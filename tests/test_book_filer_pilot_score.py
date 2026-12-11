"""EB-366 Unit 8: scoring and the reports (tools/book_filer/pilot_score.py + the score CLI)."""
from __future__ import annotations

import csv
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import book_intake_pilot as cli  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer import pilot_score as ps  # noqa: E402
from book_filer.card import shelf_values  # noqa: E402
from pilot_fixtures import SENTINEL, make_world, populate_review, put  # noqa: E402
from test_book_filer_pilot_key import _tax, enter, key_ids  # noqa: E402
from test_book_intake_run import (  # noqa: E402,F401  (world is a fixture)
    ModelClient, TextProbe, digest_of, go, run_args, run_dirs, sealed, world,
)

SH = shelf_values(_tax())
RULES = asdict(pk.Rules(tolerable_misfile_rate=0.05))


def mk_truth(**kw) -> dict:
    base = {"kind": "book", "title": "The Lighthouse Keeper", "authors": ["Jane Q. Author"], "acceptable_years": [],
            "acceptable_shelves": [SH[0]], "best_shelf": SH[0], "name_quality": "well_formed"}
    base.update(kw)
    return base


def mk_card(shelf=None, **kw) -> dict:
    shelf = SH[0] if shelf is None else shelf
    base = {"valid": True, "kind": "book", "title": "The Lighthouse Keeper", "authors": ["Jane Q. Author"], "year": None,
            "series": "", "shelf": shelf.split(" | ") if shelf != "no fit" else None, "quote": "", "quote_grounded": False,
            "flags": [], "raw": {"title": "The Lighthouse Keeper", "authors": ["Jane Q. Author"], "year": ""}}
    base.update(kw)
    return base


def mk_row(i, *, source="review", truth=None, card=None, state="assessed", shelved=False, content=None, fmt="pdf",
           attempts=1, no_card=False) -> dict:
    return {"row_id": f"R{i:03d}", "source": source, "format": fmt, "content_hash": content or f"c{i}", "state": state,
            "attempts": attempts, "card": None if no_card else (card if card is not None else mk_card()),
            "truth": truth if truth is not None else mk_truth(), "shelved": shelved}


def decided(rows, rules=None, *, shelved_fill=True, **kw):
    """Score with the frozen rules. A decision needs a scorable shelved row (a clause with nothing to judge does not
    pass), so unless the rows bring one, ten shelved books that agree with their shelf are added."""
    if shelved_fill and not any(r.get("shelved") and r["state"] == "assessed" for r in rows):
        rows = rows + [shelved(900 + i) for i in range(10)]
    return ps.score_rows(rows, rules or RULES, seed=1, **kw)


# --------------------------------------------------------------------------- a hand-built fixture with known answers
def twelve_rows():
    rows = [mk_row(i) for i in range(5)]  # 5 right
    rows += [mk_row(i, card=mk_card(SH[1])) for i in (5, 6)]  # 2 wrong shelf
    rows.append(mk_row(7, card=mk_card(kind="non_library_document", shelf="no fit")))  # true library, not shown
    rows.append(mk_row(8, state="unreadable_no_text", no_card=True))  # true library, no card
    nl = mk_truth(kind="non_library_document", acceptable_shelves=[], best_shelf="", title="")
    rows.append(mk_row(9, truth=nl, card=mk_card(kind="non_library_document", shelf="no fit")))  # true non-library, not shown
    rows.append(mk_row(10, truth=nl))  # true non-library shown as a book
    rows.append(mk_row(11, content="c0"))  # the same content as row 0
    return rows


def test_a_twelve_row_fixture_gives_the_exact_count_for_every_metric():
    result = decided(twelve_rows())
    block = result["sources"]["review"]
    assert block["sampled"] == 12 and block["duplicates"] == 1 and block["scored"] == 11
    assert block["verdicts"] == {**{v: 0 for v in ps.VERDICTS}, ps.V_RIGHT: 5, ps.V_WRONG: 2, ps.V_NOT_SHOWN: 1,
                                 ps.V_NO_CARD: 1, ps.V_NL_OK: 1, ps.V_NL_SHOWN: 1, ps.V_DUP: 1}
    assert (block["right_as_shown"]["k"], block["right_as_shown"]["n"]) == (5, 8)
    assert (block["right_over_true_library"]["k"], block["right_over_true_library"]["n"]) == (5, 9)
    assert block["book_or_not"]["true_library"] == 9 and block["book_or_not"]["true_non_library"] == 2
    assert block["book_or_not"]["library_judged_non_library"] == 1 and block["book_or_not"]["non_library_shown_as_library"] == 1
    assert (block["nonlibrary_shown_rate"]["k"], block["nonlibrary_shown_rate"]["n"]) == (1, 2)
    assert block["unreadable"]["share"]["k"] == 1 and block["unreadable"]["true_kinds"] == {"book": 1}
    assert block["states"] == {"assessed": 10, "unreadable_no_text": 1, "duplicate": 1}
    assert not result["provisional"]


