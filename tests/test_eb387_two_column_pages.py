"""EB-387: a page set in two columns, in a book read single-column, comes out left column then right column.

Column routing is decided per book from 8 sample pages (``detect_column_layout``): a book goes to the column extractor
when 60% or more of them show two columns. A book with fewer two-column pages was read single-column, and its lines were
put in order by height alone, so each two-column page came out with its columns interleaved line by line (Schurer,
History of the Jewish People 3.ii: 3 of 8 samples, and its index, pp.212-334, read across both columns).

The tests draw books with PyMuPDF and read them with ``extract_with_pdfminer_html``. Every printed line carries a token
(a letter for its part of the page, the page number and the line number), so the order of the tokens in the
paragraphs is the reading order. The negative anchors keep the order by height that the extractor gave before: a
narrow text set beside a figure (ImageNet's shape), a two-column table or a short two-column list inside single-column
prose. A book routed to the column extractor is read by it, as before.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

WIDTH, HEIGHT = 432, 648           # a 6 x 9 in book page
MARGIN = 54
LEFT = (54, 204)                   # the two columns of an index page, with a 14 pt gutter
RIGHT = (218, 378)
TOKEN = re.compile(r"\b([A-Z])(\d{3})x(\d{2})\b")

PROSE = "the quick brown fox jumps over the lazy dog while the"           # fills the 324 pt measure
ENTRY = ("Acorn, harvest, 12", "Almond, orchards, 34", "Anchor, harbour, 5", "Anvils, smithy, 78",
         "Aqueduct, water, 90", "Arbor, garden, 23")


def _quiet(_msg: str) -> None:
    pass


def _line(page, x: float, y: float, text: str, size: float = 10, limit: float | None = None) -> None:
    if limit is not None:
        assert fitz.get_text_length(text, fontname="helv", fontsize=size) <= limit - x, text
    page.insert_text((x, y), text, fontname="helv", fontsize=size)


PROSE_LINES = 30


def _prose_page(page, n: int, lines: int = PROSE_LINES, top: float = 80) -> None:
    for i in range(1, lines + 1):
        _line(page, MARGIN, top + (i - 1) * 14, f"S{n:03d}x{i:02d} {PROSE}", limit=WIDTH - MARGIN)


def _index_page(page, n: int, lines: int = 30, size: float = 9, top: float = 80, leading: float = 12,
                intro: int = 0, margin_y: float | None = None, mark: bool = False) -> None:
    """A running head (a title in the middle, the folio at the outer edge), an optional intro across the page, then
    two columns of entries, some with a turned-over line indented as an index sets it. With ``margin_y``, a line in
    small type in the outer margin at that height, outside the width of the column beside or above it (a footer, or
    a scan's mark at the edge of the page); with ``mark``, a short rule in the middle of the foot margin, across the
    line of the gutter."""
    folio_x = RIGHT[1] - 20 if n % 2 else LEFT[0]
    _line(page, 180, 50, f"H{n:03d}x01 Index", size)
    _line(page, folio_x, 50, f"F{n:03d}x01", size)
    if margin_y is not None:
        _line(page, RIGHT[1] + 6 if n % 2 else 6, margin_y, f"G{n:03d}x01 Index", 6,
              limit=WIDTH if n % 2 else LEFT[0] - 4)
    if mark:
        page.draw_line(fitz.Point(190, HEIGHT - 10), fitz.Point(230, HEIGHT - 10), width=0.5)
    for i in range(1, intro + 1):
        _line(page, MARGIN, top + (i - 1) * leading, f"I{n:03d}x{i:02d} {PROSE}", size, limit=WIDTH - MARGIN)
    top += intro * leading + (leading if intro else 0)
    for side, (x0, x1) in (("A", LEFT), ("B", RIGHT)):
        for i in range(1, lines + 1):
            indent = 10 if i % 4 == 0 else 0
            _line(page, x0 + indent, top + (i - 1) * leading, f"{side}{n:03d}x{i:02d} {ENTRY[i % len(ENTRY)]}", size,
                  limit=x1)


def _index_book(tmp_path: Path, prose_pages: int = 60, index_pages: int = 40, intro: int = 5, **index_kw) -> Path:
    """Pages of prose, then pages set in two columns, the first of them with an intro across the page. With 60 and
    40, 3 of the 8 pages detect_column_layout samples are in two columns, so the book is read single-column, as
    Schurer's was (with 8 and 2, 2 of 5)."""
    doc = fitz.open()
    for n in range(1, prose_pages + index_pages + 1):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n <= prose_pages:
            _prose_page(page, n)
        else:
            _index_page(page, n, intro=intro if n == prose_pages + 1 else 0, **index_kw)
    path = tmp_path / f"index-{prose_pages}-{index_pages}.pdf"
    doc.save(path)
    doc.close()
    return path


def _tokens_by_page(paras: list[dict]) -> dict[int, list[str]]:
    """The tokens of each page, in the order the paragraphs give them."""
    found: dict[int, list[str]] = {}
    for p in paras:
        if p.get("is_page_marker"):
            continue
        for m in TOKEN.finditer(p.get("text", "")):
            found.setdefault(int(m.group(2)), []).append(m.group(0))
    return found


def _read(path: Path, log=_quiet) -> list[dict]:
    paras, _ = ett.extract_with_pdfminer_html(str(path), log)
    return paras


@pytest.fixture(scope="module")
def index_book(tmp_path_factory):
    path = _index_book(tmp_path_factory.mktemp("eb387"))
    log: list[str] = []
    paras = _read(path, log.append)
    return path, paras, log


def test_the_book_is_read_single_column(index_book):
    _, _, log = index_book
    assert any("[EXTRACTION_PATH] html_extraction" in line for line in log)
    assert not any("[EXTRACTION_PATH] pymupdf_columns" in line for line in log)


def test_a_two_column_page_comes_out_left_column_then_right_column(index_book):
    _, paras, _ = index_book
    tokens = _tokens_by_page(paras)
    for n in range(62, 101):
        head = sorted([f"H{n:03d}x01", f"F{n:03d}x01"], key=lambda t: t[0] != ("F" if n % 2 == 0 else "H"))
        expected = head + [f"A{n:03d}x{i:02d}" for i in range(1, 31)] + [f"B{n:03d}x{i:02d}" for i in range(1, 31)]
        assert tokens[n] == expected, f"page {n}"


def test_a_head_and_an_intro_across_the_page_come_before_the_columns(index_book):
    """Schurer's first index page: a title, an intro set across the page, then the columns."""
    _, paras, _ = index_book
    tokens = _tokens_by_page(paras)[61]
    intro = [f"I061x{i:02d}" for i in range(1, 6)]
    assert tokens[:2] == ["H061x01", "F061x01"]
    assert tokens[2:7] == intro
    assert tokens[7:] == [f"A061x{i:02d}" for i in range(1, 31)] + [f"B061x{i:02d}" for i in range(1, 31)]


def test_the_single_column_pages_are_unchanged(index_book):
    _, paras, _ = index_book
    tokens = _tokens_by_page(paras)
    for n in range(1, 61):
        assert tokens[n] == [f"S{n:03d}x{i:02d}" for i in range(1, PROSE_LINES + 1)], f"page {n}"


def test_the_right_column_starts_a_paragraph_of_its_own(index_book):
    """The columns are grouped into paragraphs each on its own: no paragraph holds lines of both."""
    _, paras, _ = index_book
    for p in paras:
        sides = {m.group(1) for m in TOKEN.finditer(p.get("text", ""))}
        assert not {"A", "B"} <= sides, p["text"][:80]


def test_the_log_names_the_pages_read_column_by_column(index_book):
    _, _, log = index_book
    lines = [line for line in log if "EB-387" in line]
    assert lines and "40 pages" in lines[0] and "61-100" in lines[0]


def test_the_order_of_pdfminers_boxes_does_not_change_the_columns(tmp_path, monkeypatch):
    """EB-429: pdfminer hands its text boxes over in an order that changes from run to run."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=2)
    original = ett._extract_page_with_timeout

    def reversed_boxes(page_layout, timeout_seconds=30):
        elements = original(page_layout, timeout_seconds)
        return None if elements is None else list(elements)[::-1]

    as_given = [p.get("text") for p in _read(path)]
    assert _tokens_by_page(_read(path))[10][2:4] == ["A010x01", "A010x02"]    # the page is read column by column
    monkeypatch.setattr(ett, "_extract_page_with_timeout", reversed_boxes)
    assert [p.get("text") for p in _read(path)] == as_given


def test_a_column_reaching_the_foot_of_the_page_does_not_make_the_next_one_a_footnote(tmp_path):
    """Index type is smaller than the body, and a smaller line in the bottom 15% of the page is taken for a
    footnote. The left column runs into that band; the top of the right column is not a footnote for it."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=2, intro=0, lines=44)
    paras = _read(path)
    tokens = _tokens_by_page(paras)
    assert tokens[9][2:4] == ["A009x01", "A009x02"]                    # read column by column
    flagged = [p for p in paras if p.get("is_footnote")]
    assert flagged                                                      # the foot of each column, as before
    for p in flagged:
        rows = [int(m.group(3)) for m in TOKEN.finditer(p.get("text", ""))]
        assert rows and min(rows) > 30, p["text"][:80]


def test_a_mark_in_the_margin_beside_a_column_does_not_keep_the_page_in_the_order_by_height(tmp_path):
    """A line in other type in the outer margin, beside a column (a scan's mark at the edge of the page), lies outside
    the column's width, so a stretch between the two is covered by no line. It is not a gap inside the column (the
    columns of a table): Kolb's index had stayed interleaved on every other page."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=4, intro=0, margin_y=300)
    log: list[str] = []
    tokens = _tokens_by_page(_read(path, log.append))
    assert any("[EXTRACTION_PATH] html_extraction" in line for line in log)
    for n in range(9, 13):
        head = sorted([f"H{n:03d}x01", f"F{n:03d}x01"], key=lambda t: t[0] != ("F" if n % 2 == 0 else "H"))
        columns = [f"A{n:03d}x{i:02d}" for i in range(1, 31)] + [f"B{n:03d}x{i:02d}" for i in range(1, 31)]
        assert [t for t in tokens[n] if t[0] != "G"] == head + columns, f"page {n}"
        assert tokens[n].count(f"G{n:03d}x01") == 1, f"page {n}"


def test_a_footer_at_the_foot_of_the_page_is_read_after_the_columns(tmp_path):
    """A footer at the very foot of the page, in other type than the columns and outside their width, is no part of
    them: it is read after both, and the foot of the columns is their own last line. A rule beside the folio, in the
    margin under the gutter, is then below the columns and does not make the page a ruled table (Nowlin's index: 12
    of its 14 pages; Matthes, Sileika and Formation: every other page)."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=4, intro=0, margin_y=643, mark=True)
    log: list[str] = []
    tokens = _tokens_by_page(_read(path, log.append))
    assert any("[EXTRACTION_PATH] html_extraction" in line for line in log)
    for n in range(9, 13):
        head = sorted([f"H{n:03d}x01", f"F{n:03d}x01"], key=lambda t: t[0] != ("F" if n % 2 == 0 else "H"))
        columns = [f"A{n:03d}x{i:02d}" for i in range(1, 31)] + [f"B{n:03d}x{i:02d}" for i in range(1, 31)]
        assert tokens[n] == head + columns + [f"G{n:03d}x01"], f"page {n}"


# ── Negative anchors: pages that are not set in two columns keep the order by height ─────────────────────────────

def _drawn_order(lines: list[tuple[float, float, str]]) -> list[str]:
    """Tokens in the order of their lines on the page: top to bottom, then left to right."""
    return [TOKEN.search(t).group(0) for _, _, t in sorted(lines, key=lambda l: (l[1], l[0]))]


def _figure_page(page, n: int) -> list[tuple[float, float, str]]:
    """ImageNet's shape: prose across the page, then a narrow text beside a figure and its caption in smaller type,
    then prose across the page again, and a page number."""
    drawn = []

    def put(x, y, text, size=10, limit=None):
        _line(page, x, y, text, size, limit)
        drawn.append((x, y, text))

    for i in range(1, 9):
        put(MARGIN, 70 + i * 13, f"P{n:03d}x{i:02d} {PROSE}", limit=WIDTH - MARGIN)
    for i in range(1, 17):                                     # the narrow text, beside the figure
        put(MARGIN, 200 + i * 13, f"N{n:03d}x{i:02d} words set in a narrow run", limit=236)
    page.draw_rect(fitz.Rect(250, 205, 378, 330), width=0.8)   # the figure
    for i in range(1, 7):                                      # its caption, under it
        put(250, 340.5 + i * 10, f"C{n:03d}x{i:02d} Figure 1: a box", 8, limit=378)
    for i in range(1, 11):
        put(MARGIN, 420 + i * 13, f"P{n:03d}x{20 + i:02d} {PROSE}", limit=WIDTH - MARGIN)
    put(212, 610, f"Q{n:03d}x01")
    return drawn


def test_a_narrow_text_beside_a_figure_keeps_its_order(tmp_path):
    doc = fitz.open()
    drawn = {}
    for n in range(1, 10):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n in (3, 6, 7):
            drawn[n] = _figure_page(page, n)
        else:
            _prose_page(page, n)
    path = tmp_path / "figures.pdf"
    doc.save(path)
    doc.close()
    tokens = _tokens_by_page(_read(path))
    for n, lines in drawn.items():
        assert tokens[n] == _drawn_order(lines), f"page {n}"


def _run_around_page(page, n: int) -> list[tuple[float, float, str]]:
    """Monumental Christianity p.290's shape: a folio in the corner and a title, then a text that runs down the right
    of a figure and on below it at the left, beside a second figure, each figure with a caption."""
    drawn = []

    def put(x, y, text, size=10, limit=None):
        _line(page, x, y, text, size, limit)
        drawn.append((x, y, text))

    put(MARGIN, 50, f"F{n:03d}x01", 7)
    put(180, 50, f"H{n:03d}x01 Running Head Title", 12)
    page.draw_rect(fitz.Rect(LEFT[0], 70, LEFT[1], 455), width=0.8)      # the first figure
    page.draw_rect(fitz.Rect(RIGHT[0], 470, RIGHT[1], 585), width=0.8)   # the second figure
    # Drawn foot first, as a scan's text layer may give it: PyMuPDF then sees the two texts as two blocks.
    put(70, 466, f"C{n:03d}x01 Fig. 7 a small drawing", 7, limit=LEFT[1])
    for i in range(1, 9):                                                # the text below the first figure
        put(LEFT[0], 480 + (i - 1) * 14, f"W{n:03d}x{28 + i:02d} and it goes on at left", limit=LEFT[1])
    put(240, 598, f"C{n:03d}x02 Fig. 8 another small drawing", 7, limit=RIGHT[1])
    for i in range(1, 29):                                               # the text beside the first figure
        put(RIGHT[0], 80 + (i - 1) * 14, f"W{n:03d}x{i:02d} words run down the right", limit=RIGHT[1])
    return drawn


def test_a_text_run_around_two_figures_keeps_its_order(tmp_path):
    """The text starts at the top of the right side and goes on at the foot of the left: read column by column, its
    end would come before its beginning. The columns of a page set in two start at one height."""
    doc = fitz.open()
    drawn = {}
    for n in range(1, 10):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n == 5:
            drawn[n] = _run_around_page(page, n)
        else:
            _prose_page(page, n)
    path = tmp_path / "run-around.pdf"
    doc.save(path)
    doc.close()
    assert 4 in ett._pages_in_two_columns(str(path))                    # the per-page test calls it two-column
    tokens = _tokens_by_page(_read(path))
    assert tokens[5] == _drawn_order(drawn[5])


def _table_page(page, n: int, list_at_foot: bool = False) -> list[tuple[float, float, str]]:
    """Prose across the page with a two-column table in it (label and value on one row), or with a short list
    set in two columns at the foot of the page."""
    drawn = []

    def put(x, y, text, size=10, limit=None):
        _line(page, x, y, text, size, limit)
        drawn.append((x, y, text))

    y = 70
    for i in range(1, 15):
        y += 13
        put(MARGIN, y, f"P{n:03d}x{i:02d} {PROSE}", limit=WIDTH - MARGIN)
    y += 10
    for i in range(1, 7):
        y += 13
        put(MARGIN, y, f"L{n:03d}x{i:02d} Group {i} count", limit=LEFT[1])
        put(RIGHT[0], y, f"R{n:03d}x{i:02d} value {i * 7} share", limit=RIGHT[1])
    if not list_at_foot:
        y += 10
        for i in range(15, 27):
            y += 13
            put(MARGIN, y, f"P{n:03d}x{i:02d} {PROSE}", limit=WIDTH - MARGIN)
    return drawn


@pytest.mark.parametrize("list_at_foot", [False, True], ids=["table_in_prose", "list_at_the_foot"])
def test_two_columns_inside_single_column_prose_are_read_row_by_row(tmp_path, list_at_foot):
    doc = fitz.open()
    drawn = {}
    for n in range(1, 10):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n in (3, 6, 7):
            drawn[n] = _table_page(page, n, list_at_foot)
        else:
            _prose_page(page, n)
    path = tmp_path / "tables.pdf"
    doc.save(path)
    doc.close()
    tokens = _tokens_by_page(_read(path))
    for n, lines in drawn.items():
        assert tokens[n] == _drawn_order(lines), f"page {n}"


def test_a_book_routed_to_the_column_extractor_is_read_by_it(tmp_path):
    """Most pages in two columns: the book goes to the column extractor, which this change leaves alone."""
    doc = fitz.open()
    for n in range(1, 21):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n <= 3:
            _prose_page(page, n)
        else:
            _index_page(page, n)
    path = tmp_path / "columns.pdf"
    doc.save(path)
    doc.close()
    log: list[str] = []
    paras = _read(path, log.append)
    assert any("[EXTRACTION_PATH] pymupdf_columns" in line for line in log)
    assert not any("EB-387" in line for line in log)
    expected, _ = ett._extract_html_with_pymupdf_columns(str(path), _quiet, use_tables=True)
    assert [p.get("text") for p in paras] == [p.get("text") for p in expected]
