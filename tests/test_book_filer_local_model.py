"""EB-366 Unit 2: local-only model client and identity probe (tools/book_filer/local_model.py).

Nothing in the suite blocks network access by default, so this module installs a
socket guard: every HTTP interaction goes through a fake transport adapter mounted
on a real ``requests.Session``, and any attempt to open a real socket fails loudly.
"""
from __future__ import annotations

import ast
import json
import socket
import sys
from pathlib import Path

import pytest
import requests
from requests.adapters import BaseAdapter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import local_model  # noqa: E402
from book_filer.config import IntakeConfig, load_intake_config  # noqa: E402
from book_filer.local_model import (  # noqa: E402
    HarnessFault,
    Identity,
    LocalModelClient,
    identity_changed,
)

SENTINEL = "ZQX-SENTINEL-5520"
SCHEMA = {"type": "object", "properties": {"kind": {"type": "string"}}, "required": ["kind"]}
CHAT_PATH = "/v1/chat/completions"
MODELS_PATH = "/v1/models"
PROPS_PATH = "/props"


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


# --------------------------------------------------------------------------- fake gateway
def make_response(status=200, body=None, headers=None, raw: bytes | None = None) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = raw if raw is not None else json.dumps(body if body is not None else {}).encode("utf-8")
    r.headers.update(headers or {})
    r.encoding = "utf-8"
    return r


class FakeGateway(BaseAdapter):
    """Queued responses keyed by (method, path); exceptions in the queue are raised."""

    def __init__(self) -> None:
        super().__init__()
        self.queues: dict[tuple[str, str], list] = {}
        self.calls: list[tuple[requests.PreparedRequest, dict]] = []

    def queue(self, method: str, path: str, *items) -> None:
        self.queues.setdefault((method, path), []).extend(items)

    def send(self, request, **kwargs):
        self.calls.append((request, kwargs))
        path = request.path_url.split("?", 1)[0]
        q = self.queues.get((request.method, path))
        assert q, f"unexpected request {request.method} {request.url}"
        item = q.pop(0) if len(q) > 1 else q[0]
        if isinstance(item, BaseException):
            raise item
        item.request = request
        item.url = request.url
        return item

    def close(self) -> None:  # pragma: no cover
        pass

    def requests_to(self, path: str) -> list[requests.PreparedRequest]:
        return [r for r, _ in self.calls if r.path_url.split("?", 1)[0] == path]


