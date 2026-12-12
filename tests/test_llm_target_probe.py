"""EB-403 Unit 2: the request-shape probe (tools/llm_target_probe.py).

No real sockets: every request goes through a fake transport adapter mounted on a real session, and the
identity reader is injected, so nothing here reaches a server or spawns pwsh.
"""
from __future__ import annotations

import base64
import json
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
from requests.adapters import BaseAdapter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import llm_target_probe as probe  # noqa: E402
from book_filer.config import IntakeConfig  # noqa: E402
from book_filer.local_model import LocalModelClient  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402
from llm_targets.identity import TargetConfig, TargetIdentity, make_session  # noqa: E402

SENTINEL = "ZQXANSWER9917"
SERVER_TEXT = "ZQXSERVERBODY4410"


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


@pytest.fixture(scope="module")
def taxonomy():
    return load_taxonomy()


# --------------------------------------------------------------------------- fakes
def chat_response(content, *, finish="stop", usage=(11, 7), reasoning=None, timings=None, status=200) -> requests.Response:
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    body = {
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]},
    }
    if timings is not None:
        body["timings"] = timings
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps(body).encode("utf-8")
    r.encoding = "utf-8"
    return r


def error_response(status: int) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = json.dumps({"error": {"message": SERVER_TEXT}}).encode("utf-8")
    r.encoding = "utf-8"
    return r


def shape_of(body: dict) -> str:
    fmt = body.get("response_format", {}).get("type")
    if fmt == "json_schema":
        return "intake"
    if fmt == "json_object":
        return "text"
    return "ocr"


def good_answer(kind: str, n: int = 0) -> str:
    if kind == "intake":
        return json.dumps({
            "kind": "book", "title": f"The Lantern of Harrow Mere {SENTINEL}", "authors": ["Ottoline Prewitt"],
            "year": "1987", "series": "", "shelf": "no fit", "suggested_category": "", "quote": "",
        })
    if kind == "text":
        return json.dumps({"title_guess": f"{SENTINEL} {n}", "paragraph_count": 3})
    return "<<PAGE:1>>\n" + " ".join(probe.OCR_WORDS) + f" {SENTINEL}"


class FakeServer(BaseAdapter):
    """Answers chat requests. ``handler(kind, body, nth_for_kind)`` returns a Response or raises."""

    def __init__(self, handler=None) -> None:
        super().__init__()
        self.bodies: list[dict] = []
        self.urls: list[str] = []
        self.counts: dict[str, int] = {}
        self.handler = handler

    def send(self, request, **kwargs):
        body = json.loads(request.body)
        kind = shape_of(body)
        n = self.counts.get(kind, 0)
        self.counts[kind] = n + 1
        self.bodies.append(body)
        self.urls.append(request.url)
        resp = self.handler(kind, body, n) if self.handler else None
        if resp is None:
            resp = chat_response(good_answer(kind, 0))
        resp.request = request
        resp.url = request.url
        return resp

    def close(self) -> None:  # pragma: no cover
        pass


def ident(machine="blackwell", sha="sha-a", run_id=None, age=None, fields=None, **over) -> TargetIdentity:
    defaults = {
        "blackwell": {"tier": "flash", "backend_model": "sb-flash", "weights_file": "w.gguf", "n_ctx": 131072},
        "r9700": {"model_served": "sb-vision", "n_ctx": 8192, "model_path": "C:\\models\\dir\\v.gguf"},
        "spark": {"checkpoint": "org/ckpt", "context": 65536, "alias": "sb-flash-unc"},
    }[machine]
    return TargetIdentity(machine, True, "", fields if fields is not None else dict(defaults), sha, run_id, age, **over)


def unavailable(machine="blackwell", reason="stale") -> TargetIdentity:
    return TargetIdentity.unavailable(machine, reason)


class Reader:
    """An injected identity reader: returns queued readings in order, the last one repeating."""

    def __init__(self, *readings: TargetIdentity) -> None:
        self.readings = list(readings)
        self.calls = 0

    def __call__(self) -> TargetIdentity:
        self.calls += 1
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]


def targets_for() -> dict:
    return {
        "blackwell": TargetConfig("blackwell", "http://localhost:8000/v1", "sb-chat",
                                  props_url="http://localhost:8082/props", timeouts={"text": 120, "intake": 100}),
        "r9700": TargetConfig("r9700", "http://192.168.1.33:8080/v1", "sb-vision",
                              props_url="http://192.168.1.33:8080/props", timeouts={"vision": 600}),
        "spark": TargetConfig("spark", "http://127.0.0.1:13000/v1", "sb-flash-unc",
                              status_url="http://127.0.0.1:13000/tier-status",
                              timeouts={"text": 300, "intake": 100, "vision": 600}),
    }


