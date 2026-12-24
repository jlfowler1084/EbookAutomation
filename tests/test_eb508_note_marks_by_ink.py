"""EB-508: footnote marks of a scan, told by their ink on the page picture.

The text layer of many a scan gives a raised footnote mark the height, the place and nearly the width of any other figure:
"river.7". The picture behind the text shows it raised. A raised figure is a mark when a footnote with its number stands
lower on the page and the count goes on nearby.

In such a book the marks come first. The links that the other routes give by the numbers alone stay where they fit in the
count between the marks; a verse number seldom does.

Every book here is invented.
"""
from __future__ import annotations

import builtins
import re
import sys
from pathlib import Path

import fitz
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import extract_tts_text as ett  # noqa: E402
import ink_note_marks as ink  # noqa: E402
from test_pipeline import note_link_faults  # noqa: E402

pytest.importorskip("scipy")
import numpy as np  # noqa: E402

HOUSES = ["mill", "bridge", "barn", "church", "school", "forge", "inn", "tower", "well", "gate", "farm"]
Line = tuple  # (y, words) or (y, words, x) or (y, words, x, size)


def _quiet(_message: str) -> None:
    pass


def _key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


# ---- 1. is a figure raised? One row of ink, made of blocks -----------------------------------------------------------

def _row_of_ink(lift: float, tall: float = 1.05, figures: str = "7", aside: float = 0, joined: bool = False,
                letters: str = "nnnnnnnn", lifts: tuple = (), talls: tuple = (), at: tuple = (), sign_at: float = 0) -> bool:
    """is_raised for the figures behind eight letters. A small letter is 5 pt high and stands on the line at 30 pt; the
    text layer gives every sign a box of 5 by 11 pt. lift, tall: of the figure, in heights of a small letter; lifts,
    talls, at: of each figure; at is the middle of a figure 2 pt wide. sign_at: a raised sign the text layer lacks."""
    scale = ink.DOTS_PER_INCH / 72
    dark = np.zeros((int(50 * scale), int(120 * scale)), bool)

    def block(left: float, top: float, right: float, foot: float) -> None:
        dark[round(top * scale):round(foot * scale), round(left * scale):round(right * scale)] = True
    text = letters + figures + " " + letters
    boxes = [(10 + 5 * k, 22, 15 + 5 * k, 33) for k in range(len(text))]
    for k, sign in enumerate(text):
        left = 10 + 5 * k
        if sign.isdigit():
            foot = 30 - 5 * (lifts[k - len(letters)] if lifts else lift)
            high = 5 * (talls[k - len(letters)] if talls else tall)
            if at:
                block(at[k - len(letters)] - 1, foot - high, at[k - len(letters)] + 1, foot)
            else:
                block(left + 1 + aside, foot - high, left + 4 + aside, foot)
        elif sign != " ":
            block(left + 0.8, 25, left + 4.2, 32.2 if sign in "gpqy" else 30)
    if sign_at:
        block(sign_at - 1, 21, sign_at + 1, 27)
    if joined:      # a stroke from the last letter to the figure
        block(10 + 5 * len(letters) - 1, 25.5, 10 + 5 * len(letters) + 2, 26)
    return ink.is_raised(dark, text, boxes, len(letters), len(letters) + len(figures))


@pytest.mark.parametrize(("lift", "raised"), [(-0.2, False), (0, False), (0.2, False), (0.45, True), (0.85, True), (1.05, False)])
def test_a_mark_stands_clearly_above_the_line(lift, raised) -> None:
    assert _row_of_ink(lift) is raised


@pytest.mark.parametrize(("tall", "raised"), [(0.7, False), (0.9, True), (1.3, True)])
def test_a_raised_letter_read_as_a_figure_is_too_low(tall, raised) -> None:
    assert _row_of_ink(0.6, tall=tall) is raised


@pytest.mark.parametrize(("lifts", "raised"), [((0.6, 0.6), True), ((0.45, 0.7), True), ((0.6, 0.1), False), ((0, 0), False)])
def test_of_two_figures_the_lower_one_decides(lifts, raised) -> None:
    assert _row_of_ink(0, figures="12", lifts=lifts) is raised