@pytest.mark.parametrize("rows", [twelve_rows(), twelve_rows()[:3]])
def test_every_sampled_row_is_in_exactly_one_bucket_of_every_table(rows):
    block = decided(rows)["sources"]["review"]
    assert sum(block["verdicts"].values()) == sum(block["states"].values()) == sum(block["kind_table"].values()) == block["sampled"]


def test_two_rows_with_the_same_content_are_scored_once():
    block = decided([mk_row(1, content="same"), mk_row(2, content="same")])["sources"]["review"]
    assert block["verdicts"][ps.V_RIGHT] == 1 and block["verdicts"][ps.V_DUP] == 1


# --------------------------------------------------------------------------- numbers
def test_a_wilson_interval_matches_a_reference_value_and_a_zero_denominator_is_na():
    lo, hi = ps.wilson(22, 30)
    assert lo == pytest.approx(0.5555, abs=0.001) and hi == pytest.approx(0.8581, abs=0.001)
    assert ps.wilson(0, 0) is None
    assert ps.fmt(ps.rate(0, 0)) == "n/a" and ps.rate(0, 0)["share"] is None
    lo, hi = ps.wilson(30, 30)
    assert hi == pytest.approx(1.0) and lo == pytest.approx(0.8865, abs=0.001)


def test_titles_with_accents_or_a_subtitle_and_authors_in_any_order_compare_equal():
    assert ps.titles_match("The Cafe Years", "The Café Years")
    assert ps.titles_match("The Lighthouse Keeper: A Winter Story", "The Lighthouse Keeper")
    assert not ps.titles_match("Another Book", "The Lighthouse Keeper") and not ps.titles_match("", "x")
    assert ps.authors_match(["Smith, Jane", "Doe, John"], ["John Doe", "Jane Smith"])
    assert not ps.authors_match(["Jane Smith", "Bob Roe"], ["Jane Smith"])
    assert ps.year_right(1999, [1998, 1999]) and not ps.year_right(2001, [1998, 1999]) and not ps.year_right(None, [1999])


def test_a_leading_article_or_the_mark_between_title_and_subtitle_does_not_make_a_title_wrong():
    # found on the control books: the model left a leading "The" off, and wrote a colon the key did not
    assert ps.titles_match("Lighthouse Keeper", "The Lighthouse Keeper")
    assert ps.titles_match("The Lighthouse Keeper", "Lighthouse Keeper")
    assert ps.titles_match("An Orchard Year", "Orchard Year") and ps.titles_match("Winter Story", "A Winter Story")
    assert ps.titles_match("Lighthouse Keeper: A Winter Story", "The Lighthouse Keeper")
    assert ps.titles_match("Ada Quill: On the Tides and the Winter", "Ada Quill on the Tides and the Winter")
    assert ps.titles_match("Ada Quill on the Tides and the Winter", "Ada Quill: On the Tides and the Winter")
    assert not ps.titles_match("The Lighthouse", "The Lighthouse Keeper")  # a shorter title is still another title
    assert not ps.titles_match("Ada Quill: On the Tides", "Ada Quill on the Winter")
    assert not ps.titles_match("Theory of Tides", "Ory of Tides")  # only a whole leading word is an article
    assert ps.titles_match("The", "The") and not ps.titles_match("The", "A") and not ps.titles_match("The", "")


def test_the_scoring_version_was_bumped_for_the_title_rule():
    assert pk.SCORING_VERSION not in ("pilot-score-v1", "pilot-score-v2")


# --------------------------------------------------------------------------- the author rule (Unit 9 step 2)
def test_a_translator_beside_the_author_matches_only_when_the_key_names_the_translator():
    # Joe's rule, 2026-12-11: a card is wrong on the author when it names only the translator or editor
    # of a book that has an author of its own. Beside the author, a translator the key lists is no error.
    key, other = ["Ada Quill"], ["Tom Reeve"]
    assert ps.authors_match(["Ada Quill", "Tom Reeve"], key, other)
    assert ps.authors_match(["Quill, Ada", "T. Reeve"], key, other)
    assert not ps.authors_match(["Ada Quill", "Tom Reeve"], key)  # the key does not list him: wrong, as before
    assert not ps.authors_match(["Ada Quill", "Bob Roe"], key, other)  # a name in neither list