NOW = lambda: datetime(2026, 12, 12, 10, 30, 5, tzinfo=timezone.utc)  # noqa: E731


def run(tmp_path, taxonomy, target="blackwell", handler=None, reader=None, **kw):
    server = FakeServer(handler)
    session = make_session(server)
    reader = reader or Reader(ident(target, run_id="u20261212-100000-abcdef01" if target == "spark" else None))
    result = probe.run_probe(target, targets_for(), out_dir=tmp_path / "out", session=session,
                             identity_reader=reader, taxonomy=taxonomy, now=NOW, **kw)
    return result, server, reader


def verdicts(result) -> dict:
    return {v["shape"]: v for v in result.record["verdicts"]}


# --------------------------------------------------------------------------- happy paths
def test_blackwell_all_shapes_pass_and_record_carries_identity_and_margin(tmp_path, taxonomy):
    result, server, reader = run(tmp_path, taxonomy)
    assert result.exit_code == 0
    rec = result.record
    assert rec["overall"] == "pass" and rec["job_kind"] == "measurement" and rec["target"] == "blackwell"
    assert rec["margin"] == probe.MARGIN_TEXT
    assert rec["margin"].startswith("R1 margin: for each shape, both repeats must return HTTP 200")
    assert rec["identity_before"]["identity_sha"] == "sha-a"
    assert rec["identity_before"]["fields"]["tier"] == "flash"
    assert {v["shape"] for v in rec["verdicts"]} == set(probe.TARGET_SHAPES["blackwell"])
    assert all(v["verdict"] == "pass" for v in rec["verdicts"])
    # 2 repeats of each small shape, one of each large variant
    assert len(rec["requests"]) == 2 + 2 + 1 + 1
    assert reader.calls == 1 + len(rec["requests"])  # once before, once after every request
    for row in rec["requests"]:
        assert row["identity_sha_before"] == "sha-a" and row["identity_sha_after"] == "sha-a"
    assert result.json_path.name == "probe-blackwell-20261212T103005Z.json"
    assert result.md_path.name == "probe-blackwell-20261212T103005Z.md"
    assert json.loads(result.json_path.read_text(encoding="utf-8")) == rec
    assert probe.MARGIN_TEXT in result.md_path.read_text(encoding="utf-8")


def test_requests_post_to_chat_completions_with_localhost_connected_as_loopback(tmp_path, taxonomy):
    _, server, _ = run(tmp_path, taxonomy)
    assert set(server.urls) == {"http://127.0.0.1:8000/v1/chat/completions"}


def test_answers_and_server_text_are_never_stored(tmp_path, taxonomy):
    def handler(kind, body, n):
        return error_response(500) if kind == "text" else None

    result, _, _ = run(tmp_path, taxonomy, handler=handler)
    for path in (result.json_path, result.md_path):
        text = path.read_text(encoding="utf-8")
        assert SENTINEL not in text and SERVER_TEXT not in text
    row = next(r for r in result.record["requests"] if r["shape"] == "intake_json_schema")
    assert len(row["answer_sha256"]) == 64 and row["answer_chars"] > 0


def test_r9700_ocr_shapes_pass_and_use_production_budget(tmp_path, taxonomy):
    reader = Reader(ident("r9700", "sha-r"))
    result, server, _ = run(tmp_path, taxonomy, "r9700", reader=reader)
    assert result.exit_code == 0
    assert [v["shape"] for v in result.record["verdicts"]] == ["ocr_page", "ocr_page_budget_8192"]
    budgets = [b["max_tokens"] for b in server.bodies]
    assert budgets == [3468, 3468, 8192, 8192]  # n_ctx 8192 gives the provider's 3468
    settings = result.record["shape_settings"]
    assert settings["ocr_page"]["budget_source"] == "output_budget_for_n_ctx_from_identity"
    assert settings["ocr_page_budget_8192"]["max_tokens"] == 8192
    assert settings["ocr_page"]["timeout_s"] == 600.0
    # the model path is reduced to its last component in the tracked record
    assert result.record["identity_before"]["fields"]["model_path"] == "v.gguf"


