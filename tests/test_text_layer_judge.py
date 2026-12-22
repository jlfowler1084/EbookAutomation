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
    assert got["P"] == 3  # "Contents", the first line and the stray h3: every heading that opens no entry
    assert got["headings"] == {"h1": 2, "h2": 1, "h3": 2}


def test_two_headings_matching_one_entry_count_once():
    got = judge.structure("<h1>Of Councils</h1><h2>Of Councils</h2>", ["Of Councils", "Of Bishops"], 0.85)
    assert got["F_found"] == 1 and got["P"] == 1  # the second opens nothing: it is false, like a running head


def test_running_heads_made_headings_count_in_p_at_any_level():
    # A hidden text layer can make each page's running head an h3: the chapter's title again and again, clean or
    # garbled. One heading opens the entry; every repeat is a false heading (EB-420 smoke, A1: 388 of them).
    html = ("<h1>Of Councils</h1>" + "<p>x</p><h3>Of Councils.</h3>" * 5 + "<h3>Of C ouncilz.</h3>" * 3
            + "<h1>Of Bishops</h1><p>y</p>")
    got = judge.structure(html, ["Of Councils", "Of Bishops"], 0.85)
    assert got["F_found"] == 2 and got["F"] == 1.0
    assert got["P"] == 8 and got["headings"] == {"h1": 2, "h2": 0, "h3": 8}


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


# =========================================================================== unit 5: margins, verdicts, classes
MARKS = {"E": {"ratio": 0.5, "min_diff": 10}, "F": {"min_diff": 0.25}, "P": {"ratio": 0.5, "min_diff": 10},
         "N": {"ratio": 1.5, "min_diff": 50}, "body_words_ratio": [0.85, 1.15]}


@pytest.mark.parametrize("measure, a, b, expected", [
    ("E", 8, 30, "ocr"),        # a quarter, and 22 lower
    ("E", 7, 14, None),         # exactly half, but only 7 lower
    ("E", 30, 8, "text"),
    ("F", 0.9, 0.2, "ocr"),
    ("F", 0.2, 0.9, "text"),
    ("F", 0.6, 0.4, None),
    ("P", 3, 40, "ocr"),
    ("P", 10, 19, None),        # under half, but 9 fewer
    ("N", 300, 100, "ocr"),
    ("N", 140, 80, "ocr"),      # 1.75 times and 60 more
    ("N", 149, 100, None),      # 49 more
    ("N", 1, 0, None),          # 50 more is needed even over nothing
    ("N", 50, 0, "ocr"),
    ("E", 15, 26, None),        # 11 lower, but more than half
    ("N", 200, 140, None),      # 60 more, but under 1.5 times
    ("P", 12, 23, None),        # 11 fewer, but more than half
])
def test_the_margins(measure, a, b, expected):
    assert judge.compare(measure, a, b, MARKS) == expected


@pytest.mark.parametrize("measure, a, b", [
    ("E", 10, 20),               # exactly half and exactly 10 lower
    ("F", 0.75, 0.5),            # exactly 0.25 higher
    ("F", 0.7, 0.45),            # 0.25 higher in arithmetic, 0.24999999999999994 in floating point
    ("N", 150, 100),             # exactly 1.5 times and exactly 50 more
    ("P", 10, 20),
])
def test_a_value_exactly_at_its_margin_is_clearly_better(measure, a, b):
    assert judge.compare(measure, a, b, MARKS) == "ocr"


@pytest.mark.parametrize("measure, a, b", [("E", 10.01, 20), ("N", 149.99, 100), ("F", 0.7499, 0.5)])
def test_a_value_just_short_of_its_margin_is_not(measure, a, b):
    assert judge.compare(measure, a, b, MARKS) is None


def test_a_missing_value_is_not_assessed():
    assert judge.compare("E", None, 5, MARKS) == "not_assessed"
    assert judge.compare("N", 5, None, MARKS) == "not_assessed"