@pytest.mark.parametrize(
    "model,key,expected",
    [
        (["Jane Smith"], ["Jane Smith"], True),
        (["Doe, John", "Jane Smith"], ["Jane Smith", "John Doe"], True),  # any order
        (["J. Smith"], ["Jane Smith"], True),  # an initial is not compared
        (["Jane Smith", "Jane Smith"], ["Jane Smith"], True),
        (["J. S."], ["Jane Smith"], False),  # initials name nobody
        ([], ["Jane Smith"], False),
        (["Jane Smith"], [], False),
        (["Jane Smith", "Bob Roe"], ["Jane Smith"], False),
        (["Bob Roe", "Jane Smith"], ["Jane Smith"], False),
    ],
)
def test_with_no_other_names_every_name_on_the_card_must_be_one_of_the_keys_authors(model, key, expected):
    # the rule as it stood before the author rule; a key without other names scores exactly as it did
    assert ps.authors_match(model, key) is expected


def test_a_translator_alone_or_named_first_does_not_match():
    key, other = ["Ada Quill"], ["Tom Reeve"]
    assert not ps.authors_match(["Tom Reeve"], key, other)
    assert not ps.authors_match(["Tom Reeve", "Ada Quill"], key, other)  # the suggested name is built from the first name
    assert not ps.authors_match([], key, other)


def test_a_card_with_the_translator_beside_the_author_is_right_as_shown_and_one_with_the_translator_alone_is_wrong():
    truth = mk_truth(other_names=["Tom Reeve"])
    both = ["Jane Q. Author", "Tom Reeve"]
    beside = mk_row(1, truth=truth, card=mk_card(authors=both, raw={"title": "The Lighthouse Keeper", "authors": both, "year": ""}))
    alone = mk_row(2, truth=truth, card=mk_card(authors=["Tom Reeve"],
                                                raw={"title": "The Lighthouse Keeper", "authors": ["Tom Reeve"], "year": ""}))
    block = decided([beside, alone])["sources"]["review"]
    assert block["verdicts"][ps.V_RIGHT] == 1 and block["verdicts"][ps.V_WRONG] == 1
    authors = block["fields"]["authors"]
    assert (authors["precision_after"]["k"], authors["precision_after"]["n"]) == (1, 2)
    assert (authors["precision_before"]["k"], authors["precision_before"]["n"]) == (1, 2)


def test_the_scoring_version_was_bumped_for_the_author_rule():
    assert pk.SCORING_VERSION not in ("pilot-score-v1", "pilot-score-v2", "pilot-score-v3")


def test_a_blank_field_counts_against_coverage_not_precision_and_a_wrong_filled_field_fails_the_row():
    blank = mk_row(1, card=mk_card(title="", authors=[]))
    wrong = mk_row(2, card=mk_card(title="A Different Book"))
    right = mk_row(3)
    result = decided([blank, wrong, right])["sources"]["review"]
    assert result["verdicts"][ps.V_RIGHT] == 2 and result["verdicts"][ps.V_WRONG] == 1  # blank is not wrong; wrong title is
    title = result["fields"]["title"]
    assert (title["coverage_after"]["k"], title["coverage_after"]["n"]) == (2, 3)
    assert (title["precision_after"]["k"], title["precision_after"]["n"]) == (1, 2)


def test_grounding_is_credited_with_what_it_caught_and_charged_with_what_it_wrongly_removed():
    caught = mk_row(1, card=mk_card(title="", raw={"title": "Invented Title", "authors": [], "year": ""}))
    removed = mk_row(2, card=mk_card(title="", raw={"title": "The Lighthouse Keeper", "authors": [], "year": ""}))
    title = decided([caught, removed])["sources"]["review"]["fields"]["title"]
    assert title["grounding_caught_wrong"] == 1 and title["grounding_wrongly_removed"] == 1


def test_a_row_whose_truth_has_no_title_is_judged_on_kind_and_shelf_and_counted():
    nameless = mk_row(1, truth=mk_truth(title="", authors=[]), card=mk_card(title="Whatever It Said"))
    block = decided([nameless, mk_row(2)])["sources"]["review"]
    assert block["verdicts"][ps.V_RIGHT] == 2  # the wrong-looking title cannot fail a row the key cannot judge
    assert block["name_fields_not_checked"] == 1
    assert block["fields"]["title"]["judged"] == 1  # a field the key cannot judge is not in the denominators


# --------------------------------------------------------------------------- decisions
def shown_rows(n_right, n_total, *, source="review", start=0):
    rows = [mk_row(start + i, source=source) for i in range(n_right)]
    rows += [mk_row(start + n_right + i, source=source, card=mk_card(SH[1])) for i in range(n_total - n_right)]
    return rows


