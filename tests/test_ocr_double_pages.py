"""EB-487: a scan with two book pages on every PDF page is laid out page by page of the book.

All text is invented. The left page carries the number n, the right one n + 1, so the numbers grow by two with
every PDF page. ``book`` prints such a book in one of the ways ``STYLES`` knows."""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_double_pages import book_pages  # noqa: E402
from ocr_page_layout import _split_pages, layout_book, plain_paragraphs, render_book_body  # noqa: E402

TOWNS = ("York Leeds Hull Bath Derby Stoke Lincoln Chester Durham Exeter Oxford Truro Wells Ripon Salford Preston "
         "Lancaster Norwich Leicester Coventry Bristol Cambridge Worcester Gloucester Hereford Winchester").split()
HEAD, SIDE = "THE OLD MILL", "Book I, Chapter II"


def page(n, ends_open=False, goes_on=False):
    """The text of book page n. It can break off in a sentence that the next page goes on with."""
    town = TOWNS[n % len(TOWNS)]
    first = f"river near {town} and washed the sacks. " if goes_on else ""
    last = " In the evening they all walked down to the" if ends_open else ""
    return (f"{first}The miller of {town} kept {n} sheep on the common, and his brother sold their wool at the fair. "
            f"Nobody in {town} could say who had built the bridge, for the oldest books of the parish were lost. "
            f"Some held that the monks had paid for it, and others that a widow of {town} had left her money to the poor, "
            f"who built it with their own hands in a dry summer. The wheel turned day and night, and when the water was "
            f"low the boys of {town} carried the corn to the wind mill on the hill.{last}")


STYLES = {
    "number over head": lambda n, left, right: f"{n}\n{HEAD}\n\n{left}\n\n{SIDE}\n{n + 1}\n\n{right}",
    "head over number": lambda n, left, right: f"{HEAD}\n{n}\n\n{left}\n\n{SIDE}\n{n + 1}\n\n{right}",
    "one line": lambda n, left, right: f"{n} {HEAD}\n\n{left}\n\n{SIDE} {n + 1}\n\n{right}",
    "right number first": lambda n, left, right: f"{n}\n{HEAD}\n\n{left}\n\n{n + 1}\n{SIDE}\n\n{right}",
    "both heads on top": lambda n, left, right: f"{n}\n{HEAD}\n{SIDE}\n{n + 1}\n\n{left}\n\n{right}",
    "numbers only": lambda n, left, right: f"{n}\n\n{left}\n\n{n + 1}\n\n{right}",
    "numbers at the foot": lambda n, left, right: f"{left}\n\n{n}\n\n{right}\n\n{n + 1}",
    "one head with a stop": lambda n, left, right: f"{n}\n{HEAD}.\n\n{left}\n\n{HEAD}.\n{n + 1}\n\n{right}",
    "wrapped, numbers at the foot": lambda n, left, right: f"{wrap(left)}\n\n{n}\n\n{wrap(right)}\n\n{n + 1}",
    "wrapped lines": lambda n, left, right: (f"{n}\n{HEAD}\n\n{wrap(left)}\n\n{SIDE}\n{n + 1}\n\n{wrap(right)}"),
}


def wrap(text, width=58):
    lines = [""]
    for word in text.split():
        lines[-1:] = [f"{lines[-1]} {word}".strip()] if len(lines[-1]) + len(word) < width else [lines[-1], word]
    return "\n".join(lines)


TITLE_PAGE = "THE OLD MILL\n\nA STORY OF THE FLOOD\n\nYork"


def book(count=8, style="number over head", first=8, changed=None):
    """The title page, then ``count`` scans: PDF page p holds the book pages first + 2p and first + 2p + 1.
    ``changed``: {p: text}."""
    scans = {p: STYLES[style](first + 2 * p, page(first + 2 * p, ends_open=True), page(first + 2 * p + 1, goes_on=True))
             for p in range(2, count + 2)}
    return {1: TITLE_PAGE, **scans, **(changed or {})}