def route(E=20.0, F=0.5, P=20, N=100, body_words=10000):
    return {"E": E, "F": F, "P": P, "N": N, "body_words": body_words}


@pytest.mark.parametrize("ocr, text, verdict, tags", [
    (route(E=5), route(E=40), "ocr_better", []),
    (route(E=5, P=2), route(E=40, P=30), "ocr_better", ["P"]),
    (route(E=5), route(E=40, N=400), "mixed", ["N"]),
    (route(E=40), route(E=5), "text_better", []),
    (route(E=40, F=0.9), route(E=5, F=0.2), "mixed", ["F"]),
    (route(P=2), route(P=30), "ocr_structure_only", ["P"]),
    (route(F=0.9, N=400), route(F=0.2), "ocr_structure_only", ["F", "N"]),
    (route(N=40), route(N=400), "text_structure_only", ["N"]),
    (route(), route(), "no_clear_difference", []),
    (route(E=None), route(E=5), "could_not_assess", []),
])
def test_each_row_of_the_verdict_table(ocr, text, verdict, tags):
    v = judge.book_verdict(ocr, text, MARKS)
    assert (v["verdict"], v["tags"]) == (verdict, tags)


def test_structure_clearly_better_on_one_and_worse_on_another_is_no_clear_difference_and_flagged():
    v = judge.book_verdict(route(F=0.9, N=40), route(F=0.2, N=400), MARKS)
    assert v["verdict"] == "no_clear_difference" and "structure_conflict" in v["flags"]
    assert v["parts"] == {"E": None, "F": "ocr", "P": None, "N": "text"}


def test_structure_not_assessed_keeps_the_accuracy_verdict_with_its_flag():
    no_structure = {"F": None, "P": None, "N": None}
    v = judge.book_verdict(route(E=5) | no_structure, route(E=40) | no_structure, MARKS)
    assert v["verdict"] == "ocr_better" and v["flags"] == ["structure_not_assessed"]


def test_structure_partly_assessed_is_judged_on_what_was_assessed():
    no_contents = {"F": None, "P": None}
    v = judge.book_verdict(route(N=400) | no_contents, route(N=100) | no_contents, MARKS)
    assert (v["verdict"], v["tags"], v["flags"]) == ("ocr_structure_only", ["N"], [])


def test_a_book_that_could_not_be_assessed_is_never_also_provisional():
    v = judge.book_verdict(route(E=None, body_words=7000), route(), MARKS)
    assert v["verdict"] == "could_not_assess" and v["flags"] == []


@pytest.mark.parametrize("ocr_words, flagged", [(7000, True), (8500, False), (11500, False), (11600, True)])
def test_body_words_far_apart_make_the_verdict_provisional(ocr_words, flagged):
    v = judge.book_verdict(route(E=5, body_words=ocr_words), route(E=40), MARKS)
    assert ("provisional" in v["flags"]) is flagged and v["verdict"] == "ocr_better"


def books(problems=(), controls=(), smoke=()):
    out = [{"role": "problem", "verdict": v, "tags": t} for v, t in problems]
    out += [{"role": "control", "verdict": v, "tags": t} for v, t in controls]
    return out + [{"role": "smoke", "verdict": v, "tags": t} for v, t in smoke]


OB, OS, TB, TS, MX, NC, CNA = ("ocr_better", []), ("ocr_structure_only", ["P"]), ("text_better", []), \
    ("text_structure_only", ["N"]), ("mixed", ["F"]), ("no_clear_difference", []), ("could_not_assess", [])