def test_22_of_30_right_gives_show():
    d = decided(shown_rows(22, 30))["decisions"]["review"]
    assert d["show"] == "show" and all(d["clauses"].values())


def test_21_of_30_right_gives_do_not_show_and_flags_a_further_draw():
    d = decided(shown_rows(21, 30))["decisions"]["review"]
    assert d["show"] == "do not show" and d["further_draw_allowed"]
    assert d["clauses"]["share"] and not d["clauses"]["lower_bound"]


def test_15_of_30_right_gives_do_not_show_with_no_further_draw():
    d = decided(shown_rows(15, 30))["decisions"]["review"]
    assert d["show"] == "do not show" and not d["further_draw_allowed"]


def test_a_further_draw_is_only_for_the_review_pile():
    d = decided(shown_rows(21, 30, source="downloads"))["decisions"]["downloads"]
    assert d["show"] == "do not show" and not d["further_draw_allowed"]


def test_25_of_30_right_but_4_of_10_non_library_rows_shown_gives_do_not_show():
    nl = mk_truth(kind="non_library_document", acceptable_shelves=[], best_shelf="", title="", authors=[])
    rows = shown_rows(25, 30)
    rows += [mk_row(100 + i, truth=nl) for i in range(4)]  # shown as books
    rows += [mk_row(110 + i, truth=nl, card=mk_card(kind="non_library_document", shelf="no fit")) for i in range(6)]
    d = decided(rows)["decisions"]["review"]
    assert d["show"] == "do not show"
    assert d["clauses"]["share"] and d["clauses"]["lower_bound"] and not d["clauses"]["non_library"]


def test_a_shelved_miss_rate_over_the_threshold_gives_do_not_show():
    rows = shown_rows(22, 30)
    shelved_truth = mk_truth(title="", authors=[])
    for i in range(10):
        card = mk_card(kind="non_library_document", shelf="no fit") if i < 3 else mk_card()  # 3 of 10 missed
        rows.append(mk_row(200 + i, source="shelf", shelved=True, truth=shelved_truth, card=card))
    result = decided(rows)
    d = result["decisions"]["review"]
    assert d["show"] == "do not show" and not d["clauses"]["shelved_miss"]
    assert result["shelved_miss_rate"]["k"] == 3 and result["shelved_miss_rate"]["n"] == 10


def test_thresholds_come_from_the_design_freeze_not_from_code_defaults():
    strict = {**RULES, "show_share_min": 0.95, "show_lb_min": 0.9}
    assert decided(shown_rows(22, 30), strict)["decisions"]["review"]["show"] == "do not show"
    lax = {**RULES, "show_share_min": 0.5, "show_lb_min": 0.3}
    assert decided(shown_rows(15, 30), lax)["decisions"]["review"]["show"] == "show"


def test_the_skim_class_needs_30_rows_and_a_high_lower_bound():
    assert decided(shown_rows(29, 29))["decisions"]["review"]["skim"] == "no, too few rows"
    assert decided(shown_rows(30, 30))["decisions"]["review"]["skim"] == "yes"
    assert decided(shown_rows(22, 30))["decisions"]["review"]["skim"] == "no"


def test_a_failed_blind_check_makes_the_decision_inconclusive():
    d = decided(shown_rows(30, 30), key_check_passed=False)["decisions"]["review"]
    assert d["show"].startswith("inconclusive")


def test_with_no_scorable_shelved_row_every_sources_answer_is_inconclusive():
    gone_shelved = shelved(900, state="source_changed", no_card=True)
    for rows in (shown_rows(30, 30), shown_rows(30, 30) + [gone_shelved],
                 shown_rows(22, 30) + shown_rows(22, 30, source="downloads", start=500)):
        result = ps.score_rows(rows, RULES, seed=1)
        assert result["decisions"]
        for d in result["decisions"].values():
            assert d["show"] == "inconclusive: no shelved row could be scored"
            assert not d["further_draw_allowed"] and not d["clauses"]["shelved_miss"]


def test_a_source_with_no_true_non_library_row_reports_that_clause_as_not_tested_and_is_not_blocked():
    d = decided(shown_rows(22, 30))["decisions"]["review"]
    assert d["show"] == "show" and d["not_tested"] == ["non_library"]
    nl = mk_truth(kind="non_library_document", acceptable_shelves=[], best_shelf="", title="", authors=[])
    rows = shown_rows(22, 30) + [mk_row(100 + i, truth=nl, card=mk_card(kind="non_library_document", shelf="no fit")) for i in range(4)]
    d = decided(rows)["decisions"]["review"]
    assert d["show"] == "show" and d["not_tested"] == []


