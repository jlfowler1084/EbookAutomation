"""EB-494: the rules that decide whether a kind of hidden layer goes to whole-book OCR (tools/hidden_layer_judge.py)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import hidden_layer_judge as hlj  # noqa: E402
import text_layer_bench as tlb  # noqa: E402

MARKS = tlb.MARKS


def figures(E=0.0, F=1.0, P=0, N=0, words=1000) -> dict:
    return {"E": E, "F": F, "P": P, "N": N, "body_words": words}


# --------------------------------------------------------------------------- P, the false headings
def test_p_is_the_extra_headings_times_the_share_that_is_no_printed_heading():
    answers = ["heading"] * 9 + ["running_head", "other", "not_on_page"]
    assert hlj.false_headings(40, answers) == 10.0


def test_a_sample_of_all_the_extra_headings_counts_them():
    assert hlj.false_headings(3, ["heading", "title_matter", "running_head"]) == 2.0


def test_no_extra_heading_is_no_false_heading():
    assert hlj.false_headings(0, []) == 0.0


def test_p_stays_open_until_the_sample_is_judged():
    assert hlj.false_headings(40, None) is None
    assert hlj.false_headings(None, None) is None


def test_an_unknown_answer_or_a_short_sample_is_refused():
    with pytest.raises(ValueError):
        hlj.false_headings(40, ["heading"] * 11 + ["maybe"])
    with pytest.raises(ValueError):
        hlj.false_headings(40, ["heading"] * 11)


# --------------------------------------------------------------------------- the headings the sample comes from
HTML = ('<a id="page_3"></a><h1>The First Chapter</h1><p>x</p><h3>A Printed Section</h3>'
        '<a id="page_4"></a><p>y</p><h2>THE FIRST CHAPTER</h2><h1>The Second Chapter</h1>')


def test_the_extra_headings_are_those_the_frozen_judge_counts_with_their_pages():
    extra = hlj.extra_headings(HTML, ["The First Chapter", "The Second Chapter"], 0.85)
    assert [(h["text"], h["page"], h["level"]) for h in extra] == [("A Printed Section", 3, 3), ("THE FIRST CHAPTER", 4, 2)]
    assert len(extra) == hlj.judge.structure(HTML, ["The First Chapter", "The Second Chapter"], 0.85)["P"]


def test_the_sample_is_twelve_headings_and_the_same_every_time():
    extra = [{"index": i, "text": f"h{i}", "page": i, "level": 3} for i in range(40)]
    first = hlj.sample(extra, "F1", "ocr")
    assert len(first) == 12 and first == hlj.sample(list(reversed(extra)), "F1", "ocr")
    assert first != hlj.sample(extra, "F1", "text")
    assert len(hlj.sample(extra[:5], "F1", "ocr")) == 5


# --------------------------------------------------------------------------- a book
def test_a_book_with_equal_text_and_more_notes_by_ocr_is_ahead_for_ocr():
    v = hlj.book_verdict(figures(N=500), figures(E=5.0, N=0), {"ocr": 0.0, "text": 4.0}, MARKS)
    assert v["verdict"] == "ocr_structure_only" and hlj.side(v["verdict"]) == "ocr"


def test_the_false_headings_and_not_all_extra_ones_decide_p():
    """Genesis in EB-420: 109 extra headings by OCR, nearly all printed, against 28 false ones from the layer."""
    v = hlj.book_verdict(figures(P=109), figures(P=28), {"ocr": 9.1, "text": 28.0}, MARKS)
    assert v["parts"]["P"] == "ocr" and v["verdict"] == "ocr_structure_only"


def test_an_open_p_leaves_the_other_measures_standing():
    v = hlj.book_verdict(figures(E=0.0, P=109), figures(E=60.0, P=28), {"ocr": None, "text": 3.0}, MARKS)
    assert v["parts"]["P"] == "not_assessed" and v["verdict"] == "ocr_better"


@pytest.mark.parametrize("verdict, side", [
    ("ocr_better", "ocr"), ("ocr_structure_only", "ocr"), ("text_better", "text"), ("text_structure_only", "text"),
    ("mixed", "text"), ("no_clear_difference", "none"), ("could_not_assess", "open")])
def test_the_side_of_each_verdict(verdict, side):
    assert hlj.side(verdict) == side


# --------------------------------------------------------------------------- a kind of layer
@pytest.mark.parametrize("sides, answer", [
    (["ocr", "ocr", "ocr"], "route"),
    (["ocr", "ocr", "text"], "leave"),
    (["ocr", "none", "none"], "leave"),
    (["ocr", "ocr", "none"], "open"),
    (["ocr", "ocr", "open"], "open"),
    (["open", "open", "text"], "leave"),
    (["ocr", "ocr"], "open"),
    ([], "open")])
def test_the_answer_for_a_kind_of_layer(sides, answer):
    assert hlj.kind_answer(sides) == answer


def test_what_the_books_not_yet_judged_can_still_change():
    assert hlj.possible_answers(["text"], 2) == ["leave"]
    assert hlj.possible_answers(["ocr", "ocr"], 1) == ["route", "leave", "open"]
    assert hlj.possible_answers(["ocr", "none"], 1) == ["leave", "open"]
    assert hlj.possible_answers(["ocr", "ocr", "ocr"], 0) == ["route"]
