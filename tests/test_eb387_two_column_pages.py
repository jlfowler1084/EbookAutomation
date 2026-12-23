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

import html as H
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


def _line(page, x: float, y: float, text: str, size: float = 10, limit: float | None = None,
          font: str = "helv", render_mode: int = 0) -> None:
    if limit is not None:
        assert fitz.get_text_length(text, fontname=font, fontsize=size) <= limit - x, text
    page.insert_text((x, y), text, fontname=font, fontsize=size, render_mode=render_mode)


PROSE_LINES = 30


def _prose_page(page, n: int, lines: int = PROSE_LINES, top: float = 80) -> None:
    for i in range(1, lines + 1):
        _line(page, MARGIN, top + (i - 1) * 14, f"S{n:03d}x{i:02d} {PROSE}", limit=WIDTH - MARGIN)


HEAD_SIZE = 11                     # a head in larger type than the columns, as Pegis prints its index's


def _index_page(page, n: int, lines: int = 30, size: float = 9, top: float = 80, leading: float = 12,
                intro: int = 0, margin_y: float | None = None, mark: bool = False, split_head: bool = False,
                note: bool = False) -> None:
    """A running head (a title in the middle, the folio at the outer edge), an optional intro across the page, then
    two columns of entries, some with a turned-over line indented as an index sets it. With ``margin_y``, a line in
    small type in the outer margin at that height, outside the width of the column beside or above it (a footer, or
    a scan's mark at the edge of the page); with ``mark``, a short rule in the middle of the foot margin, across the
    line of the gutter. With ``split_head``, the head is printed in two pieces in larger type, one above each column
    (Pegis's index); with ``note``, a note in small type is set across the page under the columns."""
    folio_x = RIGHT[1] - 20 if n % 2 else LEFT[0]
    if split_head:
        _line(page, 120, 50, f"H{n:03d}x01 Index", HEAD_SIZE, limit=LEFT[1])
        _line(page, RIGHT[0], 50, f"H{n:03d}x02 Authors", HEAD_SIZE, limit=RIGHT[1] - 20)
        _line(page, folio_x, 50, f"F{n:03d}x01", HEAD_SIZE)
    else:
        _line(page, 180, 50, f"H{n:03d}x01 Index", size)
        _line(page, folio_x, 50, f"F{n:03d}x01", size)
    if note:
        _line(page, MARGIN, HEIGHT - 20, f"N{n:03d}x01 {PROSE}", 7, limit=WIDTH - MARGIN)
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


def test_a_column_reaching_the_foot_of_the_page_is_not_a_footnote(tmp_path):
    """Index type is smaller than the body, and a smaller line in the bottom 15% of the page is taken for a footnote.
    Both columns run into that band. A column's lines in its own type are the column's text, not notes, however low
    they stand, and a column is not cut where the band begins (Pegis's index: read column by column, each column's
    foot had become a footnote block of its own, 32 more). A note in smaller type under the columns is a footnote."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=2, intro=0, lines=44, note=True)
    paras = _read(path)
    tokens = _tokens_by_page(paras)
    for n in (9, 10):
        assert tokens[n][2:4] == [f"A{n:03d}x01", f"A{n:03d}x02"]       # read column by column
        assert tokens[n][-1] == f"N{n:03d}x01"                          # the note after both columns
    for p in paras:
        kinds = {m.group(1) for m in TOKEN.finditer(p.get("text", ""))}
        if kinds & {"A", "B"}:
            assert not p.get("is_footnote"), p["text"][:80]
            assert len(kinds) == 1, p["text"][:80]
        if "N" in kinds:
            assert p.get("is_footnote"), p["text"][:80]
    for n in (9, 10):
        for side in "AB":
            holding = [p for p in paras if f"{side}{n:03d}x" in p.get("text", "")]
            assert len(holding) == 1, f"{side} column of page {n} in {len(holding)} paragraphs"


def _head_first(n: int, tokens: list[str]) -> list[str]:
    """The tokens of a head line by line, left to right: the folio is at the left on an even page."""
    return sorted(tokens, key=lambda t: (t[0] != "F") if n % 2 == 0 else (t[0] == "F"))


def test_a_head_printed_in_two_pieces_is_read_before_the_columns(tmp_path):
    """Pegis's index prints its head in two pieces, one above each column, in larger type than the entries. Each
    piece lies on its own side of the gutter, so it was taken as its column's first line, and the right piece was
    read after the left column, in the middle of the page. A line in other type than its column's own, wholly above
    the highest line of both columns in their own type, is the head of the page, as such a line wholly below them is
    its foot."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=4, intro=0, split_head=True)
    log: list[str] = []
    tokens = _tokens_by_page(_read(path, log.append))
    assert any("[EXTRACTION_PATH] html_extraction" in line for line in log)
    for n in range(9, 13):
        head = _head_first(n, [f"F{n:03d}x01", f"H{n:03d}x01", f"H{n:03d}x02"])
        columns = [f"A{n:03d}x{i:02d}" for i in range(1, 31)] + [f"B{n:03d}x{i:02d}" for i in range(1, 31)]
        assert tokens[n] == head + columns, f"page {n}"


