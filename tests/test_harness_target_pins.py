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