def chat_ok(content='{"kind": "book"}', *, finish="stop", tier="flash", backend="flash-model-a", sel="sel-1", usage=(10, 5)):
    return make_response(
        200,
        {
            "choices": [{"message": {"content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]},
        },
        {"X-SB-Tier": tier, "X-SB-Selection-Id": sel, "X-SB-Backend-Model": backend},
    )


def models_ok(tier="flash", backend="flash-model-a", sel="sel-1", alias="sb-chat"):
    return make_response(200, {"data": [{"id": alias, "selected_tier": tier, "selection_id": sel, "backend_model": backend}]})


def props_ok(weights="Weights-A-QTEST-00001-of-00005.gguf", ftype="QTEST - 1.00 bpw", build="b1-abc", n_ctx=131072):
    return make_response(
        200,
        {
            "model_path": f"C:\\models\\dir\\{weights}",
            "model_ftype": ftype,
            "build_info": build,
            "total_slots": 1,
            "default_generation_settings": {"n_ctx": n_ctx},
        },
    )


def make_config(tmp_path, base="http://127.0.0.1:8000/v1", props="http://127.0.0.1:8082/props") -> IntakeConfig:
    return IntakeConfig(
        model_base_url=base,
        model_alias="sb-chat",
        props_url=props,
        download_source=None,
        working_root=tmp_path / "work",
    )


@pytest.fixture
def gw():
    return FakeGateway()


@pytest.fixture
def sleeps():
    return []


def make_client(tmp_path, gw, sleeps, **kw) -> LocalModelClient:
    return LocalModelClient(make_config(tmp_path, **kw.pop("cfg", {})), transport=gw, sleep=sleeps.append, **kw)


def known_identity(gw, client) -> Identity:
    gw.queue("GET", MODELS_PATH, models_ok())
    gw.queue("GET", PROPS_PATH, props_ok())
    ident = client.probe_identity()
    assert ident.known, ident.reason
    return ident


def ask(client, ident, **kw):
    return client.complete("sys prompt", "user text", SCHEMA, max_tokens=800, expected_identity=ident, **kw)


# --------------------------------------------------------------------------- request shape
def test_one_post_with_pinned_parameters(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok('{"kind": "book"}'))
    ans = ask(client, ident)
    posts = gw.requests_to(CHAT_PATH)
    assert len(posts) == 1
    assert posts[0].url == "http://127.0.0.1:8000/v1/chat/completions"
    body = json.loads(posts[0].body)
    assert body["model"] == "sb-chat"
    assert body["temperature"] == 0
    assert isinstance(body["seed"], int)
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["max_tokens"] == 800
    assert body["messages"][0] == {"role": "system", "content": "sys prompt"}
    assert body["messages"][1] == {"role": "user", "content": "user text"}
    rf = body["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"] == SCHEMA
    assert ans.status == "completed"
    assert ans.text == '{"kind": "book"}'
    assert ans.finish_reason == "stop"
    assert (ans.prompt_tokens, ans.completion_tokens) == (10, 5)
    assert ans.attempts_used == 1


def test_localhost_is_connected_as_the_literal_loopback_address(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps, cfg={"base": "http://localhost:8000/v1", "props": "http://localhost:8082/props"})
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok())
    ask(client, ident)
    for req, _ in gw.calls:
        assert "localhost" not in req.url.lower()
        assert req.url.startswith(("http://127.0.0.1:8000/", "http://127.0.0.1:8082/"))


def test_request_timeout_sits_below_the_gateways_120_seconds(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok())
    ask(client, ident)
    _, kwargs = gw.calls[-1]
    timeout = kwargs["timeout"]
    read_timeout = timeout[1] if isinstance(timeout, tuple) else timeout
    assert 0 < read_timeout < 120


# --------------------------------------------------------------------------- R14: local only
def test_cloud_switches_keys_proxies_and_settings_cannot_move_the_request(tmp_path, gw, sleeps, monkeypatch):
    monkeypatch.setenv("EBOOK_TEXT_PROVIDER", "claude")
    monkeypatch.setenv("LOCAL_LLM_TEXT_BASE_URL", "https://api.example-cloud.test/v1")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "https://api.example-cloud.test/v1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", SENTINEL)
    monkeypatch.setenv("OPENAI_API_KEY", SENTINEL)
    for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(proxy, "http://proxy.example-cloud.test:3128")
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"llm": {"text": {"provider": "claude", "base_url": "https://api.example-cloud.test/v1"}}, "library": {}}),
        encoding="utf-8",
    )
    cfg = load_intake_config(settings)
    client = LocalModelClient(cfg, transport=gw, sleep=sleeps.append)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok())
    ask(client, ident)
    assert gw.calls, "no request was made"
    for req, kwargs in gw.calls:
        assert req.url.startswith(("http://127.0.0.1:8000/", "http://127.0.0.1:8082/")), req.url
        assert not kwargs.get("proxies"), "a proxy reached the transport"
        assert SENTINEL not in json.dumps(dict(req.headers))
        assert "x-api-key" not in {k.lower() for k in req.headers}
        assert "authorization" not in {k.lower() for k in req.headers}


def test_redirect_to_another_host_is_a_failure_and_is_not_followed(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(307, {}, {"Location": "http://other-host.example/v1/chat/completions"}))
    with pytest.raises(HarnessFault):
        ask(client, ident)
    assert len(gw.requests_to(CHAT_PATH)) == 1
    assert all("other-host" not in r.url for r, _ in gw.calls)


def test_local_model_module_reads_no_environment_and_imports_no_llm_providers():
    source = Path(local_model.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] + [getattr(node, "module", None) or ""]
            assert not any("llm_providers" in n or "scan_bench" in n for n in names), names
    assert "environ" not in source and "getenv" not in source
    assert "trust_env = False" in source or "trust_env=False" in source


# --------------------------------------------------------------------------- status handling
def test_503_with_retry_hint_waits_then_succeeds(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue(
        "POST",
        CHAT_PATH,
        make_response(503, {"error": {"message": SENTINEL}}, {"Retry-After": "5"}),
        make_response(503, {"error": {}}, {"Retry-After": "5"}),
        chat_ok(),
    )
    ans = ask(client, ident)
    assert ans.status == "completed"
    assert sleeps == [5, 5]
    assert ans.attempts_used == 1  # a 503 is waiting, not an attempt


def test_503_past_the_total_wait_is_not_assessed(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps, max_503_wait_s=12)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(503, {}, {"Retry-After": "5"}))
    ans = ask(client, ident)
    assert ans.status == "not_assessed"
    assert sum(sleeps) <= 12
    assert len(gw.requests_to(CHAT_PATH)) == 3  # first try plus two retries within the budget