def test_the_summary_says_which_clause_was_not_tested():
    result = decided(shown_rows(22, 30))
    text = ps.render_summary(result, rules=RULES, design_digest="d" * 64, key_digest="k" * 64,
                             blind={"n": 15, "agree": 15, "overridden": 0}, amended=None)
    assert "not tested: non_library" in text


def test_the_skim_answer_is_yes_only_when_the_key_check_passed_and_the_report_is_not_provisional():
    rows = shown_rows(30, 30)
    assert decided(rows)["decisions"]["review"]["skim"] == "yes"
    failed = decided(rows, key_check_passed=False)["decisions"]["review"]
    assert failed["skim"] == failed["show"] and failed["skim"].startswith("inconclusive: the answer key failed")
    prov = decided(rows + [mk_row(300, state="not_assessed", no_card=True)])["decisions"]["review"]
    assert prov["skim"] == prov["show"] == "provisional"


def test_the_scoring_version_was_bumped_for_the_decision_changes():
    assert pk.SCORING_VERSION != "pilot-score-v1"


def test_with_a_row_unassessed_the_report_is_provisional_and_withholds_the_non_library_rates():
    nl = mk_truth(kind="non_library_document", acceptable_shelves=[], best_shelf="", title="")
    rows = shown_rows(22, 30) + [mk_row(300, truth=nl), mk_row(301, state="not_assessed", no_card=True)]
    result = decided(rows)
    block = result["sources"]["review"]
    assert result["provisional"] and result["decisions"]["review"]["show"] == "provisional"
    assert block["nonlibrary_shown_rate"] is None and block["book_or_not"]["non_library_shown_as_library"] is None


def test_the_pre_screen_pending_mark_plays_no_part_in_scoring():
    import inspect

    assert "pending_private" not in inspect.signature(ps.score_rows).parameters
    assert not decided(shown_rows(22, 30))["provisional"]


def test_a_row_with_no_answer_yet_makes_the_report_provisional():
    assert decided([mk_row(1), mk_row(2, state="not_assessed", no_card=True)])["provisional"]


# a source that is gone or changed is left out of every rate, as a duplicate is, and never makes the report provisional
def gone_rows():
    """22 of 30 right in review, plus one key row whose source is missing and one shelved row whose source changed."""
    rows = shown_rows(22, 30)
    rows.append(mk_row(300, state="source_missing", no_card=True))
    rows.append(mk_row(301, source="shelf", shelved=True, state="source_changed", no_card=True,
                       truth=mk_truth(title="", authors=[])))
    return rows


def test_a_missing_or_changed_source_does_not_make_the_report_provisional():
    result = decided(gone_rows())
    assert not result["provisional"] and result["unassessed"] == 0
    assert result["decisions"]["review"]["show"] == "show"  # decided, not "provisional"
    assert result["sources"]["review"]["nonlibrary_shown_rate"] is not None  # the non-library rates are not withheld


def test_a_missing_or_changed_source_is_in_no_denominator_and_is_counted_for_its_source():
    clean = ps.score_rows(shown_rows(22, 30), RULES, seed=1)
    result = ps.score_rows(gone_rows(), RULES, seed=1)
    block, base = result["sources"]["review"], clean["sources"]["review"]
    for name in ("right_as_shown", "right_over_true_library", "unreadable", "section_right", "subcategory_right",
                 "nonlibrary_shown_rate", "book_or_not", "skim"):
        assert block[name] == base[name], name
    assert block["left_out"] == {"source_missing": 1, "source_changed": 0}
    assert result["sources"]["shelf"]["left_out"] == {"source_missing": 0, "source_changed": 1}
    assert result["shelved_miss_rate"]["n"] == 0  # the changed shelved row is not a scorable shelved book
    assert result["sources"]["shelf"]["shelved"]["unassessed"] == 0 and result["sources"]["shelf"]["shelved"]["n"] == 0
    assert block["sampled"] == 31 and block["scored"] == 30  # the table still shows every sampled row


def test_every_sampled_row_is_in_one_bucket_even_when_its_source_is_gone():
    for source in ("review", "shelf"):
        block = decided(gone_rows())["sources"][source]
        assert sum(block["verdicts"].values()) == sum(block["states"].values()) == sum(block["kind_table"].values()) == block["sampled"]


