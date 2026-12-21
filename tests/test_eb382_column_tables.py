"""EB-382 D4: a ruled table in a book read by the column path comes out as a table, where it is printed.

A PDF whose pages are laid out in two columns is read by the PyMuPDF column path. That path could detect tables
(page.find_tables(), SCRUM-300), but only behind the --pymupdf-tables pilot switch, so a column book's tables came
out as paragraphs with their cells run together: "Physical NICs 100 Gb Ethernet ports 4 ..." (vSphere, 11 tables).
With the switch on, every table of a page was put before the page's text, whatever its place on the page.

The tests draw a ten-page two-column book. Page 8 has a ruled table in its left column, with text above and below.
find_tables() looks for grid lines in the page's vector graphics (its default "lines" strategy), so the table is
drawn with lines; a page without any drawing cannot hold one.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text  # noqa: E402
from extract_tts_text import extract_with_pdfminer_html, format_paragraphs_as_html  # noqa: E402

fitz = pytest.importorskip("fitz")

LEFT = (50, 280)
RIGHT = (315, 545)
PROSE = ("The survey asked each household how often traffic noise woke them at night and how they felt about the "
         "people who caused it, and the answers were recorded on a five point scale for later analysis.")
ABOVE = "Before the table the left column explains how the sample was drawn from the four districts of the city."
BELOW = "After the table the left column goes on to discuss what the figures show about sensitivity to noise."
RIGHT_TEXT = "The right column of the table page carries on with the discussion of the methods and their limits."
CELLS = [["Group", "Count", "Share"], ["Male", "200", "42.3"], ["Female", "273", "57.7"], ["Total", "473", "100.0"]]


def _quiet(_msg: str) -> None:
    pass


def _column_prose(page, x: tuple[float, float], y0: float, y1: float, text: str) -> None:
    page.insert_textbox(fitz.Rect(x[0], y0, x[1], y1), text, fontsize=10, fontname="helv")


def _ruled_table(page, x0: float, y0: float, cells: list[list[str]], col_w: float = 70, row_h: float = 18,
                 baseline: float = 13, caption: str | None = None) -> float:
    """A caption, if given, is a first row across the whole table: the inner rules start below it."""
    if caption:
        cells = [[caption] + [""] * (len(cells[0]) - 1)] + cells
    rows, cols = len(cells), len(cells[0])
    for r in range(rows + 1):
        page.draw_line((x0, y0 + r * row_h), (x0 + cols * col_w, y0 + r * row_h), width=0.8)
    for c in range(cols + 1):
        top = y0 + row_h if caption and 0 < c < cols else y0
        page.draw_line((x0 + c * col_w, top), (x0 + c * col_w, y0 + rows * row_h), width=0.8)
    for r, row in enumerate(cells):
        for c, text in enumerate(row):
            page.insert_text((x0 + c * col_w + 4, y0 + r * row_h + baseline), text, fontsize=9, fontname="helv")
    return y0 + rows * row_h


def _frame(page, x0: float, y0: float, x1: float, y1: float) -> None:
    """A box round the whole text area with one rule down the middle: one row, two cells, no table."""
    page.draw_rect(fitz.Rect(x0, y0, x1, y1), width=0.8)
    page.draw_line(((x0 + x1) / 2, y0), ((x0 + x1) / 2, y1), width=0.8)


def _book(tmp_path: Path, *, table: bool = True, frame: bool = False, table_y: float = 150,
          row_h: float = 18, baseline: float = 13, caption: str | None = None) -> Path:
    doc = fitz.open()
    for n in range(1, 11):
        page = doc.new_page(width=595, height=842)
        if n == 8 and table:
            _column_prose(page, LEFT, table_y - 90, table_y - 10, ABOVE)
            bottom = _ruled_table(page, LEFT[0], table_y, CELLS, row_h=row_h, baseline=baseline, caption=caption)
            if bottom + 120 < 842:
                _column_prose(page, LEFT, bottom + 20, bottom + 120, BELOW)
            _column_prose(page, RIGHT, 60, 200, RIGHT_TEXT)
        else:
            _column_prose(page, LEFT, 60, 400, f"{PROSE} (page {n}, left)")
            _column_prose(page, RIGHT, 60, 400, f"{PROSE} (page {n}, right)")
        if n == 4 and frame:
            _frame(page, 40, 50, 555, 410)
    path = tmp_path / "columns.pdf"
    doc.save(path)
    doc.close()
    return path


def _texts(paras: list[dict]) -> list[str]:
    return [p.get("raw_html") if p.get("is_raw_html") else p.get("text", "") for p in paras
            if not p.get("is_page_marker")]


def _index(texts: list[str], needle: str) -> int:
    hits = [i for i, t in enumerate(texts) if needle in re.sub(r"\s+", " ", t)]
    assert hits, f"{needle!r} not found"
    return hits[0]


def test_the_book_is_read_by_the_column_path(tmp_path: Path) -> None:
    log: list[str] = []
    extract_with_pdfminer_html(str(_book(tmp_path)), log.append)
    assert any("[EXTRACTION_PATH] pymupdf_columns" in line for line in log)


def test_a_ruled_table_in_a_column_book_becomes_a_table(tmp_path: Path) -> None:
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path)), _quiet)
    tables = [p["raw_html"] for p in paras if p.get("is_raw_html")]
    assert len(tables) == 1
    assert tables[0].count("<tr") == 4
    for cell in ("Female", "273", "57.7"):
        assert f">{cell}<" in tables[0]


def test_a_cell_of_a_tightly_set_table_holds_only_its_own_text(tmp_path: Path) -> None:
    """Sarker sets its tables in 9 pt type on 12 pt rows, so the box of each line reaches over the rules into the rows
    above and below. A cell holds the letters whose middle is inside it, not every letter that touches it: taking
    those printed "Female Sleep duration" for "Female", and the next row's label again in its own row."""
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path, row_h=12, baseline=9)), _quiet)
    tables = [p["raw_html"] for p in paras if p.get("is_raw_html")]
    assert len(tables) == 1
    assert re.findall(r"<t[hd]>(.*?)</t[hd]>", tables[0]) == [cell for row in CELLS for cell in row]


