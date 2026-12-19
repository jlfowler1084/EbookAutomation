"""EB-418 (local todo 003): the dialogue speaker-attribution call is in the counts-only call log (EB-403 R5).

``extract_tts_text._attribute_chapter_speakers`` asks a local OpenAI-compatible model who speaks each dialogue
span. Each call now writes one ``dialogue_attribution`` line: endpoint ``host:port``, outcome, seconds, token
counts and an HTTP code or exception class name. Never the excerpt, the spans or the answer. The log never
changes what the function returns, and a log that cannot be written is harmless.

No network: ``openai`` is replaced in ``sys.modules`` by a stand-in (the function imports it when called).
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import extract_tts_text as pipeline  # noqa: E402
import llm_calllog  # noqa: E402

SENTINEL = "ZQXSENTINEL4417"
URL = "http://localhost:11434/v1"
PARAGRAPHS = [f'"Where is the {SENTINEL} key?" asked Holmes.', '"In the drawer," said Watson.']
SPANS = [f"Where is the {SENTINEL} key?", "In the drawer,"]
ANSWER = json.dumps([{"span_index": 0, "speaker": "Holmes", "confidence": 0.9},
                     {"span_index": 1, "speaker": "Watson", "confidence": 0.8}])
EXPECTED = [("Holmes", 0.9), ("Watson", 0.8)]


class _StatusError(Exception):
    """Like openai.APIStatusError: the server answered with an error code."""

    def __init__(self, code: int):
        super().__init__(f"server said {code} {SENTINEL}")
        self.status_code = code


def fake_openai(monkeypatch, *, content=ANSWER, finish_reason="stop", raises=None, usage=(120, 40)):
    sent: list[dict] = []

    class _Completions:
        def create(self, **kwargs):
            sent.append(kwargs)
            if raises is not None:
                raise raises
            message = types.SimpleNamespace(content=content)
            choice = types.SimpleNamespace(message=message, finish_reason=finish_reason)
            counts = (types.SimpleNamespace(prompt_tokens=usage[0], completion_tokens=usage[1])
                      if usage else None)
            return types.SimpleNamespace(choices=[choice], usage=counts)

    class OpenAI:
        def __init__(self, base_url=None, api_key=None):
            self.base_url = base_url
            self.chat = types.SimpleNamespace(completions=_Completions())

    module = types.ModuleType("openai")
    module.OpenAI = OpenAI
    monkeypatch.setitem(sys.modules, "openai", module)
    return sent


@pytest.fixture
def call_log(tmp_path, monkeypatch):
    path = tmp_path / "calls" / "llm-calls.jsonl"
    monkeypatch.setenv("EBOOK_LLM_CALL_LOG", str(path))
    monkeypatch.setattr(llm_calllog, "load_config", lambda *a, **k: {})  # enabled, whatever the real config says
    return path


def lines_of(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def attribute(log=None):
    return pipeline._attribute_chapter_speakers(PARAGRAPHS, SPANS, URL, "m", log or (lambda msg: None))


def test_an_answered_call_writes_one_counts_only_line(call_log, monkeypatch):
    fake_openai(monkeypatch)
    assert attribute() == EXPECTED
    (line,) = lines_of(call_log)
    assert set(line) == set(llm_calllog.KEYS)
    assert line["task"] == "dialogue_attribution" and line["endpoint"] == "localhost:11434"
    assert line["outcome"] == "ok" and line["status"] == "200"
    assert line["prompt_tokens"] == 120 and line["completion_tokens"] == 40
    assert line["seconds"] >= 0


def test_no_excerpt_span_or_answer_reaches_the_log(call_log, monkeypatch):
    sent = fake_openai(monkeypatch, content=json.dumps([{"span_index": 0, "speaker": SENTINEL, "confidence": 1}]))
    attribute()
    assert SENTINEL in json.dumps(sent)  # the request did carry it
    text = call_log.read_text(encoding="utf-8")
    assert SENTINEL not in text and "Holmes" not in text and "drawer" not in text


def test_a_server_error_is_a_failed_line_with_its_code_and_the_fallback(call_log, monkeypatch):
    fake_openai(monkeypatch, raises=_StatusError(503))
    messages: list[str] = []
    assert attribute(messages.append) == [(None, 0.0), (None, 0.0)]
    (line,) = lines_of(call_log)
    assert line["outcome"] == "failed" and line["status"] == "503"
    assert line["prompt_tokens"] is None
    assert SENTINEL not in call_log.read_text(encoding="utf-8")
    assert any("attribution failed" in m for m in messages)  # the existing message is unchanged


def test_a_connection_error_is_logged_by_its_class_name(call_log, monkeypatch):
    fake_openai(monkeypatch, raises=ConnectionRefusedError(f"refused {SENTINEL}"))
    attribute()
    (line,) = lines_of(call_log)
    assert line["outcome"] == "failed" and line["status"] == "ConnectionRefusedError"


def test_an_answer_cut_off_at_its_budget_is_failed_truncated(call_log, monkeypatch):
    fake_openai(monkeypatch, content='[{"span_index": 0, "speaker": "Hol', finish_reason="length")
    assert attribute() == [(None, 0.0), (None, 0.0)]
    (line,) = lines_of(call_log)
    assert line["outcome"] == "failed" and line["status"] == "OutputTruncatedError"
    assert line["completion_tokens"] == 40


def test_an_unparseable_answer_is_still_an_answered_call(call_log, monkeypatch):
    """``ok`` means the server answered, not that the answer was usable (the call log's own rule)."""
    fake_openai(monkeypatch, content="I think Holmes said it.")
    assert attribute() == [(None, 0.0), (None, 0.0)]
    (line,) = lines_of(call_log)
    assert line["outcome"] == "ok"


def test_an_answer_without_usage_logs_no_counts(call_log, monkeypatch):
    fake_openai(monkeypatch, usage=None)
    assert attribute() == EXPECTED
    (line,) = lines_of(call_log)
    assert line["prompt_tokens"] is None and line["completion_tokens"] is None


def test_an_unwritable_log_leaves_the_result_unchanged(tmp_path, monkeypatch):
    blocked = tmp_path / "a-folder"
    blocked.mkdir()
    monkeypatch.setenv("EBOOK_LLM_CALL_LOG", str(blocked))  # a folder cannot be appended to
    monkeypatch.setattr(llm_calllog, "load_config", lambda *a, **k: {})
    fake_openai(monkeypatch)
    assert attribute() == EXPECTED


def test_a_log_writer_that_raises_leaves_the_result_unchanged(call_log, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("writer broke")

    monkeypatch.setattr(llm_calllog, "record", boom)
    fake_openai(monkeypatch)
    assert attribute() == EXPECTED
    fake_openai(monkeypatch, raises=_StatusError(500))
    assert attribute() == [(None, 0.0), (None, 0.0)]


def test_no_call_no_line(call_log, monkeypatch):
    fake_openai(monkeypatch)
    assert pipeline._attribute_chapter_speakers(PARAGRAPHS, [], URL, "m", lambda m: None) == []
    assert not call_log.exists()


def test_a_disabled_log_writes_nothing(tmp_path, monkeypatch):
    path = tmp_path / "llm-calls.jsonl"
    monkeypatch.setenv("EBOOK_LLM_CALL_LOG", str(path))
    monkeypatch.setattr(llm_calllog, "load_config", lambda *a, **k: {"enabled": False})
    fake_openai(monkeypatch)
    assert attribute() == EXPECTED
    assert not path.exists()
