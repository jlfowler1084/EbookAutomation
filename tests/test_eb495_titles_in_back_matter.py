"""EB-495: a bookmark's title that stands on the bookmark's own page is a heading in the back matter too.

From the notes on, a title that matched a bookmark was a heading only when it was "Notes", "Index" or another of a few
words. The rule is there for the chapter titles that the notes repeat. It also took "Acknowledgments" and "About the
Authors", and an index title that is set letter by letter or links back to the contents.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402

BODY = "The river rises in the hills and runs down to the sea through seven villages and one town. " * 3


def _quiet(_msg: str) -> None:
    pass


def _para(text: str, page: int, size: float = 11.0, **extra) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": False, "is_centered": False, "char_count": len(text), **extra}


def _title(text: str, page: int, size: float = 18.0, **extra) -> dict:
    """A title of the back matter; the chapter titles are larger, so its size alone does not make it one."""
    return _para(text, page, size, is_centered=True, **extra)


def _bookmark(title: str, page: int, level: int = 1) -> dict:
    return {"title": title, "page": page, "level": level, "front_matter": False, "back_matter": False}


def _book(back: list[dict], bookmarks: list[dict]) -> str:
    """Three chapters on pages 1 to 6, notes on 7 and 8 that repeat the chapter titles, and then this back matter."""
    names = {1: "The Hills", 3: "The Villages", 5: "The Sea"}
    paras: list[dict] = []
    for page in range(1, 7):
        paras.append({"is_page_marker": True, "page_number": page, "text": ""})
        if page in names:
            paras.append(_title(names[page], page, 24.0))
        paras += [_para(BODY, page), _para(BODY, page)]
    paras += [{"is_page_marker": True, "page_number": 7, "text": ""}, _title("Notes", 7)]
    for name in names.values():
        paras += [_para(name, 7, 13.0, is_bold=True), _para("A note on the source of this chapter, and where it is kept.", 7)]
    last = 7
    for p in back:
        if p["page_number"] != last:
            last = p["page_number"]
            paras.append({"is_page_marker": True, "page_number": last, "text": ""})
        paras.append(p)
    marks = [_bookmark(t, n) for n, t in names.items()] + [_bookmark("Notes", 7)] + bookmarks
    html, _ = ett.format_paragraphs_as_html(paras, 11.0, marks, _quiet)
    return html


def _headings(html: str) -> list[tuple[str, str]]:
    return [(m[1], re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m[2])).strip())
            for m in re.finditer(r"<(h[1-6])[^>]*>(.*?)</\1>", html, re.S)]


@pytest.mark.parametrize("title", ["Acknowledgments", "About the Authors", "Subject Index", "What to Read Next?"])
def test_a_title_on_its_bookmarks_page_is_a_heading(title: str) -> None:
    html = _book([_title(title, 9), _para(BODY, 9)], [_bookmark(title, 9)])
    assert ("h1", title) in _headings(html)


@pytest.mark.parametrize("bookmarks", [[], [_bookmark("The Hills", 7, level=2)]])
def test_a_chapter_title_repeated_in_the_notes_is_no_heading(bookmarks: list[dict]) -> None:
    """Also when the notes of each chapter have a bookmark of their own: the contents would name each chapter twice."""
    found = [t for _, t in _headings(_book([], bookmarks)) if t != "Front Matter"]
    assert found == ["The Hills", "The Villages", "The Sea", "Notes"]


@pytest.mark.parametrize("printed, bookmark", [("About the Authors", "ABOUT THE AUTHORS"), ("INDEX OF NAMES", "Index of Names")])
def test_the_title_keeps_its_printed_letters(printed: str, bookmark: str) -> None:
    # the last bookmark of the page is another one, so nothing else puts the bookmark's title in
    html = _book([_title(printed, 9), _para(BODY, 9)], [_bookmark(bookmark, 9), _bookmark("A", 9, level=2)])
    assert ("h1", printed) in _headings(html)


def test_a_linked_title_keeps_its_printed_letters_and_a_plain_one_gets_the_bookmarks() -> None:
    """As before EB-495: a heading takes the spelling of its page's bookmark, but a linked one never did."""
    marks = [_bookmark("SUBJECT INDEX", 9)]
    linked = '<a href="#__goto_page_2">Subject Index\n</a>'
    assert ("h1", "Subject Index") in _headings(_book([_title(linked, 9), _para(BODY, 9)], marks))
    assert ("h1", "SUBJECT INDEX") in _headings(_book([_title("Subject Index", 9), _para(BODY, 9)], marks))