def test_a_caption_across_the_table_keeps_the_column_count(tmp_path: Path) -> None:
    """A row that spans the table (Sarker's captions) is one cell and two merged ones: it stays three cells wide."""
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path, caption="Table 1 Households")), _quiet)
    tables = [p["raw_html"] for p in paras if p.get("is_raw_html")]
    assert len(tables) == 1
    rows = [re.findall(r"<t[hd]>(.*?)</t[hd]>", row) for row in re.findall(r"<tr>(.*?)</tr>", tables[0], re.S)]
    assert rows[0] == ["Table 1 Households", "", ""]
    assert rows[1:] == CELLS


def test_the_table_cells_are_not_also_paragraphs(tmp_path: Path) -> None:
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path)), _quiet)
    plain = [p.get("text", "") for p in paras if not p.get("is_raw_html")]
    assert not any("Female" in t for t in plain)


def test_the_table_stands_where_it_is_printed(tmp_path: Path) -> None:
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path)), _quiet)
    texts = _texts(paras)
    above, table, below = _index(texts, "Before the table"), _index(texts, "<table"), _index(texts, "After the table")
    right = _index(texts, "The right column of the table page")
    assert above < table < below < right


def test_a_table_at_the_foot_of_a_column_is_not_taken_for_a_footnote(tmp_path: Path) -> None:
    """The column path puts a column block in the bottom 15% of the page with the footnotes, after both columns."""
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path, table_y=730)), _quiet)
    texts = _texts(paras)
    assert _index(texts, "Before the table") < _index(texts, "<table") < _index(texts, "The right column of the table page")


def test_the_table_reaches_the_html(tmp_path: Path) -> None:
    paras, body = extract_with_pdfminer_html(str(_book(tmp_path)), _quiet)
    result = format_paragraphs_as_html(paras, body, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    table = re.search(r"<table.*?</table>", html, re.S)
    assert table and ">Female<" in table.group(0)


def test_a_one_row_frame_round_the_text_is_not_a_table(tmp_path: Path) -> None:
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path, table=False, frame=True)), _quiet)
    assert not any(p.get("is_raw_html") for p in paras)
    assert any("(page 4, left)" in t for t in _texts(paras))


def test_a_page_without_drawings_is_not_searched_for_tables(tmp_path: Path, monkeypatch) -> None:
    searched: list[int] = []
    original = fitz.Page.find_tables

    def counting(self, *args, **kwargs):
        searched.append(self.number + 1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(fitz.Page, "find_tables", counting)
    paras, _ = extract_with_pdfminer_html(str(_book(tmp_path)), _quiet)
    assert any(p.get("is_raw_html") for p in paras)
    assert searched == [8]
