"""EB-426: a contents page must not swallow the book.

The formatter skips the pages of a printed contents list. It finds "Contents", scans the next pages
for contents-like lines (at most 8 pages, within the first 15% of the book), and then used a look-ahead
end (the next bookmark match, or the next large bold heading on another page) as a floor with no limit.
The Essential Woodworker has no bookmarks and no large bold heading until a second "Table of Contents"
on page 203, so pages 6-202 were skipped and 536 words of a 204-page book survived.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from extract_tts_text import format_paragraphs_as_html  # noqa: E402

BODY = ("The first thing to learn is how to hold the saw, and the second is how to let it do the work "
        "without forcing it through the cut, which only wanders the line.")


def _quiet(_msg: str) -> None:
    pass


def para(text: str, page: int, size: float = 12.0, **extra) -> dict:
    base = {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": False, "is_centered": False, "char_count": len(text)}
    base.update(extra)
    return base


def marker(page: int) -> dict:
    return {"is_page_marker": True, "page_number": page, "text": ""}


def _book(contents: dict[int, list[str]], last_page: int, late_contents_page: int | None) -> list[dict]:
    paragraphs = []
    for page in range(1, last_page + 1):
        paragraphs.append(marker(page))
        if page in contents:
            paragraphs += [para(line, page) for line in contents[page]]
        elif page == late_contents_page:
            paragraphs.append(para("Table of Contents", page, size=36.0, is_bold=True))
        elif page > max(contents):
            paragraphs.append(para(f"{BODY} (page {page})", page))
    return paragraphs


def _html(paragraphs: list[dict]) -> str:
    result = format_paragraphs_as_html(paragraphs, 12.0, bookmarks=[], log=_quiet)
    return result[0] if isinstance(result, tuple) else result


def test_a_late_bold_heading_does_not_stretch_the_contents_over_the_body() -> None:
    contents = {6: ["Contents", "Introduction", "1 Basic Woodworking Skills", "2 Joints"],
                7: ["3 Construction and design", "4 Drawers, Handles and Boxes", "Appendices"]}
    html = _html(_book(contents, last_page=204, late_contents_page=203))
    kept = [page for page in range(9, 203) if f"(page {page})" in html]
    assert kept == list(range(9, 203))


def test_a_contents_list_with_page_numbers_is_still_skipped() -> None:
    contents = {6: ["Contents", "Chapter 1 The Saw 12", "Chapter 2 The Plane 31", "Chapter 3 Joints 55"],
                7: ["Chapter 4 Drawers 80", "Chapter 5 Boxes 102", "Index 199"]}
    html = _html(_book(contents, last_page=60, late_contents_page=None))
    assert "The Plane 31" not in html and "Boxes 102" not in html
    assert "(page 9)" in html and "(page 60)" in html


@pytest.mark.parametrize("late_page", [12, 20])
def test_a_floor_inside_the_front_of_the_book_is_still_used(late_page: int) -> None:
    # A look-ahead end inside the scan's reach still extends the skipped region, as before.
    contents = {6: ["Contents", "Introduction", "1 Basic Woodworking Skills"]}
    paragraphs = _book(contents, last_page=200, late_contents_page=late_page)
    html = _html(paragraphs)
    assert f"(page {late_page - 1})" not in html
    assert f"(page {late_page + 1})" in html
