"""回放随附月榜和能源局月报，只在测试库与临时桌面目录中写入。"""

import json
from datetime import datetime

import pytest

from backend.core import config
from backend.core.database import db_conn
from backend.repositories import task_repository as tasks
from backend.schemas import freshness as schemas
from backend.services import charging
from backend.services.sales_publication import add_snapshot
from backend.verification.audit import BUNDLE, load_json

pytestmark = pytest.mark.usefixtures("no_external_network")

API = "/api/market/freshness"
CHECKED = "2026-12-29T08:25:00+08:00"
HOME = "https://www.nea.gov.cn/"
REPORT = HOME + "20261222/a302c83782e64c228c4007fb5c72b821/c.html"
# 用 11 月真实公布值构造最小 HTML，避免依赖在线首页当前列出的文章。
# cspell:words publishdate
ARTICLE = """
<html><head><title>2026年11月电动汽车充电设施数据</title>
<meta name="publishdate" content="2026-12-22"></head>
<body>
<p>截至2026年11月底，全国电动汽车充电基础设施（枪）总数达到2606.6万个。</p>
<p>其中，公共充电设施(枪)为534.1万个，私人充电设施（枪）达2072.5万个。</p>
<script>公共充电设施（枪）为100万个</script>
</body></html>
"""


class December(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat(CHECKED).astimezone(tz)


@pytest.fixture(autouse=True)
def fixed_clock_and_storage(monkeypatch, tmp_path):
    # 月末判断与系统运行测试的实际日期无关。
    monkeypatch.setattr(charging, "datetime", December)
    monkeypatch.setattr(schemas, "datetime", December)
    monkeypatch.setattr(charging, "now", lambda: CHECKED)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)


def test_public_freshness_uses_latest_release_and_15_official_months(client):
    response = client.get(API, headers={"X-NEV-Version": "baseline"})
    assert response.status_code == 200
    data = response.json()
    assert data["sales"] == {
        "month": "2026-10",
        "checked_at": None,
        "status": "idle",
        "target": None,
    }
    series = data["charging"]
    assert series["status"] == "idle" and series["checked_at"] is None
    items = series["items"]
    assert [item["month"] for item in items] == [
        *(f"2025-{m:02d}" for m in range(6, 13)),
        *(f"2026-{m:02d}" for m in range(1, 12)),
    ]
    assert items[0]["total"] == 1610.0
    assert items[3]["total"] == 1806.3
    assert items[-1] == {
        "month": "2026-11",
        "published": "2026-12-22",
        "total": 2606.6,
        "public": 534.1,
        "private": 2072.5,
        "url": REPORT,
    }
    for row in items:
        assert row["published"][:7] > row["month"]
        assert row["url"].startswith(HOME + row["published"].replace("-", "") + "/")
        assert abs(row["total"] - row["public"] - row["private"]) <= 0.100001
    assert charging.parse_article(REPORT, ARTICLE.encode()).model_dump() == items[-1]