@pytest.mark.parametrize("problems, controls, expected", [
    ([OB, OB, CNA, CNA, CNA], [OB, OB, OB], "could_not_assess"),        # 2 problem books assessable
    ([OB, OB, OB, OB, OB], [OB, CNA, CNA], "could_not_assess"),         # 1 control assessable
    ([OB, OB, OB, TB, TB], [NC, NC, NC], "keep_routing"),               # 2 text-side books come first
    ([OB, OB, OB, TS, MX], [OB, OB, NC], "keep_routing"),
    ([NC, NC, NC, NC, NC], [NC, NC, NC], "keep_routing"),               # no OCR gain anywhere
    ([OB, OB, OB, NC, NC], [OB, OB, NC], "candidate"),
    ([OB, OB, OB, NC, CNA], [OB, OB, CNA], "candidate"),
    ([OB, OB, OB, OB, NC], [NC, NC, NC], "bad_layers_only"),
    ([OB, OB, OB, OB, NC], [OB, NC, NC], "bad_layers_only"),
    ([OB, OB, OB, OB, NC], [OB, TB, NC], "split"),                      # a control the text route wins
    ([OS, OS, OS, OS, OB], [NC, NC, NC], "fix_structure_first"),
    ([OS, OS, OS, OB, OB], [NC, NC, NC], "split"),                      # 3 of 8 is under half
    ([OS, OS, OS, OS, OB], [OB, OB, OB], "split"),                      # as many ocr_better as structure only
    ([OB, OB, NC, NC, TB], [NC, NC, NC], "split"),
    ([OB, OB, OB, NC, NC], [OB, OB, TB], "split"),                      # one text-side book stops the candidate
    ([OB, OB, NC, NC, NC], [OB, OB, NC], "split"),                      # 2 problem books are not 3
    ([OB, OB, OB, TB, NC], [OB, OB, NC], "split"),                      # 2 controls gain: not bad layers only
])
def test_the_classes_in_their_order(problems, controls, expected):
    rec = judge.recommendation(books(problems, controls))
    assert rec["class"] == expected
    assert rec["remedies"] == [] or expected == "fix_structure_first"


def test_fix_structure_first_names_the_remedy_of_its_tags():
    rec = judge.recommendation(books([OS, OS, OS, ("ocr_structure_only", ["F", "P"]), OB], [NC, NC, NC]))
    assert rec["class"] == "fix_structure_first"
    assert rec["tags"] == {"F": 1, "P": 4} and rec["remedies"] == ["EB-434", "contents_headings_on_text_route"]


def test_a_smoke_book_never_counts():
    rec = judge.recommendation(books([OB, OB, OB, NC, NC], [OB, OB, NC], smoke=[TB, TB]))
    assert rec["class"] == "candidate" and rec["counts"]["text_better"] == 0


def test_the_classes_are_listed_in_their_order():
    assert judge.CLASSES == ("could_not_assess", "keep_routing", "candidate", "bad_layers_only",
                             "fix_structure_first", "split")


def test_interim_with_two_text_wins_already_is_decided_whatever_is_left():
    done = books([TB, TB], [NC])
    out = judge.interim(done, ["problem", "problem", "problem", "control", "control"])
    assert out == {"decided": True, "class": "keep_routing", "possible": ["keep_routing"]}


def test_interim_with_books_left_that_could_turn_it_is_not_decided():
    out = judge.interim(books([OB, OB, OB], [OB]), ["problem", "problem", "control", "control"])
    assert out["decided"] is False and out["class"] is None
    assert {"candidate", "keep_routing", "bad_layers_only"} <= set(out["possible"])
    assert out["possible"] == [c for c in judge.CLASSES if c in out["possible"]]


def test_interim_with_nothing_left_is_the_recommendation():
    done = books([OB, OB, OB, NC, NC], [OB, OB, NC])
    assert judge.interim(done, []) == {"decided": True, "class": "candidate", "possible": ["candidate"]}


def test_interim_takes_a_book_left_to_be_assessable():
    # its failure would be the run's fault, not an answer: only books already failed count against class 1
    out = judge.interim(books([OB, OB], [OB, OB]), ["problem"])
    assert "could_not_assess" not in out["possible"] and out["decided"] is False


def test_interim_with_too_many_books_failed_already_is_decided_could_not_assess():
    out = judge.interim(books([CNA, CNA, CNA, OB], [OB, OB]), ["problem"])
    assert out == {"decided": True, "class": "could_not_assess", "possible": ["could_not_assess"]}