@pytest.mark.parametrize(
    "failure",
    [
        make_response(504, {}),
        make_response(502, {}),
        make_response(500, {}),
        requests.exceptions.ReadTimeout("slow"),
        requests.exceptions.ConnectionError("down"),
    ],
    ids=["504", "502", "500", "timeout", "connection"],
)
def test_transient_failures_stop_at_the_attempt_cap(tmp_path, gw, sleeps, failure):
    client = make_client(tmp_path, gw, sleeps, max_attempts=3)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, failure)
    ans = ask(client, ident)
    assert ans.status == "not_assessed"
    assert len(gw.requests_to(CHAT_PATH)) == 3
    assert ans.attempts_used == 3


def test_the_attempt_cap_is_per_request_and_the_client_takes_no_count_from_earlier_sessions(tmp_path, gw, sleeps):
    import inspect

    client = make_client(tmp_path, gw, sleeps, max_attempts=3)
    assert "prior_attempts" not in inspect.signature(type(client).complete).parameters
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(504, {}))
    first = ask(client, ident)
    assert first.status == "not_assessed" and first.attempts_used == 3
    second = ask(client, ident)  # a later session's request for the same row starts fresh
    assert second.status == "not_assessed" and second.attempts_used == 3
    assert len(gw.requests_to(CHAT_PATH)) == 6


def test_a_400_is_a_harness_fault_and_nothing_is_stored(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(400, {"error": {"message": SENTINEL}}))
    with pytest.raises(HarnessFault) as exc:
        ask(client, ident)
    assert SENTINEL not in str(exc.value)  # server text never travels in the exception
    assert len(gw.requests_to(CHAT_PATH)) == 1


def test_truncated_and_empty_answers_are_invalid_output(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok('{"kind": "bo', finish="length"))
    cut = ask(client, ident)
    assert cut.status == "invalid_output" and cut.finish_reason == "length"
    gw.queues[("POST", CHAT_PATH)] = [chat_ok("")]
    empty = ask(client, ident)
    assert empty.status == "invalid_output"
    gw.queues[("POST", CHAT_PATH)] = [chat_ok(None)]
    none = ask(client, ident)
    assert none.status == "invalid_output"