def test_empty_sales_check_does_not_advance_month_or_expose_task_details(client):
    private = "private-operator/path/to/upload.xlsx"
    due = "2026-12-30T08:25:00+08:00"
    with db_conn() as conn:
        tasks.update_scheduler_config(
            conn, True, 24, datetime.fromisoformat(due).timestamp(), "online"
        )
        run = tasks.create_task_run(conn, "next", private, CHECKED, context={"file": private})
    assert client.get(API).json()["sales"] == {
        "month": "2026-10",
        "status": "checking",
        "checked_at": None,
        "target": "2026-11",
    }
    with db_conn() as conn:
        add_snapshot(conn, load_json(BUNDLE / "2026-11.json"), private, task_id=run)
        tasks.finish_task_run(conn, run, "暂无数据", private, CHECKED, error_detail=private)
        # 更新的离线导入不能覆盖上一次联网月榜检查。
        other = tasks.create_task_run(conn, "offline", private, due)
        tasks.finish_task_run(conn, other, "已完成", private, due)
    response = client.get(API)
    assert response.status_code == 200 and private not in response.text
    public = response.json()
    assert set(public.pop("charging")) == {"items", "checked_at", "status"}
    assert public == {
        "enabled": True,
        "hours": 24,
        "mode": "online",
        "next_check": due,
        "sales": {
            "month": "2026-10",
            "target": "2026-11",
            "checked_at": CHECKED,
            "status": "unpublished",
        },
    }


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("2026年11月电动", "2026年10月电动"),
        ("2026-12-22", "2026-12-21"),
        ("截至2026年11月底", "截至2026年10月底、截至2026年11月底"),
        ("2606.6万个", "2606.6万座"),
        ("534.1万个", "535.1万个"),
        ("</body>", "<p>私人充电设施（枪）达2071万个。</p></body>"),
    ],
)
def test_article_rejects_inconsistent_evidence(before, after):
    with pytest.raises(ValueError):
        charging.parse_article(REPORT, ARTICLE.replace(before, after).encode())


@pytest.mark.parametrize("published", ["2026-11-30", "2026-12-30"])
def test_month_must_end_before_publication_and_publication_cannot_be_future(published):
    url = REPORT.replace("20261222", published.replace("-", ""))
    page = ARTICLE.replace("2026-12-22", published)
    with pytest.raises(ValueError, match="发布日期与已结束的统计月份不符"):
        charging.parse_article(url, page.encode())


def test_discovery_rejects_foreign_host_and_script_injection():
    text = "电动汽车充电基础设施总数"
    foreign = REPORT.replace("nea.gov.cn", "nea.gov.cn.example.org")
    disguised = REPORT.replace("nea.gov.cn", "nea.gov.cn@example.org")
    injected = REPORT.replace("20261222", "20261221")
    page = f"""
        <a href="{foreign}">{text}</a><a href="{disguised}">{text}</a>
        <script><a href="{injected}">{text}</a></script>
        <a href="{REPORT}">{text}</a><a href="/{REPORT.removeprefix(HOME)}">{text}</a>
    """
    assert charging.discover(page.encode()) == [REPORT]
    for url in (foreign, disguised, REPORT.replace("https:", "http:")):
        with pytest.raises(ValueError):
            charging.parse_article(url, ARTICLE.encode())


def test_incremental_report_is_idempotent_and_survives_conflict_and_outage(
    client, tmp_path, monkeypatch
):
    expected = client.get(API).json()["charging"]["items"]
    seed = tmp_path / "through-october.json"
    seed.write_text(json.dumps(expected[:-1]), encoding="utf-8")
    monkeypatch.setattr(charging, "_SEED", seed)
    calls = []
    article = ARTICLE

    async def fetch(url):
        calls.append(url)
        assert charging.charging_summary()["status"] == "checking"
        if url == HOME:
            return f'<a href="{REPORT}">2026年11月电动汽车充电设施数据</a>'.encode()
        assert url == REPORT
        if not article:
            raise OSError("月报暂时不可达")
        return article.encode()

    monkeypatch.setattr(charging, "_fetch", fetch)
    charging.refresh_charging()
    assert not calls
    monkeypatch.setattr(config, "is_desktop", lambda: True)
    assert client.get(API).json()["charging"]["items"] == expected[:-1]
    assert not calls

    def refresh(status):
        calls.clear()
        charging.refresh_charging()
        result = client.get(API).json()["charging"]
        assert calls == [HOME, REPORT]
        assert result == {"status": status, "checked_at": CHECKED, "items": expected}

    refresh("updated")
    refresh("current")
    # 总分项仍然相符，但同月数据有变化，不能静默改写已核验的记录。
    article = ARTICLE.replace("2606.6", "2607.6").replace("534.1", "535.1")
    refresh("error")
    article = ""
    refresh("error")
    article = ARTICLE
    refresh("current")
    assert json.loads(seed.read_text(encoding="utf-8")) == expected[:-1]
