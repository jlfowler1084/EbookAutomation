"""EB-420: the judging code of the text-layer bench (tools/text_layer_judge.py).

The matcher, the note counter and the aligner decide the verdicts, so each is pinned here on invented text.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import text_layer_judge as judge  # noqa: E402

PASSAGE = ("It was in the spring of that year that the council met again, and the bishops who had "
           "left the city in anger came back one by one, each with a letter from his own people asking "
           "for peace before the summer heat should close the roads over the mountains to the north")


def body(words: str, before: str = "", after: str = "") -> list[str]:
    return judge.words(f"{before} {words} {after}")


def filler(n: int, seed: str = "lorem") -> str:
    return " ".join(f"{seed}{i % 37}" for i in range(n))


# --------------------------------------------------------------------------- normalisation
def test_words_ignore_case_punctuation_and_curly_quotes():
    assert judge.words("The “Pope’s” RETURN!") == judge.words('the "pope\'s" return')


def test_ligatures_read_as_their_letters():
    assert judge.words("ﬁnal oﬀer ﬂight") == ["final", "offer", "flight"]


def test_a_line_end_hyphen_is_joined_and_an_old_spelling_is_kept():
    assert judge.words("con-\nnexion") == ["connexion"]
    assert judge.words("connection") != judge.words("connexion")


def test_a_hyphen_inside_a_line_separates_words():
    assert judge.words("well-known man—and") == ["well", "known", "man", "and"]


def test_a_composed_and_a_decomposed_accent_are_one_letter():
    assert judge.words("cafe\u0301") == judge.words("caf\u00e9") == ["caf\u00e9"]


def test_a_lost_apostrophe_is_not_a_wrong_word():
    assert judge.words("Pope's") == judge.words("Popes") == ["popes"]


def test_html_is_read_as_a_reader_sees_it():
    html = ("<html><head><title>T</title><style>p{}</style></head><body><p>con-\nnexion and"
            "<sup><a href='#n1'>12</a></sup> the&nbsp;end&amp;more</p><p>next</p></body></html>")
    text = judge.html_text(html)
    assert judge.words(text) == ["con", "nexion", "and", "the", "end", "more", "next"]


# --------------------------------------------------------------------------- the heading matcher
@pytest.mark.parametrize("heading, entry", [
    ("CHAPTER III. The Pope’s Return", "The Pope's Return"),
    ("the pope's return", "THE POPE’S RETURN"),
    ("Chapter III.\nThe Pope's Return", "III. The Pope's Return"),
    ("The Popes Retrun", "The Pope's Return"),
    ("CHAPTER III", "Chapter III. The Pope's Return"),
])
def test_a_heading_matches_its_contents_entry(heading, entry):
    assert judge.heading_matches(heading, entry, 0.85)


@pytest.mark.parametrize("heading, entry", [
    ("It was a dark and stormy night, and the", "The Pope's Return"),
    ("CHAPTER IV", "Chapter III. The Pope's Return"),
    ("PART III", "Chapter III. The Pope's Return"),
    ("", "The Pope's Return"),
])
def test_a_heading_does_not_match_another_entry(heading, entry):
    assert not judge.heading_matches(heading, entry, 0.85)


def test_two_chapters_with_the_same_title_but_other_numbers_do_not_match():
    assert not judge.heading_matches("Chapter 1 Of Councils", "Chapter 2. Of Councils", 0.85)


def test_headings_are_read_over_two_lines():
    html = "<h1>One</h1>\n<h2 class='x'>Chapter 1.<br/>\nTitle</h2><h3>Sub</h3><h4>no</h4>"
    assert judge.headings(html) == [(1, "One"), (2, "Chapter 1. Title"), (3, "Sub")]


def test_structure_counts_entries_found_and_false_headings():
    html = ("<h1>Contents</h1><h1>CHAPTER I.<br/>Of Councils</h1><p>x</p>"
            "<h2>It was a dark and stormy night, and the</h2><h3>Of Bishops</h3><h3>a stray line</h3>")
    got = judge.structure(html, ["Of Councils", "Of Bishops", "Of Letters"], 0.85)
    assert got["entries"] == 3 and got["F_found"] == 2 and got["F"] == pytest.approx(2 / 3)
    assert got["P"] == 2  # "Contents" and the first line; an h3 never counts in P
    assert got["headings"] == {"h1": 2, "h2": 1, "h3": 2}


def test_two_headings_matching_one_entry_count_once():
    got = judge.structure("<h1>Of Councils</h1><h2>Of Councils</h2>", ["Of Councils", "Of Bishops"], 0.85)
    assert got["F_found"] == 1 and got["P"] == 0


def test_one_heading_opens_only_one_of_two_like_entries():
    got = judge.structure("<h1>Notes</h1>", ["Notes", "Notes"], 0.85)
    assert got["F_found"] == 1 and got["F"] == 0.5


def test_without_contents_entries_structure_is_not_assessed():
    got = judge.structure("<h1>Anything</h1>", [], 0.85)
    assert got["F"] is None and got["P"] is None


# --------------------------------------------------------------------------- the notes
def test_a_reference_whose_note_links_back_counts():
    html = ('<p>Text<sup><a id="noteref_1" href="#endnote_1">1</a></sup>.</p>'
            '<p><a id="endnote_1"></a><a href="#noteref_1">1.</a> The note.</p>')
    assert judge.linked_notes(html) == {"N": 1, "references": 1}


def test_a_one_way_link_counts_nothing():
    html = ('<p>Text<sup><a id="noteref_1" href="#endnote_1">1</a></sup>.</p>'
            '<p><a id="endnote_1"></a>1. The note.</p><p><a href="#noteref_1">back</a></p>')
    assert judge.linked_notes(html) == {"N": 0, "references": 1}


def test_the_same_notes_built_two_ways_give_the_same_count():
    text_route = ('<p>a<sup><a id="noteref_7" href="#endnote_7">7</a></sup> b'
                  '<sup><a id="noteref_8" href="#endnote_8">8</a></sup></p>'
                  '<p><a id="endnote_7"></a><a href="#noteref_7">7.</a> One.</p>'
                  '<p><a id="endnote_8"></a><a href="#noteref_8">8.</a> Two.</p>')
    ocr_route = ('<p>a<sup><a id="noteref_fn_1" href="#footnote_fn_1">7</a></sup> b'
                 '<sup><a id="noteref_fn_2" href="#footnote_fn_2">8</a></sup></p>'
                 '<div class="footnotes"><p id="footnote_fn_1"><a href="#noteref_fn_1">7</a>. One.</p>\n'
                 '<p id="footnote_fn_2"><a href="#noteref_fn_2">8</a>. Two.</p></div>')
    assert judge.linked_notes(text_route) == judge.linked_notes(ocr_route) == {"N": 2, "references": 2}


def test_a_second_reference_to_a_note_that_links_back_to_the_first_counts_once():
    html = ('<p>a<sup><a id="noteref_fn_1" href="#footnote_fn_1">1</a></sup>'
            ' b<sup><a id="noteref_fn_1_2" href="#footnote_fn_1">1</a></sup></p>'
            '<p id="footnote_fn_1"><a href="#noteref_fn_1">1</a>. One.</p>')
    assert judge.linked_notes(html) == {"N": 1, "references": 2}


def test_a_link_to_a_missing_target_counts_nothing():
    assert judge.linked_notes('<sup><a id="r1" href="#gone">1</a></sup>') == {"N": 0, "references": 1}


def test_a_back_link_in_the_next_note_does_not_count_for_this_one():
    html = ('<sup><a id="r1" href="#n1">1</a></sup><sup><a id="r2" href="#n2">2</a></sup>'
            '<p id="n1">One, with no way back.</p><p id="n2"><a href="#r2">2</a> Two. <a href="#r1">see 1</a></p>')
    assert judge.linked_notes(html)["N"] == 1


# --------------------------------------------------------------------------- debris
def test_debris_counts_tokens_the_extractor_calls_garbage():
    assert judge.debris("a {'.ir I(J) word !!! fine � ok") == 4
    assert judge.debris("A clean sentence, with (brackets) and a question?") == 0


# --------------------------------------------------------------------------- the aligner
def test_a_route_equal_to_the_transcription_gives_no_wrong_word():
    route = body(PASSAGE, filler(300), filler(300, "ipsum"))
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert (got["errors"], got["matched_share"], got["status"]) == (0, 1.0, "aligned")


def test_one_substituted_word_gives_one():
    route = body(PASSAGE.replace("bishops", "bishop"), filler(300))
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert (got["subs"], got["dels"], got["ins"], got["errors"]) == (1, 0, 0, 1)


def test_one_dropped_word_gives_one():
    route = body(PASSAGE.replace(" anger ", " "), filler(300))
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert (got["dels"], got["errors"]) == (1, 1)


def test_a_running_header_inside_the_passage_gives_its_words_as_insertions():
    route = body(PASSAGE.replace("came back", "came 214 THE COUNCIL OF TRENT back"), filler(300))
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert (got["ins"], got["errors"]) == (5, 5)


def test_three_words_read_as_five_cost_five_not_eight():
    passage = judge.words("alpha bravo charlie delta echo")
    route = judge.words("alpha xa xb xc xd xe echo")
    got = judge.align_passage(passage, route, judge.index_of(route), absent_window=0.0)
    assert (got["subs"], got["ins"], got["dels"], got["errors"]) == (3, 2, 0, 5)


def test_a_running_header_before_the_last_words_is_counted_not_traded_for_deletions():
    words = judge.words(PASSAGE)
    route = words[:-4] + judge.words("214 THE COUNCIL OF TRENT AT ROME") + words[-4:] + judge.words(filler(200))
    got = judge.align_passage(words, route, judge.index_of(route))
    assert (got["ins"], got["dels"], got["errors"]) == (7, 0, 7)


def test_a_stray_match_far_on_is_not_worth_crossing_for():
    words = judge.words(PASSAGE)
    route = words[:-1] + judge.words(filler(50)) + words[-1:] + judge.words(filler(100, "ipsum"))
    got = judge.align_passage(words, route, judge.index_of(route))
    assert (got["dels"], got["ins"], got["errors"]) == (1, 0, 1)


def test_a_word_found_in_too_many_places_does_not_vote():
    index = {"the": list(range(0, 3000, 10)), "rare": [5000]}
    assert judge._candidates(["the", "rare"], index) == [4990]


def test_a_split_word_left_in_a_route_is_wrong():
    passage = PASSAGE.replace("council", "con-\nnexion")
    route = body(PASSAGE.replace("council", "con- nexion"), filler(300))
    got = judge.align_passage(judge.words(passage), route, judge.index_of(route))
    assert got["errors"] == 2


def test_the_window_is_found_among_text_that_shares_common_words():
    decoy = ("the council met and the bishops came back with a letter from the people " * 20)
    route = body(PASSAGE, decoy, decoy)
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert got["errors"] == 0


def test_a_passage_found_only_at_a_quarter_is_possibly_absent_and_not_scored():
    words = judge.words(PASSAGE)
    kept = " ".join(words[: len(words) // 4])
    route = body(kept, filler(400), filler(400, "ipsum"))
    got = judge.align_passage(words, route, judge.index_of(route), absent_window=0.30)
    assert got["status"] == "possibly_absent" and got["errors"] is None
    assert 0.2 <= got["matched_share"] < 0.30


def test_a_possibly_absent_passage_names_three_rarer_words_to_search_for():
    route = body(filler(500))
    got = judge.align_passage(judge.words(PASSAGE), route, judge.index_of(route))
    assert got["status"] == "possibly_absent"
    assert len(got["search_words"]) == 3 and len(set(got["search_words"])) == 3
    assert all(w in judge.words(PASSAGE) for w in got["search_words"])


def test_the_search_words_are_the_longest_the_route_lacks():
    route = judge.words("council bishops letter mountains " * 50)
    passage = judge.words(PASSAGE)
    got = judge.align_passage(passage, route, judge.index_of(route))
    lacking = [w for w in dict.fromkeys(passage) if w not in route]
    assert got["search_words"] == sorted(lacking, key=lambda w: (-len(w), lacking.index(w)))[:3]
    assert "mountains" not in got["search_words"]


def test_an_empty_route_gives_possibly_absent():
    got = judge.align_passage(judge.words(PASSAGE), [], {})
    assert got["status"] == "possibly_absent" and got["matched_share"] == 0.0


# --------------------------------------------------------------------------- E over a book
def aligned(page: int, errors: int, words: int = 80) -> dict:
    return {"page": page, "status": "aligned", "errors": errors, "words": words}


def maybe(page: int, words: int = 80) -> dict:
    return {"page": page, "status": "possibly_absent", "errors": None, "words": words}


def test_e_is_wrong_words_per_thousand_over_the_passages():
    got = judge.book_accuracy({"text": [aligned(12, 8), aligned(30, 0)], "ocr": [aligned(12, 1), aligned(30, 1)]}, {})
    assert got["text"]["E"] == pytest.approx(50.0) and got["ocr"]["E"] == pytest.approx(12.5)
    assert got["excluded"] == []


def test_a_confirmed_absent_passage_counts_every_word_wrong():
    got = judge.book_accuracy({"text": [maybe(12), aligned(30, 0)], "ocr": [aligned(12, 0), aligned(30, 0)]},
                              {"text:12": "absent"})
    assert got["text"]["E"] == pytest.approx(500.0) and got["text"]["absent"] == 1


def test_an_aligner_miss_drops_the_passage_for_both_routes():
    got = judge.book_accuracy({"text": [maybe(12), aligned(30, 4)], "ocr": [aligned(12, 40), aligned(30, 0)]},
                              {"text:12": "aligner_miss"})
    assert got["excluded"] == [12]
    assert got["text"]["E"] == pytest.approx(50.0) and got["ocr"]["E"] == pytest.approx(0.0)


def test_an_unjudged_passage_leaves_e_open():
    got = judge.book_accuracy({"text": [maybe(12), aligned(30, 0)], "ocr": [aligned(12, 0), aligned(30, 0)]}, {})
    assert got["text"]["E"] is None and got["text"]["unjudged"] == [12]
    assert got["ocr"]["E"] == 0.0


@pytest.mark.parametrize("judgments", [{"text:12": "probably"}, {"both:12": "absent"}, {"text:x": "absent"}])
def test_a_judgment_that_is_not_one_of_the_two_answers_is_refused(judgments):
    with pytest.raises(ValueError):
        judge.book_accuracy({"text": [maybe(12)], "ocr": [aligned(12, 0)]}, judgments)
