"""全部使用临时小文件和进程替身。禁止访问真实下载站、本机 Ollama 或已有模型。"""

# cspell:words ollama gguf modelfile geturl getresponse urlopen
import hashlib
import json
import subprocess
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core import model_package as package

DATA = b"GGUF-local-fixture"
HASH = hashlib.sha256(DATA).hexdigest()
LOCAL = {"modelfile": f"# generated\nFROM /models/blobs/sha256-{HASH}\n"}


class Reply(BytesIO):
    def __init__(self, body, status=200, interval="", url="https://example.invalid/model"):
        super().__init__(body)
        self.url = url
        self.status = status
        self.headers = {"Content-Range": interval}

    def geturl(self):
        return self.url


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch, no_external_network):
    # 连回环连接和进程探测也一并替换。无论被测逻辑走哪个分支都不会触及本机服务。
    path = tmp_path / package.FILENAME
    recipe = tmp_path / "Modelfile"
    recipe.write_text(f"FROM ./{path.name}\n", encoding="utf-8")
    fetch = Mock(side_effect=AssertionError("不应下载模型"))
    http = Mock(side_effect=AssertionError("不应访问本机服务"))
    process = SimpleNamespace(
        Popen=Mock(),
        run=Mock(),
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
        SubprocessError=subprocess.SubprocessError,
    )
    monkeypatch.setattr(package, "DIRECTORY", tmp_path)
    monkeypatch.setattr(package, "SIZE", len(DATA))
    monkeypatch.setattr(package, "SHA256", HASH)
    monkeypatch.setattr(package, "_executable", lambda: "fake-ollama")
    monkeypatch.setattr(package, "HTTPConnection", http)
    monkeypatch.setattr(package.urllib.request, "urlopen", fetch)
    monkeypatch.setattr(package, "subprocess", process)
    monkeypatch.setattr(
        package, "time", SimpleNamespace(sleep=lambda _: None, monotonic=lambda: 0.0)
    )
    return SimpleNamespace(
        path=path,
        part=path.with_suffix(".gguf.part"),
        recipe=recipe,
        fetch=fetch,
        http=http,
        process=process,
    )


@pytest.mark.parametrize("body", [DATA[:-1], b"X" + DATA[1:], DATA + b"X"])
def test_invalid_existing_file_is_never_replaced(sandbox, body):
    sandbox.path.write_bytes(body)
    with pytest.raises(ValueError):
        package.verify(sandbox.path)
    with pytest.raises(ValueError):
        package.obtain()
    assert sandbox.path.read_bytes() == body
    sandbox.fetch.assert_not_called()


@pytest.mark.parametrize("temporary", [True, False])
def test_complete_file_needs_no_request(sandbox, temporary):
    (sandbox.part if temporary else sandbox.path).write_bytes(DATA)
    assert package.obtain() == sandbox.path
    package.verify(sandbox.path)
    assert not sandbox.part.exists()
    sandbox.fetch.assert_not_called()


@pytest.mark.parametrize("offset,status", [(0, 200), (4, 206), (4, 200)])
def test_download_or_resume_even_if_range_ignored(sandbox, offset, status):
    if offset:
        sandbox.part.write_bytes(DATA[:offset])
    interval = f"bytes {offset}-{len(DATA) - 1}/{len(DATA)}"
    reply = Reply(DATA[offset:] if status == 206 else DATA, status, interval)
    sandbox.fetch.side_effect = [reply]
    assert package.obtain().read_bytes() == DATA
    assert not sandbox.part.exists()
    request = sandbox.fetch.call_args.args[0]
    assert request.full_url == package.URL
    assert request.get_header("Range") == (f"bytes={offset}-" if offset else None)
    assert request.get_header("Accept-encoding") == "identity"


@pytest.mark.parametrize(
    "body,status,interval,url",
    [
        (DATA, 200, "", "http://example.invalid/model"),
        (DATA, 503, "", "https://example.invalid/model"),
        (DATA[4:], 206, "bytes 0-2/3", "https://example.invalid/model"),
        (DATA + b"!", 200, "", "https://example.invalid/model"),
        (DATA[:-1], 200, "", "https://example.invalid/model"),
        (b"X" + DATA[1:], 200, "", "https://example.invalid/model"),
    ],
)
def test_invalid_response_never_publishes(sandbox, body, status, interval, url):
    sandbox.part.write_bytes(DATA[:4])
    sandbox.fetch.side_effect = [Reply(body, status, interval, url)]
    with pytest.raises(ValueError):
        package.obtain()
    assert not sandbox.path.exists()


def test_interrupted_download_keeps_only_received_bytes(sandbox):
    reply = Reply(b"")
    reply.read = Mock(side_effect=[DATA[:5], TimeoutError()])
    sandbox.fetch.side_effect = [reply]
    with pytest.raises(TimeoutError):
        package.obtain()
    assert not sandbox.path.exists()
    assert sandbox.part.read_bytes() == DATA[:5]


