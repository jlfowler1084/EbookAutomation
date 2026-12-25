"""EB-483: a line that a book repeats is a running head only where running heads stand.

The heading step took every short line that stands on five pages or more for a running head and kept its first copy only.
It never looked at where the line stands, so a book lost the title of a section that comes in every chapter
("Conclusion", "Second Article"), the numbers of its sections and lines of its code. On the 50-book kit that was more
than 2,200 lines. A running head stands in the first two or the last two rows of its page, and at one height on every page.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

BODY = 11.0
PAGES = 120             # so many that no line stands on a tenth of them: such lines fall to an earlier filter (A2)
ANYWHERE = [0.71, 0.32, 0.55, 0.44, 0.63, 0.21, 0.50, 0.38]        # heights on the page, from its foot


def _quiet(*_a, **_k) -> None:
    pass


def _para(text: str, page: int, size: float = BODY, **extra) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text), **extra}


def _amid(text: str, page: int, height: float = 0.5, **extra) -> dict:
    return _para(text, page, _amid_page=True, _height=height, **extra)


def _edge(text: str, page: int, height: float = 0.93, **extra) -> dict:
    return _para(text, page, _height=height, **extra)


def _html(lines: list[dict], pages: int = PAGES, bookmarks: list[tuple[str, int]] = ()) -> str:
    paras: list[dict] = []
    for page in range(1, pages + 1):
        paras.append({"is_page_marker": True, "page_number": page, "text": ""})
        paras.append(_para(f"The river rises in the hills, as page {page} of the book says, and runs to the sea.", page))
        paras += [ln for ln in lines if ln["page_number"] == page]
    marks = [{"title": t, "page": n, "level": 2, "front_matter": False, "back_matter": False} for t, n in bookmarks]
    return ett.format_paragraphs_as_html(paras, BODY, marks, _quiet)[0]


def _copies(html: str, text: str) -> int:
    blocks = re.findall(r"<(?:h[1-6]|p)\b[^>]*>(.*?)</(?:h[1-6]|p)>", html, re.S)
    return sum(re.sub(r"<[^>]+>", "", b).strip() == text for b in blocks)


# ── 1. a section's title ────────────────────────────────────────────────────────────────────────────────────

def test_a_section_title_that_comes_in_every_chapter_is_kept():
    lines = [_amid("Conclusion", 10 * n, h) for n, h in enumerate(ANYWHERE, 1)]
    assert _copies(_html(lines), "Conclusion") == 8


def test_a_section_title_is_kept_where_it_happens_to_open_a_page():
    lines = [_amid("Second Article", 10 * n, h) for n, h in enumerate(ANYWHERE[:5], 1)]
    lines += [_edge("Second Article", 10 * n, h) for n, h in ((6, 0.93), (7, 0.9), (8, 0.06))]
    assert _copies(_html(lines), "Second Article") == 8


def test_a_running_head_is_still_dropped():
    lines = [_edge("The Old Mill", 5 + n, 0.93 + n % 3 / 100) for n in range(8)]
    assert _copies(_html(lines), "The Old Mill") == 1


def test_a_line_whose_place_is_not_known_is_still_taken_for_a_running_head():
    lines = [_para("The Old Mill", 5 + n) for n in range(8)]
    assert _copies(_html(lines), "The Old Mill") == 1


def test_a_running_head_under_a_speck_of_the_scan_is_dropped():
    """The speck is the page's first row and the page number its second, so the head stands in the third."""
    lines = [_edge("The Old Mill", 5 + n) for n in range(4)] + [_amid("The Old Mill", 9 + n, 0.92) for n in range(5)]
    assert _copies(_html(lines), "The Old Mill") == 1


def test_the_title_that_running_heads_repeat_is_kept_wherever_it_stands():
    lines = [_edge("Homework", 5)] + [_edge("Homework", 6 + n) for n in range(7)]
    lines += [_amid("Homework", 40, 0.84), _amid("Homework", 80, 0.35)]
    assert _copies(_html(lines), "Homework") == 3


def test_no_running_head_is_kept_after_the_title_it_repeats():
    lines = [_amid("Of the Mill", 5, 0.6)] + [_edge("Of the Mill", 6 + n) for n in range(7)]
    assert _copies(_html(lines), "Of the Mill") == 1


