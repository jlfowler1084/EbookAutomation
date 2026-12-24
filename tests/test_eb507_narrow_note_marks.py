"""EB-507: footnote marks that a scan's text layer gives no smaller type, told by how narrow they are.

A scanner's software put its hidden text down in one font. It gave every letter one height, so that a raised footnote mark
came out as a plain figure ("river.1"), but it fitted the width to the print: a mark is about 0.6 to 0.8 times as wide as the
same figure in the text. A narrow figure right behind a word is a mark when its footnote stands lower on the page.

Only a book in which nearly all of its narrow figures have their footnote is read this way: elsewhere (tables, other type)
narrow says nothing.

Every book here is invented.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import fitz
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import extract_tts_text as ett  # noqa: E402
from test_pipeline import note_link_faults  # noqa: E402

HOUSES = ["mill", "bridge", "barn", "church", "school", "forge", "inn", "tower", "well", "gate", "farm"]
NARROW = 0.7


def _quiet(_message: str) -> None:
    pass


def _key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _write(page: fitz.Page, y: float, words: str, x: float = 72, narrow: float = NARROW, size: float = 11) -> float:
    """One line; what stands between two ^ is set narrow, at the height of the rest. Returns where the line ends."""
    for k, part in enumerate(words.split("^")):
        squeeze = narrow if k % 2 else 1
        point = fitz.Point(x, y)
        page.insert_text(point, part, fontsize=size, fontname="tiro", morph=(point, fitz.Matrix(squeeze, 1)))
        x += squeeze * fitz.get_text_length(part, fontname="tiro", fontsize=size)
    return x


def _scan(path: Path, *pages: tuple[list[str], list[str]], narrow: float = NARROW) -> str:
    """A PDF whose pages have these lines of text and, at the foot, these footnotes."""
    doc = fitz.open()
    for text, notes in pages:
        page = doc.new_page()
        for k, words in enumerate(text):
            _write(page, 80 + 18 * k, words, narrow=narrow)
        for k, words in enumerate(notes):
            _write(page, 640 + 18 * k, words, narrow=narrow)
    doc.save(path)
    doc.close()
    return str(path)


def _house(name: str) -> tuple[list[str], list[str]]:
    """A page with two marks and their footnotes, and two plain figures that have the numbers of the footnotes."""
    return ([f"The {name} stood by the river.^1^ In 1834 it burned", f"for 2 days.^2^ So the {name} was sold to 1 man."],
            [f"1 Parish book of the {name}.", f"2 Letter about the {name}."])


PLAIN = [_house(name) for name in HOUSES[:10]]      # 20 marks: just enough


def _marks(path: str) -> list[tuple[int, int, str, str]]:
    """(page, number, last letters before the mark, first letters of its footnote)"""
    found = ett._read_narrow_note_marks(path, _quiet)
    assert all(m["attached"] and m["note_page"] == m["page"] for m in found)
    return [(m["page"], m["num"], m["before"][-8:], m["behind"][:10]) for m in found]


def _of_page(number: int, path: str) -> list[tuple[int, str, str]]:
    return [found for page, *found in map(list, _marks(path)) if page == number]


# ---- 1. which figure is a mark ---------------------------------------------------------------------------------------

def test_a_narrow_figure_with_its_footnote_below_is_a_mark(tmp_path) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN)
    assert _marks(path) == [found for page in range(1, 11) for found in
                            ((page, 1, "theriver", "parishbook"), (page, 2, "for2days", "letterabou"))]
    first = ett._read_narrow_note_marks(path, _quiet)[0]
    assert first == {"page": 1, "num": 1, "before": _key("The mill stood by the river."), "attached": True, "note_page": 1,
                     "behind": _key("Parish book of the mill. 2 Letter about the mill.")}


@pytest.mark.parametrize("words", [
    "They sold the oak3 in the spring of that year.",           # as wide as any figure
    "They sold the oak ^3^ in the spring.",                     # apart from the word
    "They sold the oak (^3^) in the spring.",                   # in brackets
    "They sold the oak [^3^] in the spring.",
    "^3^ oaks were sold in the spring.",                        # the first of its line
    "They sold the oak.^4^ Nobody saw it.",                     # no such footnote, only a leaf 4
    "They sold the oak.^33^ Nobody saw it.",                    # one figure of a longer number
    "They sold the oak.^1^2 Nobody saw it.",
    "They sold the oak.^3333^ Nobody saw it.",
])
def test_no_other_figure_is_one(tmp_path, words) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN, ([words], ["3 Deed in the town hall, leaf 4 of it.", "12 Bill of sale.",
                                                           "333 Letter of the miller."]))
    assert _of_page(11, path) == []
    assert len(_marks(path)) == 20


@pytest.mark.parametrize(("narrow", "is_one"), [(0.84, True), (0.9, False)])
def test_how_narrow_a_mark_is(tmp_path, narrow, is_one) -> None:
    """In the one book measured the marks went up to 0.85 of the usual width, the figures of the text began at 0.87, all
    but a few of them at 0.92."""
    path = _scan(tmp_path / "book.pdf", *PLAIN, *(([f"Behind the {name} lay 12 fields and 21 oaks."], []) for name in HOUSES),
                 narrow=narrow)
    assert len(_marks(path)) == (20 if is_one else 0)


def test_every_figure_has_its_own_usual_width(tmp_path) -> None:
    """In many a type the 1 is narrower than the others: here every 1 of the book is."""
    pages = [([f"The {name} had shelf K^1^ in 2030, 2040 and 2050."], [f"^1^ Parish book of the {name}."]) for name in HOUSES * 2]
    assert _marks(_scan(tmp_path / "book.pdf", *pages)) == []


def test_a_few_stretched_figures_do_not_change_the_usual_width(tmp_path) -> None:
    doc = fitz.open(_scan(tmp_path / "book.pdf", *PLAIN, (["They sold the oak1 and the ash2 in spring."],
                                                          ["1 Deed in the town hall.", "2 Bill of sale."])))
    _write(doc[10], 200, "^The year 1212^", narrow=1.6)
    doc.save(tmp_path / "stretched.pdf")
    doc.close()
    assert len(_marks(str(tmp_path / "stretched.pdf"))) == 20


def test_a_number_of_two_figures_is_read_whole(tmp_path) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN, (["They sold the oak.^12^ Nobody saw it."],
                                                 ["2 Letter of the miller.", "12 Deed in the town hall."]))
    assert _of_page(11, path) == [[12, "ldtheoak", "deedinthet"]]


def test_a_stray_sign_under_the_mark_is_none(tmp_path) -> None:
    """The text layer had the 1 of the first note once more on the spot of the mark 2, with a space on that spot too."""
    path = Path(_scan(tmp_path / "book.pdf", *PLAIN, (["They sold the oak.^1^"], ["1 Deed in the town hall.", "2 Bill of sale."])))
    doc = fitz.open(path)
    x = _write(doc[10], 98, "Nobody saw it burn.")
    for sign in ("^1^", "^ ^", "^2^"):
        _write(doc[10], 98, sign, x=x)
    doc.save(tmp_path / "stray.pdf")
    doc.close()
    assert [(num, note) for num, _, note in _of_page(11, str(tmp_path / "stray.pdf"))] == [(1, "deedinthet"), (2, "billofsale")]


def test_a_wide_space_behind_the_mark_is_no_sign_on_its_spot(tmp_path) -> None:
    """In a line set to both margins; the text layer stretches the spaces."""
    doc = fitz.open(_scan(tmp_path / "book.pdf", *PLAIN, (["They sold the barn."], ["1 Deed in the town hall."])))
    x = _write(doc[10], 98, "They sold the oak.^1^")
    _write(doc[10], 98, "Nobody saw it.", x=_write(doc[10], 98, "^ ^", x=x, narrow=8))
    doc.save(tmp_path / "wide.pdf")
    doc.close()
    assert _of_page(11, str(tmp_path / "wide.pdf")) == [[1, "ldtheoak", "deedinthet"]]


# ---- 2. which line is its footnote -----------------------------------------------------------------------------------

def test_the_lowest_line_with_the_number_is_the_footnote(tmp_path) -> None:
    """A numbered list in the text stands between the mark and its footnote."""
    path = _scan(tmp_path / "book.pdf", *PLAIN, (["They sold the oak.^1^ This is why:", "1. The roof was bad.", "2) Rain came in."],
                                                 ["1 Deed in the town hall."]))
    assert _of_page(11, path) == [[1, "ldtheoak", "deedinthet"]]


@pytest.mark.parametrize(("way", "other"), [("", "."), ("", ")"), (".", ""), (")", ".")])
def test_a_line_written_another_way_than_the_footnotes_is_none(tmp_path, way, other) -> None:
    """The number of the footnote was lost ("Deed in the town hall."), and a list or a subheading has it too."""
    pages = [(text, [note[0] + way + note[1:] for note in notes]) for text, notes in PLAIN]
    path = _scan(tmp_path / "book.pdf", *pages, (["They sold the oak.^1^ Nobody saw it.", f"1{other} The roof was bad."],
                                                 ["Deed in the town hall."]))
    assert _of_page(11, path) == []
    assert len(_marks(path)) == 20


def test_a_speck_before_the_number_of_the_footnote_does_not_hide_it(tmp_path) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN, (["They sold the oak.^1^ Nobody saw it."], ["' 1 Deed in the town hall."]))
    assert _of_page(11, path) == [[1, "ldtheoak", "deedinthet"]]


def test_a_line_above_the_mark_is_not_its_footnote(tmp_path) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN, (["1 man was asked.", "They sold the oak.^1^ Nobody saw it."], ["2 Bill of sale."]))
    assert _of_page(11, path) == []


def test_a_page_number_at_the_foot_is_no_footnote(tmp_path) -> None:
    """Whether it comes last in the file, or first with the text of the page behind it."""
    doc = fitz.open(_scan(tmp_path / "book.pdf", *PLAIN))
    for first in (True, False):
        page = doc.new_page()
        for y, words in sorted([(800, "3"), (80, "They sold the oak.^3^ Nobody saw it.")], reverse=first):
            _write(page, y, words)
    doc.save(tmp_path / "numbered.pdf")
    doc.close()
    assert len(_marks(str(tmp_path / "numbered.pdf"))) == 20


# ---- 3. the marks of a page count up --------------------------------------------------------------------------------

@pytest.mark.parametrize(("marks", "kept"), [
    ("123", "123"),
    ("13", "13"),           # the 2 could not be read
    ("112", "2"),           # "chapter 16, I will" was read as "16,1 will"
    ("213", "3"),
    ("121", ""),
])
def test_marks_that_do_not_count_up_are_not_guessed_at(tmp_path, marks, kept) -> None:
    path = _scan(tmp_path / "book.pdf", *PLAIN, ([f"They sold the {name}.^{num}^ Nobody saw it." for name, num in zip(HOUSES, marks)],
                                                 ["1 Deed in the town hall.", "2 Bill of sale.", "3 Letter of the miller."]))
    assert "".join(str(num) for num, *_ in _of_page(11, path)) == kept


# ---- 4. in which books ----------------------------------------------------------------------------------------------

def test_a_few_narrow_figures_are_no_sign(tmp_path) -> None:
    text, notes = PLAIN[9]
    assert _marks(_scan(tmp_path / "book.pdf", *PLAIN[:9], (text[:1], notes))) == []


@pytest.mark.parametrize(("without", "count"), [(2, 20), (3, 0)])
def test_nearly_all_narrow_figures_have_their_footnote(tmp_path, without, count) -> None:
    """In the tables of other books a narrow figure means nothing, and some have a line with their number below them."""
    path = _scan(tmp_path / "book.pdf", *PLAIN, ([f"The {name} had oak^{k + 5}^ and ash." for k, name in enumerate(HOUSES[:without])]
                                                 + ["In 1756, 1765 and 1567 there was no oak."], []))
    assert len(_marks(path)) == count


def test_raised_marks_in_small_type_are_not_narrow(tmp_path) -> None:
    """A book made by a computer: the mark is smaller, and its width goes with its height."""
    doc = fitz.open()
    for name in HOUSES:
        page = doc.new_page()
        for num, words, y in (("1", f"The {name} stood by the river.", 80), ("2", "It burned in 1811 and in 1822.", 98)):
            _write(page, y - 4, num, x=_write(page, y, words), size=7)
        _write(page, 640, f"1 Parish book of the {name}.")
        _write(page, 658, f"2 Letter about the {name}.")
    doc.save(tmp_path / "book.pdf")
    doc.close()
    assert _marks(str(tmp_path / "book.pdf")) == []


def test_a_file_that_cannot_be_read_gives_no_marks_and_a_warning(tmp_path) -> None:
    broken = tmp_path / "book.pdf"
    broken.write_bytes(b"no pdf at all")
    said: list[str] = []
    assert ett._read_narrow_note_marks(str(broken), said.append) == []
    assert any("[WARN]" in m for m in said)


def test_only_a_pdf_is_read(tmp_path) -> None:
    path = Path(_scan(tmp_path / "book.pdf", *PLAIN))
    assert ett._read_narrow_note_marks(str(path.rename(tmp_path / "book.epub")), _quiet) == []


# ---- 5. beside the PDF's own links ----------------------------------------------------------------------------------

def test_the_pdfs_own_link_decides_where_there_is_one(tmp_path) -> None:
    """The link of mark 1 on page 1 leads to a note at the back; the mark is not read a second time by its width."""
    doc = fitz.open(_scan(tmp_path / "book.pdf", *PLAIN, (["Notes", "1 Report to the council."], [])))
    page = doc[0]
    page.insert_link({"kind": fitz.LINK_GOTO, "from": page.search_for("1")[0], "page": 10, "to": fitz.Point(72, 90)})
    doc.save(tmp_path / "linked.pdf")
    doc.close()
    notes = [(m["page"], m["num"], m["note_page"]) for m in ett._read_note_marks(str(tmp_path / "linked.pdf"), _quiet)]
    assert sorted(notes) == sorted([(1, 1, 11), (1, 2, 1)] + [(page, num, page) for page in range(2, 11) for num in (1, 2)])


# ---- 6. a whole book ------------------------------------------------------------------------------------------------

def _whole_book(path: Path, narrow: float) -> Path:
    """Eleven pages of four paragraphs with a mark in the first two, and two footnotes; every letter is 11 pt high."""
    doc = fitz.open()
    for n, name in enumerate(HOUSES):
        page = doc.new_page()
        for block in range(4):
            y = 90 + 90 * block
            for k, words in enumerate((f"In the spring of {1801 + 10 * n + block} they counted the oaks behind the {name},",
                                       "all along the river and up into the hills, and they wrote",
                                       "down what they found in the book of the parish, where")):
                _write(page, y + 14 * k, words)
            mark = f"^{block + 1}^" if block < 2 else ""
            _write(page, y + 42, f"it can be read by any man who asks for shelf {'abcd'[block]} of the {name}.{mark}", narrow=narrow)
        _write(page, 640, f"1 Parish book of the {name}, leaf {n + 3}, where the count is given.")
        _write(page, 658, f"2 Letter about the {name}, leaf {n + 5}, in the town hall.")
    doc.save(path)
    doc.close()
    return path


def _converted(tmp_path: Path, narrow: float) -> tuple[str, list[str]]:
    said: list[str] = []
    ett.process_kindle_html(str(_whole_book(tmp_path / "book.pdf", narrow)), str(tmp_path / "book.html"), said.append,
                            no_cache=True, extract_images=False)
    return (tmp_path / "book.html").read_text(encoding="utf-8"), said


def test_a_converted_scan_links_every_mark_to_the_footnote_on_its_page(tmp_path) -> None:
    out, said = _converted(tmp_path, NARROW)
    assert note_link_faults(out) == ([], [])
    led = []
    for m in re.finditer(r'(\w+)\.<sup><a id="noteref_[^"]*" href="#([^"]*)">(\d)</a></sup>', out):
        note = re.sub(r"<[^>]*>", "", out[out.index(f'<a id="{m[2]}"></a>'):][:200])
        led.append((m[1], m[3], re.match(r"(\d) \w+ \w+ (?:of )?the (\w+)", note).groups()))
    assert led == [(name, num, (num, name)) for name in HOUSES for num in "12"]
    assert out.count("<sup>") == 22, "no year and no leaf is raised"
    assert any("22 footnote marks" in m and "EB-507" in m for m in said)


def test_figures_of_the_usual_width_stay_as_they_are(tmp_path) -> None:
    out, said = _converted(tmp_path, 1)
    assert "<sup>" not in out and "of the mill.1" in out
    assert not any("EB-507" in m for m in said)
