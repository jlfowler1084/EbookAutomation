"""EB-476: a title printed over two columns stands above them, and a title that the running headers repeat is kept.

Fate of Empires sets each essay's title at 19.4 pt over both columns and repeats it at 9.8 pt at the head of the pages
that follow. Two rules lost the titles:

1. The column extractor puts a block in the left or the right column by its middle. A centred title's middle is a hair
   to one side of the page's, so "Introduction" came out after the whole left column.
2. A2 marks every copy of a line that repeats on enough pages, and the title is one copy: "The Fate of Empires" and
   "Search for Survival" were dropped as running headers. So were three titles in other books of the kit (a chapter of
   Israelology, a part of Unholy, the article title of someAuthor). The copy kept is the first one, when its type is
   larger than the body's and than every other copy's. Pegis, a scan whose header copies differ in size, has 126
   larger ones, and none is the first.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

WIDTH, HEIGHT = 595, 842
MIDDLE = WIDTH / 2
LEFT, RIGHT, COLUMN = 70, 310, 215          # the columns' left edges and their width
BODY = 10.5


def _quiet(_message: str) -> None:
    pass


def _column(page, x: float, top: float, token: str, lines: int = 40) -> None:
    text = " ".join(f"{token}{i:02d} plain words of the essay that run on" for i in range(1, lines // 2))
    rest = page.insert_textbox(fitz.Rect(x, top, x + COLUMN, 780), text, fontsize=BODY, fontname="helv")
    assert rest >= 0, "the column's text does not fit"


def _centred(page, y: float, text: str, size: float, shift: float = 0.0, middle: float = MIDDLE) -> None:
    x = middle - fitz.get_text_length(text, fontname="helv", fontsize=size) / 2 + shift
    page.insert_text((x, y), text, fontsize=size, fontname="helv")


def _extract(tmp_path: Path, draw, pages: int = 1) -> list[dict]:
    doc = fitz.open()
    for n in range(1, pages + 1):
        draw(doc.new_page(width=WIDTH, height=HEIGHT), n)
    path = tmp_path / "book.pdf"
    doc.save(str(path))
    doc.close()
    paras, _body = ett._extract_html_with_pymupdf_columns(str(path), _quiet)
    return paras


def _order(paras: list[dict]) -> list[str]:
    """The first word of each paragraph, each word once."""
    words = [p["text"].split()[0] for p in paras if not p.get("is_page_marker")]
    return list(dict.fromkeys(re.sub(r"\d+$", "", w) for w in words))


# ── 1. where a title over both columns comes out ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shift", [4.0, -4.0])
def test_a_title_over_both_columns_comes_before_them(tmp_path, shift):
    def draw(page, _n):
        _centred(page, 148, "Introduction", 19.5, shift)
        _column(page, LEFT, 180, "L")
        _column(page, RIGHT, 180, "R")
    assert _order(_extract(tmp_path, draw)) == ["Introduction", "L", "R"]


def test_lines_across_the_page_under_the_title_stay_under_it(tmp_path):
    def draw(page, _n):
        _centred(page, 120, "Introduction", 19.5, 4)
        page.insert_textbox(fitz.Rect(60, 140, 540, 175), "Summary " + "in full measure across the page " * 5,
                            fontsize=BODY, fontname="helv")
        _column(page, LEFT, 200, "L")
        _column(page, RIGHT, 200, "R")
    assert _order(_extract(tmp_path, draw)) == ["Introduction", "Summary", "L", "R"]


def test_a_heading_over_the_right_column_stays_in_it(tmp_path):
    def draw(page, _n):
        _centred(page, 148, "Causes", 14, middle=RIGHT + COLUMN / 2)
        _column(page, LEFT, 120, "L")
        _column(page, RIGHT, 180, "R")
    assert _order(_extract(tmp_path, draw)) == ["L", "Causes", "R"]


@pytest.mark.parametrize("edge", [302, 290])
def test_the_short_last_line_of_a_paragraph_at_the_top_of_the_right_column_stays_in_it(tmp_path, edge):
    """A commentary's columns: the right one opens with the end of a paragraph, "43:18-27.", a hair higher than the
    left one's first line. The line starts where the column starts, so its middle is near the page's. On a scan set off
    the middle the column can start on the other side of it (290)."""
    def draw(page, _n):
        _column(page, LEFT - 20, 120, "L")
        page.insert_text((edge, 117), "43:18-27.", fontsize=BODY, fontname="helv")
        _column(page, edge, 150, "R")
    assert _order(_extract(tmp_path, draw)) == ["L", "43:18-27.", "R"]


def test_a_centred_line_lower_on_the_page_keeps_its_old_place(tmp_path):
    """Only what stands above the columns moves: a line set between them further down is not looked at."""
    def draw(page, _n):
        _column(page, LEFT, 120, "L", lines=20)
        _column(page, RIGHT, 120, "R", lines=20)
        _centred(page, 600, "Interlude", 14, 4)
    assert _order(_extract(tmp_path, draw)) == ["L", "R", "Interlude"]


def test_running_heads_over_the_columns_are_still_dropped(tmp_path):
    """Three pages: too few for A2, so only the column extractor's own rule, which reads its marks, can drop them."""
    def draw(page, n):
        _centred(page, 80, "Letters of a Clerk", 9.8, 4)
        _column(page, LEFT, 110, f"L{n}x")
        _column(page, RIGHT, 110, f"R{n}x")
    html = ett.format_paragraphs_as_html(_extract(tmp_path, draw, pages=3), BODY, [], _quiet)[0]
    assert html.count("Letters of a Clerk") == 1      # its first copy is kept, as before