def test_a_contents_list_that_names_a_title_often_does_not_make_text_of_its_running_heads():
    """The list has the title ten times, but on one page."""
    lines = [_amid("Conclusion", 2, 0.8 - n / 20) for n in range(10)] + [_edge("Conclusion", 30 + n) for n in range(8)]
    assert _copies(_html(lines), "Conclusion") == 10


def test_a_long_line_on_a_tenth_of_the_pages_is_judged_by_its_place_too():
    """The filter for frequent lines (A2) takes lines of 15 letters and more."""
    title, head = "What you have learnt so far", "The Old Mill by the River"
    lines = [_amid(title, 2 * n, h) for n, h in enumerate(ANYWHERE, 1)] + [_edge(head, 2 * n) for n in range(1, 9)]
    html = _html(lines, pages=40)
    assert (_copies(html, title), _copies(html, head)) == (8, 0)


# ── 2. titles that open a page ──────────────────────────────────────────────────────────────────────────────

def test_a_chapter_title_that_opens_its_page_below_the_running_heads_is_kept():
    """The first copy is the entry in the list of contents, the second the title: the first row of its page."""
    lines = [_amid("Of the Mill", 3, 0.6, size=9.0), _edge("Of the Mill", 20, 0.86, size=14.5)]
    lines += [_edge("Of the Mill", 21 + n, size=9.5) for n in range(6)]
    assert _copies(_html(lines), "Of the Mill") == 2


def test_the_size_of_the_running_heads_is_not_taken_from_the_titles():
    """A scan reads its page heads in many sizes, so the title's own size can be the most frequent one."""
    lines = [_amid("Of the Mill", 3 + n, 0.6 - n / 10, size=16.0) for n in range(4)]
    lines += [_edge("Of the Mill", 20, 0.8, size=16.0)]
    lines += [_edge("Of the Mill", 21 + n, size=size) for n, size in enumerate((10.0, 10.0, 10.0, 9.0, 11.0, 12.0))]
    assert _copies(_html(lines), "Of the Mill") == 5


def test_a_running_head_that_stands_at_the_foot_of_some_pages_is_dropped():
    lines = [_amid("Of the Mill", 3, 0.6)] + [_edge("Of the Mill", 21 + n, 0.93 if n % 4 else 0.05) for n in range(8)]
    assert _copies(_html(lines), "Of the Mill") == 1


def test_running_heads_that_stand_at_many_heights_are_dropped_when_no_copy_stands_amid_a_page():
    heights = [0.96, 0.9, 0.84, 0.78, 0.2, 0.14, 0.08, 0.02]
    lines = [_edge("Of the Mill", 21 + n, h) for n, h in enumerate(heights)]
    assert _copies(_html(lines), "Of the Mill") == 1


def test_a_larger_copy_whose_place_is_not_known_is_dropped():
    lines = [_edge("Of the Mill", 21 + n) for n in range(7)] + [_para("Of the Mill", 40, size=16.0)]
    assert _copies(_html(lines), "Of the Mill") == 1


def test_a_running_head_that_a_scan_reads_in_larger_type_is_dropped():
    lines = [_edge("Of the Mill", 21 + n, 0.93, size=16.0 if n in (3, 5) else 11.0) for n in range(8)]
    assert _copies(_html(lines), "Of the Mill") == 1


def _headings(html: str, text: str) -> int:
    return len(re.findall(rf"<h[1-3][^>]*>{text}</h[1-3]>", html))


def test_a_section_title_that_always_opens_its_page_is_kept_on_the_pages_of_its_bookmarks():
    """All copies stand at one height, as running heads do, and in one size: that of the title."""
    pages = [10 * n for n in range(1, 9)]
    html = _html([_edge("Summary", n, 0.82, size=24.0) for n in pages], bookmarks=[("Summary", n) for n in pages])
    assert _headings(html, "Summary") == 8


def test_a_running_head_in_the_type_of_the_text_is_dropped_on_the_page_of_its_bookmark():
    html = _html([_edge("Homework", 10 + n) for n in range(8)], bookmarks=[("Homework", 14)])
    assert _copies(html, "Homework") == 1


