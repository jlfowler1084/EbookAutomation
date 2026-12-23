"""EB-434: the rules of ``tools/fitted_ocr_layer.py``, on invented lines.

The book of these tests has lines 22 pt apart in 11 pt type, 72 to 540 pt across the page.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import fitted_ocr_layer as fol  # noqa: E402

PITCH, SIZE = 22.0, 11.0
LEFT, RIGHT = 72, 540
NOISE = [9.0, 12.5, 10.0, 11.0, 8.5, 11.5, 13.0, 9.5, 10.5, 12.0]
WORDS = "The mill stood by the river for a hundred years and nobody knew"


def line(y, size, x0=LEFT, x1=RIGHT, text=WORDS):
    return {"x0": x0, "x1": x1, "y0": float(y), "size": size, "text": text}


def prose(n=8, top=700.0, pitch=PITCH, sizes=NOISE, **kw):
    return [line(top - i * pitch, sizes[i % len(sizes)], **kw) for i in range(n)]


def even(lines):
    changed = fol.even_out_sizes(lines, PITCH, SIZE)
    return changed, [ln["size"] for ln in lines]


# ---------------------------------------------------------------- the size of a line

def test_running_text_gets_the_books_size():
    lines = prose(8)
    changed, sizes = even(lines)
    assert sizes == [SIZE] * 8
    assert changed == 7                                    # one line had it already
    assert all(ln["_pitch"] == PITCH for ln in lines)


def test_a_short_last_line_belongs_to_its_paragraph():
    lines = prose(5) + [line(700 - 5 * PITCH, 8.0, x1=200, text="and so it was.")]
    assert even(lines)[1] == [SIZE] * 6


def test_a_heading_over_the_text_keeps_its_size():
    title = line(700, 17.0, x0=220, x1=390, text="The Miller")
    lines = [title] + prose(6, top=700 - PITCH)
    assert even(lines)[1] == [17.0] + [SIZE] * 6
    assert "_pitch" not in title


def test_a_much_larger_line_that_goes_on_a_paragraph_is_text():
    lines = prose(7)
    lines[3].update(size=16.0, text="river and the bridge, which was older than the mill itself")
    assert even(lines)[1] == [SIZE] * 7


def test_a_much_larger_last_line_that_begins_with_a_small_letter_is_text():
    lines = prose(6) + [line(700 - 6 * PITCH, 16.0, x1=250, text="older than the mill itself.")]
    assert even(lines)[1] == [SIZE] * 7


def test_a_large_line_at_the_end_of_a_run_that_starts_with_a_capital_keeps_its_size():
    lines = prose(6) + [line(700 - 6 * PITCH, 19.0, text="THE MILLER AND HIS DAUGHTER, A HISTORY")]
    assert even(lines)[1] == [SIZE] * 6 + [19.0]


def test_type_larger_than_the_line_distance_is_never_text():
    lines = prose(7)
    lines[3].update(size=PITCH + 2, text="river")
    assert even(lines)[1][3] == PITCH + 2


def test_a_note_mark_keeps_its_size():
    lines = prose(6)
    lines.insert(3, line(lines[2]["y0"] - 1, 4.0, x0=RIGHT + 1, x1=RIGHT + 5, text="3"))
    assert even(lines)[1][3] == 4.0


def test_notes_set_closer_in_smaller_type_get_the_middle_of_their_own_sizes():
    body = prose(8)
    notes = prose(6, top=body[-1]["y0"] - 40, pitch=16.0, sizes=[8.0, 9.5, 7.5, 8.5, 9.0, 8.0])
    sizes = even(body + notes)[1]
    assert sizes[:8] == [SIZE] * 8
    assert sizes[8:] == [8.0] * 6 or sizes[8:] == [8.5] * 6
    assert {ln["_pitch"] for ln in notes} == {16.0}


LOOSE = 1.2 * PITCH        # a little more white space than between two lines, less than between two blocks


def test_a_note_or_two_under_the_text_are_left_as_they_are():
    text = prose(8)
    notes = prose(2, top=text[-1]["y0"] - LOOSE, pitch=17.0, sizes=[7.5, 8.0])
    assert even(text + notes)[1] == [SIZE] * 8 + [7.5, 8.0]
    assert not any("_pitch" in ln for ln in notes)


def test_lines_of_the_texts_own_type_after_a_little_more_space_are_text():
    text = prose(6)
    assert even(text + prose(2, top=text[-1]["y0"] - LOOSE, sizes=[10.0, 10.5]))[1] == [SIZE] * 8


def test_a_running_head_close_above_the_text_is_set_apart():
    head = line(700, 14.0, x0=220, x1=390, text="The Miller")
    text = prose(6, top=700 - LOOSE, sizes=[10.0, 11.0, 10.5])
    assert even([head] + text)[1] == [14.0] + [SIZE] * 6
    assert head.get("_set_apart")


def test_a_wide_line_close_above_the_text_is_text():
    first = line(700, 13.0)
    assert even([first] + prose(6, top=700 - LOOSE, sizes=[10.0, 11.0, 10.5]))[1] == [SIZE] * 7
    assert "_pitch" in first


def test_much_smaller_type_at_the_books_line_distance_keeps_a_size_of_its_own():
    lines = prose(8, sizes=[6.0, 7.0, 6.5, 7.5, 6.5])
    assert even(lines)[1] == [6.5] * 8


def test_lines_set_closer_in_the_books_own_type_are_running_text():
    lines = prose(8, pitch=19.0)
    assert even(lines)[1] == [SIZE] * 8


def test_a_block_quotation_set_in_from_both_edges_is_text():
    body = prose(5)
    quotation = prose(4, top=700 - 5 * PITCH, x0=LEFT + 90, x1=RIGHT - 30)
    more = prose(4, top=700 - 9 * PITCH)
    assert even(body + quotation + more)[1] == [SIZE] * 13
    assert all(ln["_pitch"] == PITCH for ln in quotation)


def verse(sizes, first=5):
    return [line(700 - (first + i) * PITCH, s, x0=x, x1=x + 120, text="a line of verse")
            for i, (s, x) in enumerate(zip(sizes, (200, 240, 180, 260)))]


def test_verse_amid_the_text_gets_its_size_and_begins_anew_at_each_line():
    lines = prose(5) + verse([9.0, 12.5, 10.0, 13.0]) + prose(4, top=700 - 9 * PITCH)
    assert even(lines)[1] == [SIZE] * 13
    assert not any("_pitch" in ln for ln in lines[6:9])       # it is not filled up like the text
    assert [n for n, ln in enumerate(lines) if ln.get("_starts_paragraph")] == [6, 7, 8, 9]


def test_a_short_line_amid_the_text_that_is_much_larger_or_smaller_keeps_its_size():
    lines = prose(5) + verse([9.0, 16.0, 5.0, 12.0]) + prose(4, top=700 - 9 * PITCH)
    assert even(lines)[1][5:9] == [SIZE, 16.0, 5.0, SIZE]


def test_a_short_line_amid_notes_gets_the_size_of_the_notes():
    notes = prose(9, pitch=16.0, sizes=[8.0])
    notes[4].update(size=9.5, x0=250, x1=330)
    notes[3]["x1"] = 200
    assert even(notes)[1] == [8.0] * 9


def test_a_short_line_amid_notes_under_the_text_goes_by_the_notes():
    text = prose(6)
    notes = prose(9, top=700 - 6 * PITCH, pitch=16.0, sizes=[8.0])
    notes[5].update(size=9.5, x0=250, x1=330)
    notes[4]["x1"] = 200
    assert even(text + notes)[1] == [SIZE] * 6 + [8.0] * 9


def test_a_page_with_no_lines():
    assert fol.even_out_sizes([], PITCH, SIZE) == 0


# ---------------------------------------------------------------- lines set apart

def test_a_title_and_a_running_head_with_its_page_number_are_set_apart():
    head = [line(760, 9.0, x0=LEFT, x1=90, text="344"), line(759, 10.0, x0=400, x1=RIGHT, text="THE MILLER")]
    title = [line(700, 18.0, x0=220, x1=390, text="The Bridge")]
    text = prose(6, top=640)
    assert even(head + title + text)[1][:3] == [9.0, 10.0, 18.0]
    assert all(ln.get("_set_apart") for ln in head + title)
    assert not any(ln.get("_set_apart") for ln in text)


def test_the_lines_of_one_title_get_one_size():
    title = [line(700, 14.0, x0=230, x1=300, text="Rommel"), line(678, 16.0, x0=200, x1=330, text="The Old Ranch"),
             line(656, 15.0, x0=205, x1=325, text="September 1869")]
    text = prose(6, top=560)
    assert even(title + text)[1][:3] == [15.0] * 3
    assert all(ln.get("_set_apart") and "_pitch" not in ln for ln in title)


def test_a_line_as_wide_as_the_text_is_not_set_apart():
    alone = line(700, 9.0)
    even([alone] + prose(6, top=600))
    assert "_set_apart" not in alone and alone["size"] == 9.0


# ---------------------------------------------------------------- where a paragraph begins

def starts(lines):
    even(lines)
    return [n for n, ln in enumerate(lines) if ln.get("_starts_paragraph")]


def test_a_paragraph_begins_after_a_line_that_ends_short():
    lines = prose(9)
    lines[4]["x1"] = 250
    assert starts(lines) == [5]


def test_an_indented_line_begins_one_where_the_paragraphs_are_indented():
    lines = prose(12)
    lines[3]["x1"] = 250
    for n in (4, 8):                                       # the line before the ninth is full
        lines[n]["x0"] = LEFT + 16
    assert starts(lines) == [4, 8]


def test_an_indented_line_begins_none_where_paragraphs_are_not_indented():
    lines = prose(12)
    lines[3]["x1"] = 250
    lines[8]["x0"] = LEFT + 16
    assert starts(lines) == [4]


def test_notes_with_their_numbers_set_out_begin_at_the_number():
    lines = prose(10, x0=LEFT + 22)
    for n in (0, 3, 7):
        lines[n]["x0"] = LEFT
    lines[2]["x1"] = 250                                   # the note before the third number ends short, not the next
    assert starts(lines) == [3, 7]


# ---------------------------------------------------------------- lines well inside the page

def test_the_first_and_last_two_rows_of_a_page_are_not_inside_it():
    lines = prose(9)
    even(lines)
    assert [n for n, ln in enumerate(lines) if ln.get("_inside")] == [2, 3, 4, 5, 6]


def test_a_short_sentence_amid_the_text_is_inside_the_page():
    lines = prose(9)
    lines[3]["x1"] = 200
    lines[4].update(x0=LEFT + 12, x1=250, text="We proceed thus to the First Article:")
    even(lines)
    assert lines[4].get("_inside")


# ---------------------------------------------------------------- pieces of one printed line

def test_pieces_of_a_printed_line_come_from_left_to_right():
    stop = line(701.5, 5.0, x0=300, x1=303, text=".")
    first = line(700, 11.0, x1=299, text="The mill stood")
    below = line(678, 11.0, text="below")
    assert [ln["text"] for ln in fol.pieces_in_order([stop, first, below], PITCH)] == ["The mill stood", ".", "below"]


def test_pieces_that_overlap_stay_as_they_are():
    a, b = line(701, 11.0, x0=200, x1=500, text="a"), line(700, 11.0, x0=72, x1=420, text="b")
    assert [ln["text"] for ln in fol.pieces_in_order([a, b], PITCH)] == ["a", "b"]


# ---------------------------------------------------------------- the book's type

def test_the_type_of_a_book_is_its_line_distance_and_middle_size():
    pages = [prose(20, top=700) for _ in range(3)]
    assert fol.book_type(pages) == (PITCH, 11.0)


def test_notes_do_not_set_the_books_type():
    pages = [prose(20) + prose(8, top=700 - 20 * PITCH, pitch=16.0, sizes=[8.0]) for _ in range(3)]
    assert fol.book_type(pages) == (PITCH, 11.0)


def test_lines_that_fill_half_the_page_do_not_set_the_books_type():
    half = [prose(30, pitch=16.0, x1=300, sizes=[8.0]) + prose(8, top=700 - 31 * 16) for _ in range(4)]
    assert fol.book_type(half) == (PITCH, 11.0)


@pytest.mark.parametrize("pages", [[], [prose(5)], [prose(12)], [prose(30, x1=110, text="4 Jehoiarib")]])
def test_too_little_running_text_gives_no_type(pages):
    assert fol.book_type(pages) is None