@pytest.mark.parametrize("split_head", [False, True], ids=["one_piece_head", "two_piece_head"])
def test_the_head_of_a_page_read_column_by_column_is_a_running_head_candidate(tmp_path, split_head):
    """The column extractor takes a block in the top 15% of the page, no wider than 70% of it, for a running-head
    candidate, and format_paragraphs_as_html drops its repeats on 3 pages or more. A page read column by column gives
    its head the same: a paragraph of head lines there is a candidate; no paragraph with a column's text or on a page
    of prose is one."""
    path = _index_book(tmp_path, prose_pages=8, index_pages=4, intro=0, split_head=split_head)
    paras = _read(path)
    flagged = [p for p in paras if p.get("_is_running_header_candidate")]
    heads = [p for p in paras if TOKEN.search(p.get("text", "")) and TOKEN.search(p["text"]).group(1) in "HF"]
    assert len(heads) >= 4
    for p in paras:
        kinds = {m.group(1) for m in TOKEN.finditer(p.get("text", ""))}
        if not kinds:
            continue
        if kinds <= {"H", "F"}:
            assert p.get("_is_running_header_candidate"), p["text"][:80]
        else:
            assert not p.get("_is_running_header_candidate"), p["text"][:80]
    assert {p["page_number"] for p in flagged} == set(range(9, 13))


def test_a_head_welded_to_the_text_below_it_is_no_longer_a_candidate():
    """The page rejoin welds a paragraph that ends without a stop to a short one after it. Welded to a column's text,
    a head is no longer only a head: a repeat of it must never take that text with it."""
    head = {"text": "H010x01 Index", "font_size": 10, "is_bold": False, "is_italic": False, "page_number": 10,
            "_is_running_header_candidate": True, "_column_head": True}
    entry = {"text": "A010x01 acorn, harvest, 12", "font_size": 10, "is_bold": False, "is_italic": False,
             "page_number": 10}
    paras = ett.rejoin_html_fragments([dict(head), dict(entry)], 10, _quiet)
    assert "A010x01" in paras[0]["text"]                                   # the rejoin welds them, as before
    assert not paras[0].get("_is_running_header_candidate")
    other = dict(head, text="H011x01 Index", page_number=11)
    paras = ett.rejoin_html_fragments([dict(head), dict(other)], 10, _quiet)
    assert paras[0].get("_is_running_header_candidate")                 # two heads welded are still a head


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


def _year(n: int, i: int) -> str:
    """The number on line ``i`` of the left column of page ``n``: 3 figures on page 9, 4 on later pages."""
    return str(100 * n + i)


