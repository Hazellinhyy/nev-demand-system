"""问答使用隔离库的真实市场快照，模型发现、推理与传输均离线回放。"""

# cspell:words qwen gguf
import json
from unittest.mock import Mock

import pytest

from backend.services import local_model

pytestmark = pytest.mark.usefixtures("no_external_network")
PUBLIC = "/api/market/ask"
STUDY = "/api/forecast/ask"
EXTENDED = {"X-NEV-Version": "extended"}
TREND = "Model Y 最近三个月销量走势如何？"
MODEL = "qwen2.5:1.5b"


@pytest.fixture(autouse=True)
def transport(monkeypatch):
    # 即便有本地模型服务在运行，也不允许测试接入它。
    connection = Mock()
    monkeypatch.setattr(local_model, "HTTPConnection", connection)
    return connection


def test_transport_is_loopback_only_and_never_follows_redirects(transport, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "https://example.org")
    response = transport.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"models":[]}'
    assert local_model._request("tags") == {"models": []}
    transport.assert_called_once_with("127.0.0.1", 11434, timeout=3)
    assert transport.return_value.request.call_args.args[:2] == ("GET", "/api/tags")
    response.status = 302
    with pytest.raises(ValueError):
        local_model._request("chat", {"model": MODEL})
    transport.assert_called_with("127.0.0.1", 11434, timeout=25)
    assert transport.return_value.request.call_args.args[:2] == ("POST", "/api/chat")
    assert transport.call_count == transport.return_value.close.call_count == 2


@pytest.fixture
def model(monkeypatch):
    state = {"calls": [], "tags": {}, "show": {}, "mode": "valid"}

    def request(endpoint, payload: dict | None = None):
        state["calls"].append(endpoint)
        metadata = {"details": {"format": "gguf"}}
        if endpoint == "tags":
            return {"models": [{"name": MODEL, **metadata, **state["tags"]}]}
        assert payload is not None
        if endpoint == "show":
            assert payload == {"model": MODEL}
            return metadata | state["show"]
        assert endpoint == "chat" and payload["model"] == MODEL and not payload["stream"]
        if state["mode"] == "offline":
            raise OSError("private-service-detail")
        choices = json.loads(payload["messages"][1]["content"])
        assert set(choices) == {"问题", "重点", "解读", "追问"}
        schema = payload["format"]
        assert not schema["additionalProperties"]
        draft = {}
        for field in ("重点", "解读", "追问"):
            assert schema["properties"][field]["enum"] == choices[field]
            draft[field] = choices[field][0]
        if state["mode"] == "tamper":
            draft["重点"] = draft["重点"].replace("7,807", "999,999")
        return {"done": True, "message": {"content": json.dumps(draft)}}

    monkeypatch.setattr(local_model, "_request", request)
    return state


@pytest.fixture
def digest(client):
    return client.get("/api/versions").json()["extended_digest"]


def ask(client, digest, question=TREND, *, headers=None):
    response = client.post(
        STUDY if headers else PUBLIC,
        headers=EXTENDED | (headers or {}),
        json={"question": question, "version_digest": digest},
    )
    assert response.status_code == 200, response.text[:300]
    data = response.json()
    assert data["version_digest"] == digest
    return data


def test_verified_trend_ranking_and_charging(client, digest, model):
    trend = ask(client, digest)
    assert model["calls"] == ["tags", "show", "chat"]
    assert trend["model"] == MODEL and trend["follow_up"]
    assert [row[:2] for row in trend["rows"]] == [
        ["2026-08", "29,260"],
        ["2026-09", "50,359"],
        ["2026-10", "7,807"],
    ]
    assert "87,426" in trend["answer"] and "先升后降" in trend["answer"]
    rank = ask(client, digest, "最新月新能源车销量前三名是谁？")
    assert [row[:3] for row in rank["rows"]] == [
        ["1", "星愿", "50,190"],
        ["2", "元UP", "28,514"],
        ["3", "零跑A10", "27,247"],
    ]
    assert "2026-10" in rank["source"] and "tab=vehicle" in rank["url"]
    charging = ask(client, digest, "全国充电设施同比增长多少？")
    assert [row[:2] for row in charging["rows"]] == [["2025-11", "1,932.2"], ["2026-11", "2,606.6"]]
    assert "同比增长34.90%" in charging["answer"]
    assert charging["url"].startswith("https://www.nea.gov.cn/20261222/")


