"""EB-383: books whose chapters the extractor found none of.

Each fix has its own invented paragraphs; one real-book check per fix runs only when the
source file is present (the EB-383 books live in processing/batch-2026-06-07 of the main tree).

F1 (Crowley, The Book of the Law): a chapter label on a line of its own ("Chapter II") was welded
onto the verse before it, or pulled the verse after it into itself, by the page-fragment rejoin, so
the "Chapter X" rule never saw a bare label.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
CODE_ROOT = TESTS_DIR.parent
sys.path.insert(0, str(CODE_ROOT / "tools"))

from extract_tts_text import (  # noqa: E402
    _fix_word_merges_html,
    _mark_a2_running_headers,
    extract_with_pdfminer_html,
    format_paragraphs_as_html,
    rejoin_html_fragments,
)

# Data lives in the main tree; a worktree has no processing/ of its own.
DATA_ROOT = CODE_ROOT if (CODE_ROOT / "processing").is_dir() else CODE_ROOT.parent.parent
BATCH_DIR = DATA_ROOT / "processing" / "batch-2026-06-07"


def _quiet(_msg: str) -> None:
    pass


def para(text: str, page: int = 1, size: float = 12.0, **extra) -> dict:
    base = {"text": text, "page_number": page, "font_size": size, "is_bold": False,
            "is_italic": False, "is_all_caps": False, "is_centered": False,
            "char_count": len(text)}
    base.update(extra)
    return base


def texts(paragraphs: list[dict]) -> list[str]:
    return [p["text"] for p in paragraphs if p.get("text", "").strip()]


# ── F1: a standalone chapter label is never merged into or out of ────────────

def test_label_is_not_welded_onto_a_line_ending_in_a_numeral() -> None:
    paragraphs = [para("as delivered by XCIII = 418 to DCLXVI"),
                  para("Chapter I"),
                  para("1. Had! The manifestation of Nuit.")]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert texts(paragraphs) == ["as delivered by XCIII = 418 to DCLXVI", "Chapter I",
                                 "1. Had! The manifestation of Nuit."]


def test_label_does_not_pull_the_next_verse_into_itself() -> None:
    paragraphs = [para("66. The Manifestation of Nuit is at an end.", page=6),
                  para("Chapter II", page=6),
                  para("1. Nu! the hiding of Hadit.", page=6)]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert texts(paragraphs) == ["66. The Manifestation of Nuit is at an end.", "Chapter II",
                                 "1. Nu! the hiding of Hadit."]


@pytest.mark.parametrize("label", ["CHAPTER ONE", "Part 2", "Book Three", "Volume IV",
                                   "Chapter 12.", "Chapter Twenty-One"])
def test_other_label_forms_stay_standalone(label: str) -> None:
    paragraphs = [para("and so it was written in"), para(label), para("the first words of it")]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert label in texts(paragraphs)


def test_a_sentence_that_mentions_a_chapter_still_joins() -> None:
    paragraphs = [para("This argument is developed further in"),
                  para("Chapter 3 of the report, where the authors argue it at length.")]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert texts(paragraphs) == ["This argument is developed further in Chapter 3 of the report, "
                                 "where the authors argue it at length."]


def test_a_lowercase_continuation_still_joins() -> None:
    paragraphs = [para("The council met in"), para("part of the old palace, as before.")]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert texts(paragraphs) == ["The council met in part of the old palace, as before."]


# ── F2: a size seen on one page only does not set the chapter level ──────────

_BODY = ("The argument of this chapter turns on a single question, and the answer it gives is "
         "neither simple nor final, but it is the one the evidence will bear.")


# ── F3: a chapter title printed as a picture takes its bookmark's title ──────

_PROSE = ("Consider this: the oldest accounts agree on very little, but on this they agree, that the "
          "heroes of old were men of renown and that their story begins before the flood. ") * 3


def _picture_page(doc, picture_top: float, picture_width: float, text_top: float | None,
                  text: str = _PROSE) -> None:
    import fitz
    page = doc.new_page(width=432, height=648)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 10), 0)
    pix.clear_with(180)
    left = (432 - 432 * picture_width) / 2
    top = 648 * picture_top
    page.insert_image(fitz.Rect(left, top, left + 432 * picture_width, top + 80), pixmap=pix)
    if text_top is not None:
        page.insert_textbox(fitz.Rect(40, 648 * text_top, 392, 640), text, fontsize=11)


def _bookmark(title: str, page: int, **extra) -> dict:
    bm = {"title": title, "page": page, "level": 2, "front_matter": False, "back_matter": False}
    bm.update(extra)
    return bm


def test_bookmark_pages_topped_by_a_picture_are_flagged(tmp_path: Path) -> None:
    import fitz
    from extract_tts_text import _mark_picture_titled_bookmarks
    doc = fitz.open()
    _picture_page(doc, 0.09, 0.54, 0.28)          # 1: chapter banner, then text
    _picture_page(doc, 0.40, 0.54, 0.10)          # 2: text first, picture lower down
    _picture_page(doc, 0.09, 0.54, None)          # 3: picture and no text (a half-title)
    _picture_page(doc, 0.09, 0.10, 0.28)          # 4: a small ornament, not a title
    _picture_page(doc, 0.09, 0.54, 0.28)          # 5: banner, but the bookmark is front matter
    pdf = tmp_path / "banners.pdf"
    doc.save(pdf)
    bookmarks = [_bookmark("Chapter 1. Heroes of Old", 1), _bookmark("Chapter 2. Text First", 2),
                 _bookmark("Half-Title", 3), _bookmark("Chapter 4. Ornament", 4),
                 _bookmark("Contents", 5, front_matter=True)]
    _mark_picture_titled_bookmarks(str(pdf), bookmarks, _quiet)
    assert [bool(bm.get("title_is_picture")) for bm in bookmarks] == [True, False, False, False, False]


_SECTION = "Section I: The Antediluvian Epoch"


def _chapter_pages(title_as_text: bool, title_centered: bool = True) -> list[dict]:
    # A section heading in text, as in Genesis 6: with no heading at all, an older
    # zero-heading fallback would rewrite the page's first short paragraph instead.
    paragraphs = [{"is_page_marker": True, "page_number": 15, "text": ""},
                  para(_SECTION, page=15, size=18.0, is_centered=True),
                  para(_BODY, page=15, size=11.0),
                  {"is_page_marker": True, "page_number": 16, "text": ""}]
    if title_as_text:
        paragraphs.append(para("Chapter 1. Heroes of Old", page=16,
                               size=18.0 if title_centered else 11.0, is_centered=title_centered))
    paragraphs += [para("The Nephilim were on the earth in those days.", page=16, size=11.0,
                        is_italic=True),
                   para(_BODY, page=16, size=11.0), para(_BODY, page=16, size=11.0)]
    return paragraphs


def _format_with(paragraphs: list[dict], bookmarks: list[dict]) -> str:
    result = format_paragraphs_as_html(paragraphs, 11.0, bookmarks=bookmarks, log=_quiet)
    return result[0] if isinstance(result, tuple) else result


def test_a_picture_titled_chapter_gets_its_bookmark_title_as_heading() -> None:
    html = _format_with(_chapter_pages(title_as_text=False),
                        [_bookmark(_SECTION, 15), _bookmark("Chapter 1. Heroes of Old", 16, title_is_picture=True)])
    found = headings(html)
    assert [(t, x) for t, x in found if x == "Chapter 1. Heroes of Old"] == [("h1", "Chapter 1. Heroes of Old")]
    page_16 = html.index('<a id="page_16">')
    assert page_16 < html.index("Chapter 1. Heroes of Old") < html.index("The Nephilim were")


def test_without_the_picture_flag_nothing_is_added() -> None:
    html = _format_with(_chapter_pages(title_as_text=False),
                        [_bookmark(_SECTION, 15), _bookmark("Chapter 1. Heroes of Old", 16)])
    assert "Chapter 1. Heroes of Old" not in html


@pytest.mark.parametrize("centered", [True, False], ids=["display_title", "plain_text_title"])
def test_a_title_that_is_also_text_is_not_doubled(centered: bool) -> None:
    html = _format_with(_chapter_pages(title_as_text=True, title_centered=centered),
                        [_bookmark(_SECTION, 15), _bookmark("Chapter 1. Heroes of Old", 16, title_is_picture=True)])
    assert html.count("Chapter 1. Heroes of Old") == 1


@pytest.mark.parametrize("first_line", ["Cain was then building a city of his own.", ""],
                         ids=["centred_epigraph", "empty_centred_line"])
def test_a_centred_line_under_the_picture_does_not_stand_in_for_the_title(first_line: str) -> None:
    # Genesis 6: under the picture title comes a centred epigraph in a larger type (or an
    # empty centred line). The page fallback took it as the page's heading candidate, so
    # 59 of 99 chapters got no title.
    paragraphs = [{"is_page_marker": True, "page_number": 15, "text": ""},
                  para(_SECTION, page=15, size=25.0, is_centered=True),
                  para(_BODY, page=15, size=11.0),
                  {"is_page_marker": True, "page_number": 16, "text": ""},
                  para(first_line, page=16, size=21.5, is_centered=True),
                  para(_BODY, page=16, size=11.0), para(_BODY, page=16, size=11.0)]
    html = _format_with(paragraphs, [_bookmark(_SECTION, 15),
                                     _bookmark("Chapter 1. Heroes of Old", 16, title_is_picture=True)])
    found = headings(html)
    assert ("h1", "Chapter 1. Heroes of Old") in found
    assert html.index('<a id="page_16">') < html.index("Chapter 1. Heroes of Old")
    if first_line:
        assert html.index("Chapter 1. Heroes of Old") < html.index(first_line)
        assert not any(tag in ("h1", "h2") and text == first_line for tag, text in found)


def test_a_printed_title_with_merged_words_is_still_the_title() -> None:
    # Atomic Habits p.144: a picture of the number, then the title as text with two words
    # merged ("EveryDay"); the bookmark carries the number ("16: ... Every Day"). The page
    # already gets its heading from the title text, so no second title is written.
    paragraphs = [{"is_page_marker": True, "page_number": 15, "text": ""},
                  para(_SECTION, page=15, size=25.0, is_centered=True),
                  para(_BODY, page=15, size=11.0),
                  {"is_page_marker": True, "page_number": 16, "text": ""},
                  para("How to Stick with Good Habits EveryDay", page=16, size=22.5, is_centered=True),
                  para(_BODY, page=16, size=11.0), para(_BODY, page=16, size=11.0)]
    html = _format_with(paragraphs, [_bookmark(_SECTION, 15),
                                     _bookmark("16: How to Stick with Good Habits Every Day", 16,
                                               title_is_picture=True)])
    assert html.count("How to Stick with Good Habits") == 1
    assert any(tag in ("h1", "h2") and "How to Stick" in text for tag, text in headings(html))


def test_genesis6_chapter_bookmarks_are_picture_titled() -> None:
    import glob
    from extract_tts_text import _mark_picture_titled_bookmarks, extract_bookmarks
    hits = glob.glob(str(BATCH_DIR / "*Genesis 6 Conspiracy*.pdf"))
    if not hits:
        pytest.skip("EB-383 source not present: Genesis 6")
    bookmarks = extract_bookmarks(hits[0], _quiet)
    _mark_picture_titled_bookmarks(hits[0], bookmarks, _quiet)
    chapters = [bm for bm in bookmarks if bm["title"].startswith("Chapter ")]
    assert len(chapters) == 98
    assert all(bm.get("title_is_picture") for bm in chapters)
    assert not any(bm.get("title_is_picture") for bm in bookmarks
                   if bm["title"].startswith("Section") or bm.get("front_matter") or bm.get("back_matter"))


# ── F2: a size seen on one page only does not set the chapter level (tests) ──

def _invented_book(front: list[dict], chapters: list[tuple[str, str]], number_size: float,
                   title_size: float) -> list[dict]:
    """Front matter, then one chapter a page: a centred number line, a centred title, body text."""
    paragraphs = list(front)
    for n, (number, title) in enumerate(chapters, start=10):
        paragraphs += [para(number, page=n, size=number_size, is_centered=True),
                       para(title, page=n, size=title_size, is_centered=True)]
        paragraphs += [para(_BODY, page=n, size=11.0) for _ in range(4)]
    return paragraphs


def _format(paragraphs: list[dict]) -> str:
    result = format_paragraphs_as_html(paragraphs, 11.0, bookmarks=[], log=_quiet)
    return result[0] if isinstance(result, tuple) else result


_CHAPTERS = [("ONE", "Of Hermetic Traditions"), ("TWO", "Of Masonic Lodges"),
             ("THREE", "Of Rosicrucian Societies"), ("FOUR", "Of the Transcendentalists")]


def test_a_one_page_ornament_does_not_take_the_chapter_level() -> None:
    ornament = para("1", page=3, size=30.0, is_centered=True)
    html = _format(_invented_book([ornament], _CHAPTERS, 18.5, 14.0))
    found = headings(html)
    assert [t for tag, t in found if tag == "h1"] == ["ONE", "TWO", "THREE", "FOUR"]
    assert ("h1", "1") not in found


def test_a_size_on_two_pages_only_does_not_take_the_chapter_level() -> None:
    # Versluis: the title (page 1) and a display "3" (page 5) share the largest size.
    front = [para("The Esoteric Origins", page=1, size=24.0, is_centered=True),
             para("3", page=5, size=24.0, is_centered=True)]
    html = _format(_invented_book(front, _CHAPTERS, 18.5, 14.0))
    assert [t for tag, t in headings(html) if tag == "h1"] == ["ONE", "TWO", "THREE", "FOUR"]


def test_a_largest_size_on_three_pages_still_sets_the_chapter_level() -> None:
    parts = []
    for page, name in ((3, "Book the First"), (40, "Book the Second"), (80, "Book the Third")):
        parts += [para(name, page=page, size=30.0, is_centered=True), para(_BODY, page=page, size=11.0)]
    html = _format(_invented_book(parts, _CHAPTERS, 18.5, 14.0))
    assert [t for tag, t in headings(html) if tag == "h1"] == ["Book the First", "Book the Second",
                                                              "Book the Third"]


def test_with_no_recurring_size_the_largest_still_sets_the_chapter_level() -> None:
    book = [para("The Only Title", page=1, size=24.0, is_centered=True)]
    book += [para(_BODY, page=p, size=11.0) for p in range(2, 8)]
    html = _format(book)
    assert ("h1", "The Only Title") in headings(html)


def headings(html: str) -> list[tuple[str, str]]:
    found = re.findall(r"<(h[1-6])(?:\s[^>]*)?>(.*?)</\1>", html, re.DOTALL)
    return [(tag, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip()) for tag, inner in found]


def _html_for(pdf: Path) -> str:
    para_dicts, body_size = extract_with_pdfminer_html(str(pdf), _quiet)
    _fix_word_merges_html(para_dicts, _quiet)
    _mark_a2_running_headers(para_dicts, _quiet)
    para_dicts = rejoin_html_fragments(para_dicts, body_size, _quiet)
    result = format_paragraphs_as_html(para_dicts, body_size, bookmarks=[], log=_quiet)
    return result[0] if isinstance(result, tuple) else result


def test_crowley_has_its_three_chapters() -> None:
    pdf = BATCH_DIR / "Unknown - Aleister Crowley - Book Of The Law.pdf"
    if not pdf.is_file():
        pytest.skip(f"EB-383 source not present: {pdf.name}")
    html = _html_for(pdf)
    assert headings(html) == [("h2", "Chapter I"), ("h2", "Chapter II"), ("h2", "Chapter III")]