def _catalogue_page(page, n: int, lines: int = 30, size: float = 9, top: float = 80, leading: float = 12,
                    roman: str = "helv", italic: str = "heit", render_mode: int = 0) -> None:
    """Monumental Christianity's catalogue: a head, the folio alone in smaller type at the outer edge, then two
    columns; in the left one each work's title in italic, and its year under it in roman on a line of its own.
    ``roman``, ``italic`` and ``render_mode`` 3 make it a scan's hidden OCR layer in a monospace face."""
    kw = {"render_mode": render_mode}
    folio_x = RIGHT[1] - 20 if n % 2 else LEFT[0]
    _line(page, 180, 50, f"H{n:03d}x01 Index", size, font=roman, **kw)
    _line(page, folio_x, 50, str(400 + n), size - 1, font=roman, **kw)
    for i in range(1, lines + 1):
        y = top + (i - 1) * leading
        if i % 2:
            _line(page, LEFT[0], y, f"A{n:03d}x{i:02d} Title of a work", size, limit=LEFT[1], font=italic, **kw)
        else:
            _line(page, LEFT[0], y, _year(n, i), size, limit=LEFT[1], font=roman, **kw)
    for i in range(1, lines + 1):
        _line(page, RIGHT[0], top + (i - 1) * leading, f"B{n:03d}x{i:02d} {ENTRY[i % len(ENTRY)]}", size,
              limit=RIGHT[1], font=roman, **kw)


def _formatted(path: Path) -> str:
    """The book through the steps of process_kindle_html that drop page numbers: EB-212's (STEP 1d), and the
    formatter's own (a paragraph of 1 to 3 figures, FIX 3, FIX 8)."""
    paras, body = ett.extract_with_pdfminer_html(str(path), _quiet)
    ett._mark_a2_running_headers(paras, _quiet, body)
    paras = ett.rejoin_html_fragments(paras, body, _quiet)
    ett._strip_page_number_debris(paras, _quiet)
    html, _ = ett.format_paragraphs_as_html(paras, body, [], _quiet)
    return html


def test_a_lone_number_inside_a_column_is_not_a_folio(tmp_path):
    """Read column by column, a year on a line of its own under an italic title is a paragraph of its own, and the
    page-number filters dropped it (Monumental Christianity's catalogue, pp.477-496: 6 years lost; in the order by
    height each had been glued to a line of the other column). A lone number inside a column is not a folio: it is
    kept, in its place. The folio above the columns still is one and is dropped, as before."""
    doc = fitz.open()
    for n in range(1, 13):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n <= 8:
            _prose_page(page, n)
        else:
            _catalogue_page(page, n)
    path = tmp_path / "catalogue.pdf"
    doc.save(path)
    doc.close()
    words = re.sub(r"<[^>]+>", " ", _formatted(path)).split()
    for n in range(9, 13):
        years = {_year(n, i) for i in range(2, 31, 2)}
        column = [w for w in words if w.startswith(f"A{n:03d}x") or w in years]
        assert column == [f"A{n:03d}x{i:02d}" if i % 2 else _year(n, i) for i in range(1, 31)], f"page {n}"
        assert str(400 + n) not in words, f"the folio of page {n}"


def _catalogue_book(tmp_path: Path, page_kind, name: str) -> Path:
    doc = fitz.open()
    for n in range(1, 13):
        page = doc.new_page(width=WIDTH, height=HEIGHT)
        if n <= 8:
            _prose_page(page, n)
        else:
            page_kind(page, n)
    path = tmp_path / name
    doc.save(path)
    doc.close()
    return path


def _plain(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text).strip()


def _lone_numbers(paras: list[dict], first_page: int = 9) -> list[str]:
    """The paragraphs that are only a number, on the two-column pages, folios (above the columns) aside."""
    folios = {str(400 + n) for n in range(first_page, 13)}
    return [_plain(p["text"]) for p in paras if not p.get("is_page_marker") and p.get("page_number", 0) >= first_page
            and re.fullmatch(r"\d{1,4}", _plain(p.get("text", ""))) and _plain(p["text"]) not in folios]