@pytest.mark.parametrize(("figures", "talls"), [("12", (0.66, 1.05)), ("81", (1.05, 0.66)), ("310", (1.05, 0.66, 0.66))])
def test_a_low_old_style_figure_goes_with_the_tall_one_beside_it(figures, talls) -> None:
    """1, 2 and 0 are then as low as a raised letter, so one alone is no mark."""
    assert _row_of_ink(0.6, figures=figures, talls=talls) and not _row_of_ink(0, figures=figures, talls=talls)
    assert not _row_of_ink(0.6, figures="1", talls=(0.66,))


@pytest.mark.parametrize("aside", [-1, 2])
def test_the_boxes_may_lie_a_little_beside_the_print(aside) -> None:
    assert _row_of_ink(0.6, aside=aside) and not _row_of_ink(0, aside=aside)


def test_two_figures_may_stand_a_whole_box_beside_theirs() -> None:
    """Their boxes have the middle at 52.5 and 57.5 pt. The ink nearest to the first one is that of the letter before it."""
    beside = {"figures": "12", "at": (58.5, 62.5)}
    assert _row_of_ink(0.6, **beside) and not _row_of_ink(0, **beside)


def test_the_raised_sign_behind_a_figure_does_not_raise_it() -> None:
    assert not _row_of_ink(0, sign_at=56)


def test_ink_further_away_is_not_that_of_the_figure() -> None:
    assert not _row_of_ink(0, tall=0, letters="nnnnnnn ", sign_at=59)


def test_a_figure_that_touches_the_letter_before_it_is_measured_alone() -> None:
    """The two are one piece of ink, and the letter stands on the line."""
    assert _row_of_ink(0.6, joined=True) and not _row_of_ink(0, joined=True)


def test_letters_that_reach_below_the_line_do_not_tell_where_it_is() -> None:
    assert not _row_of_ink(0, letters="ngpnqygpnyqg") and _row_of_ink(0.6, letters="ngpnqygpnyqg")


def test_a_row_without_letters_tells_nothing() -> None:
    assert not _row_of_ink(0.6, letters="") and not _row_of_ink(0.6, letters="gpqy")


def test_a_figure_without_ink_is_not_raised() -> None:
    assert not _row_of_ink(0.6, tall=0)


# ---- 2. which raised figures of a book are marks, and which footnote each one has ------------------------------------

def _page(marks: str, notes: str, middle: float | None = None, **more) -> dict:
    """marks: raised figures, one line of the text each; notes: the numbers of the footnotes, from 300 pt down."""
    return {"figures": [{"num": int(num), "left": 80, "foot": 60 + 12 * k, "before": ""} for k, num in enumerate(marks.split())],
            "notes": [_note(num, 300 + 12 * k, **more) for k, num in enumerate(notes.split())], "middle": middle}


def _note(num: str, top: float, left: float = 40, size: float = 9, behind: str = "parish book") -> dict:
    digits = re.match(r"\d+", num)[0]
    return {"num": int(digits), "way": num[len(digits):], "behind": _key(behind), "left": left, "top": top, "size": size}


BOOK = [_page("1 2", "1. 2.")] * 10     # 20 marks: just enough


def _pairs(*pages: dict, book: list = BOOK) -> list[list[tuple[int, float]]]:
    """(number, top of its footnote) of the marks on each of these pages, which follow on the ten of the book."""
    found = ink.pair_with_footnotes([*book, *pages])
    return [[(figure["num"], note["top"]) for index, figure, note in found if index == len(book) + k] for k in range(len(pages))]


def test_every_mark_has_the_footnote_with_its_number() -> None:
    assert _pairs(_page("1 2 3", "1. 2. 3.")) == [[(1, 300), (2, 312), (3, 324)]]


def test_a_book_with_few_marks_has_none() -> None:
    assert ink.pair_with_footnotes(BOOK[:9] + [_page("1", "1. 2.")]) == []
    assert len(ink.pair_with_footnotes(BOOK)) == 20
    assert ink.pair_with_footnotes([]) == []


@pytest.mark.parametrize(("others", "count"), [(190, 20), (191, 0)])
def test_a_long_book_with_few_marks_has_none_either(others, count) -> None:
    """Two books of 1,100 pages had 16 and 17 figures that looked like marks, and no notes."""
    assert len(ink.pair_with_footnotes(BOOK + [_page("", "")] * others)) == count


