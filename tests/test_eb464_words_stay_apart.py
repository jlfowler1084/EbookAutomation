"""EB-464: STEP 1c joins the pieces of a split word, never two whole words.

``_fix_ligature_splits`` (Phase 3b) accepted a joined string that is no word when it was one with a suffix taken off, so
"were able" came out as "wereable" (were + able) and "Roman city" as "Romancity" (romance + ity). It also joined a piece
that starts with a capital to the small letters before it ("Grand Master"), and looked up a last piece cut at its first
letter outside A-Z ("du décret" as "du" + "d").

A join now has to make a dictionary word, out of a last piece read whole, and a capital after a small letter starts a
new word. The suffix rule had also helped to build long words in steps in letter-spaced scans ("re s" as "res", then
"result"), so a join may now take up to eight pieces at once, not four. All phrases here are invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402


def fixed(text: str) -> str:
    paras = [{"text": text}]
    pipeline._fix_ligature_splits(paras, lambda _msg: None)
    return paras[0]["text"]


@pytest.mark.parametrize("text", [
    # no dictionary word comes of it, only a word and a suffix
    "they were able to go",
    "it had been able to",
    "the old Roman city",
    "Smith et al. wrote",
    "close ties between them",
    "some place names here",
    "the 2nd ed. of it",
    "ein Haus in der Stadt",                # one piece is no English word
    "a day for good maners",
])
def test_words_that_make_no_word_together_stay_apart(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text", [
    "di S. Maria",
    "when S\u00e1nchez went",
    "then Arthur S. Brown came",
    "the Grand Master rose",
    "at the Round Table then",
])
def test_a_capital_after_a_small_letter_starts_a_new_word(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text", [
    "le texte du d\u00e9cret royal",        # "dud"
    "they were with s\u00e9ances then",     # "withs"
    "a man e\ufb00ort was made",            # "mane" (ff as one character)
])
def test_a_last_piece_is_looked_up_whole(text):
    assert fixed(text) == text


@pytest.mark.parametrize("text, joined", [
    ("a sym bolic use", "a symbolic use"),
    ("paid att en tion to it", "paid attention to it"),
    ("the Presi dent spoke", "the President spoke"),
    ("he was kidnap ping them", "he was kidnapping them"),  # two words, but the whole is one too
    ("it was oft en so", "it was often so"),
    ("K ing of the hill", "King of the hill"),
    ("the CHAP TERS here", "the CHAP TERS here"),           # capitals only: left alone, as before
    ("some twent y-three men", "some twenty-three men"),
    ("the bett er able man", "the better able man"),        # not on to "betterable"
    ("it was oth er wise so", "it was otherwise so"),       # the longest word, not "other" and then "wise"
    ("the re s u l t is", "the result is"),                 # letter-spaced scans: more than four pieces
    ("an el em en t s of it", "an elements of it"),
    ("a longer st ru ct ur e here", "a longer structure here"),
    ("he said SOM Ething", "he said SOMEthing"),            # a capital after a capital is no new word
])
def test_split_words_are_joined_as_before(text, joined):
    assert fixed(text) == joined
