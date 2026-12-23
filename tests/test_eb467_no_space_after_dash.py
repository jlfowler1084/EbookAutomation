"""EB-467: STEP 1c leaves no space after a dash that had none.

``_fix_ligature_splits`` (Phase 3b) puts a space after an em or en dash before one to four small letters, so that the
pieces of a split word behind a dash can be joined ("—fi tt ing"). It never took that space out again, so "one—and" came
out as "one— and". The space now goes when the joining is done. One that was in the text before stays. All phrases here
are invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402

EM, EN = "\u2014", "\u2013"


def fixed(text: str) -> str:
    paras = [{"text": text}]
    pipeline._fix_ligature_splits(paras, lambda _msg: None)
    return paras[0]["text"]


@pytest.mark.parametrize("text", [
    f"the first one{EM}and the last",
    f"he came{EM}so he said{EM}to stay",
    f"it was good{EM}a gift",
    f"pages 12a{EN}b of it",
    f"the years 1914{EN}and later",
    f"{EM}and then he left",
    f"he did{EM}don\u2019t ask",
    f"the end{EM}all of it.",
    f"<em>one{EM}and</em> the other",
    f"a longer word{EM}however it goes",       # five letters or more: the step never touched these
])
def test_a_dash_without_a_space_gets_none(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text", [
    f"the first one{EM} and the last",
    f"the first one {EM} and the last",
    f"from 1914{EN} to the end",
])
def test_a_space_that_was_there_stays(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text, joined", [
    (f"a good death{EM}fi tt ing for him", f"a good death{EM}fitting for him"),
    (f"the rule{EM}sym bolic only", f"the rule{EM}symbolic only"),
    (f"a good death{EN}fi tt ing for him", f"a good death{EN}fitting for him"),
    (f"he paid{EM}a tt en tion to it", f"he paid{EM}attention to it"),
    (f"the rule{EM} sym bolic only", f"the rule{EM} symbolic only"),
    (f"paid att en tion{EM}and time", f"paid attention{EM}and time"),
])
def test_a_split_word_behind_or_before_a_dash_is_still_joined(text, joined):
    assert fixed(text) == joined


def test_no_helper_character_is_left_in_the_text():
    out = fixed(f"one{EM}and two{EN}or three{EM}fi tt ing{EM}to go{EM}")
    assert out == f"one{EM}and two{EN}or three{EM}fitting{EM}to go{EM}"
    assert all(ch.isprintable() for ch in out)