def test_a_figure_without_a_footnote_below_it_is_no_mark() -> None:
    high = _page("1 2 3", "1. 2. 3.")
    high["notes"][2]["top"] = 40
    assert _pairs(_page("1 7", "1. 2."), high) == [[(1, 300)], [(1, 300), (2, 312)]]


@pytest.mark.parametrize("list_", ["2", "2)"])
def test_a_list_in_the_text_is_written_another_way_than_the_footnotes(list_) -> None:
    page = _page("1 2", "1. 2.")
    page["notes"].insert(0, _note(list_, 120))
    assert _pairs(page) == [[(1, 300), (2, 312)]]
    page["notes"].pop()             # the footnote's own number was lost
    assert _pairs(page) == [[(1, 300)]]


def test_a_line_of_the_text_that_begins_with_a_number_has_larger_letters() -> None:
    page = _page("1 2", "1.")
    page["notes"].append(_note("2.", 200, size=10.5))
    assert _pairs(page) == [[(1, 300)]]


def test_such_a_line_does_not_tell_that_the_count_goes_on_either() -> None:
    page = _page("12", "12.")
    page["notes"].append(_note("11.", 200, size=10.5))
    assert _pairs(page) == [[]]
    page["notes"][-1]["size"] = 9
    assert _pairs(page) == [[(12, 300)]]


def test_a_number_alone_at_the_foot_of_the_page_is_no_footnote() -> None:
    page = _page("1 2", "1.")
    page["notes"].append(_note("2.", 380, behind="ab"))
    assert _pairs(page) == [[(1, 300)]]


def test_of_two_places_for_one_footnote_none_is_guessed() -> None:
    page = _page("2", "1. 2. 2.")
    assert _pairs(page) == [[]]


@pytest.mark.parametrize(("marks", "notes", "kept"), [
    ("31 32 8 33", "31. 32. 33. 8.", [31, 32, 33]),     # 8: a verse, and an entry of a list below
    ("31 32 34", "31. 32. 33. 34.", [31, 32, 34]),      # 33 could not be read: its footnote is there
    ("31 32 1", "31. 32. 1.", [31, 32]),                # no 2 follows
    ("31 32 1", "31. 32. 1. 2.", [31, 32, 1]),          # a new chapter begins
])
def test_the_count_goes_on_nearby(marks, notes, kept) -> None:
    page = _page(marks, notes)
    assert [num for num, _ in _pairs(page)[0]] == kept


def test_the_count_may_go_on_over_the_page() -> None:
    assert _pairs(_page("7", "7."), _page("8", "8.")) == [[(7, 300)], [(8, 300)]]


def test_a_footnote_without_a_mark_tells_it_too_on_the_page_before_or_the_next() -> None:
    """The ink misses a mark now and then."""
    assert _pairs(_page("7", "7. 8."), _page("9", "9.")) == [[(7, 300)], [(9, 300)]]
    assert _pairs(_page("7", "7."), _page("", "8.")) == [[(7, 300)], []]


def test_a_mark_far_away_does_not_tell_that_the_count_goes_on() -> None:
    assert _pairs(_page("7 8", "7. 8."), *BOOK[:2], _page("9", "9."))[-1] == []


def test_two_columns_are_read_one_after_the_other() -> None:
    """The text layer holds the lines of both columns row by row, and the footnotes 1 and 2 under the first."""
    page = _page("", "", middle=200)
    page["figures"] = [{"num": num, "left": left, "foot": foot, "before": ""}
                       for num, left, foot in ((1, 80, 60), (3, 280, 62), (2, 80, 90), (4, 280, 92))]
    page["notes"] = [_note("1.", 300), _note("3.", 301, left=240), _note("2.", 312), _note("4.", 313, left=240)]
    assert _pairs(page) == [[(1, 300), (2, 312), (3, 301), (4, 313)]]


# ---- 3. reading a scan -----------------------------------------------------------------------------------------------