# ── 2. the title that the running headers repeat ────────────────────────────────────────────────────────────

def _marker(page: int) -> dict:
    return {"text": "", "font_size": 0, "is_bold": False, "is_italic": False, "is_centered": False,
            "is_all_caps": False, "page_number": page, "line_count": 0, "char_count": 0, "is_page_marker": True}


def _para(text: str, page: int, size: float = BODY, centred: bool = False) -> dict:
    return {"text": text, "font_size": size, "is_bold": False, "is_italic": False, "is_centered": centred,
            "is_all_caps": text == text.upper(), "page_number": page, "line_count": 1, "char_count": len(text),
            "is_page_marker": False}


def _book(copies: dict[int, float], text: str = "The Fate of Empires", pages: int = 30) -> list[dict]:
    """Body text on every page; ``copies`` gives the pages where ``text`` stands at the head, and its type size."""
    out = []
    for n in range(1, pages + 1):
        out.append(_marker(n))
        if n in copies:
            out.append(_para(text, n, copies[n], centred=True))
        out.append(_para(f"Page {n} opens with a plain sentence that has words enough to be read as body text.", n))
    return out


def _kept(paras: list[dict], text: str = "The Fate of Empires") -> list[int]:
    ett._mark_a2_running_headers(paras, _quiet, BODY)
    return [p["page_number"] for p in paras if p["text"] == text and not p.get("_is_a2_running_header")]


HEADERS = {n: 10.0 for n in range(5, 28)}


def test_the_title_the_headers_repeat_is_not_marked():
    assert _kept(_book({4: 19.5, **HEADERS})) == [4]


@pytest.mark.parametrize("why, copies", [
    ("no larger copy", {4: 10.0, **HEADERS}),
    ("the first copy is larger than the headers but no larger than body type (Kass)", {4: BODY, **{n: 7.0 for n in HEADERS}}),
    ("the larger copy is not the first (Pegis)", {4: 10.0, **HEADERS, 12: 19.5}),
    ("larger copies all along (Pegis)", {n: 13.5 if n % 3 == 1 else 9.0 for n in range(4, 28)}),
])
def test_every_copy_is_still_marked_when(why, copies):
    assert _kept(_book(copies)) == [], why


def test_the_title_is_not_marked_when_its_headers_carry_page_numbers():
    paras = _book({4: 19.5})
    for p in [q for q in paras if q.get("is_page_marker") and 5 <= q["page_number"] < 28]:
        n = p["page_number"]
        paras.insert(paras.index(p) + 1, _para(f"The Fate of Empires {n - 3}", n, 10.0))
    assert _kept(paras) == [4]


def test_the_title_is_the_heading_not_the_title_page_that_names_it():
    """The title page, two pages before, prints the same words. One heading per text within 50 pages: that was the
    first, so the contents led to the title page and the essay had no heading."""
    paras = _book({4: 19.5, **HEADERS})
    paras.insert(paras.index(next(p for p in paras if p["page_number"] == 2)) + 1,
                 _para("THE FATE OF EMPIRES", 2, 19.5, centred=True))
    paras.insert(paras.index(next(p for p in paras if p["page_number"] == 3)) + 1,
                 _para("Introduction", 3, 19.5, centred=True))
    html = ett.format_paragraphs_as_html(paras, BODY, [], _quiet)[0]
    page_4 = html.split('id="page_4"')[1].split('id="page_5"')[0]
    assert re.search(r"<h1[^>]*>The Fate of Empires</h1>", page_4)
    assert len(re.findall("The Fate of Empires", html)) == 1
    assert "<p>THE FATE OF EMPIRES</p>" in html
