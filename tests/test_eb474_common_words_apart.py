"""EB-474: STEP 1c (_fix_ligature_splits) leaves common words apart when they make a dictionary word together, and does
not join a word in small letters to capitals before it. Joining the pieces of a split word stays as it was."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402

pytest.importorskip("spellchecker")


def fixed(text: str) -> str:
    paragraphs = [{"text": text}]
    ett._fix_ligature_splits(paragraphs, lambda *_: None)
    return paragraphs[0]["text"]


@pytest.mark.parametrize("text", [
    "the road was cut off by snow",                 # cutoff
    "they walked every day to the mill",            # everyday
    "a thing that every man knows",                 # everyman
    "the hills were far away then",                 # faraway
    "Every day he wrote a page",                    # a capital at the start changes nothing
    "she would rather (every day) go alone",
    "they were cut off, and then relieved",
])
def test_common_words_stay_apart(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text", [
    "in chapter VI and in the next",                # viand
    "King OT to the north",                         # otto
])
def test_small_letters_after_capitals_start_a_new_word(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text, joined", [
    ("the ST rata of the rock", "the STrata of the rock"),
    ("see CHA rter 6", "see CHArter 6"),                                # small capitals of a scan's running header
    ("the PRO jEC t S here", "the PROjECt S here"),
])
def test_a_piece_after_capitals_that_is_no_common_word_is_still_joined(text, joined):
    assert fixed(text) == joined


@pytest.mark.parametrize("text, joined", [
    ("a matter of under standing", "a matter of understanding"),        # "standing" is not common enough
    ("he spoke very care fully", "he spoke very carefully"),
    ("the Presi dent arrived", "the President arrived"),
    ("paying att en tion now", "paying attention now"),
    ("a T hermal spring", "a Thermal spring"),                          # one capital is the start of a split word
    ("it was oth er wise so", "it was otherwise so"),                   # a piece that is no word: not a run of common words
])
def test_split_words_are_still_joined(text, joined):
    assert fixed(text) == joined


@pytest.mark.parametrize("text, joined", [
    ("they said some\u00ad thing else", "they said something else"),
    ("a great set\u00ad back, then", "a great setback, then"),
    ("he went when- ever he could", "he went whenever he could"),
    ("a word like SOM\u00ad ething here", "a word like SOMething here"),
])
def test_a_mark_at_the_break_says_that_it_is_one_word(text, joined):
    """A line-end hyphen, soft or printed, left between the pieces: neither rule applies."""
    assert fixed(text) == joined