def _scan(path: Path, *pages: list[Line], hidden: bool = True, size: tuple[int, int] = (430, 200), narrow: bool = True) -> str:
    """A PDF whose pages are pictures of print, with the text hidden behind them.

    What stands between two ^ is printed small and raised, and "a=2" there is printed a and read 2. The text layer gives
    every letter of a line one height and puts it on the line, as wide as the print (narrow) or as any other."""
    doc = fitz.open()
    for lines in pages:
        paper, page = fitz.open().new_page(width=size[0], height=size[1]), doc.new_page(width=size[0], height=size[1])
        layer = []
        for y, words, *rest in lines:
            x, type_ = (*rest, *(40, 11)[len(rest):])
            for k, part in enumerate(words.split("^")):
                printed, _, read = part.partition("=")
                height = 0.68 * type_ if k % 2 else type_
                paper.insert_text((x, y - 0.36 * type_ * (k % 2)), printed, fontsize=height, fontname="tiro")
                width = fitz.get_text_length(printed, fontname="tiro", fontsize=height)
                full = fitz.get_text_length(read or printed, fontname="tiro", fontsize=type_)
                layer.append((fitz.Point(x, y), read or printed, type_, width / full if narrow and full else 1))
                x += width
        page.insert_image(page.rect, pixmap=paper.get_pixmap(dpi=300, colorspace=fitz.csGRAY))
        for at, words, height, share in layer:
            page.insert_text(at, words, fontsize=height, fontname="tiro", render_mode=3 if hidden else 0,
                             morph=(at, fitz.Matrix(share, 1)))
    doc.save(path)
    doc.close()
    return str(path)


def _house(name: str) -> list[Line]:
    """A page with two marks and their footnotes, and two plain figures that have the numbers of the footnotes."""
    return [(40, f"The {name} stood by the river.^1^ In 1834 it burned"), (54, f"for 2 days.^2^ So the {name} was sold to 1 man."),
            (150, f"1. Parish book of the {name}.", 40, 9), (164, f"2. Letter about the {name}.", 40, 9)]


PAGES = [_house(name) for name in HOUSES[:10]]      # 20 marks: just enough


def _marks(path: str) -> list[tuple[int, int, str, str]]:
    """(page, number, last letters before the mark, first letters of its footnote)"""
    found = ett._read_ink_note_marks(path, _quiet)
    assert all(m["attached"] and m["by_ink"] and m["note_page"] == m["page"] for m in found)
    return [(m["page"], m["num"], m["before"][-8:], m["behind"][:10]) for m in found]


def _of_page_11(tmp_path: Path, *lines: Line, **more) -> list[list]:
    found = _marks(_scan(tmp_path / "book.pdf", *PAGES, list(lines), **more))
    assert len([m for m in found if m[0] < 11]) == 20
    return [list(m[1:]) for m in found if m[0] == 11]


def test_the_marks_of_a_scan_are_read(tmp_path) -> None:
    path, said = _scan(tmp_path / "book.pdf", *PAGES), []
    assert _marks(path) == [found for page in range(1, 11) for found in
                            ((page, 1, "theriver", "parishbook"), (page, 2, "for2days", "letterabou"))]
    first = ett._read_ink_note_marks(path, said.append)[0]
    assert first == {"page": 1, "num": 1, "before": _key("The mill stood by the river."), "attached": True, "note_page": 1,
                     "behind": _key("Parish book of the mill. 2. Letter about the mill."), "by_ink": True}
    assert [m for m in said if "20 footnote marks" in m and "EB-508" in m]


NOTES = [(136, "2. Letter of the miller.", 40, 9), (150, "3. Deed in the town hall.", 40, 9), (164, "4. Bill of sale.", 40, 9)]


@pytest.mark.parametrize("words", [
    "They sold the oak3 in the spring.",                # on the line
    "3 oaks were sold in the spring.",
    "They sold the oak.^a=3^ Nobody saw it.",           # a raised letter
    "They sold the oak.^03^ Nobody saw it.",            # no count begins with 0
    "They sold the oak.^1333^ Nobody saw it.",
    "They sold the ^3^rd oak in spring.",
    "They sold the oak.^9^ Nobody saw it.",             # no such footnote
])
def test_no_other_figure_is_a_mark(tmp_path, words) -> None:
    assert _of_page_11(tmp_path, (40, words), *NOTES) == []


@pytest.mark.parametrize("words", ["They sold the oak.^3^ Nobody saw it.", "They sold the oak. ^3^ Nobody saw it.",
                                   "They sold the oak (^3^) in the spring.", "They sold the oak^3^"])
def test_where_a_mark_can_stand(tmp_path, words) -> None:
    """Also apart from the word: the text layer may put a space there, and the ink tells enough."""
    assert _of_page_11(tmp_path, (40, words), *NOTES) == [[3, "ldtheoak", "deedinthet"]]