def test_ocr_budget_falls_back_to_4096_when_window_unknown():
    assert probe.ocr_production_budget(None) == (4096, "default_4096_n_ctx_unknown")
    assert probe.ocr_production_budget(32768)[0] == 8192
    assert probe.ocr_production_budget(8192)[0] == 3468


def test_spark_runs_every_shape_and_records_age_and_run_id(tmp_path, taxonomy):
    rid = "u20261212-100000-abcdef01"
    reader = Reader(ident("spark", "sha-s", rid, 3.0), ident("spark", "sha-s", rid, 12.5), ident("spark", "sha-s", rid, 7.0))
    result, _, _ = run(tmp_path, taxonomy, "spark", reader=reader)
    assert result.exit_code == 0
    assert {v["shape"] for v in result.record["verdicts"]} == set(probe.TARGET_SHAPES["spark"])
    assert result.record["observed_max_age_s"] == 12.5
    assert result.record["identity_before"]["run_id"] == rid
    first = result.record["requests"][0]
    assert first["run_id_before"] == rid and first["age_s_before"] == 3.0 and first["age_s_after"] == 12.5


def test_shape_subset_runs_only_those(tmp_path, taxonomy):
    result, server, _ = run(tmp_path, taxonomy, shapes=["text_json_object"], repeats=3)
    assert [v["shape"] for v in result.record["verdicts"]] == ["text_json_object"]
    assert len(server.bodies) == 3


# --------------------------------------------------------------------------- failures
def test_400_on_json_schema_fails_that_shape_only(tmp_path, taxonomy):
    def handler(kind, body, n):
        return error_response(400) if kind == "intake" else None

    result, server, _ = run(tmp_path, taxonomy, handler=handler)
    v = verdicts(result)
    assert result.exit_code == 1 and result.record["overall"] == "fail"
    assert v["intake_json_schema"]["verdict"] == "fail" and v["intake_json_schema"]["reasons"] == ["http_400"]
    assert v["intake_json_schema_large"]["reasons"] == ["http_400"]
    assert v["text_json_object"]["verdict"] == "pass" and v["text_json_object_large"]["verdict"] == "pass"
    assert server.counts["text"] == 3


@pytest.mark.parametrize("make, reason", [
    (lambda: chat_response(good_answer("text") + "<think>x</think>"), "thinking_leak"),
    (lambda: chat_response(good_answer("text"), reasoning="some thoughts"), "thinking_leak"),
    (lambda: chat_response(good_answer("text"), finish="length"), "truncated"),
    (lambda: chat_response('{"title_guess": "x"'), "not_parsed"),
    (lambda: chat_response('{"other": 1}'), "invalid"),
    (lambda: chat_response(good_answer("text"), finish="tool_calls"), "bad_finish"),
])
def test_text_shape_failure_reasons(tmp_path, taxonomy, make, reason):
    result, _, _ = run(tmp_path, taxonomy, "blackwell", handler=lambda k, b, n: make() if k == "text" else None)
    assert verdicts(result)["text_json_object"]["reasons"] == [reason]
    assert verdicts(result)["intake_json_schema"]["verdict"] == "pass"
    assert result.exit_code == 1


def test_intake_invalid_card_fails_as_invalid(tmp_path, taxonomy):
    bad = json.dumps({"kind": "not-a-kind", "title": "x"})
    result, _, _ = run(tmp_path, taxonomy, handler=lambda k, b, n: chat_response(bad) if k == "intake" else None)
    assert verdicts(result)["intake_json_schema"]["reasons"] == ["invalid"]


def test_ocr_wrong_marker_or_low_recall_is_invalid(tmp_path, taxonomy):
    answers = iter(["The page says " + " ".join(probe.OCR_WORDS), "<<PAGE:1>>\nlantern harbour"])
    reader = Reader(ident("r9700", "sha-r"))
    result, _, _ = run(tmp_path, taxonomy, "r9700", reader=reader, repeats=1, shapes=["ocr_page"],
                       handler=lambda k, b, n: chat_response(next(answers)))
    assert verdicts(result)["ocr_page"]["reasons"] == ["invalid"]
    assert probe.ocr_check("<<PAGE:1>>\n" + " ".join(probe.OCR_WORDS[:34])) == (True, True)  # 34/40 = 0.85
    assert probe.ocr_check("<<PAGE:1>>\n" + " ".join(probe.OCR_WORDS[:30])) == (True, False)  # 0.75