def test_an_unparseable_200_body_is_invalid_output_not_a_crash(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    sb = {"X-SB-Tier": "flash", "X-SB-Selection-Id": "sel-1", "X-SB-Backend-Model": "flash-model-a"}
    gw.queue("POST", CHAT_PATH, make_response(200, raw=b"<html>not json</html>", headers=sb))
    assert ask(client, ident).status == "invalid_output"


def test_completing_with_an_unknown_identity_is_refused(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, models_ok())
    gw.queue("GET", PROPS_PATH, requests.exceptions.ConnectionError("down"))
    ident = client.probe_identity()
    assert not ident.known
    with pytest.raises(HarnessFault):
        ask(client, ident)
    assert gw.requests_to(CHAT_PATH) == []


# --------------------------------------------------------------------------- identity
def test_identity_from_model_entry_plus_props(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    assert ident.tier == "flash"
    assert ident.weights_file == "Weights-A-QTEST-00001-of-00005.gguf"
    assert ident.quantisation == "QTEST - 1.00 bpw"
    assert ident.n_ctx == 131072
    assert ident.build == "b1-abc"
    assert ident.selection_id == "sel-1" and ident.backend_model == "flash-model-a"
    assert len(ident.fingerprint) == 64


def test_tier_is_read_from_selected_tier_the_gateways_real_field_name_and_bare_tier_still_works(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, models_ok())
    gw.queue("GET", PROPS_PATH, props_ok())
    assert client.probe_identity().known
    entry = {"id": "sb-chat", "tier": "flash", "selection_id": "sel-1", "backend_model": "flash-model-a"}
    gw.queues[("GET", MODELS_PATH)] = [make_response(200, {"data": [entry]})]
    assert client.probe_identity().known  # tolerated alias
    entry = {"id": "sb-chat", "selected_tier": "pro", "selection_id": "sel-1", "backend_model": "flash-model-a"}
    gw.queues[("GET", MODELS_PATH)] = [make_response(200, {"data": [entry]})]
    assert not client.probe_identity().known  # a non-flash selected_tier is refused


def test_fingerprint_ignores_the_session_id_but_not_the_weights(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    a = known_identity(gw, client)
    gw.queues[("GET", MODELS_PATH)] = [models_ok(sel="sel-2")]
    b = client.probe_identity()
    assert b.known and b.selection_id == "sel-2"
    assert a.fingerprint == b.fingerprint
    gw.queues[("GET", PROPS_PATH)] = [props_ok(weights="Weights-B-QTEST-00001-of-00005.gguf")]
    c = client.probe_identity()
    assert c.known and c.fingerprint != a.fingerprint
    for field_change in (props_ok(ftype="Q8_0"), props_ok(build="b2-def"), props_ok(n_ctx=65536)):
        gw.queues[("GET", PROPS_PATH)] = [field_change]
        assert client.probe_identity().fingerprint != a.fingerprint


def test_answer_with_a_different_tier_or_backend_header_is_discarded_as_identity_change(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok(tier="pro"))
    wrong_tier = ask(client, ident)
    assert wrong_tier.status == "identity_changed" and wrong_tier.text == ""
    gw.queues[("POST", CHAT_PATH)] = [chat_ok(backend="flash-model-b")]
    wrong_backend = ask(client, ident)
    assert wrong_backend.status == "identity_changed" and wrong_backend.text == ""
    gw.queues[("POST", CHAT_PATH)] = [chat_ok(sel="sel-2")]
    wrong_selection = ask(client, ident)
    assert wrong_selection.status == "identity_changed" and wrong_selection.text == ""
    gw.queues[("POST", CHAT_PATH)] = [make_response(200, {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})]
    missing = ask(client, ident)
    assert missing.status == "identity_changed"  # absent headers cannot confirm identity


def test_props_unreachable_or_non_flash_tier_is_unknown(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, models_ok())
    gw.queue("GET", PROPS_PATH, requests.exceptions.ConnectionError("down"))
    a = client.probe_identity()
    assert not a.known and a.fingerprint == "" and a.reason
    gw.queues[("GET", PROPS_PATH)] = [props_ok()]
    gw.queues[("GET", MODELS_PATH)] = [models_ok(tier="pro")]
    b = client.probe_identity()
    assert not b.known
    gw.queues[("GET", MODELS_PATH)] = [make_response(503, {}, {"Retry-After": "5"})]
    c = client.probe_identity()
    assert not c.known
    gw.queues[("GET", MODELS_PATH)] = [models_ok()]
    gw.queues[("GET", PROPS_PATH)] = [make_response(200, {"total_slots": 1})]  # no weights identity
    d = client.probe_identity()
    assert not d.known


def test_two_probes_in_one_process_see_a_change_and_the_probe_is_never_cached(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    first = known_identity(gw, client)
    gw.queues[("GET", PROPS_PATH)] = [props_ok(weights="Weights-C-QTEST-00001-of-00005.gguf")]
    second = client.probe_identity()
    assert identity_changed(first, second) is True
    assert identity_changed(first, first) is False
    assert len(gw.requests_to(MODELS_PATH)) == 2 and len(gw.requests_to(PROPS_PATH)) == 2
    # an unknown identity is always a change from a known one, and unknown vs unknown is not "the same build"
    unknown = Identity.unknown("test")
    assert identity_changed(first, unknown) is True
    assert identity_changed(unknown, unknown) is True


def test_probe_never_follows_a_redirect(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, make_response(302, {}, {"Location": "http://other-host.example/v1/models"}))
    gw.queue("GET", PROPS_PATH, props_ok())
    ident = client.probe_identity()
    assert not ident.known
    assert all("other-host" not in r.url for r, _ in gw.calls)


# --------------------------------------------------------------------------- EB-405 Unit 3: call recorder
def recorded_client(tmp_path, gw, sleeps, calls, **kw):
    return make_client(tmp_path, gw, sleeps, call_recorder=calls.append, **kw)


def test_recorder_sees_a_503_wait_then_an_ok_with_token_counts(tmp_path, gw, sleeps):
    calls: list[dict] = []
    client = recorded_client(tmp_path, gw, sleeps, calls)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(503, {"error": {"message": SENTINEL}}, {"Retry-After": "5"}),
             chat_ok(usage=(21, 8)))
    assert ask(client, ident).status == "completed"
    assert [c["outcome"] for c in calls] == ["waited", "ok"]
    assert calls[0]["seconds"] == 5 and calls[0]["status"] == 503
    assert calls[1]["prompt_tokens"] == 21 and calls[1]["completion_tokens"] == 8
    assert all(c["endpoint"] == "127.0.0.1:8000" for c in calls)
    assert SENTINEL not in json.dumps(calls)


def test_recorder_sees_skipped_when_the_503_budget_runs_out(tmp_path, gw, sleeps):
    calls: list[dict] = []
    client = recorded_client(tmp_path, gw, sleeps, calls, max_503_wait_s=12)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(503, {}, {"Retry-After": "5"}))
    assert ask(client, ident).status == "not_assessed"
    assert [c["outcome"] for c in calls] == ["waited", "waited", "skipped"]
    assert calls[-1]["seconds"] == 10


def test_recorder_sees_one_failed_line_per_failed_attempt_and_on_a_400(tmp_path, gw, sleeps):
    calls: list[dict] = []
    client = recorded_client(tmp_path, gw, sleeps, calls, max_attempts=3)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, requests.exceptions.ConnectionError(f"down {SENTINEL}"))
    assert ask(client, ident).status == "not_assessed"
    assert [(c["outcome"], c["status"]) for c in calls] == [("failed", "ConnectionError")] * 3

    calls.clear()
    gw.queues[("POST", CHAT_PATH)] = [make_response(500, {})]
    assert ask(client, ident).status == "not_assessed"
    assert [(c["outcome"], c["status"]) for c in calls] == [("failed", 500)] * 3

    calls.clear()
    gw.queues[("POST", CHAT_PATH)] = [requests.exceptions.ConnectionError("a"), make_response(502, {}), chat_ok()]
    assert ask(client, ident).status == "completed"
    assert [(c["outcome"], c["status"]) for c in calls] == [
        ("failed", "ConnectionError"), ("failed", 502), ("ok", None)]

    calls.clear()
    gw.queues[("POST", CHAT_PATH)] = [make_response(400, {"error": {"message": SENTINEL}})]
    with pytest.raises(HarnessFault):
        ask(client, ident)
    assert [(c["outcome"], c["status"]) for c in calls] == [("failed", 400)]
    assert SENTINEL not in json.dumps(calls)


def test_a_recorder_that_raises_cannot_break_the_request(tmp_path, gw, sleeps):
    def boom(fields):
        raise RuntimeError("recorder fault")

    client = make_client(tmp_path, gw, sleeps, call_recorder=boom)
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, make_response(503, {}, {"Retry-After": "5"}), chat_ok())
    assert ask(client, ident).status == "completed"


