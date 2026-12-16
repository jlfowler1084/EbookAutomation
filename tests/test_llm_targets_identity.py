"""EB-403 Unit 1: identity readers and target config (tools/llm_targets/identity.py).

No test opens a socket or spawns pwsh: HTTP goes through a fake transport adapter on a real
``requests.Session`` and the tunnel check goes through an injected runner.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import requests
from requests.adapters import BaseAdapter

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

from llm_targets import identity as ident  # noqa: E402
from llm_targets.identity import (  # noqa: E402
    TargetConfigError,
    TargetIdentity,
    load_targets,
    read_identity,
    same_build,
)

PINNED_SHA = "2edc6cd49940caf0805ecdbc98fc331ce6ca1f85fe152f7dfbbd29acc45495b0"
SPARK_FIELDS = {
    "checkpoint": "dealignai/Qwen3.8-Flash-Next-ABLITERATED-FP8",
    "revision": "e6b9e4541bb6ff7c5a02410d22a1fa3c19d17eda",
    "precision": "fp8",
    "kv_precision": "bfloat16",
    "context": 131072,
    "alias": "sb-flash-unc",
    "image_id": "sha256:07c25a2f87be1fd3fbe021fa66a804310a39bdad650787b9b2cfc5d8ab83e91b",
    "source_revision": "4ccff141dbe992794f9da6c3aa23535b4f72000d",
}
RUN_ID = "u20261025-221040-17cadc49"
FAKE_PWSH = os.path.join(os.path.abspath(os.sep), "fakepwsh", "pwsh.exe")


def status_body(**over) -> dict:
    body = {**SPARK_FIELDS, "state": "serving", "provenance_verified": True, "age_s": 4.2, "run_id": RUN_ID}
    body.update(over)
    return body


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)

    def _no_spawn(*a, **k):
        raise AssertionError("a test tried to spawn a process")

    monkeypatch.setattr(subprocess, "run", _no_spawn)
    monkeypatch.setattr(subprocess, "Popen", _no_spawn)


# --------------------------------------------------------------------------- fake transport
def make_response(status=200, body=None, headers=None, raw: bytes | None = None) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = raw if raw is not None else json.dumps(body if body is not None else {}).encode("utf-8")
    r.headers.update(headers or {})
    r.encoding = "utf-8"
    return r


class FakeGateway(BaseAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.queues: dict[str, list] = {}
        self.calls: list[tuple[requests.PreparedRequest, dict]] = []

    def queue(self, path: str, *items) -> None:
        self.queues.setdefault(path, []).extend(items)

    def send(self, request, **kwargs):
        self.calls.append((request, kwargs))
        path = request.path_url.split("?", 1)[0]
        q = self.queues.get(path)
        assert q, f"unexpected request {request.method} {request.url}"
        item = q.pop(0) if len(q) > 1 else q[0]
        if isinstance(item, BaseException):
            raise item
        item.request = request
        item.url = request.url
        return item

    def close(self) -> None:  # pragma: no cover
        pass


@pytest.fixture
def gw():
    return FakeGateway()


@pytest.fixture
def session(gw):
    return ident.make_session(gw)


# --------------------------------------------------------------------------- config
@pytest.fixture
def sb(tmp_path):
    root = tmp_path / "sb"
    script = root / ".codex" / "spark-setup" / "Test-PilotTunnel.ps1"
    script.parent.mkdir(parents=True)
    script.write_text("# read-only check\n", encoding="utf-8")
    return root, script


def real_settings() -> dict:
    return json.loads((REPO / "config" / "settings.json").read_text(encoding="utf-8"))


def settings_for(sb_paths) -> dict:
    root, script = sb_paths
    s = real_settings()
    s["llm"]["targets"]["spark"]["sb_root"] = str(root)
    s["llm"]["targets"]["spark"]["tunnel_check_script"] = str(script)
    return s


@pytest.fixture
def targets(sb):
    return load_targets(settings_for(sb))


def tunnel_runner(state="owned_verified", reason="none", code=0, extra_lines=(), listener="127.0.0.1:13000"):
    calls = []

    def run(args, timeout):
        calls.append((list(args), timeout))
        body = {"schema": 1, "state": state, "reason": reason, "pid": 1}
        if listener is not None:
            body["listener"] = listener
        line = json.dumps(body)
        return code, "\n".join([*extra_lines, line]) + "\n"

    run.calls = calls
    return run


def spark_read(targets, session, runner=None, **kw):
    return read_identity("spark", targets, session=session, tunnel_runner=runner or tunnel_runner(),
                         which=lambda n: FAKE_PWSH, **kw)


def queue_status(gw, **over):
    gw.queue("/tier-status", make_response(200, status_body(**over)))


def test_real_config_loads_and_keeps_existing_keys():
    settings = real_settings()
    t = load_targets(settings)
    assert set(t) == {"blackwell", "r9700", "spark"}
    assert settings["llm"]["text"]["model"] == "sb-chat"
    assert settings["llm"]["ocr"]["provider"] == "local"
    assert "visual_qa" in settings
    # EB-407: only the spark has cleared_for, and OCR is its only task. The entries themselves are checked in
    # tests/test_llm_targets_resolve.py.
    assert all("cleared_for" not in v for n, v in settings["llm"]["targets"].items() if n != "spark")
    assert set(settings["llm"]["targets"]["spark"]["cleared_for"]) == {"ocr"}
    assert t["spark"].max_status_age_s == 30
    assert t["r9700"].base_url == "http://192.168.1.33:8080/v1"  # LAN address accepted


def test_non_loopback_spark_url_refused(sb):
    for key, bad in (("base_url", "http://192.168.1.33:13000/v1"), ("status_url", "http://10.0.0.5:13000/tier-status"),
                     ("base_url", "https://127.0.0.1:13000/v1"), ("status_url", "http://127.0.0.1.evil.test/tier-status"),
                     ("base_url", "http://user:pw@127.0.0.1:13000/v1")):
        s = settings_for(sb)
        s["llm"]["targets"]["spark"][key] = bad
        with pytest.raises(TargetConfigError):
            load_targets(s)


def test_loopback_spellings_accepted(sb):
    for url in ("http://localhost:13000/v1", "http://127.0.0.1:13000/v1", "http://[::1]:13000/v1"):
        s = settings_for(sb)
        s["llm"]["targets"]["spark"]["base_url"] = url
        assert load_targets(s)["spark"].base_url == url


@pytest.mark.parametrize("mutate", [
    lambda s: s["llm"].pop("targets"),
    lambda s: s["llm"]["targets"].pop("spark"),
    lambda s: s["llm"]["targets"].pop("r9700"),
    lambda s: s["llm"]["targets"]["spark"].pop("accepted_checkpoints"),
    lambda s: s["llm"]["targets"]["spark"].update(accepted_checkpoints=["no-at-sign"]),
    lambda s: s["llm"]["targets"]["spark"].update(max_status_age_s=0),
    lambda s: s["llm"]["targets"]["spark"].update(max_status_age_s=True),
    lambda s: s["llm"]["targets"]["blackwell"].update(timeouts={"text": -1}),
    lambda s: s["llm"]["targets"]["blackwell"].update(model=""),
    lambda s: s["llm"]["targets"]["blackwell"].update(props_url="ftp://x/props"),
])
def test_invalid_config_is_a_clear_error(sb, mutate):
    s = settings_for(sb)
    mutate(s)
    with pytest.raises(TargetConfigError):
        load_targets(s)


def test_load_targets_rejects_non_dict_settings():
    with pytest.raises(TargetConfigError):
        load_targets(None)
    with pytest.raises(TargetConfigError):
        load_targets({"llm": {"targets": []}})


def test_script_path_unc_relative_and_outside_root_refused(sb, tmp_path):
    root, script = sb
    cases = [
        "\\\\server\\share\\sb\\.codex\\Test-PilotTunnel.ps1",
        "//server/share/sb/Test-PilotTunnel.ps1",
        "\\\\?\\" + str(script),
        "Test-PilotTunnel.ps1",
        ".codex\\Test-PilotTunnel.ps1",
        "\\rooted\\Test-PilotTunnel.ps1",
        str(tmp_path / "elsewhere" / "Test-PilotTunnel.ps1"),
        str(root) + "-evil\\Test-PilotTunnel.ps1",  # shares a name prefix with sb_root
        str(root / ".." / "elsewhere" / "Test-PilotTunnel.ps1"),  # dot-dot out of the root
        str(root / "notes.txt"),
    ]
    for bad in cases:
        s = settings_for(sb)
        s["llm"]["targets"]["spark"]["tunnel_check_script"] = bad
        with pytest.raises(TargetConfigError):
            load_targets(s)


def test_script_path_compare_is_case_insensitive_and_slash_tolerant(sb):
    root, script = sb
    s = settings_for(sb)
    s["llm"]["targets"]["spark"]["tunnel_check_script"] = str(script).upper().replace("\\", "/")
    s["llm"]["targets"]["spark"]["sb_root"] = str(root).lower()
    assert load_targets(s)["spark"].tunnel_check_script.lower().endswith("test-pilottunnel.ps1")


def test_sb_root_unc_refused(sb):
    s = settings_for(sb)
    s["llm"]["targets"]["spark"]["sb_root"] = "\\\\server\\share\\sb"
    with pytest.raises(TargetConfigError):
        load_targets(s)


def test_reparse_point_in_path_refused_at_load(sb, monkeypatch):
    root, script = sb
    real = ident._is_reparse_point
    monkeypatch.setattr(ident, "_is_reparse_point", lambda p: True if p == str(script.parent) else real(p))
    with pytest.raises(TargetConfigError):
        load_targets(settings_for(sb))


def test_reparse_point_at_read_time_is_unavailable(sb, session, gw, monkeypatch):
    t = load_targets(settings_for(sb))
    root, script = sb
    real = ident._is_reparse_point
    monkeypatch.setattr(ident, "_is_reparse_point", lambda p: True if p == str(root) else real(p))
    runner = tunnel_runner()
    result = spark_read(t, session, runner)
    assert (result.available, result.reason) == (False, "tunnel:script_reparse")
    assert runner.calls == [] and gw.calls == []


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_real_junction_is_detected(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "Test-PilotTunnel.ps1").write_text("#", encoding="utf-8")
    link = tmp_path / "link"
    # the autouse guard blocks subprocess.run; use os-level junction creation via _winapi
    import _winapi

    try:
        _winapi.CreateJunction(str(target), str(link))
    except OSError:
        pytest.skip("cannot create a junction here")
    try:
        assert ident._is_reparse_point(str(link)) is True
        assert ident._is_reparse_point(str(target)) is False
        assert ident.check_script_filesystem(str(link / "Test-PilotTunnel.ps1"), str(tmp_path)) == "script_reparse"
        assert ident.check_script_filesystem(str(target / "Test-PilotTunnel.ps1"), str(tmp_path)) == ""
    finally:
        os.rmdir(link)


def test_missing_script_is_unavailable_not_a_load_error(sb, session, gw):
    root, script = sb
    t = load_targets(settings_for(sb))
    script.unlink()
    runner = tunnel_runner()
    result = spark_read(t, session, runner)
    assert result.reason == "tunnel:script_missing" and not result.available
    assert runner.calls == [] and gw.calls == []


# --------------------------------------------------------------------------- spark identity hash
def test_hash_matches_secondbrain_pin():
    assert ident.spark_identity_sha(SPARK_FIELDS) == PINNED_SHA
    assert ident.spark_identity_sha(status_body()) == PINNED_SHA  # extra keys do not matter


def test_spark_happy_path(targets, session, gw):
    queue_status(gw)
    runner = tunnel_runner()
    r = spark_read(targets, session, runner)
    assert r.available and r.reason == "" and r.machine == "spark"
    assert r.identity_sha == PINNED_SHA
    assert r.run_id == RUN_ID and r.age_s == 4.2
    assert r.fields == SPARK_FIELDS
    # tunnel check ran first, as an argument list with the documented flags
    args, timeout = runner.calls[0]
    assert args[1:4] == ["-NoProfile", "-NonInteractive", "-File"] and args[0] == FAKE_PWSH
    assert args[4] == targets["spark"].tunnel_check_script and timeout == 10
    # status read is a GET with no redirects, on the literal loopback address
    req, kwargs = gw.calls[0]
    assert req.method == "GET" and req.url == "http://127.0.0.1:13000/tier-status"
    assert kwargs.get("proxies") in ({}, None) or not kwargs.get("proxies")


def test_same_identity_new_run_id_same_hash_different_run(targets, session, gw):
    queue_status(gw)
    a = spark_read(targets, session)
    gw.queues.clear()
    queue_status(gw, run_id="u20261025-230000-deadbeef")
    b = spark_read(targets, session)
    assert a.identity_sha == b.identity_sha == PINNED_SHA
    assert a.run_id != b.run_id
    assert same_build(a, a) and not same_build(a, b)


def test_localhost_status_url_never_resolved(sb, gw):
    s = settings_for(sb)
    s["llm"]["targets"]["spark"]["status_url"] = "http://localhost:13000/tier-status"
    t = load_targets(s)
    queue_status(gw)
    r = spark_read(t, ident.make_session(gw))
    assert r.available and gw.calls[0][0].url == "http://127.0.0.1:13000/tier-status"


@pytest.mark.parametrize("age,ok", [(0, True), (0.0, True), (29.9, True), (30, False), (30.0, False), (500, False)])
def test_age_boundary(targets, session, gw, age, ok):
    queue_status(gw, age_s=age)
    r = spark_read(targets, session)
    assert r.available is ok
    if not ok:
        assert r.reason == "stale"


@pytest.mark.parametrize("age", [float("nan"), -1, -0.5, float("inf"), None, "4.2", True])
def test_age_invalid_values_fail(targets, session, gw, age):
    gw.queue("/tier-status", make_response(200, raw=json.dumps(status_body(age_s=age), allow_nan=True).encode()))
    r = spark_read(targets, session)
    assert not r.available and r.reason == "age_invalid"


def test_age_missing_fails(targets, session, gw):
    body = status_body()
    del body["age_s"]
    gw.queue("/tier-status", make_response(200, body))
    assert spark_read(targets, session).reason == "age_invalid"


@pytest.mark.parametrize("value", ["true", "True", 1, None, "yes"])
def test_provenance_must_be_boolean_true(targets, session, gw, value):
    queue_status(gw, provenance_verified=value)
    r = spark_read(targets, session)
    assert not r.available and r.reason == "provenance_unverified"


def test_provenance_false_fails(targets, session, gw):
    queue_status(gw, provenance_verified=False)
    assert spark_read(targets, session).reason == "provenance_unverified"


@pytest.mark.parametrize("state", ["parked", "draining", "starting", "failed"])
def test_state_not_serving_gives_its_own_code(targets, session, gw, state):
    queue_status(gw, state=state)
    r = spark_read(targets, session)
    assert not r.available and r.reason == f"state_{state}"


@pytest.mark.parametrize("state", ["Parked", "has-hyphen", "x" * 41, "", None, 5, ["serving"]])
def test_odd_state_is_unrecognized(targets, session, gw, state):
    queue_status(gw, state=state)
    assert spark_read(targets, session).reason == "state_unrecognized"


@pytest.mark.parametrize("missing", ident.SPARK_IDENTITY_FIELDS)
def test_missing_identity_field(targets, session, gw, missing):
    body = status_body()
    del body[missing]
    gw.queue("/tier-status", make_response(200, body))
    r = spark_read(targets, session)
    assert not r.available and r.reason == "identity_incomplete"


@pytest.mark.parametrize("key,value", [("context", "131072"), ("context", True), ("context", 0), ("precision", 8),
                                       ("image_id", ""), ("image_id", "x" * 500)])
def test_wrong_typed_identity_field(targets, session, gw, key, value):
    queue_status(gw, **{key: value})
    assert spark_read(targets, session).reason == "identity_incomplete"


def test_checkpoint_not_accepted(targets, session, gw):
    queue_status(gw, checkpoint="someone/else-model")
    assert spark_read(targets, session).reason == "checkpoint_not_accepted"


def test_revision_not_accepted(targets, session, gw):
    queue_status(gw, revision="0" * 40)
    assert spark_read(targets, session).reason == "checkpoint_not_accepted"


def test_alias_mismatch(targets, session, gw):
    queue_status(gw, alias="sb-other")
    assert spark_read(targets, session).reason == "alias_mismatch"


def test_server_hash_must_agree_when_present(targets, session, gw):
    queue_status(gw, model_identity_sha256=PINNED_SHA)
    assert spark_read(targets, session).available
    gw.queues.clear()
    queue_status(gw, model_identity_sha256="0" * 64)
    assert spark_read(targets, session).reason == "identity_hash_mismatch"


@pytest.mark.parametrize("run_id", [None, "", 5, "has space", "x" * 65, "sk-live-SECRET", "u20261025-221040-XYZXYZXY"])
def test_run_id_required(targets, session, gw, run_id):
    queue_status(gw, run_id=run_id)
    assert spark_read(targets, session).reason == "run_id_invalid"


def test_secret_in_status_body_is_never_echoed(targets, session, gw):
    secret = "sk-live-SECRET-0123456789"
    for over in ({"state": secret}, {"checkpoint": secret}, {"provenance_verified": secret},
                 {"image_id": secret, "age_s": 99}, {"run_id": secret}, {"alias": secret}, {"precision": 3},
                 {"model_identity_sha256": secret}):
        gw.queues.clear()
        queue_status(gw, **over)
        r = spark_read(targets, session)
        assert not r.available
        assert "SECRET" not in r.reason and secret not in repr(r)


def test_secret_in_non_json_and_error_bodies_not_echoed(targets, session, gw):
    secret = "sk-live-SECRET-0123456789"
    for resp in (make_response(500, raw=secret.encode()), make_response(200, raw=secret.encode()),
                 make_response(200, raw=json.dumps([secret]).encode()), make_response(404, {"error": secret})):
        gw.queues.clear()
        gw.queue("/tier-status", resp)
        r = spark_read(targets, session)
        assert not r.available and secret not in repr(r)


def test_status_http_and_transport_failures(targets, session, gw):
    cases = [(make_response(503), "status_http_503"), (make_response(200, raw=b"not json"), "status_not_json"),
             (make_response(200, raw=b"[1]"), "status_not_object"),
             (requests.exceptions.ConnectionError("boom SECRET"), "status_unreachable"),
             (requests.exceptions.ReadTimeout("slow"), "status_unreachable")]
    for item, reason in cases:
        gw.queues.clear()
        gw.queue("/tier-status", item)
        r = spark_read(targets, session)
        assert (r.available, r.reason) == (False, reason)
        assert "SECRET" not in r.reason


def test_redirect_is_not_followed(targets, session, gw):
    gw.queue("/tier-status", make_response(302, headers={"Location": "http://evil.test/"}))
    r = spark_read(targets, session)
    assert r.reason == "status_redirect_refused"
    assert len(gw.calls) == 1  # the 3xx is refused, never followed


def test_status_body_cap(targets, session, gw):
    big = json.dumps({**status_body(), "pad": "x" * (64 * 1024)}).encode()
    gw.queue("/tier-status", make_response(200, raw=big))
    assert spark_read(targets, session).reason == "status_body_too_large"
    gw.queues.clear()
    gw.queue("/tier-status", make_response(200, raw=b"{}", headers={"Content-Length": str(10 * 1024 * 1024)}))
    assert spark_read(targets, session).reason == "status_body_too_large"


def test_status_body_cap_streamed():
    class Streamed:
        status_code = 200
        headers: dict = {}
        _content = False

        def iter_content(self, n):
            for _ in range(100):
                yield b"x" * 8192

    assert ident._read_capped(Streamed(), 64 * 1024) is None


# --------------------------------------------------------------------------- tunnel check
def test_tunnel_failure_means_the_port_is_never_touched(targets, session, gw):
    for state, reason in (("absent", "no_listener"), ("unverifiable", "verifier_error"),
                          ("foreign_listener", "owner_mismatch")):
        r = spark_read(targets, session, tunnel_runner(state, reason, code=0))
        assert not r.available and r.reason == f"tunnel:{state}:{reason}"
    assert gw.calls == []


def test_tunnel_state_and_reason_are_sanitised(targets, session, gw):
    r = spark_read(targets, session, tunnel_runner("Bad State!", "sk-live-SECRET"))
    assert r.reason == "tunnel:unrecognized:unrecognized"
    r = spark_read(targets, session, tunnel_runner("absent", None))
    assert r.reason == "tunnel:absent:none"
    r = spark_read(targets, session, tunnel_runner("a" * 41, "b" * 41))
    assert r.reason == "tunnel:unrecognized:unrecognized"
    assert gw.calls == []


def test_tunnel_last_nonempty_line_is_parsed(targets, session, gw):
    queue_status(gw)
    r = spark_read(targets, session, tunnel_runner(extra_lines=["WARNING: noise", '{"state": "absent"}', ""]))
    assert r.available


def test_tunnel_non_json_and_nonzero_exit(targets, session, gw):
    cases = [
        ((0, "all good\n"), "tunnel:not_json"),
        ((1, "Traceback SECRET\n"), "tunnel:exit_nonzero"),
        ((0, ""), "tunnel:no_output"),
        ((0, "\n  \n"), "tunnel:no_output"),
        ((0, "[1, 2]\n"), "tunnel:bad_schema"),
        ((0, '{"state": 5}\n'), "tunnel:bad_schema"),
        ((0, '{"schema": 1}\n'), "tunnel:bad_schema"),
    ]
    for (code, out), reason in cases:
        r = spark_read(targets, session, lambda args, timeout, c=code, o=out: (c, o))
        assert (r.available, r.reason) == (False, reason)
        assert "SECRET" not in repr(r)
    assert gw.calls == []


def test_tunnel_owned_verified_with_nonzero_exit_fails(targets, session, gw):
    r = spark_read(targets, session, tunnel_runner(code=1))
    assert r.reason == "tunnel:exit_nonzero" and gw.calls == []


def test_tunnel_listener_missing_or_not_a_string_is_unverified(targets, session, gw):
    for listener in (None, 13000, ["127.0.0.1:13000"]):
        def run(args, timeout, v=listener):
            body = {"schema": 1, "state": "owned_verified", "reason": "none"}
            if v is not None:
                body["listener"] = v
            return 0, json.dumps(body) + "\n"

        r = spark_read(targets, session, run)
        assert (r.available, r.reason) == (False, "tunnel:listener_unverified")
    assert gw.calls == []


def test_tunnel_listener_on_another_port_is_a_mismatch(targets, session, gw):
    for listener in ("127.0.0.1:13001", "127.0.0.1:80", "0.0.0.0:13000", "x"):
        r = spark_read(targets, session, tunnel_runner(listener=listener))
        assert (r.available, r.reason) == (False, "tunnel:port_mismatch")
    assert gw.calls == []


def test_status_url_on_a_different_port_than_base_url_is_refused_at_load(sb):
    for key, bad in (("status_url", "http://127.0.0.1:13001/tier-status"),
                     ("base_url", "http://127.0.0.1:13002/v1"),
                     ("base_url", "http://127.0.0.1/v1")):
        s = settings_for(sb)
        s["llm"]["targets"]["spark"][key] = bad
        with pytest.raises(TargetConfigError):
            load_targets(s)


def test_tunnel_timeout_and_launch_failure(targets, session, gw):
    def timeout(args, t):
        raise subprocess.TimeoutExpired(args, t)

    def launch(args, t):
        raise FileNotFoundError("nope")

    assert spark_read(targets, session, timeout).reason == "tunnel:timeout"
    assert spark_read(targets, session, launch).reason == "tunnel:launch_failed"
    assert gw.calls == []


def test_pwsh_must_resolve_to_an_absolute_path(targets, session, gw):
    runner = tunnel_runner()
    for found in (None, "pwsh", "pwsh.exe", "", os.path.join(os.getcwd(), "pwsh.exe")):
        r = read_identity("spark", targets, session=session, tunnel_runner=runner, which=lambda n, f=found: f)
        assert r.reason == "tunnel:pwsh_missing"
    assert runner.calls == [] and gw.calls == []


def test_default_runner_uses_an_argument_list_without_a_shell(monkeypatch):
    seen = {}

    def fake_run(args, **kwargs):
        seen["args"], seen["kwargs"] = args, kwargs
        return subprocess.CompletedProcess(args, 0, stdout="{}\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert ident._default_runner(["pwsh", "-File", "x.ps1"], 10) == (0, "{}\n")
    assert isinstance(seen["args"], list)
    assert seen["kwargs"]["shell"] is False and seen["kwargs"]["timeout"] == 10


# --------------------------------------------------------------------------- blackwell
def models_ok(tier="flash", backend="flash-model-a", sel="sel-1", alias="sb-chat"):
    return make_response(200, {"data": [{"id": alias, "selected_tier": tier, "selection_id": sel, "backend_model": backend}]})


def props_ok(weights="Weights-A-QTEST-00001-of-00005.gguf", ftype="QTEST - 1.00 bpw", build="b1-abc", n_ctx=131072):
    return make_response(200, {
        "model_path": f"C:\\models\\dir\\{weights}", "model_ftype": ftype, "build_info": build,
        "total_slots": 1, "default_generation_settings": {"n_ctx": n_ctx},
    })


def test_blackwell_fingerprint_equals_local_model(targets, session, gw):
    from book_filer import local_model

    gw.queue("/v1/models", models_ok())
    gw.queue("/props", props_ok())
    r = read_identity("blackwell", targets, session=session)
    assert r.available and r.machine == "blackwell"
    expected = local_model._fingerprint("Weights-A-QTEST-00001-of-00005.gguf", "QTEST - 1.00 bpw", 131072, "b1-abc")
    assert r.identity_sha == expected
    assert r.fields["tier"] == "flash" and r.fields["selection_id"] == "sel-1"
    assert r.fields["backend_model"] == "flash-model-a" and r.fields["total_slots"] == 1
    assert r.run_id is None and r.age_s is None


def test_blackwell_fingerprint_matches_local_model_client_probe(targets, gw):
    from book_filer import local_model
    from book_filer.config import IntakeConfig

    gw.queue("/v1/models", models_ok())
    gw.queue("/props", props_ok())
    cfg = IntakeConfig(model_base_url="http://127.0.0.1:8000/v1", model_alias="sb-chat",
                       props_url="http://127.0.0.1:8082/props", download_source=None, working_root=Path("."))
    theirs = local_model.LocalModelClient(cfg, transport=gw).probe_identity()
    ours = read_identity("blackwell", targets, session=ident.make_session(gw))
    assert theirs.known and theirs.fingerprint == ours.identity_sha


def test_blackwell_does_not_require_flash(targets, session, gw):
    gw.queue("/v1/models", models_ok(tier="", backend="", sel=""))
    gw.queue("/props", props_ok())
    assert read_identity("blackwell", targets, session=session).available


def test_blackwell_weights_swap_changes_hash(targets, session, gw):
    gw.queue("/v1/models", models_ok())
    gw.queue("/props", props_ok())
    a = read_identity("blackwell", targets, session=session)
    gw.queues["/props"] = [props_ok(weights="Weights-B.gguf")]
    b = read_identity("blackwell", targets, session=session)
    assert a.identity_sha != b.identity_sha and not same_build(a, b) and same_build(a, a)


def test_blackwell_tier_change_is_not_the_same_build(targets, session, gw):
    gw.queue("/v1/models", models_ok(tier="flash"))
    gw.queue("/props", props_ok())
    a = read_identity("blackwell", targets, session=session)
    gw.queues["/v1/models"] = [models_ok(tier="pro")]
    b = read_identity("blackwell", targets, session=session)
    assert a.identity_sha == b.identity_sha and not same_build(a, b)


def test_blackwell_unknowns_are_unavailable(targets, session, gw):
    gw.queue("/v1/models", models_ok())
    gw.queue("/props", make_response(200, {"model_path": "", "default_generation_settings": {"n_ctx": 8192}}))
    assert read_identity("blackwell", targets, session=session).reason == "weights_unknown"
    gw.queues["/props"] = [make_response(200, {"model_path": "C:\\m\\a.gguf", "default_generation_settings": {}})]
    assert read_identity("blackwell", targets, session=session).reason == "n_ctx_unknown"
    gw.queues["/props"] = [make_response(500)]
    assert read_identity("blackwell", targets, session=session).reason == "props_http_500"
    gw.queues["/v1/models"] = [make_response(200, {"data": []})]
    assert read_identity("blackwell", targets, session=session).reason == "model_not_listed"
    gw.queues["/v1/models"] = [requests.exceptions.ConnectionError("x")]
    assert read_identity("blackwell", targets, session=session).reason == "models_unreachable"
    gw.queues["/v1/models"] = [make_response(200, {"data": "oops"})]
    assert read_identity("blackwell", targets, session=session).reason == "model_not_listed"


# --------------------------------------------------------------------------- r9700
def r9700_models(n_ctx=32768, train=262144, alias="sb-vision"):
    meta = {"n_ctx_train": train}
    if n_ctx is not None:
        meta["n_ctx"] = n_ctx
    return make_response(200, {"data": [{"id": alias, "owned_by": "llamacpp", "meta": meta}]})


def r9700_props(**over):
    body = {"total_slots": 1, "model_path": "C:\\models\\vl.gguf", "build_info": "b9-xyz",
            "default_generation_settings": {"n_ctx": 8192}}
    body.update(over)
    return make_response(200, body)


def test_r9700_reads_describe_fields(targets, session, gw):
    gw.queue("/v1/models", r9700_models())
    gw.queue("/props", r9700_props())
    r = read_identity("r9700", targets, session=session)
    assert r.available and r.machine == "r9700"
    assert r.fields == {"model_served": "sb-vision", "n_ctx": 32768, "n_ctx_source": "models",
                        "n_ctx_train": 262144, "total_slots": 1, "model_path": "C:\\models\\vl.gguf",
                        "build_info": "b9-xyz"}
    assert r.identity_sha == ident.r9700_identity_sha(r.fields) and len(r.identity_sha) == 64
    assert {c[0].url for c in gw.calls} == {"http://192.168.1.33:8080/v1/models", "http://192.168.1.33:8080/props"}


def test_r9700_n_ctx_falls_back_to_props_and_hash_ignores_source(targets, session, gw):
    gw.queue("/v1/models", r9700_models(n_ctx=None))
    gw.queue("/props", r9700_props(default_generation_settings={"n_ctx": 32768}))
    a = read_identity("r9700", targets, session=session)
    assert a.available and a.fields["n_ctx"] == 32768 and a.fields["n_ctx_source"] == "props"
    gw.queues["/v1/models"] = [r9700_models()]
    b = read_identity("r9700", targets, session=session)
    assert a.identity_sha == b.identity_sha and same_build(a, b)


def test_r9700_build_change_changes_hash(targets, session, gw):
    gw.queue("/v1/models", r9700_models())
    gw.queue("/props", r9700_props())
    a = read_identity("r9700", targets, session=session)
    gw.queues["/props"] = [r9700_props(build_info="b10-new")]
    b = read_identity("r9700", targets, session=session)
    assert not same_build(a, b)


def test_r9700_failures_have_codes(targets, session, gw):
    gw.queue("/v1/models", r9700_models(n_ctx=None))
    gw.queue("/props", r9700_props(default_generation_settings={}))
    assert read_identity("r9700", targets, session=session).reason == "n_ctx_unknown"
    gw.queues["/props"] = [r9700_props(model_path=None)]
    gw.queues["/v1/models"] = [r9700_models()]
    assert read_identity("r9700", targets, session=session).reason == "model_path_unknown"
    gw.queues["/props"] = [make_response(200, raw=b"<html>SECRET</html>")]
    r = read_identity("r9700", targets, session=session)
    assert r.reason == "props_not_json" and "SECRET" not in repr(r)
    gw.queues["/props"] = [r9700_props()]
    gw.queues["/v1/models"] = [r9700_models(alias="other")] * 2
    assert read_identity("r9700", targets, session=session).available  # a single listed entry is taken
    gw.queues["/v1/models"] = [make_response(200, {"data": [{"id": "a"}, {"id": "b"}]})]
    assert read_identity("r9700", targets, session=session).reason == "model_not_listed"


# --------------------------------------------------------------------------- misc contract
def test_unknown_target_and_never_raises(targets, session):
    assert read_identity("nope", targets, session=session).reason == "unknown_target"

    class Exploding:
        def get(self, *a, **k):
            raise RuntimeError("secret internals")

    r = read_identity("blackwell", targets, session=Exploding())
    assert (r.available, r.reason) == (False, "internal_error") and "secret" not in repr(r)
    r = read_identity("spark", targets, session=Exploding(), tunnel_runner=tunnel_runner(), which=lambda n: FAKE_PWSH)
    assert r.reason == "internal_error"


def test_session_is_hardened():
    s = ident.make_session()
    assert s.trust_env is False and s.proxies == {} and s.max_redirects == 0


def test_same_build_requires_both_available_and_same_machine():
    ok = TargetIdentity("spark", True, "", {}, "abc", RUN_ID, 1.0)
    bad = TargetIdentity.unavailable("spark", "stale")
    assert same_build(ok, ok)
    assert not same_build(ok, bad) and not same_build(bad, bad)
    assert not same_build(ok, TargetIdentity("r9700", True, "", {}, "abc", RUN_ID, 1.0))
    assert not same_build(ok, TargetIdentity("spark", True, "", {}, "abc", None, 1.0))
    assert not same_build(TargetIdentity("spark", True, "", {}, "abc", None), TargetIdentity("spark", True, "", {}, "abc", None))
    assert not same_build(ok, TargetIdentity("spark", True, "", {}, "other", RUN_ID))


def test_nothing_in_llm_targets_imports_providers_or_book_filer():
    import ast

    for path in (REPO / "tools" / "llm_targets").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for n in names:
                assert not n.startswith(("llm_providers", "book_filer", "tools.llm_providers")), (path.name, n)
    assert (REPO / "tools" / "llm_targets" / "__init__.py").read_text(encoding="utf-8").strip() == ""