def test_timeout_and_other_exceptions_record_class_names_only(tmp_path, taxonomy):
    def handler(kind, body, n):
        if kind == "text":
            raise requests.exceptions.ReadTimeout(SERVER_TEXT)
        if kind == "intake":
            raise requests.exceptions.ConnectionError(SERVER_TEXT)
        return None

    result, _, _ = run(tmp_path, taxonomy, handler=handler)
    v = verdicts(result)
    assert v["text_json_object"]["reasons"] == ["timeout"]
    assert v["intake_json_schema"]["reasons"] == ["ConnectionError"]
    assert SERVER_TEXT not in result.json_path.read_text(encoding="utf-8")
    row = next(r for r in result.record["requests"] if r["shape"] == "text_json_object")
    assert row["error"] == "ReadTimeout" and row["http_status"] is None


def test_differing_repeats_are_recorded_but_not_gated(tmp_path, taxonomy):
    def handler(kind, body, n):
        return chat_response(good_answer("text", n)) if kind == "text" else None

    result, _, _ = run(tmp_path, taxonomy, handler=handler)
    v = verdicts(result)
    assert v["text_json_object"]["verdict"] == "pass" and v["text_json_object"]["repeat_identical"] is False
    assert v["intake_json_schema"]["repeat_identical"] is True
    assert v["text_json_object_large"]["repeat_identical"] is None  # a single request


def test_server_timings_are_summarised(tmp_path, taxonomy):
    timings = {"prompt_n": 1000, "prompt_ms": 500.0, "predicted_n": 40, "predicted_ms": 1000.0}
    result, _, _ = run(tmp_path, taxonomy, shapes=["text_json_object"], repeats=2,
                       handler=lambda k, b, n: chat_response(good_answer("text"), timings=timings))
    t = result.record["timing_summary"]["text_json_object"]
    assert t["server_timings"] is True
    assert t["prefill_tokens_per_s_mean"] == 2000.0 and t["decode_tokens_per_s_mean"] == 40.0
    assert t["prefill_ms_max"] == 500.0 and t["decode_ms_max"] == 1000.0 and t["prompt_tokens_max"] == 11


# --------------------------------------------------------------------------- identity bracketing
def test_unavailable_before_refuses_and_writes_nothing(tmp_path, taxonomy):
    result, server, _ = run(tmp_path, taxonomy, reader=Reader(unavailable()))
    assert result.exit_code == 2 and result.record is None
    assert server.bodies == []
    assert not (tmp_path / "out").exists()


def test_identity_hash_change_stops_run_and_marks_could_not_assess(tmp_path, taxonomy):
    a = ident("blackwell", "sha-a")
    b = ident("blackwell", "sha-b", fields={"tier": "flash", "backend_model": "sb-flash", "weights_file": "other.gguf",
                                            "n_ctx": 131072})
    reader = Reader(a, a, a, b)  # before, after r1, after r2, then changed after request 3
    result, server, _ = run(tmp_path, taxonomy, reader=reader)
    rec = result.record
    assert result.exit_code == 2 and rec["overall"] == "could_not_assess"
    assert rec["could_not_assess"]["field"] == "identity_sha"
    assert rec["could_not_assess"]["fields_changed"] == ["weights_file"]
    assert len(server.bodies) == 3 and len(rec["requests"]) == 3  # nothing sent after the change
    states = {v["shape"]: v["verdict"] for v in rec["verdicts"]}
    assert states["intake_json_schema"] == "pass"
    assert states["text_json_object"] == "could_not_assess"
    assert states["intake_json_schema_large"] == "not_run" and states["text_json_object_large"] == "not_run"
    assert result.json_path.exists() and result.md_path.exists()
    assert "Could not assess" in result.md_path.read_text(encoding="utf-8")


def test_spark_run_id_change_is_could_not_assess(tmp_path, taxonomy):
    one = ident("spark", "sha-s", "u20261212-100000-abcdef01", 1.0)
    two = ident("spark", "sha-s", "u20261212-110000-abcdef02", 1.0)
    result, server, _ = run(tmp_path, taxonomy, "spark", reader=Reader(one, two))
    assert result.exit_code == 2
    assert result.record["could_not_assess"]["field"] == "run_id"
    assert len(server.bodies) == 1


def test_identity_unavailable_after_a_request_is_could_not_assess(tmp_path, taxonomy):
    result, _, _ = run(tmp_path, taxonomy, reader=Reader(ident(), unavailable(reason="stale")))
    assert result.exit_code == 2
    assert result.record["could_not_assess"]["field"] == "unavailable:stale"


