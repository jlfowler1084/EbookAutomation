"""EB-482: the rules of ``tools/printed_lines.py``, on invented lines.

The book of these tests is set in 10 pt type, 12 pt from line to line, 72 to 400 pt across the page.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import printed_lines as pl  # noqa: E402

LEFT, RIGHT, SIZE, PITCH = 72.0, 400.0, 10.0, 12
FULL = "The mill stood by the river for a hundred years and nobody in the valley"


def line(row, text=FULL, x0=LEFT, x1=RIGHT, size=SIZE, bold=False, italic=False, **kw):
    """A printed line, ``row`` line distances under the top of the page."""
    return {"x0": x0, "x1": x1, "y0": 700.0 - row * PITCH, "size": size, "text": text, "bold": bold, "italic": italic,
            "bold_ends": (bold, bold), **kw}


def prose(n=8, first=20, **kw):
    return [line(first + i, **kw) for i in range(n)]


BOOK = pl.learn([prose() for _ in range(3)])


def goes_on(above, below, *others, book=BOOK):
    page = [above, below, *others, *prose()]
    pl.mark_rows(page, book)
    return pl.goes_on(above, below, page, book)


# ---------------------------------------------------------------- what the book does

def test_the_line_distance_is_the_usual_one_of_lines_of_that_size():
    page = prose(8) + [line(40, size=8.0), line(40.75, size=8.0)] * 5
    assert pl.learn([page]).distance(SIZE) == 12
    assert pl.learn([page]).distance(8.0) == 9


def test_short_lines_do_not_tell_the_line_distance():
    cells = [line(20 + 2 * i, "Mills", x1=100) for i in range(12)]          # a table with more rows than the page has text
    assert pl.learn([prose() + cells]).distance(SIZE) == 12


def test_a_size_without_lines_of_its_own_has_the_distance_of_its_type():
    assert BOOK.distance(20.0) == 24.0
    assert pl.learn([prose(5)]).distance(SIZE) == 12.0              # four distances: too few, but 1.2 x 10 all the same
    assert pl.learn([[line(i * 2) for i in range(5)]]).distance(SIZE) == 12.0


@pytest.mark.parametrize("size", [10.5, 14.0])
def test_the_text_under_a_heading_does_not_tell_the_headings_line_distance(size):
    pages = [[line(0, "The mill and the bridge", size=size), line(2), *prose()] for _ in range(9)]
    assert pl.learn(pages).distance(size) == pytest.approx(1.2 * size)


def test_a_short_line_on_five_pages_is_repeated():
    page = [line(0, "[Back]", x1=110), *prose()]
    assert "[Back]" in pl.learn([page] * 5).repeated
    assert "[Back]" not in pl.learn([page] * 4).repeated
    assert "[Back]" not in pl.learn([page + page]).repeated         # one page, twice
    assert FULL not in pl.learn([page] * 5).repeated                # a full line of text


# ---------------------------------------------------------------- a paragraph goes on

def test_the_short_last_line_belongs_to_its_paragraph():
    assert goes_on(line(0), line(1, "had built it.", x1=130))


def test_a_line_in_italics_goes_on_in_plain_type_and_back():
    assert goes_on(line(0), line(1, "had read it in the Chronicle of the Valley and", italic=True))
    assert goes_on(line(0, italic=True), line(1, "had built it."))


def test_a_sentence_that_fills_its_line_ends_no_paragraph():
    full = line(0, "and so nobody in the whole of the valley could say who had built it.")
    assert goes_on(full, line(1, "The bridge was older."))
    assert not goes_on(full, line(1, "The bridge was older.", italic=True))         # another type: something new begins
    assert not goes_on(full, line(1, "12. The bridge was older."))                  # the next note
    assert not goes_on(full, line(1, "The bridge was older.", size=9.0))


def test_a_line_that_ends_short_ends_its_paragraph():
    short = line(0, "had built it.", x1=130)
    assert not goes_on(short, line(1))
    assert not goes_on(line(0, "The Mill", x1=120), line(1))
    assert goes_on(line(0, x1=RIGHT - 15), line(1)) and not goes_on(line(0, x1=RIGHT - 25), line(1))   # an uneven edge


def test_a_sentence_goes_on_in_small_letters_behind_an_uneven_edge():
    ragged = line(0, "The mill stood by the river for a", x1=260)
    assert goes_on(ragged, line(1, "hundred years."))
    assert not goes_on(ragged, line(1, "Hundreds came."))
    assert not goes_on(line(0, "It stood by the river.", x1=260), line(1, "a hundred years"))
    assert not goes_on(line(0, "the mill", x1=110), line(1, "a hundred years"))     # too short to be text: a cell, a label
    assert not goes_on(ragged, line(1, "hundred years.", x0=LEFT + 60))


def test_the_first_line_may_be_set_in():
    assert goes_on(line(0, x0=LEFT + 20), line(1))
    assert not goes_on(line(0), line(1, x0=LEFT + 20))              # this one begins the next paragraph
    assert goes_on(line(0), line(1, "had built it, or why", x0=LEFT + 20))          # not when its sentence goes on
    assert not goes_on(line(0, x0=LEFT + 60), line(1))


def test_bold_type_begins_and_ends_a_paragraph():
    assert not goes_on(line(0, bold=True), line(1))
    assert not goes_on(line(0), line(1, bold=True))
    assert goes_on(line(0, bold=True), line(1, bold=True))


def test_a_bold_word_across_two_lines_does_not():
    assert goes_on(line(0, bold=True, bold_ends=(True, False)), line(1, "had built it."))
    assert not goes_on(line(0, bold=True, bold_ends=(True, True)), line(1, "had built it."))


def test_a_wider_gap_ends_a_paragraph():
    assert goes_on(line(0), line(1.2, "had built it."))
    assert not goes_on(line(0), line(1.4, "had built it."))
    assert not goes_on(line(1), line(0, "had built it."))           # upwards: the next column, the next text box


def test_a_size_far_from_it_is_another_text():
    assert goes_on(line(0), line(1, "had built it.", size=9.0))
    assert not goes_on(line(0), line(1, "had built it.", size=8.0))


@pytest.mark.parametrize("text", ["\u2022 the bridge", "* The bridge", "\u2020 the bridge", "214", "[17]", "12. the bridge"])
def test_an_item_a_sign_or_a_number_alone_begins_something_new(text):
    ended = line(0, "and so nobody in the whole of the valley could say who had built it.")
    assert not goes_on(ended, line(1, text))


def test_a_line_that_the_book_repeats_is_never_joined():
    book = pl.learn([[line(0, "[Back]", x1=110), *prose()]] * 5)
    assert not goes_on(line(0), line(1, "[Back]", x1=110), book=book)
    assert goes_on(line(0), line(1, "[Back]", x1=110))


def test_code_is_left_to_its_own_rules():
    assert not goes_on(line(0, code_x0=72.0), line(1, "had built it."))
    assert not goes_on(line(0), line(1, "had built it.", code_x0=72.0))


def test_a_paragraph_that_the_fitted_layer_begins_stays_begun():
    assert not goes_on(line(0), line(1, _starts_paragraph=True))


@pytest.mark.parametrize("key", ["_column_text", "_column_side"])
def test_in_a_column_a_capital_begins_the_next_entry(key):
    assert not goes_on(line(0, **{key: 1}), line(1, "Bridge, the old", **{key: 1}))
    assert goes_on(line(0, **{key: 1}), line(1, "bridge, the old", **{key: 1}))


# ---------------------------------------------------------------- one printed row

def test_pieces_a_word_space_apart_are_one_line():
    left = line(0, "The mill stood", x1=140)
    assert goes_on(left, line(0, "by the river", x0=145, x1=200))
    assert not goes_on(left, line(0, "by the river", x0=170, x1=225))               # the next cell of a table
    assert not goes_on(left, line(0, "by the river", x0=145, x1=200, bold=True))
    assert goes_on(left, line(0.2, "by the river", x0=145, x1=200))                 # a scan's pieces stand unevenly


def test_lines_set_closer_than_the_books_are_still_lines():
    assert goes_on(line(0), line(0.6, "had built it."))             # a quotation between lines set twice as wide


def test_a_row_begins_where_its_first_piece_begins():
    first, text = line(0, "Matt. 12:4", x1=122), line(0, x0=130)
    assert goes_on(text, line(1, "The bridge was older."), first)
    assert not goes_on(text, line(1, "The bridge was older."))
    far = line(0, "12", x0=20, x1=30)                                # over a gutter: not of this row
    text = line(0, x0=90)
    page = [far, text, line(1)]
    pl.mark_rows(page, BOOK)
    assert text["_left"] == 90


# ---------------------------------------------------------------- what is no heading

def no_heading(heading, *others):
    page = [*others, heading, *prose()]
    pl.mark_rows(page, BOOK)
    return heading["_no_heading"]


def test_a_number_close_above_the_title_belongs_to_it():
    for number in ("7", "12", "IV"):
        assert not no_heading(line(5, **TITLE), line(4, number, x0=190, x1=200))
    assert no_heading(line(5, **TITLE), line(4, number, x0=190, x1=200), line(4, "Valley", x0=300, x1=340))


def test_the_other_column_says_nothing_about_a_title():
    title = line(5, **TITLE, _column_side="left")
    assert not no_heading(title, line(5, x0=240, _column_side="right"), line(4.2, x0=240, _column_side="right"))
    assert no_heading(title, line(4.2, _column_side="left"))


@pytest.mark.parametrize("row, size, no_text", [
    (10, 4.0, True), (9.3, 4.0, True),          # a speck of the scan, or a note's mark, beside the title or over it
    (10, 9.0, False),                           # the next cell of a table
])
def test_a_small_number_beside_a_title_is_no_text(row, size, no_text):
    title = line(10, "Wheels and Stones", x1=170, bold=True)
    assert no_heading(title, line(row, "1", x0=175, x1=180, size=size)) is not no_text


@pytest.mark.parametrize("flags, no_heading", [
    ((("3.1", True), ("Wheels and Stones", False)), False),             # the title speaks for its number
    ((("3.1", True), ("Wheels and", False), ("Stones", True)), False),  # and its first line for the second
    ((("3.1", True), ("Mills", True)), True),
    ((("3.1", True),), True),
    ((("3.1", False),), False),
])
def test_a_title_with_its_number_is_what_the_title_is(flags, no_heading):
    assert pl.no_heading([line(0, text, _no_heading=flag) for text, flag in flags]) is no_heading


TITLE = {"text": "The Old Bridge", "x0": 150.0, "x1": 230.0, "bold": True}


def test_a_line_that_stands_free_may_be_a_heading():
    assert not no_heading(line(5, **TITLE), line(3))


def test_a_cell_of_a_table_is_none():
    assert no_heading(line(5, **TITLE), line(5, "Valley", x0=300, x1=340))
    assert no_heading(line(5, **TITLE), line(5, "The Mill", x0=72, x1=120))


def test_a_number_before_the_title_belongs_to_it():
    for number in ("7", "3.1", "IV", "B."):
        assert not no_heading(line(5, **TITLE), line(5, number, x0=72, x1=90))
    assert no_heading(line(5, **TITLE), line(5, "217", x0=380, x1=400))             # a page number behind it


def test_a_line_close_under_another_is_none():
    assert no_heading(line(5, **TITLE), line(4))
    assert no_heading(line(5, **TITLE), line(3.8))
    assert not no_heading(line(5, **TITLE), line(3.5))


def test_the_specks_of_a_scan_do_not_count():
    assert not no_heading(line(5, **TITLE), line(5, "!", x0=60, x1=63), line(5.2, "I", x0=300, x1=303),
                          line(4.3, ",\u2022", x0=60, x1=66), line(5, "! 1", x0=50, x1=60))


# ---------------------------------------------------------------- the lines of one paragraph

def test_a_paragraph_has_the_size_of_most_of_its_letters_and_keeps_those_of_its_ends():
    lines, ends = pl.one_paragraph([line(0, "Two words", size=11.0), line(1), line(2, "and so it was.", size=9.0)])
    assert lines[0]["size"] == SIZE and ends == (11.0, 9.0)


def test_lines_of_one_style_are_left_as_they_are():
    group = [line(0, italic=True, styled_text="<em>all of it</em>"), line(1, italic=True)]
    lines, ends = pl.one_paragraph(group)
    assert lines == group and ends == (SIZE, SIZE)


def test_a_mixed_paragraph_is_plain_with_its_italics_marked():
    group = [line(0, "The mill"), line(1, "Chronicle, <strong>p. 3</strong>", italic=True, styled_text="<em>Chronicle,</em> p. 3")]
    lines, _ = pl.one_paragraph(group)
    assert [ln["text"] for ln in lines] == ["The mill", "<em>Chronicle,</em> p. 3"]
    assert not any(ln["italic"] or ln["bold"] for ln in lines)
    assert group[1]["italic"]                                        # the page's own lines stay


@pytest.mark.parametrize("text, tidy", [
    ("16.<em> The Mill</em>", "16. <em>The Mill</em>"),
    ("The<em> </em>Mill", "The Mill"),
    ("<em>The Mill </em>stood", "<em>The Mill</em> stood"),
    ("<strong></strong>12. Text", "12. Text"),
])
def test_no_tag_holds_only_a_space_or_begins_or_ends_with_one(text, tidy):
    lines, _ = pl.one_paragraph([line(0), line(1, "x", italic=True, styled_text=text)])
    assert lines[1]["text"] == tidy
