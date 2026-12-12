"""EB-406 Unit 6: harness target pins and the text timeout knob.

Part 1 (characterization) records how the text and vision targets resolve today, from the real
``config/settings.json`` and a clean environment. It was written and passed BEFORE any pin changed, so
a later failure here means a default moved.

No test here opens a socket: identity readers and HTTP calls are replaced.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from llm_providers import text_provider  # noqa: E402
import visual_qa  # noqa: E402

SETTINGS = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8-sig"))

TEXT_VARS = ("LOCAL_LLM_TEXT_BASE_URL", "LOCAL_LLM_TEXT_MODEL", "LOCAL_LLM_TEXT_TIMEOUT_S")
VISION_VARS = ("LOCAL_LLM_BASE_URL", "LOCAL_LLM_VISION_MODEL", "LOCAL_LLM_N_CTX")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (*TEXT_VARS, *VISION_VARS, "EBOOK_TEXT_PROVIDER", "EBOOK_OCR_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


# --------------------------------------------------------------------------- characterization
def test_characterize_text_target_from_real_config() -> None:
    target = text_provider.resolve_text_target(SETTINGS["llm"]["text"], {})
    assert target == {
        "provider": "local", "base_url": "http://localhost:8000/v1", "model": "sb-chat", "timeout": 120.0,
    }


def test_characterize_text_target_with_empty_config_uses_code_defaults() -> None:
    target = text_provider.resolve_text_target({}, {})
    assert (target["base_url"], target["model"], target["timeout"]) == ("http://localhost:8000/v1", "sb-chat", 120.0)


def test_characterize_text_config_timeout_is_honoured() -> None:
    assert text_provider.resolve_text_target({"timeout_seconds": 200}, {})["timeout"] == 200.0


def test_characterize_vision_target_from_real_config() -> None:
    target = visual_qa.resolve_local_vqa_target(settings=SETTINGS, env={})
    assert target["base_url"] == "http://192.168.1.33:8080/v1"
    assert target["model"] == "sb-vision"
    assert (target["base_url_source"], target["model_source"]) == ("config", "config")


def test_characterize_blank_vision_env_resolves_like_unset() -> None:
    blank = {name: "" for name in VISION_VARS}
    target = visual_qa.resolve_local_vqa_target(settings=SETTINGS, env=blank)
    assert target["base_url"] == "http://192.168.1.33:8080/v1"
    assert target["model"] == "sb-vision"
    assert target["env_base_url_present_but_empty"] is True
    assert visual_qa.default_n_ctx_from_env(blank) is None


def test_characterize_blank_text_env_resolves_like_unset() -> None:
    blank = {"LOCAL_LLM_TEXT_BASE_URL": "", "LOCAL_LLM_TEXT_MODEL": "", "EBOOK_TEXT_PROVIDER": ""}
    assert text_provider.resolve_text_target(SETTINGS["llm"]["text"], blank) == \
        text_provider.resolve_text_target(SETTINGS["llm"]["text"], {})


# --------------------------------------------------------------------------- the shared helper
from llm_targets import identity as identity_mod  # noqa: E402
from llm_targets import pins  # noqa: E402
from llm_targets import text_identity  # noqa: E402

SPARK_URL = "http://127.0.0.1:13000/v1"


def test_pinned_env_blanks_every_pinned_variable_even_when_the_parent_points_at_the_spark() -> None:
    parent = {name: SPARK_URL for name in (*pins.TEXT_PIN_VARS, *pins.VISION_PIN_VARS, *pins.CLOUD_PIN_VARS)}
    parent["UNRELATED"] = "kept"
    env = pins.pinned_env(parent)
    for name in (*pins.TEXT_PIN_VARS, *pins.VISION_PIN_VARS, *pins.CLOUD_PIN_VARS):
        assert env[name] == "", name  # present and empty, never deleted
    assert env["UNRELATED"] == "kept"
    assert parent["LOCAL_LLM_TEXT_BASE_URL"] == SPARK_URL  # the parent is not mutated


def test_pinned_variable_set_is_the_agreed_one() -> None:
    assert set(pins.TEXT_PIN_VARS) == {"LOCAL_LLM_TEXT_BASE_URL", "LOCAL_LLM_TEXT_MODEL", "LOCAL_LLM_TEXT_TIMEOUT_S"}
    assert set(pins.VISION_PIN_VARS) == {"LOCAL_LLM_BASE_URL", "LOCAL_LLM_VISION_MODEL", "LOCAL_LLM_N_CTX"}
    assert {"ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
            "EBOOK_TEXT_PROVIDER", "EBOOK_OCR_PROVIDER"} <= set(pins.CLOUD_PIN_VARS)


def test_pinned_env_uses_os_environ_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCAL_LLM_TEXT_BASE_URL", SPARK_URL)
    assert pins.pinned_env()["LOCAL_LLM_TEXT_BASE_URL"] == ""


def test_pinned_env_groups_can_be_left_alone() -> None:
    parent = {"LOCAL_LLM_BASE_URL": "http://v/v1", "ANTHROPIC_API_KEY": "k", "LOCAL_LLM_TEXT_MODEL": "m"}
    env = pins.pinned_env(parent, vision=False, cloud=False)
    assert env["LOCAL_LLM_BASE_URL"] == "http://v/v1" and env["ANTHROPIC_API_KEY"] == "k"
    assert env["LOCAL_LLM_TEXT_MODEL"] == ""


def test_overrides_set_an_arms_text_values_on_top_of_the_pins() -> None:
    env = pins.pinned_env(
        {"LOCAL_LLM_TEXT_BASE_URL": "http://other/v1"},
        overrides={"LOCAL_LLM_TEXT_BASE_URL": SPARK_URL, "LOCAL_LLM_TEXT_MODEL": "sb-flash-unc",
                   "LOCAL_LLM_TEXT_TIMEOUT_S": 300},
        job_kind="measurement",
    )
    assert env["LOCAL_LLM_TEXT_BASE_URL"] == SPARK_URL
    assert env["LOCAL_LLM_TEXT_MODEL"] == "sb-flash-unc"
    assert env["LOCAL_LLM_TEXT_TIMEOUT_S"] == "300"
    assert env["LOCAL_LLM_BASE_URL"] == "" and env["ANTHROPIC_API_KEY"] == ""
    assert env["EBOOK_LLM_JOB_KIND"] == "measurement"


def test_overrides_reject_names_that_are_not_pinnable() -> None:
    with pytest.raises(ValueError):
        pins.pinned_env({}, overrides={"PATH": "x"})
    with pytest.raises(ValueError):
        pins.pinned_env({}, job_kind="production-ish")


def test_a_pinned_env_resolves_text_and_vision_from_config() -> None:
    env = pins.pinned_env({name: SPARK_URL for name in pins.TEXT_PIN_VARS + pins.VISION_PIN_VARS})
    assert text_provider.resolve_text_target(SETTINGS["llm"]["text"], env)["base_url"] == "http://localhost:8000/v1"
    assert visual_qa.resolve_local_vqa_target(settings=SETTINGS, env=env)["base_url"] == "http://192.168.1.33:8080/v1"


# --------------------------------------------------------------------------- text identity record
def _blackwell_identity(sha: str = "b" * 64) -> identity_mod.TargetIdentity:
    fields = {"tier": "flash", "backend_model": "m", "weights_file": "w.gguf", "quantisation": "Q4",
              "n_ctx": 65536, "build": "b1"}
    return identity_mod.TargetIdentity("blackwell", True, "", fields, sha)


def test_record_for_the_blackwell_reads_its_identity() -> None:
    calls = []

    def reader(name, targets):
        calls.append(name)
        return _blackwell_identity()

    record = text_identity.text_identity_record(pins.pinned_env({}), settings=SETTINGS, reader=reader)
    assert calls == ["blackwell"]
    assert (record["base_url"], record["model"], record["timeout_s"]) == ("http://localhost:8000/v1", "sb-chat", 120.0)
    assert record["identity_known"] and record["identity_sha"] == "b" * 64
    assert record["backend"]["weights_file"] == "w.gguf"


def test_record_for_another_target_reads_nothing() -> None:
    def reader(name, targets):  # pragma: no cover - must not be called
        raise AssertionError("a non-Blackwell target must never be contacted")

    env = pins.pinned_env({}, overrides={"LOCAL_LLM_TEXT_BASE_URL": SPARK_URL, "LOCAL_LLM_TEXT_TIMEOUT_S": "300"})
    record = text_identity.text_identity_record(env, settings=SETTINGS, reader=reader)
    assert (record["base_url"], record["timeout_s"]) == (SPARK_URL, 300.0)
    assert record["identity_known"] is False and record["reason"] == "target_not_read"


def test_record_when_the_blackwell_is_unreachable_says_why() -> None:
    reader = lambda name, targets: identity_mod.TargetIdentity.unavailable("blackwell", "models_unreachable")  # noqa: E731
    record = text_identity.text_identity_record({}, settings=SETTINGS, reader=reader)
    assert record["identity_known"] is False and record["reason"] == "models_unreachable"
    assert record["base_url"] == "http://localhost:8000/v1"


def test_record_survives_a_reader_that_raises_and_a_bad_timeout() -> None:
    def boom(name, targets):
        raise RuntimeError("secret server text")

    record = text_identity.text_identity_record({}, settings=SETTINGS, reader=boom)
    assert record["reason"] == "internal_error" and "secret" not in json.dumps(record)
    bad = text_identity.text_identity_record({"LOCAL_LLM_TEXT_TIMEOUT_S": "0"}, settings=SETTINGS, reader=boom)
    assert bad["resolved"] is False and "LOCAL_LLM_TEXT_TIMEOUT_S" in bad["error"]


def test_record_for_the_paid_provider_reads_nothing() -> None:
    record = text_identity.text_identity_record({"EBOOK_TEXT_PROVIDER": "claude"}, settings=SETTINGS,
                                                reader=lambda n, t: pytest.fail("no read"))
    assert record["provider"] == "claude" and record["reason"] == "not_a_local_target"


# --------------------------------------------------------------------------- comparison (warn, never fail)
def _rec(sha: str | None = "b" * 64, url: str = "http://localhost:8000/v1", weights: str = "w.gguf") -> dict:
    return {"resolved": True, "provider": "local", "base_url": url, "model": "sb-chat", "timeout_s": 120.0,
            "identity_known": sha is not None, "identity_sha": sha, "backend": {"weights_file": weights},
            "reason": None}


def test_same_identity_has_no_warnings() -> None:
    assert text_identity.compare_text_identity(_rec(), _rec()) == []


def test_changed_backend_warns_and_names_the_field() -> None:
    warnings = text_identity.compare_text_identity(_rec(), _rec(sha="c" * 64, weights="other.gguf"))
    assert len(warnings) == 1 and "weights_file" in warnings[0]


def test_changed_target_warns() -> None:
    warnings = text_identity.compare_text_identity(_rec(), _rec(sha=None, url=SPARK_URL))
    assert any("base_url differs" in w for w in warnings)


def test_a_baseline_with_no_recorded_identity_is_unknown_not_a_warning() -> None:
    assert text_identity.compare_text_identity(None, _rec()) == []
    assert text_identity.compare_text_identity({}, _rec()) == []
    assert text_identity.compare_text_identity(_rec(sha=None), _rec(sha="c" * 64)) == []


def test_known_recorded_identity_with_unreadable_current_one_warns() -> None:
    current = _rec(sha=None)
    current["reason"] = "models_unreachable"
    warnings = text_identity.compare_text_identity(_rec(), current)
    assert len(warnings) == 1 and "models_unreachable" in warnings[0]