def test_the_copy_that_is_still_there_is_the_one_scored_when_the_other_copy_is_gone():
    rows = [mk_row(1, content="same", state="source_missing", no_card=True), mk_row(2, content="same")]
    block = decided(rows)["sources"]["review"]
    assert block["verdicts"][ps.V_RIGHT] == 1 and block["verdicts"][ps.V_DUP] == 1 and block["left_out"]["source_missing"] == 0


def test_the_summary_reports_the_left_out_count_for_each_source_and_not_provisional():
    result = decided(gone_rows())
    text = ps.render_summary(result, rules=RULES, design_digest="d" * 64, key_digest="k" * 64,
                             blind={"n": 15, "agree": 15, "overridden": 0}, amended=None)
    assert "PROVISIONAL" not in text
    assert "left out (source missing 1, source changed 0)" in text and "left out (source missing 0, source changed 1)" in text


# --------------------------------------------------------------------------- shelved books
def shelved(i, card=None, state="assessed", no_card=False):
    return mk_row(i, source="shelf", shelved=True, truth=mk_truth(title="", authors=[]), card=card, state=state, no_card=no_card)


def test_a_shelved_book_judged_non_library_unreadable_or_no_fit_is_a_miss_and_another_shelf_is_a_disagreement():
    rows = [
        shelved(1, card=mk_card(kind="non_library_document", shelf="no fit")),  # non-library: miss
        shelved(2, state="unreadable_no_text", no_card=True),  # unreadable: miss
        shelved(3, card=mk_card("no fit")),  # "no fit": miss
        shelved(4, card=mk_card(SH[2])),  # another shelf: disagreement
        shelved(5),  # agrees
        shelved(6, state="not_assessed", no_card=True),  # unassessed: not scored as a miss
    ]
    block = ps.score_rows(rows, RULES, seed=1)["sources"]["shelf"]["shelved"]
    assert block["misses"] == 3 and block["scorable"] == 5 and block["unassessed"] == 1
    assert [d["row_id"] for d in block["disagreements"]] == ["R004"]


def test_the_adjudication_sheet_has_20_seeded_rows_in_random_order_and_does_not_say_which_shelf_is_the_models():
    rows = [shelved(i, card=mk_card(SH[1 + i % 5])) for i in range(30)]
    one = ps.score_rows(rows, RULES, seed=7)["sources"]["shelf"]["shelved"]
    two = ps.score_rows(rows, RULES, seed=7)["sources"]["shelf"]["shelved"]
    assert len(one["adjudication_sheet"]) == 20 and one["adjudication_sheet"] == two["adjudication_sheet"]
    assert all(set(item) == {"item", "shelf_a", "shelf_b"} for item in one["adjudication_sheet"])
    assert {v["model_is"] for v in one["adjudication_key"].values()} == {"a", "b"}  # not always the same side


# --------------------------------------------------------------------------- reports
def test_file_derived_strings_in_the_full_report_are_escaped():
    assert ps.md_cell("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert ps.md_cell("a|b") == "a" + chr(92) + "|b"
    assert ps.md_cell("x`y") == "x" + chr(92) + "`y"
    rows = [shelved(1, card=mk_card(SH[2]))]
    result = ps.score_rows(rows, RULES, seed=1)
    text = ps.render_full(result, {"R001": "=cmd|' /C calc'!A0 `tick`.pdf"}, amended=None)
    assert "'=cmd" in text and "=cmd|" not in text.replace("'=cmd", "") and (chr(92) + "|") in text and (chr(92) + "`tick") in text


def test_sentinels_in_every_text_field_never_reach_the_tracked_summary():
    s = SENTINEL
    rows = [mk_row(i, truth=mk_truth(title=f"{s} title", authors=[f"{s} Author"]),
                   card=mk_card(title=f"{s} title", authors=[f"{s} Author"], quote=s, raw={"title": s, "authors": [s], "year": s}))
            for i in range(5)]
    result = decided(rows)
    summary = ps.render_summary(result, rules=RULES, design_digest="d" * 64, key_digest="k" * 64,
                                blind={"n": 15, "agree": 15, "overridden": 0}, amended=None)
    assert s not in summary and "R00" not in summary
    assert "right as shown" in summary


# --------------------------------------------------------------------------- the score command
def test_score_reads_the_sealed_key_and_shows_the_amended_key_beside_it_as_an_upper_bound(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient()) == 0
    rdir = world.root / "tracked"
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(rdir)) == 0
    (folder,) = run_dirs(world)
    first = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert first["amended_upper_bound"] is None
    rid = key_ids(world)[0]
    amended = {"kind": "book", "name_quality": "well_formed", "title": "Changed After", "authors": ["Jane Q. Author"],
               "acceptable_shelves": SH[:1], "best_shelf": SH[0]}
    assert enter(world, rid, amended, reason="judged again after scoring") == 0
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(rdir)) == 0
    second = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    assert second["result"] == first["result"]  # decisions read the sealed key even when amendments exist
    assert second["amended_upper_bound"] is not None
    assert "upper bound" in (rdir / "summary.md").read_text(encoding="utf-8")