def test_metadata_requires_exact_local_blob_name():
    assert package.matches(LOCAL)
    assert package.matches({"modelfile": f'FROM "C:\\My Models\\sha256-{HASH}"'})
    assert package.matches({"modelfile": f"FROM sha256:{HASH}"})
    for info in (
        {},
        {"modelfile": f"# FROM sha256-{HASH}"},
        {"modelfile": f"FROM sha256-{HASH}.bak"},
        {"modelfile": f"FROM another-{HASH}"},
        {**LOCAL, "remote_host": "example.invalid"},
        {**LOCAL, "remote_model": package.MODEL},
    ):
        assert not package.matches(info)


@pytest.mark.parametrize("status", [200, 404, 500])
def test_metadata_distinguishes_absent_and_unavailable(sandbox, status):
    conn = Mock()
    sandbox.http.side_effect = [conn]
    payload = LOCAL if status == 200 else {"error": "failed"}
    conn.getresponse.return_value = Reply(json.dumps(payload).encode(), status)
    if status == 500:
        with pytest.raises(ValueError):
            package._metadata()
    else:
        assert package._metadata() == (LOCAL if status == 200 else None)
    assert sandbox.http.call_args.args[:2] == ("127.0.0.1", 11434)
    method, endpoint, body, _ = conn.request.call_args.args
    assert (method, endpoint, json.loads(body)) == ("POST", "/api/show", {"model": package.MODEL})
    conn.close.assert_called_once()


@pytest.mark.parametrize("same", [True, False])
def test_existing_model_and_service_are_never_replaced(sandbox, monkeypatch, same):
    existing = LOCAL if same else {"modelfile": "FROM /models/other"}
    monkeypatch.setattr(package, "_metadata", lambda: existing)
    if same:
        with package.runtime(install=True):
            pass
    else:
        with pytest.raises(ValueError):
            with package.runtime(install=True):
                pytest.fail("来源不同的同名模型应拒绝安装")
    sandbox.fetch.assert_not_called()
    sandbox.process.run.assert_not_called()
    sandbox.process.Popen.assert_not_called()
    sandbox.process.Popen.return_value.terminate.assert_not_called()
    sandbox.process.Popen.return_value.kill.assert_not_called()


def test_normal_start_never_downloads_missing_weights(sandbox, monkeypatch):
    monkeypatch.setattr(package, "_metadata", lambda: None)
    with package.runtime():
        pass
    sandbox.fetch.assert_not_called()
    sandbox.process.run.assert_not_called()
    sandbox.process.Popen.assert_not_called()


@pytest.mark.parametrize("valid_recipe,valid_import", [(True, True), (False, False), (True, False)])
def test_install_validates_recipe_and_imported_source(
    sandbox, monkeypatch, valid_recipe, valid_import
):
    if not valid_recipe:
        sandbox.recipe.write_text("FROM wrong-model\n", encoding="utf-8")
    sandbox.fetch.side_effect = [Reply(DATA)]
    monkeypatch.setattr(
        package, "_metadata", Mock(side_effect=[None, None, LOCAL if valid_import else {}])
    )
    if valid_import:
        with package.runtime(install=True):
            pass
    else:
        with pytest.raises(ValueError):
            with package.runtime(install=True):
                pytest.fail("不能接受错误的来源")
    if not valid_recipe:
        sandbox.process.run.assert_not_called()
        return
    command = sandbox.process.run.call_args
    assert command.args[0] == ["fake-ollama", "create", package.MODEL, "-f", str(sandbox.recipe)]
    assert command.kwargs["cwd"] == sandbox.path.parent and command.kwargs["check"]
    env = command.kwargs["env"]
    assert env["OLLAMA_HOST"] == "127.0.0.1:11434" and env["OLLAMA_NO_CLOUD"] == "1"


@pytest.mark.parametrize("timeout", [True, False])
def test_only_owned_process_is_stopped_on_exception(sandbox, monkeypatch, timeout):
    monkeypatch.setattr(
        package,
        "_metadata",
        Mock(side_effect=[ConnectionRefusedError(), TimeoutError(), LOCAL, LOCAL]),
    )
    child = sandbox.process.Popen.return_value
    child.poll.return_value = None
    if timeout:
        child.wait.side_effect = [subprocess.TimeoutExpired("serve", 5), 0]
    with pytest.raises(RuntimeError, match="退出"):
        with package.runtime():
            child.terminate.assert_not_called()
            raise RuntimeError("退出")
    assert sandbox.process.Popen.call_args.args[0] == ["fake-ollama", "serve"]
    child.terminate.assert_called_once()
    assert child.kill.call_count == int(timeout)
    assert child.wait.call_count == 1 + int(timeout)