def layout(scans):
    return layout_book("\n\n".join(f"<<PAGE:{p}>>\n{text}" for p, text in sorted(scans.items())))


def right_pages(scans):
    """{PDF page: the first line of its right page}, for the scans that are taken apart."""
    text = "\n\n".join(f"<<PAGE:{p}>>\n{text}" for p, text in sorted(scans.items()))
    pages, _ = book_pages(_split_pages(text)) or ([], [])
    return {p.number // 2: next((line for line in p.lines if line.strip()), "") for p in pages if p.number % 2}


def lines_of(result):
    """The text of every block, without the marks for page turns and notes."""
    return [re.sub("\ue000[^\ue001]*\ue001", "", block.text) for block in result.blocks]


def titles(result):
    return [(block.page, block.text) for block in result.blocks if block.kind == "heading"]


def anchors(html):
    return [int(n) for n in re.findall(r'<a id="page_(\d+)"></a>', html)]


# ── Numbers and running heads of both pages ───────────────────────────────


@pytest.mark.parametrize("style", STYLES)
def test_the_numbers_and_heads_of_both_pages_leave_the_text(style):
    result = layout(book(style=style))
    text = "\n".join(lines_of(result))
    assert not titles(result)
    assert text.count(HEAD) == 1 and "Chapter II" not in text       # the title page has it
    assert not [line for line in lines_of(result) if re.fullmatch(r"[\d\s]*", line)]
    assert all(text.count(f"kept {n} sheep") == 1 for n in range(12, 28))
    assert result.report["double_pages"] == 8 and result.report["unaccounted_lines"] == 0
    assert result.report.get("dropped_number", 0) + result.report.get("dropped_header", 0) == (
        {"numbers only": 16, "numbers at the foot": 16, "wrapped, numbers at the foot": 16, "one line": 16}.get(style, 32))


@pytest.mark.parametrize("style", [s for s in STYLES if s != "both heads on top"])
def test_a_sentence_that_runs_from_the_left_page_to_the_right_one_is_whole(style):
    text = "\n".join(lines_of(layout(book(style=style))))
    assert all(f"walked down to the river near {TOWNS[n % len(TOWNS)]} and" in text for n in range(13, 28, 2))


def test_a_sentence_that_runs_from_the_right_page_to_the_next_scan_is_whole():
    scans = {p: STYLES["number over head"](8 + 2 * p, page(8 + 2 * p, goes_on=p > 2), page(9 + 2 * p, ends_open=True))
             for p in range(2, 10)}
    text = "\n".join(lines_of(layout({1: TITLE_PAGE, **scans})))
    assert all(f"walked down to the river near {TOWNS[n % len(TOWNS)]} and" in text for n in range(14, 27, 2))


def test_a_head_without_its_number_goes_when_it_heads_right_pages_nearby():
    left, right = page(18, ends_open=True), page(19, goes_on=True)
    result = layout(book(changed={5: f"{HEAD}\n\n{left}\n\n{SIDE}\n\n{right}"}))
    text = "\n".join(lines_of(result))
    assert "Chapter II" not in text and text.count(HEAD) == 1 and result.report["double_pages"] == 8
    assert f"walked down to the river near {TOWNS[19]} and" in text


@pytest.mark.parametrize("number", ["18\n", ""])
def test_a_head_that_both_pages_have_goes_without_its_number_too(number):
    left, right = page(18, ends_open=True), page(19, goes_on=True)
    result = layout(book(style="one head with a stop", changed={5: f"{number}{HEAD}.\n\n{left}\n\n{HEAD}.\n\n{right}"}))
    text = "\n".join(lines_of(result))
    assert text.count(HEAD) == 1 and result.report["double_pages"] == 8
    assert f"walked down to the river near {TOWNS[19]} and" in text


def test_a_head_that_stands_on_both_pages_of_one_scan_only():
    left, right = page(18, ends_open=True), page(19, goes_on=True)
    result = layout(book(changed={5: f"18\nOf Sheep.\n\n{left}\n\nOf Sheep.\n\n{right}"}))
    text = "\n".join(lines_of(result))
    assert text.count("Of Sheep") == 1                              # the first of two may be a title, as in any book
    assert f"walked down to the river near {TOWNS[19]} and" in text
    assert right_pages(book(changed={5: f"18\nOf Sheep\n\n{page(18)}\n\nOf Sheep\n\n{page(19)}"}))[5] == "Of Sheep"


def test_a_head_on_top_only_is_that_of_the_left_page():
    text = f"18\n{HEAD}.\n\n{page(18)}\n\n{page(19)}"
    assert 5 not in right_pages(book(style="one head with a stop", changed={5: text}))


def test_the_head_of_a_column_is_no_head_of_the_right_page():
    """A page with two versions of the text side by side: the second begins in mid-sentence, under its name."""
    versions = f"{page(18, ends_open=True)}\n\nLatin\n\n{page(18, goes_on=True)}"
    numbered = {p: STYLES["number over head"](8 + 2 * p, versions, page(9 + 2 * p)) for p in (3, 4, 6, 7)}
    result = right_pages(book(changed={**numbered, 5: f"18\n{HEAD}\n\n{versions}"}))
    assert 5 not in result and result[4] == result[6] == SIDE


def test_the_words_of_the_head_in_the_middle_of_a_paragraph_are_text():
    text = f"18\nOf Sheep\n\n{wrap(page(18, ends_open=True))}\nof sheep\n{wrap(page(19))}"
    assert 5 not in right_pages(book(changed={5: text}))


def broken_by(line, *scans):
    """The right page of these scans shows no number, only a line that breaks the sentence of the left page in two."""
    return book(changed={p: f"{8 + 2 * p}\n{HEAD}\n\n{page(8 + 2 * p, ends_open=True)}\n\n{line}\n\n{page(9 + 2 * p, goes_on=True)}"
                         for p in scans})


def test_a_line_that_breaks_a_sentence_on_two_scans_is_the_head_of_the_right_page():
    result = layout(broken_by("Of Sheep.", 4, 6))
    text = "\n".join(lines_of(result))
    assert result.report["double_pages"] == 8 and text.count("Of Sheep") <= 1
    assert all(f"walked down to the river near {TOWNS[n]} and" in text for n in (17, 21))


def test_a_line_between_two_sentences_on_two_scans_is_a_title():
    text = {p: f"{8 + 2 * p}\n{HEAD}\n\n{page(8 + 2 * p)}\n\nOf Sheep\n\n{page(9 + 2 * p)}" for p in (4, 6)}
    assert "\n".join(lines_of(layout(book(changed=text)))).count("Of Sheep") == 2


def test_the_same_words_in_the_lines_of_two_pages_are_no_head():
    text = {p: f"{8 + 2 * p}\n{HEAD}\n\n{wrap(page(8 + 2 * p))}\nThe wheel turned day\nand night.\n{wrap(page(9 + 2 * p))}" for p in (4, 6)}
    assert set(right_pages(book(changed=text))) == {2, 3, 5, 7, 8, 9}


def test_a_line_that_breaks_one_sentence_may_be_a_verse():
    result = layout(broken_by("All Things Are Water", 5))
    assert "All Things Are Water" in "\n".join(lines_of(result)) and result.report["double_pages"] == 7


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("mark, note", [("[^1]", "[^1]: "), ("¹", "¹ ")])
@pytest.mark.parametrize("head, foot", [(f"18\n{HEAD}", ""), (f"18\n{HEAD}", "\n\n19"), (f"18\n{HEAD}\n{SIDE}\n19", "")])
def test_the_notes_of_the_left_page_end_where_the_right_page_begins(head, foot, mark, note, wrapped):
    """Else the text of the right page, down to its own notes, would be the last words of a note."""
    notes = f"{note}The clerk of Derby wrote this down in the winter of the flood, and his book is lost. See the parish roll of 1740."
    left, right = page(18, ends_open=True).replace("at the fair.", f"at the fair.{mark}"), page(19, goes_on=True) + mark
    left, notes, right = (wrap(part) if wrapped else part for part in (left, notes, right))
    result = layout(book(changed={5: f"{head}\n\n{left}\n\n{notes}\n\n{right}\n\n{note}See the roll of 1750.{foot}"}))
    text = "\n".join(lines_of(result))
    assert f"walked down to the river near {TOWNS[19]} and" in text and "Chapter II" not in text and result.report["double_pages"] == 8
    assert [n.text.split()[-1] for n in result.notes.values()] == ["1740.", "1750."] and result.report["notes_linked"] == 2


def test_notes_with_plain_numbers_belong_to_the_notes_above_them():
    notes = "[^1]: The parish roll of 1740.\n\n2. The clerk of Derby, in his book of the flood.\n\n3. The same book, at the end."
    left, right = page(18, ends_open=True).replace("at the fair.", "at the fair.[^1]"), page(19, goes_on=True)
    result = layout(book(changed={5: f"18\n{HEAD}\n\n{left}\n\n{notes}\n\n{right}"}))
    assert f"walked down to the river near {TOWNS[19]} and" in "\n".join(lines_of(result))


def test_the_title_on_the_first_scan_is_not_the_head_that_repeats_it():
    first = f"The Parish Journal\n\nYork\n\nNo. 4, April 1904\n\n{HEAD}\n\nBy a miller of York\n\n{page(11)}"
    result = layout({**book(style="one head with a stop"), 1: first})
    assert lines_of(result)[:5] == ["The Parish Journal", "York", "No. 4, April 1904", HEAD, "By a miller of York"]
    assert 1 not in right_pages({**book(style="one head with a stop"), 1: first})


@pytest.mark.parametrize("style, scan", [
    ("numbers only", f"18\n\n{page(18)}\n\nNobody asked them why.\n19\n\n{page(19)}"),
    ("numbers only", f"18\n\n{wrap(page(18))}\nNobody asked them why or\n19\n\n{wrap(page(19, goes_on=True))}"),
    ("one line", f"18 {HEAD}\n\n{page(18)}\n\nNobody Asked, Clerk\n\n{SIDE} 19\n\n{page(19)}"),
    ("numbers only", f"18\n\n{page(18)}\n\n## The Flood\n\n{page(19)}\n\nNobody Asked, Clerk\n19")])
def test_the_last_words_of_a_page_are_no_head(style, scan):
    result = layout(book(style=style, changed={5: scan}))
    text = "\n".join(lines_of(result))
    assert text.count("Nobody") - text.count("Nobody in") == 1 and "Chapter II" not in text and result.report["double_pages"] == 8


def test_a_head_seen_once_over_its_number():
    left, right = page(18, ends_open=True), page(19, goes_on=True)
    result = layout(book(changed={5: f"18\n{HEAD}\n\n{left}\n\nThe Preface\n19\n\n{right}"}))
    text = "\n".join(lines_of(result))
    assert "The Preface" not in text and f"walked down to the river near {TOWNS[19]} and" in text


def test_a_head_seen_once_with_its_number_goes_without_it_too():
    """The pages between show nothing, and each has its text in one long paragraph above the head."""
    left, right = page(12, ends_open=True), page(13, goes_on=True)
    bare = {p: f"{page(8 + 2 * p, ends_open=True)}\n\nThe Preface\n\n{page(9 + 2 * p, goes_on=True)}" for p in (3, 4, 5)}
    result = layout(book(changed={2: f"12\n{HEAD}\n\n{left}\n\nThe Preface\n13\n\n{right}", **bare}))
    assert "Preface" not in "\n".join(lines_of(result)) and result.report["double_pages"] == 8


def test_a_head_without_its_number_is_known_a_few_scans_away():
    """The right pages begin with a sentence of their own, so that nothing but the head shows them."""
    bare = {p: f"{8 + 2 * p}\n{HEAD}\n\n{page(8 + 2 * p)}\n\n{SIDE}\n\n{page(9 + 2 * p)}" for p in (*range(5, 10), 30)}
    cuts = right_pages(book(count=30, style="numbers only", changed={
        **{p: STYLES["number over head"](8 + 2 * p, page(8 + 2 * p), page(9 + 2 * p)) for p in (2, 3, 4)}, **bare}))
    assert [p for p, line in cuts.items() if line == SIDE] == list(range(2, 10))


def test_the_words_of_a_head_stay_where_they_are_a_title_far_from_its_pages():
    """The notes at the back stand under the names of the chapters they belong to."""
    notes = f"The notes were written by the clerk of the parish.\n\n## {SIDE}\n\nHe wrote them in the winter of the flood."
    plain = {p: f"{page(8 + 2 * p)}\n\n{page(9 + 2 * p)}" for p in range(10, 24)}
    result = layout(book(changed={**plain, 24: notes}))
    assert (24, SIDE) in titles(result)


def test_a_subheading_does_not_take_a_scan_apart():
    text = f"18\n{HEAD}\n\n{page(18)}\n\n## Of Sheep\n\n{page(19)}"
    assert 5 not in right_pages(book(changed={1: CONTENTS, 5: text}))


def test_a_page_that_shows_neither_number_nor_head_stays_in_one_piece():
    result = layout(book(changed={5: f"{page(18, ends_open=True)}\n\n{page(19, goes_on=True)}"}))
    text = "\n".join(lines_of(result))
    assert result.report["double_pages"] == 7 and text.count("kept 18 sheep") == text.count("kept 19 sheep") == 1
    assert f"walked down to the river near {TOWNS[19]} and" in text


# ── Where a chapter begins ────────────────────────────────────────────────


@pytest.mark.parametrize("title", ["## Chapter III\n\n## THE FLOOD", "Chapter III\n\nTHE FLOOD", "## The Flood"])
def test_a_chapter_on_the_right_page_with_its_number_at_the_foot(title):
    result = layout(book(changed={5: f"18\n{HEAD}\n\n{page(18)}\n\n{title}\n\n{page(19)}\n\n19"}))
    assert [p for p, _ in titles(result)] == [5] and "flood" in titles(result)[0][1].lower()
    assert "19" not in lines_of(result)


@pytest.mark.parametrize("more", [1, 4])
@pytest.mark.parametrize("title", ["## Chapter III\n\n## The Flood", "Chapter III\n\nTHE FLOOD", "THE BOOKS OF THE PARISH OF YORK"])
def test_the_right_page_begins_with_the_title_nearest_the_middle(title, more):
    left = f"{page(17)}\n\n## Chapter II\n\n{page(18)}\n\n{page(17)}"
    right = "\n\n".join(page(19 + n) for n in range(more + 1))
    cuts = right_pages(book(changed={5: f"18\n{HEAD}\n\n{left}\n\n{title}\n\n{right}\n\n19"}))
    assert cuts[5] == title.splitlines()[0]


def test_the_number_of_the_right_page_counts_for_more_than_a_title_below_it():
    scan = f"18\n\n{page(18)}\n\n19\n\n{page(19)}\n\n## The Flood\n\n{page(20)}"
    assert right_pages(book(style="numbers only", changed={5: scan}))[5] == "19"


def test_the_last_line_over_the_number_at_the_foot_is_no_head():
    scan = f"18\n\n{page(18)}\n\n## The Flood\n\n{page(19)}\n\nNobody Asked, Clerk\n19"
    assert right_pages(book(style="numbers only", changed={5: scan}))[5] == "## The Flood"


def test_a_number_at_the_foot_goes_where_no_title_shows_the_turn():
    scans = book(changed={5: f"18\n{HEAD}\n\n{page(18)}\n\n{page(19)}\n\n19"})
    result = layout(scans)
    assert "19" not in lines_of(result) and not titles(result) and right_pages(scans)[5] == "19"


CONTENTS = ("## CONTENTS\n\nThe Old Mill ........ 15\nThe Long Road ........ 20\nThe Flood ........ 25\nIndex ........ 27")


def with_contents(first_page):
    chapters = {n: f"## {t}\n\n{page(n)}" for n, t in ((15, "The Old Mill"), (20, "The Long Road"), (25, "The Flood"))}
    scans = {1: first_page}
    for p in range(2, 9):
        n = 10 + 2 * p
        left = chapters[n] + f"\n\n{n}" if n in chapters else f"{n}\n{HEAD}\n\n{page(n)}"
        right = chapters[n + 1] + f"\n\n{n + 1}" if n + 1 in chapters else f"{SIDE}\n{n + 1}\n\n{page(n + 1)}"
        scans[p] = f"{left}\n\n{right}"
    return scans


@pytest.mark.parametrize("first_page", [
    CONTENTS, f"Printed in York by the parish press.\n\nAll rights are reserved by the miller and his heirs.\n\n{CONTENTS}",
    f"{CONTENTS}\n\n## FOREWORD\n\n{page(1)}\n\n{page(2)}"])
def test_the_printed_contents_leads_to_the_chapters(first_page):
    result = layout(with_contents(first_page))
    assert result.report["contents_entries"] == 4 and result.report["contents_missing"] == ["Index"]
    where = {b.anchor: (b.page, b.text) for b in result.blocks if b.kind == "heading"}
    leads = [where.get(b.anchor, b.anchor) for b in result.blocks if b.kind == "contents"]
    assert leads == [(2, "The Old Mill"), (5, "The Long Road"), (7, "The Flood"), "page_8"]
    text = "\n".join(lines_of(result))
    assert ("Printed in York" in text) == ("Printed in York" in first_page)
    assert any(t == "FOREWORD" or t == "Foreword" for _, t in titles(result)) == ("FOREWORD" in first_page)


def test_notes_that_end_in_page_numbers_are_no_contents():
    """Far from the printed contents a marked heading below such lines begins a chapter of the notes."""
    rows = "\n".join(f"{n}. See the roll of {TOWNS[n]}, p. {n + 40}" for n in range(1, 9))
    notes = f"32\n{HEAD}\n\n{rows}\n\n## The Flood\n\n{page(5)}\n\n{page(6)}"
    scans = book(count=14, changed={**with_contents(CONTENTS), 12: notes})
    assert 12 not in right_pages(scans)


def test_a_contents_that_is_the_head_of_its_second_page_ends_with_the_right_page():
    """PDF page 2: the second page of the contents, with its head, and a notice on the right."""
    rows = "\n".join(f"{name}, . . . . {n}" for name, n in (("The Bridge", 14), ("The Flood", 17), ("The Fair", 20)))
    notice = f"## NOTICE\n\n{page(5)}"
    result = layout(book(changed={2: f"xii\nContents.\n\n{rows}\n\n{notice}"}))
    assert (2, "Notice") in [(p, text.capitalize()) for p, text in titles(result)]
    assert [b.page for b in result.blocks if b.kind == "contents"] == [2, 2, 2]


# ── The numbers of the PDF pages come back ────────────────────────────────


def test_blocks_anchors_and_reports_go_by_pdf_pages():
    scans = book(changed={4: f"16\n{HEAD}\n\n{page(16)}\n\n{SIDE}\n17\n\n{page(17)}\n\nFIG. 1.—The wheel of the mill.",
                          6: f"20\n{HEAD}\n\n{page(20)}\n\n{SIDE}\n21\n\n{page(21)} It was sold to a man from the\n\n"
                             "The Parish of York bought the wheel.",
                          7: f"22\n{HEAD}\n\n## The Sale of the Mill\n\n{page(22)}\n\n{SIDE}\n23\n\n{page(23)}", 10: ""})
    result = layout(scans)
    assert result.pages == list(range(1, 11)) and result.report["pages"] == 10
    assert anchors(render_book_body(result)) == list(range(1, 11))
    assert [record["page_number"] for record in plain_paragraphs(result) if record.get("is_page_marker")] == list(range(1, 10))
    assert {b.page for b in result.blocks} <= set(range(1, 10)) and titles(result) == [(7, "The Sale of the Mill")]
    assert result.report["picture_pages"] == [4] and result.report["broken_off_pages"] == [6]
    assert {p for p, _, line in result.dropped if line == "17"} == {4}


def test_a_picture_stands_with_its_page():
    result = layout(book())
    html = render_book_body(result, {5: [{"path": "images/wheel.png", "caption": ""}]})
    assert html.index("kept 16 sheep") < html.index("wheel.png") < html.index("kept 20 sheep")


def test_notes_of_both_pages_find_their_marks():
    """Each page counts its notes from 1."""
    def scan(p):
        n = 10 + 2 * p
        return (f"{n}\n{HEAD}\n\n{page(n)}[^1]\n\n[^1]: See the parish book, leaf {n}.\n\n"
                f"{SIDE}\n{n + 1}\n\n{page(n + 1)}[^1]\n\n[^1]: See the parish book, leaf {n + 1}.")
    result = layout({p: scan(p) for p in range(1, 9)})
    assert result.report["notes"] == result.report["notes_linked"] == 16
    assert sorted({note.page for note in result.notes.values()}) == list(range(1, 9))
    html = render_book_body(result)
    assert re.search(r"kept 13 sheep.*?</sup>", html).group(0).endswith("</a></sup>")


# ── Which books are printed so ────────────────────────────────────────────


def test_numbers_in_roman_figures_and_a_plate_between_the_pages():
    """The front matter has a count of its own, and a plate without a number moves the count by one leaf."""
    roman = ["xiv", "xv", "xvi", "xvii", "xviii", "xix", "xx", "xxi", "xxii", "xxiii"]
    scans = {p + 3: f"{roman[2 * p]}\nTHE OLD MILL\n\n{page(100 + 2 * p)}\n\nPreface\n{roman[2 * p + 1]}\n\n{page(101 + 2 * p)}"
             for p in range(5)}
    scans.update({1: TITLE_PAGE, 2: f"## Preface\n\n{page(90)}\n\n{page(91)}\n\nxiii"})
    body = [text for p, text in sorted(book(16, first=0).items()) if p > 1]
    scans.update({p + 8: text for p, text in enumerate(body[:8])})
    scans[16] = "THE WHEEL OF THE MILL"
    scans.update({p + 9: text for p, text in enumerate(body) if p >= 8})
    result = layout(scans)
    text = lines_of(result)
    assert not [line for line in text if re.fullmatch(r"[\dxvi]+", line)] and titles(result) == [(2, "Preface")]
    assert "Preface" not in "\n".join(text).replace("Preface", "", 1) and "\n".join(text).count(HEAD) == 1
    assert "THE WHEEL OF THE MILL" in "\n".join(text) and result.report["double_pages"] == 22


def test_the_last_scan_goes_by_the_numbers_before_it():
    cuts = right_pages(book(style="numbers only", changed={9: f"{page(26)}\n\n27\n\n{page(27)}", 2: f"{page(12)}\n\n13\n\n{page(13)}"}))
    assert cuts[9] == "27" and cuts[2] == "13"


@pytest.mark.parametrize("last", ["[^1]: Ibid., p. 19", f"{page(19)} He sold two sheep and paid for them 19"])
def test_a_number_that_ends_a_note_or_a_paragraph_is_not_that_of_the_page(last):
    scan = f"18\n{HEAD}\n\n{page(18)}[^1]\n\n{last}"
    assert 5 not in right_pages(book(changed={5: scan}))


def test_a_number_that_ends_a_line_of_text_is_not_that_of_the_page():
    scan = f"18\n{HEAD}\n\n{wrap(page(18))}\nHe sold two sheep and paid 19\nshillings for them.\n\n{SIDE}\n19\n\n{wrap(page(19))}"
    assert right_pages(book(changed={5: scan}))[5] == SIDE


@pytest.mark.parametrize("count, apart", [(5, 5), (4, 0)])
def test_five_pages_show_that_a_book_is_printed_so(count, apart):
    assert layout(book(count)).report["double_pages"] == apart


def ordinary(count=12):
    return {p: f"{p + 10}\n{HEAD if p % 2 else SIDE}\n\n{page(p + 10, ends_open=True, goes_on=p > 1)}"
            for p in range(1, count + 1)}


def verses(count=30):
    """A psalter: every page has a run of verse numbers, each on a line of its own."""
    return {p: f"{p + 10}\nTHE PSALTER\n\n" + "\n\n".join(
        f"{v}\n\n{page(100 * p + v)}" for v in range(2 * p + 1, 2 * p + 5)) for p in range(1, count + 1)}


def endnotes(count=30, on_page=9, note="{n}. Barker, Records of {town}, p. {n}."):
    """Pages of notes without page numbers: some of the notes have the numbers that two pages here would have."""
    return {p: "\n".join(note.format(n=n, town=TOWNS[n % len(TOWNS)]) for n in range(on_page * p, on_page * (p + 1)))
            for p in range(1, count + 1)}


def two_a_page(count=12):
    """Two numbered letters on every page of a book that does not show its page numbers."""
    return {p: f"{2 * p}. To the widow of {TOWNS[p]}\n\n{page(p)}\n\n{2 * p + 1}. To the clerk of {TOWNS[p + 1]}\n\n{page(40 + p)}"
            for p in range(1, count + 1)}


def hymns(count=30):
    """Two hymns on some of the pages; the pages show their own numbers, and those are the more."""
    pages = {p: f"{p + 40}\n\n{page(p)}" for p in range(1, count + 1)}
    return {**pages, **{p: f"{2 * p}\n\n{page(p)}\n\n{2 * p + 1}\n\n{page(60 + p)}" for p in range(3, 9)},
            **{p: f"{p + 7 * (p % 5)}\n\n{page(p)}" for p in range(12, count + 1)}}


def ledger(count=30):
    """Two numbered lines in the middle of every page; the book does not show its page numbers."""
    return {p: f"{page(p)}\n\n{page(p + 1)}\n\n{page(p + 2)}\n\n{2 * p}\n\n{2 * p + 1}\n\n{page(p + 3)}\n\n{page(p + 4)}"
            for p in range(1, count + 1)}


def letters(count=20):
    """Two numbered letters on a page. On six of the pages the numbers go on as those of two pages would."""
    first = {p: 2 * p if p <= 6 else 3 * p + p * p for p in range(1, count + 1)}
    return {p: f"{n}\n\n{page(p)}\n\n{n + 1}\n\n{page(p + 50)}" for p, n in first.items()}


@pytest.mark.parametrize("scans", [
    ordinary(), verses(), hymns(), ledger(), letters(), endnotes(), endnotes(on_page=3), endnotes(note="{n}\nBarker, Records of {town}."), two_a_page(),
    {1: page(1)}, {}])
def test_a_book_with_one_page_to_a_scan_is_not_taken_apart(scans):
    result = layout(scans)
    assert result.report["double_pages"] == 0 and result.pages == sorted(scans)


def test_a_numbered_list_does_not_hide_the_numbers_of_the_pages():
    """On the scan with the pages 18 and 19 stands a list of eight things, 15 to 22."""
    things = "\n".join(f"{n}. A sack of corn from {TOWNS[n]}, sold in the summer." for n in range(15, 23))
    result = layout(book(changed={5: f"18\n{HEAD}\n\n{page(18)}\n\n{things}\n\n{SIDE}\n19\n\n{page(19)}"}))
    text = "\n".join(lines_of(result))
    assert text.count("A sack of corn from") == 8 and text.count(HEAD) == 1 and "Chapter II" not in text


def test_an_ordinary_book_with_a_few_double_pages_is_left_as_it_is():
    """Six maps of two pages among forty ordinary ones: the count is the ordinary one."""
    scans = ordinary(40)
    scans.update({p: STYLES["number over head"](2 * p + 100, page(60 + p), page(160 + p)) for p in (5, 6, 7, 8, 9, 10)})
    assert layout(scans).report["double_pages"] == 0