def test_score_writes_a_summary_with_no_file_derived_text_and_a_sheet_for_joe(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient()) == 0
    rdir = world.root / "tracked"
    out_before = capsys.readouterr().out
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(rdir)) == 0
    out = capsys.readouterr().out
    summary = (rdir / "summary.md").read_text(encoding="utf-8")
    for blob in (out, summary):
        assert SENTINEL not in blob and "Austen" not in blob and "Quartz" not in blob
    assert "decision=" in out and "right as shown" in summary
    assert "name_fields_not_checked=" in out and "name fields not checked:" in summary
    (folder,) = run_dirs(world)
    with open(folder / "adjudication_sheet.csv", encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh))
    assert header == ["item", "shelf_a", "shelf_b", "joe_choice"]
    assert (folder / "report.md").exists() and out_before is not None


def test_score_is_provisional_with_exit_1_when_a_row_is_unassessed(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient(transport_at={3})) == cli.ExitCode.WARN  # one row got no answer
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked")) == cli.ExitCode.WARN
    assert "provisional=yes" in capsys.readouterr().out
    assert "PROVISIONAL" in (world.root / "tracked" / "summary.md").read_text(encoding="utf-8")


def test_a_key_row_deleted_after_the_seal_is_left_out_and_the_report_is_not_provisional(world, capsys):
    """Repro (EB-366 review): one key row's file deleted after the seal made every source 'provisional' for good."""
    digest = sealed(world)
    manifest = json.loads((world.work / cli.MANIFEST_FILE).read_text(encoding="utf-8"))
    victim = next(r for r in pf.key_rows(manifest))
    Path(victim["path"]).unlink()
    assert go(world, *run_args(world), client=ModelClient()) == cli.ExitCode.WARN  # the run still reports the gap
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked")) == 0
    out = capsys.readouterr().out
    assert "provisional=no" in out and "decision=provisional" not in out
    assert f"score: {victim['source']} left_out source_missing=1 source_changed=0" in out
    assert SENTINEL not in out
    summary = (world.root / "tracked" / "summary.md").read_text(encoding="utf-8")
    assert "PROVISIONAL" not in summary and "left out (source missing 1, source changed 0)" in summary


def test_a_changed_shelved_row_is_counted_and_never_provisional(world, capsys):
    digest = sealed(world)
    manifest = json.loads((world.work / cli.MANIFEST_FILE).read_text(encoding="utf-8"))
    shelved_row = next(r for r in manifest["rows"] if r["role"] == pf.ROLE_SHELVED)
    Path(shelved_row["path"]).write_bytes(b"not the file that was drawn")
    assert go(world, *run_args(world), client=ModelClient()) == cli.ExitCode.WARN
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked")) == 0
    out = capsys.readouterr().out
    assert "provisional=no" in out and f"score: {shelved_row['source']} left_out source_missing=0 source_changed=1" in out


def test_score_refuses_a_run_folder_with_no_run_summary(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient()) == 0
    (folder,) = run_dirs(world)
    (folder / "run_summary.json").unlink()  # that session did not end normally
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked")) == cli.ExitCode.FAIL
    out = capsys.readouterr().out
    assert "did not finish" in out and "started again" in out
    assert not (world.root / "tracked" / "summary.md").exists()


def test_score_states_the_repeat_checks_result_on_the_console_and_in_the_tracked_summary(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient()) == 0
    tracked = world.root / "tracked"

    def score():
        capsys.readouterr()
        assert go(world, "score", "--design-digest", digest, "--report-dir", str(tracked)) == 0
        return capsys.readouterr().out, (tracked / "summary.md").read_text(encoding="utf-8")

    out, summary = score()
    assert "score: repeat-check none on hand" in out and "Repeat check: none on hand" in summary
    assert go(world, "repeat-check", "--design-digest", digest, client=ModelClient()) == 0
    out, summary = score()
    assert "score: repeat-check 0 of 20 rows differing" in out and "Repeat check: 0 of 20 rows differing" in summary
    assert go(world, "repeat-check", "--design-digest", digest, client=ModelClient(mode="vary")) == cli.ExitCode.WARN
    out, summary = score()
    found = re.search(r"score: repeat-check (\d+) of 20 rows differing", out)
    assert found and int(found.group(1)) > 0 and f"Repeat check: {found.group(1)} of 20 rows differing" in summary
    assert go(world, "repeat-check", "--design-digest", digest, client=ModelClient(swap_at=2)) == cli.ExitCode.FAIL
    out, summary = score()
    assert "score: repeat-check could not assess (identity_changed)" in out
    assert "Repeat check: could not assess (identity_changed)" in summary
    for blob in (out, summary):
        assert SENTINEL not in blob


