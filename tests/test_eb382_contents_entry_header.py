"""EB-382 D2: a contents entry must not take the place of the chapter title it lists.

The formatter's FIX 3 treats a short text found on 5 or more pages as a running header: it keeps the first copy
and skips the rest. It also matches a paragraph after taking a page number off its start or end, so
"238 INDEX OF MODERN AUTHORS" counts as a copy of "INDEX OF MODERN AUTHORS".

A contents entry ("15 Up to Their Necks in Mischief 295", chapter number and page number) matches the same way.
Where the contents pages are not recognised as such, the entry came first, was kept as the copy, and the chapter
title itself was skipped as a repeat. In Codex Magica this hid itself while the contents line was letter-split
("M i sc h i ef"); once D2 mended it, chapters 15, 17 and 18 lost their titles.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from extract_tts_text import format_paragraphs_as_html  # noqa: E402

TITLE = "Up to Their Necks in Mischief"
BODY = ("When the lodge met that winter the members spoke of little else, and the minutes record the matter "
        "at length over several evenings, with every objection noted.")


def _quiet(_msg: str) -> None:
    pass


def para(text: str, page: int, size: float = 12.0, **extra) -> dict:
    base = {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text)}
    base.update(extra)
    return base


def marker(page: int) -> dict:
    return {"is_page_marker": True, "page_number": page, "text": ""}


def _book(contents_line: str, head: str) -> list[dict]:
    """Front pages, a contents page (no "Contents" heading), a chapter opening, then pages under a running head."""
    paragraphs = []
    for page in range(1, 31):
        paragraphs.append(marker(page))
        if page == 4:
            paragraphs += [para("14 Silence, Slaves 285", page), para(contents_line, page),
                           para("16 Hand On Heart 300", page)]
        elif page == 10:
            paragraphs += [para("FIFTEEN", page, is_centered=True),
                           para(TITLE, page, size=18.0, is_bold=True, is_centered=True),
                           para(f"{BODY} (page {page})", page)]
        elif 11 <= page <= 16:
            paragraphs += [para(head.format(page=page), page, size=9.0), para(f"{BODY} (page {page})", page)]
        else:
            paragraphs.append(para(f"{BODY} (page {page})", page))
    return paragraphs


def _html(paragraphs: list[dict]) -> str:
    result = format_paragraphs_as_html(paragraphs, 12.0, bookmarks=[], log=_quiet)
    return result[0] if isinstance(result, tuple) else result


def _headings(html: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", m.group(1)).strip() for m in re.finditer(r"<h[1-6][^>]*>(.*?)</h[1-6]>", html, re.S)]


def _paragraphs_with(html: str, needle: str) -> int:
    return sum(1 for m in re.finditer(r"<(p|h[1-6])[^>]*>(.*?)</\1>", html, re.S)
               if needle.lower() in re.sub(r"<[^>]+>", "", m.group(2)).lower())


def test_the_chapter_title_survives_a_contents_entry_that_lists_it() -> None:
    html = _html(_book(f"15 {TITLE} 295", "UP TO THEIR NECKS IN MISCHIEF"))
    assert TITLE in _headings(html)


def test_the_contents_entry_itself_is_kept() -> None:
    html = _html(_book(f"15 {TITLE} 295", "UP TO THEIR NECKS IN MISCHIEF"))
    assert f"15 {TITLE} 295" in html


def test_the_running_heads_after_the_title_are_still_skipped() -> None:
    html = _html(_book(f"15 {TITLE} 295", "UP TO THEIR NECKS IN MISCHIEF"))
    # The contents entry and the title; none of the six heads.
    assert _paragraphs_with(html, TITLE) == 2


def test_running_heads_numbered_on_one_side_are_still_skipped() -> None:
    html = _html(_book(f"15 {TITLE} 295", "{page} UP TO THEIR NECKS IN MISCHIEF"))
    assert TITLE in _headings(html)
    assert _paragraphs_with(html, TITLE) == 2


def test_a_header_always_numbered_on_one_side_keeps_only_its_first_copy() -> None:
    """No title and no contents entry: "238 Index of Modern Authors" is kept once, as before.

    The book is long enough (6 copies in 80 pages) that the A2 filter, which drops every copy, does not apply.
    """
    paragraphs = []
    for page in range(1, 81):
        paragraphs.append(marker(page))
        if 11 <= page <= 16:
            paragraphs.append(para(f"{page + 227} Index of Modern Authors", page))
        paragraphs.append(para(f"{BODY} (page {page})", page))
    assert _paragraphs_with(_html(paragraphs), "Index of Modern Authors") == 1