def test_the_number_of_a_footnote_may_stand_in_a_line_of_its_own(tmp_path) -> None:
    """The text layer holds the numbers as a column beside the notes."""
    found = _of_page_11(tmp_path, (40, "They sold the oak.^1^ Nobody"), (54, "saw it.^2^ It was dark."), (150, "1.", 40, 9),
                        (164, "2.", 40, 9), (150, "Deed in the town hall.", 60, 9), (164, "Bill of sale.", 60, 9))
    assert [(num, note) for num, _, note in found] == [(1, "deedinthet"), (2, "billofsale")]


def _rows(*rows: tuple[str, list[float]]) -> list[dict]:
    """_footnote_rows of a page with these rows: the words, and the height of each of their signs (the last one's goes on)."""
    text = "".join(words + "\n" for words, _ in rows)
    boxes: list = []
    for k, (words, tall) in enumerate(rows):
        heights = [*tall, *[tall[-1]] * len(words)][:len(words)]
        boxes += [(5 * i, 30 * k, 5 * i + 5, 30 * k + height) for i, height in enumerate(heights)] + [None]
    return ett._footnote_rows(text, boxes)


def test_the_size_of_a_footnote_is_that_of_most_of_its_letters() -> None:
    assert [(row["num"], row["way"], row["size"]) for row in _rows(("3. Deed of sale", [9, 9, 9, 14, 9]))] == [(3, ".", 9)]


def test_a_row_of_numbers_is_no_footnote() -> None:
    assert [row["num"] for row in _rows(("3. 14, 15", [9]), ("4. Bill of sale", [9]))] == [4]


@pytest.mark.parametrize("beside", [[], [(180, "of the old mill", 260, 9)]])
def test_a_page_number_with_nothing_beside_it_is_no_footnote(tmp_path, beside) -> None:
    found = _of_page_11(tmp_path, (40, "They sold the oak.^1^ Nobody saw it.^2^ But why?^3^"), (136, "1. Deed in the town hall.", 40, 9),
                        (150, "2. Bill of sale.", 40, 9), (180, "3.", 40, 9), *beside)
    assert [(num, note) for num, _, note in found] == [(1, "deedinthet"), (2, "billofsale")]


def test_a_page_in_two_columns(tmp_path) -> None:
    rows = [(40 + 14 * k, words, x) for k in range(9) for x, words in ((30, "oaks along the river and"), (230, "elms along the hill and"))]
    rows[2:4] = [(54, "the mill.^1^ It was sold and", 30), (54, "the barn.^3^ It was sold and", 230)]
    rows[8:10] = [(96, "the inn.^2^ It was sold and", 30), (96, "the gate.^4^ It was sold and", 230)]
    notes = [(200, "1. Deed of the mill, town hall.", 30, 9), (201, "3. Deed of the barn, town hall.", 230, 9),
             (214, "2. Deed of the inn, town hall.", 30, 9), (215, "4. Deed of the gate, town hall.", 230, 9)]
    path = _scan(tmp_path / "book.pdf", *PAGES, rows + notes, size=(430, 240))
    assert [(num, note) for page, num, _, note in _marks(path) if page == 11] == \
        [(1, "deedofthem"), (2, "deedofthei"), (3, "deedoftheb"), (4, "deedoftheg")]


@pytest.mark.parametrize(("rows", "middle"), [
    ([(30, 200), (230, 400)] * 9, 0.48 * 430),
    ([(30, 400)] * 18, None),
    ([(30, 200), (230, 400)] * 9 + [(30, 400)] * 6, None),      # a table in a page of one column
    ([(30, 200), (230, 400)] * 5, None),
    ([(30, 200)] * 9 + [(230, 250)] * 9, None),                 # page numbers behind an index
])
def test_when_a_page_has_two_columns(rows, middle) -> None:
    assert ett._second_column([(left, 10 * k, right, 10 * k + 9) for k, (left, right) in enumerate(rows)] + [None], 430) == middle


def test_only_a_scan_is_looked_at(tmp_path, monkeypatch) -> None:
    """In a book made by a computer the text tells the marks, and no page is drawn."""
    monkeypatch.setattr(ett, "_page_ink", lambda *_: pytest.fail("a page was drawn"))
    assert _marks(_scan(tmp_path / "book.pdf", *PAGES, hidden=False)) == []