def test_the_recorder_changes_no_request_field(tmp_path, gw, sleeps):
    plain_gw = FakeGateway()
    plain = make_client(tmp_path, plain_gw, [])
    plain_gw.queue("GET", MODELS_PATH, models_ok())
    plain_gw.queue("GET", PROPS_PATH, props_ok())
    plain_ident = plain.probe_identity()
    plain_gw.queue("POST", CHAT_PATH, chat_ok())
    ask(plain, plain_ident)

    client = recorded_client(tmp_path, gw, sleeps, [])
    ident = known_identity(gw, client)
    gw.queue("POST", CHAT_PATH, chat_ok())
    ask(client, ident)
    assert plain_gw.requests_to(CHAT_PATH)[0].body == gw.requests_to(CHAT_PATH)[0].body


# --------------------------------------------------------------------------- EB-406: the Spark is refused by identity
def sglang_models(alias="sb-flash-unc"):
    """An SGLang-shaped model list: no tier, no selection id, no backend model."""
    return make_response(200, {"object": "list", "data": [{"id": alias, "object": "model", "owned_by": "sglang"}]})


def test_an_sglang_shaped_server_has_an_unknown_identity_and_the_client_refuses_to_ask(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, sglang_models("sb-chat"))  # there is no /props queue: any read of it would fail the fake
    ident = client.probe_identity()
    assert not ident.known
    assert "flash required" in ident.reason
    assert gw.requests_to(PROPS_PATH) == []  # the backend's /props is not even asked for
    with pytest.raises(HarnessFault):
        ask(client, ident)
    assert gw.requests_to(CHAT_PATH) == []  # nothing was sent


def test_an_sglang_server_that_also_serves_props_is_still_refused_without_the_flash_tier(tmp_path, gw, sleeps):
    client = make_client(tmp_path, gw, sleeps)
    gw.queue("GET", MODELS_PATH, sglang_models("sb-chat"))
    gw.queue("GET", PROPS_PATH, props_ok())
    assert not client.probe_identity().known