def test_blackwell_tier_change_with_same_hash_is_caught(tmp_path, taxonomy):
    a = ident("blackwell", "sha-a")
    b = ident("blackwell", "sha-a", fields={"tier": "pro", "backend_model": "sb-flash", "weights_file": "w.gguf",
                                            "n_ctx": 131072})
    result, _, _ = run(tmp_path, taxonomy, reader=Reader(a, b))
    assert result.record["could_not_assess"]["field"] == "tier"


# --------------------------------------------------------------------------- request content
URL_OR_PATH = re.compile(r"[\\/]|\b\w+\.(?:pdf|epub|mobi|azw3?|kfx|txt|md|json|docx?|png|jpe?g|gguf|py|ps1|csv)\b", re.I)


def _text_parts(body: dict, *, skip_system: bool) -> list[str]:
    parts: list[str] = []
    for msg in body["messages"]:
        if skip_system and msg["role"] == "system":
            continue
        content = msg["content"]
        if isinstance(content, str):
            parts.append(content)
        else:
            parts += [p["text"] for p in content if p["type"] == "text"]  # not the image data URL
    return parts


def test_synthetic_request_text_has_no_path_separators_or_file_extensions(tmp_path, taxonomy):
    _, server, _ = run(tmp_path, taxonomy, "spark")
    assert len(server.bodies) >= 10
    seen = set()
    for body in server.bodies:
        kind = shape_of(body)
        seen.add(kind)
        # The intake system prompt is the production template, whose shelf names contain slashes; every
        # part of the request that the probe itself supplies is scanned.
        for text in _text_parts(body, skip_system=kind in ("intake", "ocr")):
            assert not URL_OR_PATH.search(text), text[:80]
        assert "file name" not in " ".join(_text_parts(body, skip_system=True)) if kind == "intake" else True
    assert seen == {"intake", "text", "ocr"}


def test_synthetic_content_is_deterministic_and_sized():
    assert probe.synthetic_front_matter() == probe.synthetic_front_matter()
    large = probe.synthetic_front_matter(probe.LARGE_INTAKE_CHARS)
    assert abs(len(large) - probe.LARGE_INTAKE_CHARS) <= 2 and large == probe.synthetic_front_matter(probe.LARGE_INTAKE_CHARS)
    words = probe.synthetic_paragraphs(probe.LARGE_TEXT_WORDS)
    assert len(re.findall(r"[A-Za-z]+", words)) - words.count("Paragraph") == probe.LARGE_TEXT_WORDS
    assert probe.synthetic_paragraphs(9000) == words
    png = probe.synthetic_ocr_png()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and png == probe.synthetic_ocr_png()
    assert len(probe.OCR_WORDS) == 40 and len(set(probe.OCR_WORDS)) == 40


# --------------------------------------------------------------------------- wire-shape parity
def test_intake_body_equals_local_model_client_body(taxonomy, tmp_path):
    text = probe.synthetic_front_matter()
    mine = probe.build_intake_body("sb-chat", text, taxonomy)
    client = LocalModelClient(IntakeConfig(
        model_base_url="http://127.0.0.1:8000/v1", model_alias="sb-chat",
        props_url="http://127.0.0.1:8082/props", download_source=None, working_root=tmp_path / "work"))
    from book_filer import card
    pair = card.prompt_for_row("text_only", text, taxonomy)
    expected = client._body(pair.system, pair.user, card.build_schema(taxonomy), 1024)
    assert mine == expected
    assert mine["seed"] == 366 and mine["temperature"] == 0 and mine["max_tokens"] == 1024
    assert mine["chat_template_kwargs"] == {"enable_thinking": False}
    assert mine["response_format"]["json_schema"]["strict"] is True


def test_text_body_equals_request_text_payload(monkeypatch):
    import llm_providers.text_provider as tp

    monkeypatch.setenv("EBOOK_TEXT_PROVIDER", "local")
    monkeypatch.setenv("LOCAL_LLM_TEXT_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LOCAL_LLM_TEXT_MODEL", "sb-chat")
    monkeypatch.setattr(tp, "_record_call", lambda *a, **k: None, raising=False)
    captured = {}
    response = MagicMock()
    response.json.return_value = {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}], "usage": {}}

    def fake_post(url, **kwargs):
        captured["url"], captured["json"] = url, kwargs["json"]
        return response

    monkeypatch.setattr(tp.requests, "post", fake_post)
    user = probe.text_user_message(probe.synthetic_paragraphs())
    tp.request_text(system_prompt=probe.TEXT_SYSTEM, user_message=user, max_tokens=probe.TEXT_MAX_TOKENS)
    assert captured["url"] == "http://127.0.0.1:9/v1/chat/completions"
    assert probe.build_text_body("sb-chat", probe.TEXT_SYSTEM, user) == captured["json"]
    assert "seed" not in captured["json"]


