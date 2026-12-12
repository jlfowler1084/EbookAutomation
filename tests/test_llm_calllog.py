"""EB-405 Unit 3: the EA call log writer, and its use by the text provider and the vision provider."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import llm_calllog as cl  # noqa: E402
from llm_providers import text_provider  # noqa: E402

SENTINEL = "ZQX-SENTINEL-4051"


@pytest.fixture
def log_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "calls" / "log.jsonl"  # parent does not exist yet
    monkeypatch.setenv(cl.ENV_PATH, str(path))
    monkeypatch.setattr(cl, "load_config", lambda path=None: {})
    return path


def lines(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------------- writer
def test_record_writes_exact_keys_and_format(log_path):
    assert cl.record("intake", "http://127.0.0.1:8000/v1", "waited", 5, None, None, 503)
    raw = log_path.read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    [rec] = lines(log_path)
    assert set(rec) == set(cl.KEYS)
    assert rec["schema"] == 1 and rec["task"] == "intake" and rec["endpoint"] == "127.0.0.1:8000"
    assert rec["outcome"] == "waited" and rec["seconds"] == 5.0 and rec["status"] == "503"
    assert rec["job_kind"] == "production" and rec["prompt_tokens"] is None
    assert cl.TS_RE.match(rec["ts"])
    # sorted keys, compact separators
    assert raw.decode().strip() == json.dumps(rec, sort_keys=True, separators=(",", ":"))


def test_appends_do_not_overwrite(log_path):
    cl.record("text", "localhost:8000", "ok", 1.23456, 10, 20)
    cl.record("text", "localhost:8000", "failed", 0, status="ConnectionError")
    first, second = lines(log_path)
    assert first["seconds"] == 1.235 and first["prompt_tokens"] == 10 and first["completion_tokens"] == 20
    assert second["status"] == "ConnectionError"


@pytest.mark.parametrize("value,expected", [
    ("http://localhost:8000/v1/chat/completions?x=1", "localhost:8000"),
    ("http://example.test/v1", "example.test:80"),
    ("https://api.example.test/v1", "api.example.test:443"),
    ("https://user:secret@api.example.test:8443/v1", "api.example.test:8443"),
    ("host.test:9000", "host.test:9000"),
    ("host.test", "host.test:80"),
    ("", None),
    (None, None),
    ("http://", None),
    ("http://host.test:99999/v1", None),
])
def test_endpoint_is_host_port_only(value, expected):
    assert cl.endpoint_of(value) == expected


@pytest.mark.parametrize("value,expected", [
    (503, "503"), ("503", "503"), ("ConnectionError", "ConnectionError"), ("requests.ReadTimeout", "requests.ReadTimeout"),
    ("50", None), ("5030", None), ("has space", None), ("a/b", None), ("1abc", None), ("x" * 65, None),
    ("", None), (None, None), (True, None), (3.5, None), ("Boom: secret text", None),
])
def test_status_is_a_code_or_class_name_else_null(value, expected):
    assert cl.clean_status(value) == expected


def test_invalid_task_endpoint_outcome_write_nothing(log_path):
    assert not cl.record("Bad Task", "h:80", "ok")
    assert not cl.record("intake", "", "ok")
    assert not cl.record("intake", "h:80", "great")
    assert not log_path.exists()


def test_seconds_and_token_cleaning():
    line = cl.build_line("text", "h:80", "ok", seconds=-4, prompt_tokens=True, completion_tokens="7")
    assert line["seconds"] == 0.0 and line["prompt_tokens"] is None and line["completion_tokens"] is None
    assert cl.build_line("text", "h:80", "ok", seconds=float("nan"))["seconds"] == 0.0


@pytest.mark.parametrize("env_value,expected", [
    (None, "production"), ("production", "production"), ("measurement", "measurement"),
    ("MEASUREMENT", "measurement"), ("bogus", "production"), ("", "production"),
])
def test_job_kind_from_env(monkeypatch, env_value, expected):
    if env_value is None:
        monkeypatch.delenv(cl.ENV_JOB_KIND, raising=False)
    else:
        monkeypatch.setenv(cl.ENV_JOB_KIND, env_value)
    assert cl.build_line("text", "h:80", "ok")["job_kind"] == expected


# --------------------------------------------------------------------------- path and switches
def test_path_precedence(tmp_path, monkeypatch):
    cfg = {"path": str(tmp_path / "from-config.jsonl")}
    assert cl.resolve_path(env={cl.ENV_PATH: str(tmp_path / "env.jsonl")}, config=cfg) == tmp_path / "env.jsonl"
    assert cl.resolve_path(env={}, config=cfg) == tmp_path / "from-config.jsonl"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    assert cl.resolve_path(env={}, config={}) == tmp_path / "lad" / "EbookAutomation" / "llm-calls.jsonl"
    assert cl.resolve_path(env={cl.ENV_PATH: "  "}, config={}) == cl.default_path()


def test_config_path_is_used_without_env(tmp_path, monkeypatch):
    monkeypatch.delenv(cl.ENV_PATH, raising=False)
    target = tmp_path / "cfg.jsonl"
    monkeypatch.setattr(cl, "load_config", lambda path=None: {"path": str(target)})
    assert cl.record("text", "h:80", "ok")
    assert len(lines(target)) == 1


def test_disabled_by_config_writes_nothing(log_path, monkeypatch):
    monkeypatch.setattr(cl, "load_config", lambda path=None: {"enabled": False})
    assert not cl.record("text", "h:80", "ok")
    assert not log_path.exists()


def test_absent_config_block_is_tolerated(tmp_path):
    assert cl.load_config(tmp_path / "missing.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert cl.load_config(bad) == {}
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"llm": {"text": {}}}), encoding="utf-8")
    assert cl.load_config(ok) == {}


def test_unwritable_path_never_raises(tmp_path, monkeypatch):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(cl.ENV_PATH, str(blocker / "sub" / "log.jsonl"))
    monkeypatch.setattr(cl, "load_config", lambda path=None: {})
    assert cl.record("text", "h:80", "ok") is False


def test_recorder_callback_uses_fixed_fields_only(log_path):
    rec = cl.recorder("intake")
    rec({"endpoint": "127.0.0.1:8000", "outcome": "ok", "seconds": 2, "prompt_tokens": 5, "completion_tokens": 6,
         "prompt": SENTINEL, "text": SENTINEL, "task": "hijack"})
    rec({"outcome": "nonsense"})
    rec(None)  # a bad call is dropped, not raised
    [line] = lines(log_path)
    assert line["task"] == "intake" and line["prompt_tokens"] == 5
    assert SENTINEL not in log_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- text provider
@pytest.fixture
def text_env(monkeypatch, log_path):
    monkeypatch.setattr(text_provider, "load_text_config", lambda: {})
    monkeypatch.setattr(text_provider.requests, "get", Mock(side_effect=requests.ConnectionError("probe off")))
    text_provider.probe_text_endpoint.cache_clear()
    for name in ("EBOOK_TEXT_PROVIDER", "LOCAL_LLM_TEXT_BASE_URL", "LOCAL_LLM_TEXT_MODEL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def _ok_response(usage=None):
    r = Mock()
    body = {"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}]}
    if usage:
        body["usage"] = usage
    r.json.return_value = body
    return r


def test_request_text_success_records_ok_with_counts(text_env, log_path, monkeypatch):
    monkeypatch.setattr(text_provider.requests, "post",
                        Mock(return_value=_ok_response({"prompt_tokens": 11, "completion_tokens": 3})))
    text_provider.request_text(system_prompt="s", user_message=SENTINEL, max_tokens=10)
    [rec] = lines(log_path)
    assert (rec["task"], rec["outcome"], rec["endpoint"]) == ("text", "ok", "localhost:8000")
    assert rec["prompt_tokens"] == 11 and rec["completion_tokens"] == 3 and rec["status"] is None
    assert SENTINEL not in log_path.read_text(encoding="utf-8")


def test_request_text_connection_error_records_class_name_only(text_env, log_path, monkeypatch):
    monkeypatch.setattr(text_provider.requests, "post",
                        Mock(side_effect=requests.ConnectionError(f"secret host detail {SENTINEL}")))
    with pytest.raises(requests.ConnectionError):
        text_provider.request_text(system_prompt="s", user_message=SENTINEL, max_tokens=10)
    [rec] = lines(log_path)
    assert rec["outcome"] == "failed" and rec["status"] == "ConnectionError"
    assert "secret host detail" not in log_path.read_text(encoding="utf-8")
    assert SENTINEL not in log_path.read_text(encoding="utf-8")


def test_request_text_http_error_records_status_code(text_env, log_path, monkeypatch):
    err = requests.HTTPError("boom")
    err.response = Mock(status_code=503)
    resp = Mock()
    resp.raise_for_status.side_effect = err
    monkeypatch.setattr(text_provider.requests, "post", Mock(return_value=resp))
    with pytest.raises(requests.HTTPError):
        text_provider.request_text(system_prompt="s", user_message="u", max_tokens=10)
    assert lines(log_path)[0]["status"] == "503"


def test_request_text_result_unchanged_when_log_unwritable(text_env, tmp_path, monkeypatch):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(cl.ENV_PATH, str(blocker / "sub" / "log.jsonl"))
    monkeypatch.setattr(text_provider.requests, "post", Mock(return_value=_ok_response()))
    assert text_provider.request_text(system_prompt="s", user_message="u", max_tokens=10) == '{"a": 1}'


def test_request_text_job_kind_measurement(text_env, log_path, monkeypatch):
    monkeypatch.setenv(cl.ENV_JOB_KIND, "measurement")
    monkeypatch.setattr(text_provider.requests, "post", Mock(return_value=_ok_response()))
    text_provider.request_text(system_prompt="s", user_message="u", max_tokens=10)
    assert lines(log_path)[0]["job_kind"] == "measurement"


# --------------------------------------------------------------------------- vision provider
def test_vision_call_records_ok_and_failures(log_path, monkeypatch):
    import openai
    from llm_providers.local_provider import LocalVisionProvider

    monkeypatch.setattr("llm_providers.local_provider.time.sleep", lambda s: None)
    provider = LocalVisionProvider(base_url="http://10.1.2.3:8080/v1", n_ctx=32768)
    payload = {"model": "m", "messages": [{"role": "system", "content": "s"},
                                          {"role": "user", "content": [{"type": "text", "text": SENTINEL}]}]}

    ok = MagicMock()
    ok.choices[0].message.content = '{"pages": []}'
    ok.choices[0].finish_reason = "stop"
    ok.usage.prompt_tokens = 100
    ok.usage.completion_tokens = 7
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        openai.APIConnectionError(request=httpx_request()), ok,
    ]
    with patch("openai.OpenAI", return_value=client):
        provider.call(payload)
    first, second = lines(log_path)
    assert first["outcome"] == "failed" and first["status"] == "APIConnectionError"
    assert second["outcome"] == "ok" and second["task"] == "vision" and second["endpoint"] == "10.1.2.3:8080"
    assert second["prompt_tokens"] == 100 and second["completion_tokens"] == 7
    assert SENTINEL not in log_path.read_text(encoding="utf-8")


def httpx_request():
    import httpx
    return httpx.Request("POST", "http://10.1.2.3:8080/v1/chat/completions")
