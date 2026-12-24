"""EB-504: chapter labels, a chapter's title and a note that says only "Ibid." are no running headers.

The heading step takes a short line that stands on five pages or more for a running header and keeps its first copy
only. It compares lines without the page number at either end. Three kinds of real text were lost that way:

1. "Chapter 1", "Chapter 2", ... are all "chapter" without their number. Only the first one stayed (r02 had 1 of 8
   chapters in its contents list). The check for a heading that comes again within 50 pages takes the number off too.
2. A chapter named like the book: the title page has the first copy, the page heads repeat it, and the chapter's own
   title was one more copy.
3. "Ibid.", also with the note's number before it.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402

BODY = 11.0
TEXT = "The river rises in the hills and runs down to the sea through seven villages and one town"


def _quiet(_message: str) -> None:
    pass


def _para(text: str, page: int, size: float = BODY, **extra) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text), **extra}


def _title(text: str, page: int, size: float = 18.0) -> dict:
    return _para(text, page, size, is_centered=True)


def _head(text: str, page: int, size: float = 9.0) -> dict:
    return _para(text, page, size, is_centered=True)


def _html(tops: dict[int, list[dict]], pages: int = 120, bookmarks: list[tuple[str, int]] = (),
          feet: dict[int, list[dict]] | None = None) -> str:
    """A book of plain pages; tops gives what stands above the text of a page, feet what stands under it.

    It is long enough that no line stands on a tenth of its pages: such lines fall to an earlier filter (A2).
    """
    paras: list[dict] = []
    for page in range(1, pages + 1):
        paras.append({"is_page_marker": True, "page_number": page, "text": ""})
        paras += tops.get(page, [])
        paras.append(_para(f"{TEXT}, as page {page} of the book says.", page))
        paras += (feet or {}).get(page, [])
    marks = [{"title": t, "page": n, "level": 1, "front_matter": False, "back_matter": False} for t, n in bookmarks]
    return ett.format_paragraphs_as_html(paras, BODY, marks, _quiet)[0]


def _lines(html: str) -> list[str]:
    """Every heading and paragraph without the plain text of the pages."""
    found = (re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m[2])).strip()
             for m in re.finditer(r"<(h[1-6]|p)\b[^>]*>(.*?)</\1>", html, re.S))
    return [t for t in found if t and not t.startswith(TEXT)]


def _headings(html: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", m[2]).strip() for m in re.finditer(r"<(h[1-6])\b[^>]*>(.*?)</\1>", html, re.S)]


# ── 1. a label and its number ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label", ["Chapter", "CHAPTER", "Part", "Book", "Volume", "Section", "Lecture", "Article",
                                   "Lesson", "Unit", "Appendix"])
def test_every_numbered_label_is_a_heading(label: str) -> None:
    names = [f"{label} {n}" for n in range(1, 8)]
    html = _html({5 * n: [_title(name, 5 * n)] for n, name in enumerate(names, 1)})
    assert _headings(html) == names


def test_the_label_stays_where_the_word_alone_is_on_many_pages() -> None:
    """The word alone is a line that repeats; the numbered label is not a copy of it."""
    names = [f"Chapter {n}" for n in range(1, 5)]
    tops = {5 * n: [_title(name, 5 * n)] for n, name in enumerate(names, 1)}
    for page in range(30, 37):
        tops[page] = [_head("chapter", page)]
    assert [t for t in _lines(_html(tops)) if t != "chapter"] == names


def test_a_label_that_heads_the_pages_of_its_chapter_is_still_a_running_header() -> None:
    tops = {5: [_title("CHAPTER 3", 5)], **{n: [_head("CHAPTER 3", n)] for n in range(6, 14)}}
    assert _lines(_html(tops)) == ["CHAPTER 3"]


@pytest.mark.parametrize("title, head", [("INDEX OF NAMES", "{n} INDEX OF NAMES"), ("INDEX OF NAMES", "INDEX OF NAMES {n}"),
                                         ("Chapters", "{n} Chapters"), ("Chapter 2", "{n} Chapter 2"),
                                         ("Chapter 2", "Chapter 2 {n}")])
def test_page_heads_with_a_page_number_are_still_a_running_header(title: str, head: str) -> None:
    """Also when the head is a label with its own number: only the page number comes off "92 Chapter 2"."""
    tops = {19: [_title(title, 19)], **{n: [_head(head.format(n=n), n)] for n in range(20, 30)}}
    assert _lines(_html(tops)) == [title]


# ── 2. a title that the running headers repeat ──────────────────────────────────────────────────────────────

NAME = "The Seven Villages"


def _named_like_the_book(own: list[dict], pages: range = range(11, 19)) -> dict[int, list[dict]]:
    return {1: [_title(NAME, 1, 24.0)], 10: own, **{n: [_head(NAME, n)] for n in pages}}


@pytest.mark.parametrize("before", [[], ["The Hills"]])
def test_a_chapter_named_like_the_book_keeps_its_title(before: list[str]) -> None:
    """The title page's copy becomes text (EB-476), also when no other chapter stands between the two."""
    tops = _named_like_the_book([_title(NAME, 10)])
    tops[4] = [_title(name, 4) for name in before]
    html = _html(tops, bookmarks=[("The Hills", 4), (NAME, 10)])
    assert _headings(html) == [*before, NAME]
    assert html.index(f">{NAME}</h") > html.index('id="page_10"')
    assert _lines(html) == [NAME, *before, NAME]