def test_a_lone_number_inside_a_column_joins_the_entry_above(tmp_path):
    """A lone number inside a column belongs to the entry above it in the same column (Joe, 2026-12-22): a year under
    the title of a work (Monumental Christianity's catalogue), a locator turned over (an index). It is joined to that
    entry's paragraph, not left as a paragraph of its own, which the validate guard on standalone page numbers counts
    (Mexico, p.200). The folio above the columns is still dropped."""
    paras = _read(_catalogue_book(tmp_path, _catalogue_page, "catalogue.pdf"))
    assert _lone_numbers(paras) == []
    texts = [_plain(p["text"]) for p in paras if not p.get("is_page_marker")]
    for n in range(9, 13):
        for i in range(1, 31, 2):
            title = [t for t in texts if t.startswith(f"A{n:03d}x{i:02d} ")]
            assert len(title) == 1 and title[0].endswith(" " + _year(n, i + 1)), (n, i, title)
    html = _formatted(_catalogue_book(tmp_path, _catalogue_page, "catalogue2.pdf"))
    assert not re.search(r"<p>\s*\d{1,4}\s*</p>", html)
    assert all(str(400 + n) not in html.split() for n in range(9, 13))


def test_a_lone_number_joins_the_entry_above_in_a_hidden_ocr_layer(tmp_path):
    """A scan's OCR layer set in a monospace face and hidden (Wilson, Phoenix): its paragraphs are code paragraphs
    (EB-435), whose prose text is taken back once the page's monospace text is found all hidden (EB-430). The number
    joined to the entry above must be in that prose text too: it was lost (Wilson 5 locators, Phoenix 2)."""
    def hidden(page, n):
        _catalogue_page(page, n, size=8, roman="cour", italic="coit", render_mode=3)

    paras = _read(_catalogue_book(tmp_path, hidden, "hidden.pdf"))
    assert _lone_numbers(paras) == []
    texts = [_plain(p["text"]) for p in paras if not p.get("is_page_marker")]
    for n in range(9, 13):
        for i in range(1, 31, 2):
            title = [t for t in texts if t.startswith(f"A{n:03d}x{i:02d} ")]
            assert len(title) == 1 and title[0].endswith(" " + _year(n, i + 1)), (n, i, title)


def _locator_page(page, n: int, size: float = 9, top: float = 80, leading: float = 12) -> None:
    """An index whose entries begin in larger type than the rest (The Knock: 8.5 pt over 7.5 pt): in the left column
    14 entries in the column's own type, then 8 entries whose first line is a point larger, each followed by a lone
    locator in the column's type, turned over from it."""
    _line(page, 180, 50, f"H{n:03d}x01 Index", size)
    for i in range(1, 31):
        y = top + (i - 1) * leading
        if i <= 14:
            _line(page, LEFT[0], y, f"A{n:03d}x{i:02d} Aqueduct, water, 90, 91, 92", size, limit=LEFT[1])
        elif i % 2:
            _line(page, LEFT[0], y, f"A{n:03d}x{i:02d} Arbor, garden, 23,", size + 1, limit=LEFT[1])
        else:
            _line(page, LEFT[0] + 10, y, _year(n, i), size, limit=LEFT[1])
    for i in range(1, 31):
        _line(page, RIGHT[0], top + (i - 1) * leading, f"B{n:03d}x{i:02d} {ENTRY[i % len(ENTRY)]}", size,
              limit=RIGHT[1])


def test_a_lone_number_joins_an_entry_above_set_in_another_size(tmp_path):
    """The entry above a turned-over locator may begin in another size than the column's own type: it is still the
    paragraph above the number in the same column (The Knock, pp.426-427; Wilson, p.520)."""
    paras = _read(_catalogue_book(tmp_path, _locator_page, "locators.pdf"))
    assert _lone_numbers(paras) == []
    texts = [_plain(p["text"]) for p in paras if not p.get("is_page_marker")]
    for n in range(9, 13):
        for i in range(15, 31, 2):
            entry = [t for t in texts if t.startswith(f"A{n:03d}x{i:02d} ")]
            assert len(entry) == 1 and entry[0].endswith(", " + _year(n, i + 1)), (n, i, entry)


