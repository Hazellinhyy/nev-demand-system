"""研究页只读浏览、服务端计算及冻结输入重跑。"""

from __future__ import annotations

from fastapi import HTTPException

from ..core.version_context import get_active_version
from ..domain.research import (
    POWER,
    rolling_analysis,
    battery_analysis,
    battery_cutoffs,
    battery_conflict,
)
from ..repositories.research_repository import releases
from ..schemas.research import Battery, Rolling
from .experiment_service import save_research_snapshot
from .market_service import data_label, get_spec_rev
from .research_assets import (
    battery_months,
    books_for,
    event_signals,
    get_release,
    reconcile,
    validate_entries,
    vehicle_ranges,
)


def research_overview(user: dict, release_id: int | None = None) -> dict:
    digest, pub = get_release(release_id)
    validate_entries(pub)
    results = []
    for b in books_for(user):
        summary = {
            k: b[k]
            for k in (
                "name",
                "kind",
                "key",
                "sheets",
                "time_range",
                "cutoff",
                "count",
                "builtin",
            )
        }
        if b["kind"] == "rolling":
            checks = reconcile(b, pub["items"])
            summary.update(
                vehicle=b["vehicle"],
                maker=b["maker"],
                checks=checks,
                features=b["features"],
                matched=sum(c["status"] == "一致" for c in checks),
                conflicts=sum(
                    "冲突" in c["status"] or "多条" in c["status"] for c in checks
                ),
                forecasts=len(b["rows"]) - b["count"],
                reference=b["reference"],
            )
        else:
            months = battery_months(b, pub["items"])
            summary.update(
                months=months,
                cutoffs=battery_cutoffs(months),
                verified=sum(m["verified"] for m in months),
                gaps=sum(not r["battery"]["urls"] for r in b["rows"]),
                full_structure=sum(
                    all(
                        r["structure"].get(k) is not None
                        for k in ("bev", "phev", "erev")
                    )
                    for r in months
                ),
            )
        results.append(summary)
    return dict(
        books=results,
        version=data_label(),
        release_id=release_id,
        releases=releases(),
        supplement_count=len(pub["items"]),
        digest=digest,
        checked=pub["checked"],
        methods=POWER,
    )


def _evaluate(kind: str, inputs: dict) -> dict:
    analysis = rolling_analysis if kind == "rolling" else battery_analysis
    try:
        result = analysis(inputs)
    except (ValueError, ArithmeticError) as ex:
        raise HTTPException(422, "研究输入校验失败。" + str(ex)[:200]) from ex
    return dict(
        result,
        inputs=inputs,
        version=inputs["version"],
        version_key=inputs["version_key"],
        spec_revision=inputs["spec_revision"],
    )


def _save(user: dict, kind: str, result: dict, parent_id: int | None = None) -> int:
    return save_research_snapshot(
        user, kind, result["vehicle"] + " · " + result["algorithm"], result, parent_id
    )


def rerun_research_snapshot(user: dict, kind: str, result: dict, parent_id: int) -> int:
    inputs = result.get("inputs")
    if not inputs or inputs.get("schema") != 1:
        raise HTTPException(409, "原始研究输入不完整，无法重跑")
    return _save(user, kind, _evaluate(kind, inputs), parent_id)


def run_research(user: dict, kind: str, params: Rolling | Battery) -> dict:
    book = next(
        (b for b in books_for(user) if b["key"] == params.book and b["kind"] == kind),
        None,
    )
    if book is None:
        raise HTTPException(404, "档案不可用，请先检查模板类型和审核状态")
    digest, pub = get_release(params.release_id)
    validate_entries(pub)
    common = dict(
        schema=1,
        book=book,
        version=data_label(),
        version_key=get_active_version(),
        supplement_hash=digest,
        release_id=params.release_id,
        checked=pub["checked"],
        spec_revision=get_spec_rev(),
    )
    if kind == "rolling":
        inputs = dict(
            common,
            gate=params.gate,
            events=event_signals(book),
            checks=reconcile(book, pub["items"]),
        )
    else:
        months = battery_months(book, pub["items"])
        day = params.information_date.isoformat() if params.information_date else None
        choices = battery_cutoffs(months, day)
        if not choices:
            raise HTTPException(
                409, "没有连续 30 个月可用的装车量，请检查信息日、缺失和冲突"
            )
        cutoff = params.cutoff or choices[-1]
        if any(battery_conflict(m) for m in months if m["month"] <= cutoff):
            raise HTTPException(409, "补证装车量与原表冲突，请切换或复核补证版本")
        if day and cutoff > choices[-1]:
            raise HTTPException(422, "截止月超出所选信息日可用范围")
        inputs = dict(
            common,
            information_date=day,
            cutoff=cutoff,
            months=months,
            horizon=params.horizon,
            method=params.method,
            change=params.change,
            vehicles=vehicle_ranges(cutoff),
        )
    result = _evaluate(kind, inputs)
    rid = _save(user, kind, result) if params.save else None
    return {"id": rid, **{k: v for k, v in result.items() if k != "inputs"}}
