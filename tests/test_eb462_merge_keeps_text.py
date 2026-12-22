"""EB-462: joining the pieces of a split word never takes letters or figures out of the text.

STEP 1c (``_fix_ligature_splits``, Phase 3b) joins neighbouring pieces that make a dictionary word: "sym bolic". It
looked each piece up by its first run of the letters A-Z, and then built the joined word from those runs, so anything
else in a piece was lost: the second half of a hyphenated word, a year before its "s", the part after an apostrophe,
a letter outside A-Z. The result read as good English, so no counter saw it.

A join may take out the spaces between the pieces and a mark at the end of a piece that stands where the word was broken
(a line-end hyphen, or what a scan or a font makes of one or of an accent). It never takes out a letter, a figure, an
apostrophe, a quote or a bracket, and a piece that starts with a mark is a new word, not the rest of a split one.
All phrases here are invented.
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402


def fixed(*texts: str) -> list[str]:
    paras = [{"text": t} for t in texts]
    pipeline._fix_ligature_splits(paras, lambda _msg: None)
    return [p["text"] for p in paras]


LOSSES = [
    "meant for non-Jewish readers, and others",     # printed "nonreaders,"
    "the pre-Christian history of the valley",      # "prehistory"
    "the sub-Saharan standard of the day",          # "substandard"
    "the co-author operation went on",              # "cooperation"
    "a self-made less thing",                       # "selfless"
    "it was built in the late 1950s, they said",    # "lates,"
    "from the early 1720s onward",                  # "earlys"
    "see note12 s and the next",                    # "notes"
    "it was the king's man who came",               # "kingman"
    "he was a con\ufb01dence man, she said",        # "conman," (fi as one character)
    "the caf\u00e9 in question",
    "the word pass (port side) here",               # an opening bracket on the second piece
    "the farmer 's cart",                           # "farmers"
    "the farmer \u2019s cart",
    "the farmer' s cart",
    "they don' t know",
    "in Miller (ed.), the text",                    # "Millered.),"
    "it was for \u2018tis said",                    # "fortis"
]


@pytest.mark.parametrize("text", LOSSES)
def test_a_join_that_would_drop_text_is_not_made(text):
    assert fixed(text) == [text]


@pytest.mark.parametrize("text, joined", [
    ("a sym bolic use", "a symbolic use"),
    ("paid att en tion to it", "paid attention to it"),
    ("for ex- ample, this", "for example, this"),           # a hyphen at a line end goes
    ("for ex\u00ad ample, this", "for example, this"),      # so does a soft hyphen
    ("the (sym bolic) use", "the (symbolic) use"),          # brackets round the whole word stay
    ("the \u201csym bolic,\u201d use", "the \u201csymbolic,\u201d use"),
    ("some twent y-three men", "some twenty-three men"),    # the last piece's remainder stays
    ("the resis\u00b4 tance grew", "the resistance grew"),  # an accent the font sets apart
    ("an impor\u2014 tant day", "an important day"),        # a scan's dash for a line-end hyphen
    ("he was offen= ded by it", "he was offended by it"),
])
def test_a_split_word_is_still_joined(text, joined):
    assert fixed(text) == [joined]


def test_no_letter_or_figure_is_lost_whatever_the_pieces():
    first = ["non-Local", "pre-Norman", "late", "early", "note7", "king's", "con\ufb01dent", "sym", "over-", "wel\u00e9"]
    second = ["history", "1950s,", "s", "man", "bolic", "'s", "(ing", "come.", "readers"]
    texts = [f"the {a} {b} here" for a, b in itertools.product(first, second)]
    texts += [f"the {a} {b} {c} here" for a, b, c in itertools.product(first, second[2:6], second)]

    def bag(text: str) -> list[str]:
        return sorted(c for c in text if c.isalnum())

    lost = [(t, out) for t, out in zip(texts, fixed(*texts)) if bag(t) != bag(out)]
    assert lost == []