def test_a_page_without_a_figure_in_question_is_not_drawn(tmp_path, monkeypatch) -> None:
    drawn, draw = [], ett._page_ink
    monkeypatch.setattr(ett, "_page_ink", lambda page, dpi: drawn.append(page.number) or draw(page, dpi))
    _marks(_scan(tmp_path / "book.pdf", *PAGES, [(40, "They sold the oak in 1834.")], [(40, "Nobody saw 3 of them.")]))
    assert drawn == list(range(10))


def test_without_numpy_and_scipy_no_mark_is_read_and_the_log_says_so(tmp_path, monkeypatch) -> None:
    path, said, load = _scan(tmp_path / "book.pdf", *PAGES), [], builtins.__import__

    def without(name, *rest, **more):
        if name.startswith("scipy"):
            raise ImportError(name)
        return load(name, *rest, **more)
    monkeypatch.setattr(builtins, "__import__", without)
    assert ett._read_ink_note_marks(path, said.append) == []
    assert any("scipy" in m and "EB-508" in m for m in said)


def test_a_file_that_cannot_be_read_gives_no_marks_and_a_warning(tmp_path) -> None:
    broken, said = tmp_path / "book.pdf", []
    broken.write_bytes(b"no pdf at all")
    assert ett._read_ink_note_marks(str(broken), said.append) == []
    assert any("[WARN]" in m for m in said)


def test_only_a_pdf_is_read(tmp_path) -> None:
    path = Path(_scan(tmp_path / "book.pdf", *PAGES))
    assert ett._read_ink_note_marks(str(path.rename(tmp_path / "book.epub")), _quiet) == []


def test_a_mark_told_by_its_narrow_type_is_not_read_twice(tmp_path) -> None:
    narrow = _scan(tmp_path / "narrow.pdf", *PAGES)
    assert len(ett._read_narrow_note_marks(narrow, _quiet)) == 20
    assert [m.get("by_ink") for m in ett._read_note_marks(narrow, _quiet)] == [None] * 20
    wide = _scan(tmp_path / "wide.pdf", *PAGES, narrow=False)
    assert [m.get("by_ink") for m in ett._read_note_marks(wide, _quiet)] == [True] * 20


# ---- 4. linking ------------------------------------------------------------------------------------------------------

# The routes that go by the numbers alone look only at a text with 20 numbered paragraphs or more.
LIST = '\n<a id="page_90"></a>\n' + "\n".join(f"<p>{num}. Lot of timber.</p>" for num in range(101, 121))


def _text(body: str, notes: str = "", page: int = 1) -> str:
    paragraphs = [f"<p>{words}</p>" for words in (body, *filter(None, notes.split("|")))]
    return "\n".join([f'<a id="page_{page}"></a>', *paragraphs])


def _by_ink(html: str, *marks: tuple[int, int]) -> list[dict]:
    """The marks (page, number) as the reader gives them; in the text they stand as ^7^, or raised already."""
    found = []
    for page, num in marks:
        words = html.split(f'<a id="page_{page}"></a>')[1]
        m = re.search(rf"\^{num}\^|<sup>{num} ?</sup>", words)
        note = re.search(rf"<p>{num}\. ([^<]*)", words)
        found.append({"page": page, "num": num, "before": _key(re.sub(r"<[^>]*>", "", words[:m.start()]))[-60:], "attached": True,
                      "note_page": page, "behind": _key(note[1])[:60], "by_ink": True})
    return found


def _links(html: str, *marks: tuple[int, int], said: list | None = None) -> list[tuple[str, str]]:
    """(last word and number of the reference, first words of the note it leads to)"""
    html += LIST
    out = ett._link_endnotes(html.replace("^", ""), (said if said is not None else []).append, _by_ink(html, *marks))
    assert note_link_faults(out) == ([], [])
    strip = lambda words: _key(re.sub(r"<[^>]*>", "", words))  # noqa: E731
    assert strip(out) == strip(html)
    return [(re.sub(r"<[^>]*>", "", out[:m.start()]).split()[-1] + m[2],
             re.sub(r"<[^>]*>", "", out[out.index(f'<a id="{m[1]}"></a>'):]).split("\n")[0][:12])
            for m in re.finditer(r'<a id="noteref_[^"]*" href="#([^"]*)">(\d+)</a>', out)]