def test_score_refuses_a_wrong_design_digest_and_needs_no_gateway(world, capsys):
    digest = sealed(world)
    assert go(world, *run_args(world), client=ModelClient()) == 0

    class Down:
        def probe_identity(self):
            raise ConnectionError("down")

    assert go(world, "score", "--design-digest", "0" * 64, client=Down()) == cli.ExitCode.FAIL
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked"), client=Down()) == 0


def test_the_same_scorer_runs_on_the_trial_space_for_control_books(world, tmp_path, capsys):
    assert go(world, "draw", "--pilot-size", "10", "--dev-size", "3") == 0
    control = put(tmp_path / "controls" / "Control Book.epub")
    assert go(world, "trial", "--canaries", "0", "--control", str(control)) == 0
    ledger = json.loads((world.work / pk.TRIAL_DIR / pk.TRIAL_INPUTS_FILE).read_text(encoding="utf-8"))
    cid = next(iter(ledger))
    record = tmp_path / "t.json"
    record.write_text(json.dumps({"kind": "book", "name_quality": "well_formed", "title": "The Lighthouse Keeper",
                                  "authors": ["Jane Q. Author"], "acceptable_shelves": SH[:2], "best_shelf": SH[0]}), encoding="utf-8")
    assert go(world, "trial-truth", "--row", cid, "--by", "reader", "--file", str(record)) == 0
    capsys.readouterr()
    assert go(world, "score", "--trial") == 0
    assert "trial sampled=1" in capsys.readouterr().out
    assert (world.work / pk.TRIAL_DIR / "trial_report.md").exists()


def test_the_not_checked_count_sits_beside_every_right_as_shown_figure():
    result = decided([mk_row(1, truth=mk_truth(title="", authors=[])), mk_row(2)])
    summary = ps.render_summary(result, rules=RULES, design_digest="d" * 64, key_digest="k" * 64,
                                blind={"n": 15, "agree": 15, "overridden": 0}, amended=None)
    full = ps.render_full(result, {}, amended=None)
    for text in (summary, full):
        line = next(ln for ln in text.splitlines() if "right as shown:" in ln)
        assert "name fields not checked: 1" in line


def test_score_uses_the_thresholds_frozen_with_the_design(world, capsys):
    from test_book_filer_pilot_key import fill_all_truth, freeze_args, label_blind, prepare, report_dir

    prepare(world)
    assert go(world, *freeze_args(world, "--show-share", "0.0", "--show-lb", "0.0")) == 0
    assert go(world, "key", "packets") in (0, 1)
    fill_all_truth(world)
    label_blind(world)
    assert go(world, "key", "seal", "--report-dir", str(report_dir(world))) == 0
    assert go(world, *run_args(world), client=ModelClient()) == 0
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest_of(world), "--report-dir", str(world.root / "tracked")) == 0
    out = capsys.readouterr().out
    assert "decision=show " in out  # the default bars (70% / 55%) would say "do not show" for these cards


def test_end_to_end_on_the_fake_tree_every_count_reconciles(world, capsys):
    """draw, pre-screen, freeze, key, run, repeat-check, replay and score, in order."""
    digest = sealed(world)
    manifest = json.loads((world.work / cli.MANIFEST_FILE).read_text(encoding="utf-8"))
    assert sum(sum(c.values()) for c in manifest["counts"].values()) == manifest["listing_total"]
    assert go(world, *run_args(world), client=ModelClient()) == 0
    assert go(world, "repeat-check", "--design-digest", digest, client=ModelClient()) == 0
    assert go(world, *run_args(world, "--replay")) == 0
    capsys.readouterr()
    assert go(world, "score", "--design-digest", digest, "--report-dir", str(world.root / "tracked")) == 0
    (folder,) = run_dirs(world)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))["result"]
    run_rows = [r for r in manifest["rows"] if r["role"] in (pf.ROLE_PILOT, pf.ROLE_KEY, pf.ROLE_SHELVED)]
    assert report["sampled"] == len(run_rows) == len(pr.all_states(folder))
    assert sum(b["sampled"] for b in report["sources"].values()) == report["sampled"]
    for block in report["sources"].values():
        assert sum(block["verdicts"].values()) == block["sampled"]
