"""车市助手和增长拆解共用同一公开快照与基期，离线验证贡献口径。"""

from unittest.mock import Mock

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services import local_model
from backend.services import market_service as market

QUESTION = "哪种动力对样本销量同比增长贡献最大？"
HEADERS = {"X-NEV-Version": "extended"}


@pytest.fixture
def model(monkeypatch):
    installed = Mock(return_value=None)
    monkeypatch.setattr(local_model, "_installed", installed)
    return installed


@pytest.fixture
def client(isolated_local_db, no_external_network, model):
    return TestClient(app, headers=HEADERS)


def ask(client, question=QUESTION, energy="新能源汽车"):
    response = client.post(
        "/api/market/ask",
        json={
            "question": question,
            "energy_type": energy,
            "version_digest": market.EXTENDED.version_digest,
        },
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    "question, comparison, change, delta, contribution",
    [
        (QUESTION, "yoy", "同比下降11.13%", "+46,062", "+3.80"),
        (
            "2026-10 哪种动力对样本销量环比增长贡献最大？",
            "mom",
            "环比增长3.08%",
            "+17,816",
            "+1.71",
        ),
    ],
)
def test_growth_matches_analysis(client, question, comparison, change, delta, contribution):
    result = ask(client, question)
    assert result["url"] == f"#/analysis?tab=growth&end=2026-10&comparison={comparison}"
    assert change in result["answer"] and "无法拆分到单一动力" in result["answer"]
    assert result["rows"][0][0] == "新能源（多种动力）"
    assert result["rows"][0][-2:] == [delta, contribution]
    ref = client.get(
        "/api/market/overview", params={"energy_type": "新能源汽车", "end": "2026-10"}
    ).json()["growth"][comparison]
    assert result["rows"] == [
        [
            item["energy_type"],
            f"{item['base_sales']:,}",
            f"{item['sales']:,}",
            f"{item['delta']:+,}",
            f"{item['contribution_pp']:+.2f}",
        ]
        for item in sorted(ref["items"], key=lambda row: row["delta"], reverse=True)
    ]


def test_growth_respects_selected_energy(client):
    result = ask(client, energy="纯电动")
    assert "仅有纯电动一组" in result["answer"]
    assert len(result["rows"]) == 1 and result["rows"][0][0] == "纯电动"
    assert result["rows"][0][3] == "-136,405"


@pytest.mark.parametrize(
    "question",
    [
        "2026-11 " + QUESTION,
        "2026-10 上月" + QUESTION,
        "最近三个月" + QUESTION,
        "哪些动力对全国销量增长贡献最大？",
        "比亚迪" + QUESTION,
        "预测明年" + QUESTION,
        "各能源类型对销量同比和环比增长贡献如何？",
    ],
)
def test_ambiguous_or_unsupported_requests_skip_model(client, question, model):
    result = ask(client, question)
    assert not result["rows"] and result["url"] is None
    model.assert_not_called()


@pytest.mark.parametrize(
    "previous, current, expected",
    [
        ((None, None), (5, 7), "记录不全"),
        ((0, 0), (5, 7), "样本销量为零"),
        ((2, None), (5, 7), "部分动力类型缺少记录"),
        ((2, 4), (5, 7), "正向贡献并列最大"),
        ((6, 8), (5, 7), "均未带来正向贡献"),
    ],
)
def test_comparability_and_ties(client, previous, current, expected, model):
    rows = [
        (month, label, count)
        for month, values in (("2025-10", previous), ("2026-10", current))
        for label, count in zip(("纯电动", "增程式"), values)
        if count is not None
    ]
    months, labels, counts = zip(*rows)
    frame = market.RAW_SALES.head(len(rows)).assign(
        month=pd.to_datetime(list(months)), energy_type=list(labels), sales=list(counts)
    )
    market.publish_extended(frame, 0, None)
    result = ask(client)
    assert expected in result["answer"]
    if None in previous or not any(previous):
        assert not result["rows"]
        model.assert_not_called()