FOOT = "1. Parish book.|2. Letter of May.|3. Deed of sale.|4. Bill of wood.|5. Map of the hill.|6. Count of oaks."


def test_a_mark_that_stands_as_a_plain_figure_is_raised_and_linked() -> None:
    html = _text("The mill burned.^1^ In 2 days the barn.^2^ And the inn.^3^", FOOT)
    assert _links(html, (1, 1), (1, 2), (1, 3)) == [("burned.1", "1. Parish bo"), ("barn.2", "2. Letter of"), ("inn.3", "3. Deed of s")]


def test_a_mark_apart_from_its_word_is_one_too() -> None:
    assert _links(_text("The old mill burned. ^1^ Nobody saw it.", FOOT), (1, 1)) == [("burned.1", "1. Parish bo")]


def test_a_space_inside_a_raised_figure_does_not_hide_it() -> None:
    """A text layer can hold "7 " as one word, raised as a whole."""
    html = _text("The mill burned.<sup>1 </sup>Nobody saw the barn.<sup>2 </sup>And", FOOT) + LIST
    out = ett._link_endnotes(html, _quiet, _by_ink(html, (1, 1), (1, 2)))
    assert re.search(r'burned\.<sup><a [^>]*>1</a></sup> Nobody', out)
    assert re.search(r'burned\.<sup><a [^>]*>1</a></sup> Nobody', ett._link_endnotes(html, _quiet)), "in any book"


def test_a_mark_the_ink_missed_keeps_its_link() -> None:
    said: list[str] = []
    html = _text("The mill burned.<sup>1</sup> Then the barn.<sup>2</sup> And the inn.<sup>3</sup>", FOOT)
    assert _links(html, (1, 1), (1, 3), said=said) == \
        [("burned.1", "1. Parish bo"), ("barn.2", "2. Letter of"), ("inn.3", "3. Deed of s")]
    assert any("1 links by the numbers alone" in m and "EB-508" in m for m in said)
    assert any("2 of 2 numbers are linked" in m for m in said)


@pytest.mark.parametrize(("body", "marks"), [
    ("The mill burned.<sup>1</sup> And he went out.<sup>3</sup> The barn.^2^", (1, 2)),                 # a verse
    ("The mill burned.^3^ And he went out.<sup>2</sup> The inn.^4^", (3, 4)),
    ("The mill burned.<sup>1</sup> (6:<sup>2</sup> says so.) And the inn.<sup>3</sup>", (1, 3)),       # chapter and verse
    ("The mill burned.<sup>1</sup> (<sup>2</sup>:14 says so.) And the inn.<sup>3</sup>", (1, 3)),
    ("The mill burned.<sup>1</sup> The barn.1<sup>2</sup> And the inn.<sup>3</sup>", (1, 3)),          # half of a 12
    ("The mill burned.<sup>1</sup> The barn.<sup>2</sup>9 And the inn.<sup>3</sup>", (1, 3)),
    ("The mill burned.^2^ The barn.^1^ And he went out.<sup>2</sup>", (2, 1)),                          # note 2 has its mark
])
def test_a_number_that_does_not_fit_gets_no_link(body, marks) -> None:
    """The routes that go by the numbers alone see only what is raised already, and link it."""
    html = _text(body, FOOT)
    number = re.search(r"<sup>(\d)</sup>(?! The| And)|out\.<sup>(\d)</sup>|1<sup>(\d)</sup>", body)
    assert next(filter(None, number.groups())) in [link[0][-1] for link in _links(html.replace("^", ""))]
    assert [link[0][-1] for link in _links(html, *((1, num) for num in marks))] == [str(num) for num in marks]


def test_the_note_that_the_ink_gives_a_mark_stays() -> None:
    """Two lines begin with 2, a list in the text and the footnote."""
    html = _text("The barn.<sup>1</sup> The mill burned.<sup>2</sup> So:", "1. Parish book.|2. The roof was bad.|2. Letter of May.")
    marks = _by_ink(html, (1, 1), (1, 2))
    assert marks[1]["behind"].startswith("theroof")
    marks[1]["behind"] = _key("Letter of May.")
    out = ett._link_endnotes(html + LIST, _quiet, marks)
    assert re.search(r"<a id=[^>]*></a>(<a [^>]*>)?2\.?(</a>)?\.? Letter of May", out) and "<p>2. The roof" in out