def test_a_back_matter_title_is_no_part_of_the_book() -> None:
    """Chapters at level 2 with no part over them: the index's heading alone calls for no "Front Matter" heading."""
    paras: list[dict] = []
    names = ["The Hills", "The Villages", "The Sea", "The Town"]
    for n, name in enumerate(names):
        paras += [{"is_page_marker": True, "page_number": n + 1, "text": ""}, _title(name, n + 1, 24.0),
                  _para(BODY, n + 1)]
    paras += [{"is_page_marker": True, "page_number": 5, "text": ""}, _title("Notes", 5), _para(BODY, 5),
              {"is_page_marker": True, "page_number": 6, "text": ""}, _title("Subject Index", 6), _para(BODY, 6)]
    marks = [_bookmark(name, n + 1, level=2) for n, name in enumerate(names)]
    marks += [{**_bookmark("Notes", 5), "back_matter": True}, {**_bookmark("Subject Index", 6), "back_matter": True}]
    html, _ = ett.format_paragraphs_as_html(paras, 11.0, marks, _quiet)
    assert _headings(html) == [("h2", name) for name in names] + [("h1", "Notes"), ("h1", "Subject Index")]


def test_the_fallback_uses_the_title_on_the_page_and_overwrites_nothing() -> None:
    """More headings than a book can have are all taken down; then each bookmark's title goes back in. It took the place
    of the first paragraph on the page, also where the title itself stood there (EB-448)."""
    paras: list[dict] = []
    for page in range(1, 61):
        paras += [{"is_page_marker": True, "page_number": page, "text": ""}, _title(f"Line number {page} of a list", page, 24.0),
                  _para(BODY, page)]
    paras += [{"is_page_marker": True, "page_number": 61, "text": ""}, _title("Index", 61),
              _para("Symbols", 61, is_bold=True), _para("adders, 12", 61)]
    log: list[str] = []
    html, _ = ett.format_paragraphs_as_html(paras, 11.0, [_bookmark("Index", 61)], log.append)
    assert any("fallback promotion" in line for line in log)
    page = html[html.index('<a id="page_61">'):]
    assert ("h1", "Index") in _headings(page) and page.count("Index</") == 1
    assert "Symbols" in page


def test_only_the_title_is_the_heading_when_a_page_head_has_its_words() -> None:
    html = _book([_para("ABOUT THE AUTHORS", 9, 11.0, is_centered=True), _title("About the Authors", 9), _para(BODY, 9)],
                 [_bookmark("About the Authors", 9)])
    assert [h for h in _headings(html) if h[1].lower() == "about the authors"] == [("h1", "About the Authors")]
    assert html.index("ABOUT THE AUTHORS") < html.index("About the Authors</h1>")


@pytest.mark.parametrize("printed", ['<a href="#__goto_page_2">BIBLIOGRAPHY\n</a>',
                                     '<a href="#__goto_page_2">B I B L I O G R A P H Y\n</a>', "B IBLIOGRAPHY"])
def test_a_linked_or_letter_spaced_title_is_the_heading_and_its_page_heads_go(printed: str) -> None:
    back = [_title(printed, 9), _para("Author, A Book on Rivers (London, 1900).", 9, 9.0)]
    for page in range(10, 16):
        back += [_para(f"Bibliography {page + 90}", page, 11.0, is_centered=True),
                 _para(f"Author {page}, A Second Book on Rivers (London, 1910).", page, 9.0)]
    # the bookmark of the letter A points to the same page, after the title's own
    html = _book(back, [_bookmark("Bibliography", 9), _bookmark("A", 9, level=2)])
    level, text = _headings(html)[-1]
    assert (level, text.lower()) == ("h1", "bibliography")
    assert not re.search(r"Bibliography 1\d\d", html)