def test_ocr_body_equals_local_vlm_ocr_payload_with_extra_body_flattened(monkeypatch):
    import local_vlm_ocr as ocr

    png = probe.synthetic_ocr_png()
    monkeypatch.setenv("EBOOK_OCR_PROVIDER", "local")
    monkeypatch.setenv("LOCAL_LLM_N_CTX", "")
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "")
    monkeypatch.setenv("LOCAL_LLM_VISION_MODEL", "")
    monkeypatch.setattr(ocr, "load_settings_json", lambda: {
        "visual_qa": {"local_base_url": "http://vision:8080/v1", "local_model": "sb-vision"}})
    provider = MagicMock()
    provider.describe.return_value = {"base_url": "x", "model_served": "sb-vision", "n_ctx": 32768,
                                      "total_slots": 1, "probe_ok": True}
    provider.output_budget_for.return_value = 24576
    from llm_providers.base import VisionResponse
    provider.call.return_value = VisionResponse("<<PAGE:1>>\nText.", 1, 1)
    monkeypatch.setattr(ocr, "LocalVisionProvider", MagicMock(return_value=provider))
    monkeypatch.setattr(ocr, "_get_page_count", lambda path: 1)
    monkeypatch.setattr(ocr, "_ensure_safe_path", lambda path: (path, None))
    monkeypatch.setattr(ocr, "_cleanup_safe_path", MagicMock())
    monkeypatch.setattr(ocr, "_render_pages", lambda path, pages, **kw: [(pages[0], png)])
    ocr.extract_text_ocr("book.pdf", lambda m: None)
    payload = dict(provider.call.call_args.args[0])
    extra = payload.pop("extra_body")
    payload.update(extra)  # the SDK sends extra_body keys at the top level
    assert probe.build_ocr_body("sb-vision", 8192, png) == payload
    assert payload["chat_template_kwargs"] == {"enable_thinking": False} and "extra_body" not in probe.build_ocr_body("m", 1, png)
    url = payload["messages"][1]["content"][1]["image_url"]["url"]
    assert base64.b64decode(url.split(",", 1)[1]) == png


# --------------------------------------------------------------------------- cli
def test_argument_errors_exit_3_not_2(capsys):
    for argv in (["--target", "bogus"], [], ["--target", "blackwell", "--repeats", "x"]):
        with pytest.raises(SystemExit) as exc:
            probe.main(argv)
        assert exc.value.code == 3


def test_help_exits_zero():
    with pytest.raises(SystemExit) as exc:
        probe.main(["--help"])
    assert exc.value.code == 0


def test_invalid_shape_for_target_and_bad_repeats_are_config_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(probe, "load_targets_from_file", lambda path: targets_for())
    assert probe.main(["--target", "blackwell", "--shapes", "ocr_page", "--out-dir", str(tmp_path)]) == 3
    assert probe.main(["--target", "blackwell", "--repeats", "0", "--out-dir", str(tmp_path)]) == 3


def test_unreadable_settings_is_a_config_error(tmp_path):
    assert probe.main(["--target", "blackwell", "--settings", str(tmp_path / "missing.json"),
                       "--out-dir", str(tmp_path)]) == 3


def test_main_end_to_end_with_injected_transport(monkeypatch, tmp_path):
    server = FakeServer()
    session = make_session(server)
    monkeypatch.setattr(probe, "load_targets_from_file", lambda path: targets_for())
    monkeypatch.setattr(probe, "make_session", lambda *a, **k: session)
    monkeypatch.setattr(probe, "read_identity", lambda name, targets, **kw: ident(name, "sha-a"))
    code = probe.main(["--target", "blackwell", "--shapes", "text_json_object,intake_json_schema",
                       "--out-dir", str(tmp_path / "o")])
    assert code == 0
    assert len(list((tmp_path / "o").glob("probe-blackwell-*.json"))) == 1
    assert len(server.bodies) == 4


def test_default_out_dir_is_under_the_repo_root():
    assert probe._resolve("data/batch_reports/eb403-spark") == probe.REPO_ROOT / "data" / "batch_reports" / "eb403-spark"
    assert probe.DEFAULT_OUT_DIR == Path("data") / "batch_reports" / "eb403-spark"