def _top_number_page(page, n: int, size: float = 9, top: float = 80, leading: float = 12) -> None:
    """A catalogue page whose right column begins with a lone number, level with the left column's first line: nothing
    stands above it in its column. The head is in larger type, as Pegis prints it."""
    folio_x = RIGHT[1] - 20 if n % 2 else LEFT[0]
    _line(page, 180, 50, f"H{n:03d}x01 Index", HEAD_SIZE)
    _line(page, folio_x, 50, str(400 + n), size - 1)
    for i in range(1, 31):
        y = top + (i - 1) * leading
        if i % 2:
            _line(page, LEFT[0], y, f"A{n:03d}x{i:02d} Title of a work", size, limit=LEFT[1], font="heit")
        else:
            _line(page, LEFT[0], y, _year(n, i), size, limit=LEFT[1])
    _line(page, RIGHT[0], top, str(700 + n), size, limit=RIGHT[1])
    for i in range(2, 31):
        _line(page, RIGHT[0], top + (i - 1) * leading, f"B{n:03d}x{i:02d} {ENTRY[i % len(ENTRY)]}", size,
              limit=RIGHT[1])


def test_a_lone_number_first_in_its_column_stays_a_paragraph_of_its_own(tmp_path):
    """With nothing above it in its column, a lone number has no entry to join there: the entry it ends may be the
    last of the other column or of the page before, and nothing on the page says which. It stays a paragraph of its
    own, in its place: kept, and never a heading."""
    path = _catalogue_book(tmp_path, _top_number_page, "top-number.pdf")
    assert _lone_numbers(_read(path)) == [str(700 + n) for n in range(9, 13)]
    html = _formatted(path)
    for n in range(9, 13):
        assert re.search(rf"<p>\s*{700 + n}\s*</p>", html), n


def test_a_number_inside_a_column_is_not_taken_for_a_running_head():
    """FIX 3 reads a number at the start of a paragraph as a chapter number, so "1829-" passed for a copy of a stray
    "-" that stands on five pages, and was dropped (Monumental Christianity). Inside a column it is a year."""
    def para(text: str, page: int, **extra) -> dict:
        return {"text": text, "page_number": page, "font_size": 10.0, "is_bold": False, "is_italic": False,
                "is_all_caps": False, "is_centered": False, "char_count": len(text), **extra}

    paras = []
    for page in range(1, 7):
        paras += [para(f"P{page:03d}x01 {PROSE}.", page), para("-", page), para("' '", page)]
    paras += [para("1829-", 7, _column_text=True), para("1830-", 7), para("' '", 7, _column_text=True)]
    html, _ = ett.format_paragraphs_as_html(paras, 10.0, [], _quiet)
    assert "1829-" in html
    assert "1830-" not in html                                          # outside a column, as before
    # A copy of the repeated text itself, with no number taken off, is still a repeat (a scan's mark, csapp p.1084)
    assert H.unescape(re.sub(r"<[^>]+>", " ", html)).split().count("'") == 2


def test_a_number_inside_a_column_is_not_a_heading():
    """A short bold paragraph is an h3, and an h3 on a bookmarked page takes the bookmark's title when its own text,
    a leading number taken off, begins that title; a bare number leaves nothing, which begins every title. So a
    locator turned over in a bold index column became the bookmark's title (The Knock, p.412: 2 locators). Inside a
    column a lone number is the column's text."""
    def para(text: str, page: int, **extra) -> dict:
        return {"text": text, "page_number": page, "font_size": 10.0, "is_bold": False, "is_italic": False,
                "is_all_caps": False, "is_centered": False, "char_count": len(text), **extra}

    paras = []
    for page in range(1, 9):
        paras += [{"text": "", "page_number": page, "is_page_marker": True}, para(f"P{page:03d}x01 {PROSE}.", page)]
    paras += [para("A008x01 Acorn, harvest, 12,", 8, is_bold=True, _column_text=True),
              para("130", 8, is_bold=True, _column_text=True),
              para("1916", 8, is_bold=True, _column_text=True)]
    html, _ = ett.format_paragraphs_as_html(paras, 10.0, [{"title": "Zygote", "level": 1, "page": 8}], _quiet)
    words = re.sub(r"<[^>]+>", " ", html).split()
    assert "Zygote" not in words
    assert words[-2:] == ["130", "1916"]
    assert not re.search(r"<h\d[^>]*>\s*(130|1916)\s*</h\d>", html)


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