def test_the_title_is_kept_where_its_heads_stand_on_a_tenth_of_the_pages() -> None:
    """Such heads fall to the earlier filter (A2), which marks the chapter's title too. The title page's copy, larger
    than all others, stays a heading there (EB-476)."""
    html = _html(_named_like_the_book([_title(NAME, 10)]), pages=40, bookmarks=[("The Hills", 4), (NAME, 10)])
    assert _headings(html) == _lines(html) == [NAME, NAME]


@pytest.mark.parametrize("number", ["3", "3.", "III", "Three", "THREE", "Chapter 3", "CHAPTER III"])
def test_a_title_under_its_chapters_number_is_kept_without_a_bookmark(number: str) -> None:
    html = _html(_named_like_the_book([_title(number, 10), _title(NAME, 10)]))
    assert _lines(html) == [NAME, number, NAME]


@pytest.mark.parametrize("why, own", [
    ("in the header's type", [_head(NAME, 10)]),
    ("hardly larger than the text", [_title(NAME, 10, BODY * 1.1)]),
])
def test_a_page_head_on_the_bookmarks_page_is_no_title(why: str, own: list[dict]) -> None:
    html = _html(_named_like_the_book(own), bookmarks=[("The Hills", 4), (NAME, 10)])
    assert _lines(html) == [NAME], why


@pytest.mark.parametrize("why, own", [
    ("nothing says that a chapter begins here", [_title(NAME, 10)]),
    ("the line above is no number", [_title("A Word Before", 10), _title(NAME, 10)]),
    ("the number is a page number in small type", [_para("Three", 10, 9.0), _title(NAME, 10)]),
])
def test_a_large_copy_elsewhere_is_still_a_running_header(why: str, own: list[dict]) -> None:
    assert _lines(_html(_named_like_the_book(own))).count(NAME) == 1, why


def test_a_number_at_the_foot_of_the_page_before_makes_no_title() -> None:
    html = _html(_named_like_the_book([_title(NAME, 10)]), feet={9: [_title("9", 9)]})
    assert _lines(html).count(NAME) == 1


def test_large_heads_of_a_scan_are_no_titles_even_on_the_bookmarks_page() -> None:
    """Pegis: the page heads themselves are in large type, so a large copy says nothing."""
    tops = {1: [_title(NAME, 1, 24.0)], **{n: [_head(NAME, n, 18.0)] for n in range(10, 19)}}
    assert _lines(_html(tops, bookmarks=[("The Hills", 4), (NAME, 10)])) == [NAME]


def test_large_heads_under_their_page_numbers_are_no_titles() -> None:
    """A title stands once; Pegis has a hundred heads in large type under the number of the page."""
    tops = {1: [_title(NAME, 1, 24.0)], **{n: [_head(NAME, n)] for n in range(10, 16)}}
    for n in (20, 25, 30):
        tops[n] = [_title(str(n), n), _title(NAME, n)]
    assert _lines(_html(tops)).count(NAME) == 1


def test_a_mark_without_letters_is_no_title() -> None:
    tops = {n: [_head(",", n)] for n in range(10, 19)}
    tops[14] = [_title("3", 14), _title(",", 14)]
    assert _lines(_html(tops)).count(",") == 1


# ── 3. notes that say only where the last one was from ──────────────────────────────────────────────────────

@pytest.mark.parametrize("note", ["Ibid.", "ibid", "Ibid., p. 4.", "2. Ibid.", "12 Ibid.", "Idem.", "Loc. cit.",
                                  "Op. cit., 7"])
def test_the_same_short_note_on_many_pages_is_kept(note: str) -> None:
    html = _html({n: [_para(note, n, 9.0)] for n in range(20, 30)})
    assert _lines(html).count(note) == 10


@pytest.mark.parametrize("head", ["Ibidem Tales", "Identity", "2. Identity"])
def test_a_header_that_only_begins_like_such_a_note_is_still_dropped(head: str) -> None:
    assert _lines(_html({n: [_head(head, n)] for n in range(20, 30)})) == [head]