@pytest.mark.parametrize("stage", ["tags", "show"])
@pytest.mark.parametrize("key", ["remote_model", "remote_host"])
def test_remote_metadata_blocks_chat(client, digest, model, stage, key):
    model[stage][key] = "cloud"
    result = ask(client, digest)
    assert model["calls"] == (["tags"] if stage == "tags" else ["tags", "show"])
    assert result["model"] is None and "87,426" in result["answer"]


@pytest.mark.parametrize("mode", ["tamper", "offline"])
def test_untrusted_or_disconnected_model_falls_back_to_facts(client, digest, model, mode):
    model["mode"] = mode
    result = ask(client, digest)
    assert model["calls"] == ["tags", "show", "chat"]
    assert result["model"] is None and result["follow_up"] is None
    assert "7,807" in result["answer"] and "87,426" in result["answer"]
    assert "999,999" not in str(result) and "private-service-detail" not in str(result)


@pytest.mark.parametrize(
    "question", ["2026-11 Model Y 销量如何？", "Model Y 在 2026-11 的销量如何？"]
)
def test_unobserved_month_does_not_invent_sales(client, digest, model, question):
    empty = ask(client, digest, question)
    assert "2026-10" in empty["answer"] and "2026-11" in empty["answer"]
    assert empty["rows"] == [] and empty["model"] is None
    assert not model["calls"]


def test_invalid_fields_and_stale_snapshot_skip_model(client, digest, model):
    body = {"question": TREND, "version_digest": digest}
    assert client.post(PUBLIC, headers={"X-NEV-Version": "baseline"}, json=body).status_code == 409
    for extra in (
        {"role": "analyst"},
        {"model": MODEL},
        {"question": " "},
        {"question": "长" * 181},
    ):
        assert client.post(PUBLIC, headers=EXTENDED, json=body | extra).status_code == 422
    assert not model["calls"]


def test_analyst_only_study_matches_context_endpoint(client, digest, model, register_login):
    question = "Model Y 三个月回测哪个方法 MAE 最低？"
    body = {"question": question, "version_digest": digest}
    user, viewer = register_login()
    _, admin = register_login(admin=True)
    assert client.post(STUDY, headers=EXTENDED, json=body).status_code == 401
    assert client.post(STUDY, headers=EXTENDED | viewer, json=body).status_code == 403
    assert "分析员" in ask(client, digest, question)["answer"]
    changed = client.patch(
        f"/api/admin/users/{user['id']}", headers=admin, json={"role": "analyst"}
    )
    assert changed.status_code == 200
    login = client.post(
        "/api/auth/login", json={"username": user["username"], "password": "TestPass123"}
    )
    analyst = {"Authorization": "Bearer " + login.json()["token"]}
    assert (
        client.post(STUDY, headers=analyst | {"X-NEV-Version": "baseline"}, json=body).status_code
        == 409
    )
    assert not model["calls"]
    result = ask(client, digest, question, headers=analyst)
    ref = client.get(
        "/api/forecast/context",
        headers=EXTENDED | analyst,
        params={
            "vehicle": "Model Y",
            "energy_type": "新能源汽车",
            "horizon": 3,
            "version_digest": digest,
        },
    ).json()
    expected = sorted(ref["methods"], key=lambda row: row["mae"])
    assert ref["available"] and ref["points"] == 3 * ref["folds"]
    assert [row[:2] for row in result["rows"]] == [
        [item["name"], f"{item['mae']:,.2f}"] for item in expected
    ]
    assert expected[0]["name"] in result["answer"] and "MAE" in result["answer"]
    assert "2026-10" in result["source"] and model["calls"] == ["tags", "show", "chat"]