# --- EB-463: a list of entries in columns --------------------------------------------------------------------------

def _set_columns(page, n: int, left: list[tuple[float, str]], right: list[tuple[float, str]], size: float = 10) -> None:
    """A head, and two columns of (indent, text) lines, 12 pt apart."""
    _line(page, 180, 50, f"H{n:03d}x01 Index", size)
    for (x0, x1), column in ((LEFT, left), (RIGHT, right)):
        for i, (indent, text) in enumerate(column):
            _line(page, x0 + indent, 80 + i * 12, text, size, limit=x1)


def _columns_book(tmp_path: Path, left: list[tuple[float, str]], right: list[tuple[float, str]]) -> Path:
    """Sixteen pages of prose, then one page of these two columns, set in the prose's type."""
    doc = fitz.open()
    for n in range(1, 17):
        _prose_page(doc.new_page(width=WIDTH, height=HEIGHT), n)
    _set_columns(doc.new_page(width=WIDTH, height=HEIGHT), 17, left, right)
    path = tmp_path / "columns.pdf"
    doc.save(path)
    doc.close()
    return path


def _column_paragraphs(path: Path) -> list[str]:
    """The paragraphs of the two columns as the formatter gets them, after the page fragments are rejoined."""
    paras, body = ett.extract_with_pdfminer_html(str(path), _quiet)
    paras = ett.rejoin_html_fragments(paras, body, _quiet)
    return [_plain(p["text"]) for p in paras
            if p.get("page_number") == 17 and p.get("_column_side") and p.get("text", "").strip()]


# An index: an entry begins at the column's edge, its turned-over lines are set in. The first line of an entry that
# goes on fills the measure; a turned-over line may be as short as one number.
ENTRIES = (("Acorns, 12",), ("Almond orchards, 3, 14-15,", "92, 107"), ("Anchor, 5",),
           ("Anvils in the smithy, 78,", "90"), ("Aqueducts, 41",), ("Arbor, garden, 23",),
           ("Barley harvest in May, 9,", "14, 27-31, 40, 66, 71,", "88"), ("Barns, 6",))


def _as_lines(entries) -> list[tuple[float, str]]:
    return [(10 if k else 0, text) for entry in entries for k, text in enumerate(entry)]


@pytest.fixture(scope="module")
def entries_book(tmp_path_factory):
    left = tuple(tuple(f"L{t}" if k == 0 else t for k, t in enumerate(e)) for e in ENTRIES)
    right = tuple(tuple(f"R{t}" if k == 0 else t for k, t in enumerate(e)) for e in ENTRIES)
    path = _columns_book(tmp_path_factory.mktemp("eb463"), _as_lines(left), _as_lines(right))
    return path, [" ".join(e) for e in left + right]


def test_no_line_in_a_column_is_centred_on_the_page(entries_book):
    """The gutter is the middle of the page, so a short line beside it passed for a centred one (Mexico p.200)."""
    path, _ = entries_book
    paras = _read(path)
    assert [p["text"] for p in paras if p.get("_column_side") and p["is_centered"]] == []
    assert any(p["is_centered"] for p in paras if not p.get("_column_side") and not p.get("is_page_marker"))


def test_each_entry_of_a_list_in_columns_is_one_paragraph(entries_book):
    path, entries = entries_book
    assert _column_paragraphs(path) == entries


