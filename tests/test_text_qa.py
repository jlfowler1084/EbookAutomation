"""EB-411: the text check keeps only claims that quote the page, and never reads a failed call as a clean page."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import text_qa  # noqa: E402

PAGE = "The first lin’s end is non-\nlinear (cid:5)\n(cid:9) here.\nThe tra ding day.\nSame again.\nSame again.\n"


def issue(quote, kind="garbled", **extra):
    return {"quote": quote, "kind": kind, "severity": "major", "why": "x", **extra}


def check(issues, page=PAGE):
    return text_qa.check_page(page, prompt="p", request=lambda **_: json.dumps({"issues": issues}))


def test_a_quoted_claim_is_kept_with_its_place():
    result = check([issue("tra ding", "split")])
    page = text_qa.collapse(PAGE)
    assert result.status == "ok" and [c.kind for c in result.claims] == ["split"]
    assert page[result.claims[0].start:result.claims[0].end] == "tra ding"


@pytest.mark.parametrize("bad, reason", [
    (issue("not printed here"), "quote_not_on_page"),
    (issue(""), "no_quote"),
    (issue("x" * 161), "quote_too_long"),
    (issue("The first", "duplicate"), "not_repeated"),
])
def test_a_claim_without_evidence_is_dropped_and_counted(bad, reason):
    result = check([bad])
    assert result.status == "ok" and result.claims == [] and result.rejected == {reason: 1}


def test_the_same_claim_twice_counts_once():
    result = check([issue("tra ding", "split"), issue("tra ding", "split")])
    assert len(result.claims) == 1 and result.rejected == {"repeated_claim": 1}


def test_a_duplicate_is_placed_at_its_second_copy():
    claim = check([issue("Same again.", "duplicate")]).claims[0]
    assert claim.start == text_qa.collapse(PAGE).rfind("Same again.")


PARA = ("The harbour works went on through the winter, and the engineers, who had not been asked, kept their "
        "doubts to themselves until the money was gone and the minutes had been signed by all of them.")


def test_a_whole_repeated_paragraph_is_good_evidence_however_long():
    claim = check([issue(PARA, "duplicate")], page=PARA + "\n" + PARA).claims[0]
    assert len(PARA) > text_qa.MAX_QUOTE and claim.start == len(PARA) + 1
    assert check([issue(PARA, "duplicate")], page=PARA).rejected == {"not_repeated": 1}


def test_a_quote_that_runs_over_both_copies_is_evidence_of_a_repeat():
    page = "Before. " + PARA + "\n" + PARA + " After."
    assert len(check([issue(PARA[-60:] + " " + PARA[:60], "duplicate")], page=page).claims) == 1
    assert check([issue("Before. " + PARA[:60], "duplicate")], page="Before. " + PARA).rejected == {"not_repeated": 1}


def test_a_line_break_after_a_symbol_does_not_hide_a_quote():
    assert len(check([issue("(cid:5)(cid:9)", "stray_code"), issue("non-linear")]).claims) == 2


def test_a_space_between_letters_is_not_forgiven():
    # "trading" is not on the page: "tra ding" is, and the difference is the damage itself.
    assert check([issue("trading")]).rejected == {"quote_not_on_page": 1}


def test_occurrences_ends_where_the_quote_ends():
    assert text_qa.occurrences("a (b) c", "(b)") == [(2, 5)]


@pytest.mark.parametrize("answer", ["", "not json", "[]", '{"issues": null}', '{"issues": ["x"]}', "{}", None])
def test_a_malformed_answer_is_a_failure_not_a_clean_page(answer):
    result = text_qa.check_page(PAGE, prompt="p", request=lambda **_: answer)
    assert result.status == "failed" and result.failure_class == "invalid_answer"


@pytest.mark.parametrize("error, expected", [
    (ValueError("local text response was truncated"), "truncated"),
    (ValueError("local text response had no content"), "empty"),
    (TimeoutError("slow"), "timeout"),
    (RuntimeError("secret server text"), "RuntimeError"),
])
def test_a_failed_call_is_a_failure_and_its_class_holds_no_server_text(error, expected):
    def request(**_):
        raise error

    result = text_qa.check_page(PAGE, prompt="p", request=request)
    assert (result.status, result.failure_class) == ("failed", expected)


def test_an_empty_page_is_not_reported_clean():
    assert text_qa.check_page(" \n ", prompt="p", request=lambda **_: "{}").status == "failed"


def test_the_prompt_lists_every_kind():
    prompt = text_qa.load_prompt()
    assert all(f"- {kind}:" in prompt for kind in text_qa.KINDS)


@pytest.mark.parametrize("bad", [issue(None), issue("first", "ugly"), issue("first", "garbled words"),
                                 {"text": "first", "type": "garbled"}])
def test_an_issue_in_the_wrong_shape_is_a_failed_check_not_silence(bad):
    """The model was trying to report something. Dropping it would score the page as clean."""
    assert (check([bad]).status, check([bad]).failure_class) == ("failed", "invalid_answer")


def test_issues_past_the_limit_are_counted():
    result = check([issue("first", "garbled")] * (text_qa.MAX_ISSUES + 3))
    assert result.rejected["over_limit"] == 3


def test_a_straight_quotation_mark_matches_a_curly_one():
    page = "He said \u201cthe ship\u2019s hul l\u201d was sound."
    (claim,) = check([issue("ship's hul l\"", "split")], page).claims
    assert (claim.start, claim.end) == (13, 26)