def test_a_running_head_in_large_type_is_dropped_on_the_page_of_its_bookmark():
    """The copies on other pages have the same size, so the size says nothing."""
    html = _html([_edge("Homework", 10 + n, size=16.0) for n in range(8)], bookmarks=[("Homework", 14)])
    assert _copies(html, "Homework") == 1


# ── 3. lines without a word ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("scrap", [".", ". .", "~", "I", "ee", "•"])
def test_specks_and_lone_letters_do_not_come_back(scrap):
    lines = [_amid(scrap, 10 * n, h, size=4.0) for n, h in enumerate(ANYWHERE, 1)]
    assert _copies(_html(lines), scrap) == 1


def test_a_lone_brace_of_a_listing_is_kept():
    lines = [p for n, h in enumerate(ANYWHERE, 1) for p in (
        _amid(f"function Turn{n}() {{", 10 * n, h, is_monospace=True, font_name="Courier"),
        _amid("}", 10 * n, h - 0.02, is_monospace=True, font_name="Courier"))]
    assert len(re.findall(r"^\}", _html(lines), re.M)) == 8


@pytest.mark.parametrize("numbers", [["I", "II", "III"], ["i", "ii", "iii", "iv"], ["1.", "2.", "3."]])
def test_the_numbers_of_the_sections_are_kept_in_every_chapter(numbers):
    lines = [_amid(number, 10 * n + k, ANYWHERE[k]) for n in range(1, 8) for k, number in enumerate(numbers)]
    html = _html(lines)
    assert [_copies(html, number) for number in numbers] == [7] * len(numbers)


def test_a_stroke_of_the_scan_before_the_second_section_is_no_first_section():
    lines = [p for n, h in enumerate(ANYWHERE, 1) for p in (_amid("I", 10 * n, h), _amid("2.", 10 * n, h - 0.1))]
    assert _copies(_html(lines), "I") == 1


# ── 4. where a line stands ──────────────────────────────────────────────────────────────────────────────────

ROWS, LINE, TOP = 30, 14, 100


def _pdf(tmp_path: Path, columns: tuple[int, ...]) -> str:
    """Ten pages of thirty rows between a running head and a foot. From page to page "The Moral" stands three rows lower,
    first in the page's second row, with white space round it; head and foot stand still. ``columns``: their left
    edges."""
    doc = fitz.open()
    for n in range(10):
        page = doc.new_page(width=432, height=648)
        page.insert_text((180, TOP - 2 * LINE), "The Old Mill", fontname="helv", fontsize=9)
        page.insert_text((180, TOP + (ROWS + 2) * LINE), "Second Printing", fontname="helv", fontsize=9)
        for c, left in enumerate(columns):
            for row in range(ROWS):
                text = "The Moral" if c == 0 and row == 3 * n else f"row {row} of column {c} on leaf {n} is plain"
                if c or abs(row - 3 * n) != 1:
                    page.insert_text((left, TOP + row * LINE), text, fontname="helv", fontsize=9)
    path = tmp_path / "book.pdf"
    doc.save(str(path))
    doc.close()
    return str(path)


def _places(paras: list[dict], text: str) -> tuple[list[bool], list[float]]:
    found = [p for p in paras if text in p.get("text", "")]
    return [bool(p.get("_amid_page")) for p in found], [p["_height"] for p in found]


def test_the_line_builder_says_where_a_line_stands(tmp_path):
    paras, _ = ett.extract_with_pdfminer_html(_pdf(tmp_path, (54,)), _quiet)
    for text in ("The Old Mill", "Second Printing"):
        amid, heights = _places(paras, text)
        assert amid == [False] * 10 and max(heights) - min(heights) < 0.001
    amid, heights = _places(paras, "The Moral")
    assert amid == [False] + [True] * 9 and heights == sorted(heights, reverse=True)


def test_the_column_route_says_where_a_line_stands(tmp_path):
    paras, _ = ett._extract_html_with_pymupdf_columns(_pdf(tmp_path, (54, 240)), _quiet)
    for text in ("The Old Mill", "Second Printing"):
        amid, heights = _places(paras, text)
        assert amid == [False] * 10 and max(heights) - min(heights) < 0.001
    amid, heights = _places(paras, "The Moral")
    assert amid == [False] + [True] * 9 and heights == sorted(heights, reverse=True)