def test_an_entry_that_begins_like_a_chapter_title_is_no_heading(tmp_path):
    entries = (("Acorns, 12",), ("Book of hours, 7",), ("Part songs, 31",), ("Volume of trade, 8",)) + ENTRIES
    out = _formatted(_columns_book(tmp_path, _as_lines(entries), _as_lines(ENTRIES)))
    assert "Book of hours" in out and not re.search(r"<h[1-6][^>]*>(?:Book of hours|Part songs|Volume of trade)", out)


FULL = "the quick brown fox and the"           # fills the column


@pytest.mark.parametrize("shape", ["one entry", "indented first lines", "uneven line ends"])
def test_running_text_in_columns_is_not_cut_into_entries(tmp_path, shape):
    """Mexico p.198: a whole column that goes on one entry, every line of it at the same edge. And prose, whose
    paragraphs begin with a line set in, after a line that ends short. And a caption set beside a picture (Codex p.188),
    whose lines end where they like: most of them go on with the sentence of the line before."""
    if shape == "one entry":
        column = [(0, FULL)] * 24
    elif shape == "uneven line ends":
        column = [(0, "The old brown fox and"), (0, "ran home"), (0, "over the"), (0, "hill.")] * 6
    else:
        column = [(10, "The old brown fox and"), (0, FULL), (0, FULL), (0, "sleeps.")] * 6
    left = [(x, f"L{t}" if i == 0 else t) for i, (x, t) in enumerate(column)]
    right = [(x, f"R{t}" if i == 0 else t) for i, (x, t) in enumerate(column)]
    paras = _read(_columns_book(tmp_path, left, right))
    assert not any(p.get("_starts_entry") for p in paras)
    begins = [_plain(p["text"]) for p in paras if p.get("_column_side")]
    assert all(t.startswith((f"L{column[0][1]}", f"R{column[0][1]}", "The old brown fox and")) for t in begins), begins


def _para(text: str, page: int, size: float = 8, **extra) -> dict:
    return {"text": text, "font_size": size, "font_name": "Times", "is_bold": False, "is_italic": False,
            "is_centered": False, "is_monospace": False, "is_all_caps": False, "page_number": page, "line_count": 1,
            "char_count": len(text), "is_page_marker": False, **extra}


def _entry(text: str, page: int, **extra) -> dict:
    return _para(text, page, _column_side="left", _column_text=True, _starts_entry=True, **extra)


def test_the_head_of_an_index_page_is_not_joined_to_the_folio_at_its_foot():
    """Short paragraphs in small type between two in body type are skipped as footnote numbers when a sentence is
    rejoined over them. Entries of an index are not that: over them "Author Index" had met "400"."""
    paras = [_para("Author Index", 40, size=10, _column_head=True), _entry("Ache, 3", 40), _entry("Bell, 7", 40),
             _para("400", 40, size=10)]
    texts = [p["text"] for p in ett.rejoin_html_fragments(paras, 10.5, _quiet)]
    assert texts == ["Author Index", "Ache, 3", "Bell, 7", "400"]


def test_an_entry_that_begins_with_a_number_is_no_note(tmp_path):
    """The index of a book on law: "1926 Law on ..." stood after the notes, and became the anchor of note 1926."""
    paras = [_para("A sentence with a reference.<sup>1</sup> And one more.<sup>2</sup>", 1, size=10),
             _para("Notes", 30, size=16, is_bold=True), _para("1. The first note.", 30), _para("2. The second note.", 30),
             _entry("1926 Law on weights, 12", 31), _entry("1931 Law on measures, 14", 31), _entry("Bell, 7", 31)]
    html, _ = ett.format_paragraphs_as_html(paras, 10, [], _quiet)
    html = ett._link_endnotes(html, _quiet).replace(ett._ENTRY_NUMBER_KEPT, "")
    assert set(re.findall(r'id="endnote_(\d+)"', html)) == {"1", "2"}
    assert "<p>1926 Law on weights, 12</p>" in html and "<p>1931 Law on measures, 14</p>" in html