def test_where_the_count_begins_again_a_number_goes_on_with_one_of_the_two() -> None:
    first = _text("The mill burned.<sup>8</sup> The barn.<sup>9</sup>", "7. Map.|8. Parish book.|9. Letter of May.")
    second = _text("The inn stood.<sup>1</sup> The farm.<sup>2</sup>", "1. Deed of sale.|2. Bill of wood.", page=2)
    both = [("burned.8", "8. Parish bo"), ("barn.9", "9. Letter of"), ("stood.1", "1. Deed of s"), ("farm.2", "2. Bill of w")]
    assert _links(first + "\n" + second, (1, 8), (2, 1), (2, 2)) == both
    assert _links(first + "\n" + second, (1, 8), (1, 9), (2, 2)) == both


def test_a_note_far_from_the_page_is_none() -> None:
    """The numbers alone lead to a list many pages on, where the page itself has no such footnote."""
    html = "\n".join([_text("The mill burned.<sup>1</sup> And the barn.<sup>2</sup>", "1. Parish book."),
                      *(_text("Nobody saw it.", page=page) for page in range(2, 9)),
                      _text("So:", "1. Rain came in.|2. The roof was bad.|3. It fell.|4. It was cold.", page=9)])
    assert ("barn.2", "2. The roof ") in _links(html)
    assert _links(html, (1, 1)) == [("burned.1", "1. Parish bo")]


def test_without_a_mark_by_ink_a_book_is_linked_as_before() -> None:
    said: list[str] = []
    html = _text("The mill burned.<sup>3</sup> And he went out.<sup>5</sup>", FOOT)
    assert _links(html, said=said) == [("burned.3", "3. Deed of s"), ("out.5", "5. Map of th")]
    assert not any("EB-508" in m for m in said)


# ---- 5. a whole book -------------------------------------------------------------------------------------------------

def _whole_book(path: Path, hidden: bool) -> Path:
    """Eleven pages of three paragraphs with a mark at the end of the first two, and two footnotes."""
    pages = []
    for n, name in enumerate(HOUSES):
        lines: list[Line] = []
        for block in range(3):
            y = 60 + 90 * block
            lines += [(y + 14 * k, words) for k, words in enumerate((
                f"In the spring of {1801 + 10 * n + block} they counted the oaks behind the {name},",
                "all along the river and up into the hills, and they wrote",
                "down what they found in the book of the parish, where"))]
            mark = f"^{block + 1}^" if block < 2 else ""
            lines.append((y + 42, f"it can be read by any man who asks for shelf {'abc'[block]} of the {name}.{mark}"))
        lines += [(420, f"1. Parish book of the {name}, leaf {n + 3}, where the count is given.", 40, 9),
                  (434, f"2. Letter about the {name}, leaf {n + 5}, in the town hall.", 40, 9)]
        pages.append(lines)
    _scan(path, *pages, size=(430, 480), hidden=hidden, narrow=False)
    return path


def test_a_converted_scan_links_every_mark_to_the_footnote_on_its_page(tmp_path) -> None:
    said: list[str] = []
    ett.process_kindle_html(str(_whole_book(tmp_path / "book.pdf", True)), str(tmp_path / "book.html"), said.append,
                            no_cache=True, extract_images=False)
    out = (tmp_path / "book.html").read_text(encoding="utf-8")
    assert note_link_faults(out) == ([], [])
    led = []
    for m in re.finditer(r'(\w+)\.<sup><a id="noteref_[^"]*" href="#([^"]*)">(\d)</a></sup>', out):
        note = re.sub(r"<[^>]*>", "", out[out.index(f'<a id="{m[2]}"></a>'):][:200])
        led.append((m[1], m[3], re.match(r"(\d)\. \w+ \w+ (?:of )?the (\w+)", note).groups()))
    assert led == [(name, num, (num, name)) for name in HOUSES for num in "12"]
    assert out.count("<sup>") == 22, "no year and no leaf is raised"
    assert any("22 footnote marks told by their ink" in m for m in said)


def test_saved_text_of_an_older_reader_is_not_used_again() -> None:
    """The extractor keeps its results under a hash of the code that made them."""
    source = (ROOT / "tools" / "extract_tts_text.py").read_text(encoding="utf-8")
    assert "ink_note_marks.py" in source.split("def _compute_pipeline_hash")[1].split("\ndef ")[0]
