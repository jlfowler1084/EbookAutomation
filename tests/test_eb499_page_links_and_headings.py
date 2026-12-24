"""EB-499: a PDF's links to its own pages stay out of the text, and the headings no longer lean on them.

The line builder wrote every link into the text as markup, and the markup of a page link came out again only just
before the notes were linked. Until then the line joining and the heading step read it as text: a paragraph was cut
where a link began, a title with a link was too long for a heading, a contents page ended in the wrong place.

Some headings had been right only because of that markup. Four rules of the heading step now find them by what the
book prints: a chapter's number in words, the last page of a contents list, "Section I" over chapters, and a part
whose page is a picture.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402

BODY = 11.0
TEXT = "The river rises in the hills and runs down to the sea through seven villages and one town"
WEB = "https://lodge.example/minutes"


def _quiet(_message: str) -> None:
    pass


# ---- 1. page links and the text ------------------------------------------------------------------------------------

def _pdf(path: Path, links: bool) -> Path:
    """Contents, three chapters whose titles link back to it, and a cross-reference in the middle of a sentence."""
    titles = [f"{name} and the long way from the hills to the harbour" for name in ("Rivers", "Bridges", "Mills")]
    doc = fitz.open()

    def write(page: fitz.Page, y: float, text: str, size: float = 11, font: str = "tiro") -> float:
        page.insert_text((72, y), text, fontsize=size, fontname=font)
        return y

    contents = doc.new_page()
    write(contents, 90, "Contents", 18, "tibo")
    for k, title in enumerate(titles):
        write(contents, 130 + 20 * k, f"{title}  {2 + 4 * k}")
    for chapter, title in enumerate(titles):
        for n in range(4):
            page = doc.new_page()
            top = 80.0
            if n == 0:
                write(page, 90, title, 16, "tibo")
                top = 130.0
            for block in range(5):
                for k in range(4):
                    write(page, top + 80 * block + 14 * k,
                          (f"They went over the {title.split()[0].lower()} again in the spring of {1900 + 10 * n + block},",
                           "and, as the second chapter tells, no two of them came back",
                           "by the same road, which was a pity, because the old road",
                           "had been the better one.")[k])
            write(page, 760, f"{len(doc)}")
    if links:
        for page in doc:
            for area in page.search_for("the second chapter tells"):
                page.insert_link({"kind": fitz.LINK_GOTO, "from": area + (0.6, 0, -0.6, 0), "page": 5,
                                  "to": fitz.Point(0, 0)})
            for title in titles:
                for area in page.search_for(title):
                    page.insert_link({"kind": fitz.LINK_GOTO, "from": area + (0.6, 0, -0.6, 0),
                                      "page": 0 if page.number else 1 + 4 * titles.index(title), "to": fitz.Point(0, 0)})
    doc.set_toc([[1, title, 2 + 4 * k] for k, title in enumerate(titles)])
    doc.save(path)
    doc.close()
    return path


def _converted(pdf: Path) -> tuple[str, list[str]]:
    said: list[str] = []
    out = pdf.with_suffix(".html")
    ett.process_kindle_html(str(pdf), str(out), said.append, no_cache=True, extract_images=False)
    return out.read_text(encoding="utf-8"), said


def test_a_pdf_with_page_links_comes_out_like_the_same_pdf_without(tmp_path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    linked, said = _converted(_pdf(tmp_path / "a" / "book.pdf", links=True))
    plain, _ = _converted(_pdf(tmp_path / "b" / "book.pdf", links=False))
    assert any("66 internal" in m for m in said), "the test's own links are missing"
    assert linked == plain
    assert linked.count("<h") >= 3 and "__goto_page_" not in linked


def test_only_web_links_are_collected_and_page_links_are_counted(tmp_path) -> None:
    doc = fitz.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 90), "the minutes and the second chapter", fontsize=11)
    page = doc[1]
    page.insert_link({"kind": fitz.LINK_URI, "uri": WEB, "from": page.search_for("minutes")[0]})
    for number in (0, 1):
        page = doc[number]
        page.insert_link({"kind": fitz.LINK_GOTO, "page": 2, "to": fitz.Point(0, 0),
                          "from": page.search_for("second chapter")[0]})
    pdf = tmp_path / "links.pdf"
    doc.save(pdf)
    said: list[str] = []
    links = ett.extract_pdf_links(str(pdf), said.append)
    assert {page: [link["uri"] for link in on_page] for page, on_page in links.items()} == {2: [WEB]}
    assert any("1 external" in m and "2 internal" in m for m in said)


def test_a_pdf_with_nothing_but_page_links_has_none_to_write(tmp_path) -> None:
    doc = fitz.open()
    for _ in range(2):
        doc.new_page().insert_text((72, 90), "the second chapter", fontsize=11)
    doc[0].insert_link({"kind": fitz.LINK_GOTO, "page": 1, "to": fitz.Point(0, 0),
                        "from": doc[0].search_for("second chapter")[0]})
    pdf = tmp_path / "links.pdf"
    doc.save(pdf)
    said: list[str] = []
    assert ett.extract_pdf_links(str(pdf), said.append) == {}
    assert any("1 internal" in m for m in said)


# ---- the heading step on invented paragraphs -------------------------------------------------------------------------

def _para(text: str, page: int, size: float = BODY, **extra) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text), **extra}


def _title(text: str, page: int, size: float = 18.0) -> dict:
    return _para(text, page, size, is_centered=True)


def _mark(title: str, page: int, level: int = 2, **extra) -> dict:
    return {"title": title, "page": page, "level": level, "front_matter": False, "back_matter": False, **extra}


def _html(tops: dict[int, list[dict]], bookmarks: list[dict], pages: int = 60, bare: tuple[int, ...] = (),
          pictures: tuple[int, ...] = ()) -> str:
    """A book of plain pages; tops gives what stands above the text of a page. A bare page has nothing else on it."""
    paras: list[dict] = []
    for page in range(1, pages + 1):
        paras.append({"is_page_marker": True, "page_number": page, "text": ""})
        paras += tops.get(page, [])
        if page not in bare:
            paras.append(_para(f"{TEXT}, as page {page} of the book says.", page))
    images = {page: [{"path": f"images/p{page}.png"}] for page in pictures}
    return ett.format_paragraphs_as_html(paras, BODY, bookmarks, _quiet, page_images=images)[0]


def _headings(html: str) -> list[tuple[int, str]]:
    return [(int(m[1]), re.sub(r"<[^>]+>", "", m[2]).strip())
            for m in re.finditer(r"<h([1-6])\b[^>]*>(.*?)</h\1>", html, re.S)]


# ---- 2. a chapter's number in words ----------------------------------------------------------------------------------

def _under(line: dict) -> str:
    """A chapter page that prints the line, and another chapter with its title: a book without any heading is special."""
    return _html({5: [line], 20: [_title("The Mill", 20)]}, [_mark("The Hills", 5, 1), _mark("The Mill", 20, 1)])


@pytest.mark.parametrize("printed, heading", [("one", "one"), ("o n e", "one"), ("t w e l v e", "twelve"),
                                              ("twenty", "twenty")])
def test_a_number_word_alone_in_a_headings_type_is_a_chapters_number(printed: str, heading: str) -> None:
    assert _headings(_under(_title(printed, 5))) == [(1, heading), (1, "The Mill")]


@pytest.mark.parametrize("text", ["river", "o n", "one road", "one by one"])
def test_any_other_line_in_small_letters_is_still_no_heading(text: str) -> None:
    html = _under(_title(text, 5))
    assert _headings(html) == [(1, "The Mill")]
    assert f">{text}<" in html


def test_a_number_word_in_the_type_of_the_text_is_text() -> None:
    assert _headings(_under(_para("one", 5, BODY, is_bold=True))) == [(1, "The Mill")]


# ---- 3. the last page of a contents list -----------------------------------------------------------------------------

NAMES = ["The Hills", "The Bridge", "The Harbour", "The Mill"]


def _with_contents(last_page: list[dict], marks: list[dict]) -> str:
    listed = [_para(name, 3) for name in NAMES[:3]]
    opens = {mark["page"]: [_title(mark["title"], mark["page"])] for mark in marks if mark["page"] > 4}
    return _html({3: [_title("Contents", 3), *listed], 4: last_page, **opens}, marks, bare=(3, 4))


def test_one_entry_on_the_next_page_still_belongs_to_the_contents() -> None:
    marks = [_mark(name, 10 * n, 1) for n, name in enumerate(NAMES, 1)]
    html = _with_contents([_para("The Mill", 4)], marks)
    assert [text for _, text in _headings(html)] == ["Contents", *NAMES]
    assert html.count("The Mill") == 1


def test_a_chapter_that_opens_after_the_contents_does_not() -> None:
    """Its page has one line that a bookmark gives too, in the type of the entries, but the bookmark is that page's own."""
    marks = [_mark("The Mill", 4, 1), *(_mark(name, 10 * n, 1) for n, name in enumerate(NAMES[:3], 1))]
    html = _with_contents([_para("The Mill", 4, is_bold=True)], marks)
    assert "The Mill" in [text for _, text in _headings(html)]


def test_a_title_after_the_contents_does_not_when_its_bookmark_is_a_page_off() -> None:
    """The bookmark leads to page 5; the title stands alone on page 4, larger than the entries of the list."""
    marks = [_mark("The Mill", 5, 1), *(_mark(name, 10 * n, 1) for n, name in enumerate(NAMES[:3], 1))]
    listed = [_para(name, 3) for name in NAMES]
    chapters = {10 * n: [_title(name, 10 * n)] for n, name in enumerate(NAMES[:3], 1)}
    html = _html({3: [_title("Contents", 3), *listed], 4: [_title("The Mill", 4)], **chapters}, marks, bare=(3, 4))
    assert "The Mill" in [text for _, text in _headings(html)]


def test_a_page_with_other_text_does_not_belong_to_the_contents() -> None:
    marks = [_mark(name, 10 * n, 1) for n, name in enumerate(NAMES, 1)]
    html = _with_contents([_para("The Mill", 4), _para("For my sister, who knew the road.", 4)], marks)
    assert "For my sister, who knew the road." in html


# ---- 4. "Section I" over chapters ------------------------------------------------------------------------------------

def _outline(*titles: str) -> list[dict]:
    return [_mark(title, 4 + 3 * n) for n, title in enumerate(titles)]


def _levels(marks: list[dict]) -> dict[str, int]:
    html = _html({mark["page"]: [_title(mark["title"], mark["page"])] for mark in marks}, marks)
    return {text: level for level, text in _headings(html)}


def test_numbered_sections_over_chapters_stand_above_them() -> None:
    marks = _outline("Section I: Water", "Chapter 1. Hills", "Chapter 2. Rivers", "Section II: Stone",
                     "Chapter 3. Bridges", "Section III: Wood", "Chapter 4. Mills")
    assert _levels(marks) == {mark["title"]: 1 if mark["title"].startswith("Section") else 2 for mark in marks}


def test_the_outline_that_the_caller_gave_is_not_changed() -> None:
    marks = _outline("Section I: Water", "Chapter 1. Hills", "Section II: Stone", "Chapter 2. Bridges")
    _levels(marks)
    assert {mark["level"] for mark in marks} == {2}


@pytest.mark.parametrize("titles", [
    ("Chapter 1. Hills", "Section 1: Water", "Springs", "Section 2: Stone", "Quarries"),        # inside a chapter
    ("1 Hills", "Section 1: Water", "Springs", "Section 2: Stone", "Quarries"),                 # the same, no "Chapter"
    ("Hills", "Section 1: Water", "Springs", "Section 2: Stone", "Quarries", "Rivers",
     "Section 1: Fords", "Shallows", "Section 2: Ferries", "Ropes"),                            # counted again
    ("Section I: Water", "Section II: Stone", "Section III: Wood", "Section IV: Iron", "Section V: Rope", "Mills"),
    ("Section I: Water", "Hills", "Rivers", "Bridges", "Mills", "Section II: Stone"),           # nothing under the last
])
def test_other_sections_stay_where_they_were(titles: tuple[str, ...]) -> None:
    assert _levels(_outline(*titles)) == dict.fromkeys(titles, 2)


def test_one_section_is_no_part() -> None:
    marks = [*_outline("Section I: Water", "Hills", "Rivers", "Bridges", "Mills"), _mark("Afterword", 40, 1)]
    assert _levels(marks)["Section I: Water"] == 2


# ---- 5. a part whose page is a picture -------------------------------------------------------------------------------

def test_a_part_whose_page_is_a_picture_has_its_heading() -> None:
    marks = [_mark("PART I: WATER", 10, 1), _mark("Hills", 12), _mark("Rivers", 20), _mark("PART II: STONE", 30, 1),
             _mark("Mills", 32), _mark("Bridges", 40)]
    chapters = {mark["page"]: [_title(mark["title"], mark["page"])] for mark in marks if mark["level"] == 2}
    html = _html(chapters, marks, bare=(10, 30), pictures=(10, 30))
    assert _headings(html) == [(mark["level"], mark["title"]) for mark in marks]
    assert html.index("PART I: WATER") < html.index("images/p10.png")


def test_no_heading_for_a_picture_page_that_is_no_part_or_has_text_or_no_picture() -> None:
    marks = [_mark("Map of the river", 10, 1), _mark("PART I: WATER", 20, 1), _mark("PART II: STONE", 30, 1),
             _mark("Hills", 40)]
    html = _html({40: [_title("Hills", 40)]}, marks, bare=(10, 30), pictures=(10, 20))
    assert [text for _, text in _headings(html)] == ["Hills"]


# ---- 6. a title in italics under its chapter's label -----------------------------------------------------------------

def _labelled(italic_line: str, bookmark: str = "{n} {name}") -> str:
    """Five chapters, each "Chapter n" over its title; the third has the given line in italics under its label."""
    names = [*NAMES, "The Road"]
    marks = [_mark(bookmark.format(n=n, name=name.upper()), 10 * n) for n, name in enumerate(names, 1)]
    tops = {10 * n: [_title(f"Chapter {n}", 10 * n, 14.0), _title(name, 10 * n)] for n, name in enumerate(names, 1)}
    tops[30][1] = {**_title(italic_line, 30), "is_italic": True}
    return _html(tops, marks)


def test_a_title_in_italics_under_its_label_is_the_title_and_no_epigraph() -> None:
    html = _labelled("The Harbour")
    assert [text for level, text in _headings(html) if level == 2] == [
        "1 THE HILLS", "2 THE BRIDGE", "3 THE HARBOUR", "4 THE MILL", "5 THE ROAD"]
    assert "<blockquote>" not in html


def test_a_label_that_the_bookmark_names_too_stands_for_the_chapter() -> None:
    """Dionysius: "CHAPTER XII" is the chapter's heading, and each chapter has its subject in italics under it."""
    html = _labelled("The Harbour", bookmark="Chapter {n}. {name}")
    assert "<blockquote>\n<p><em>The Harbour</em></p>\n</blockquote>" in html
    assert (2, "THE HARBOUR") not in _headings(html) and (2, "The Harbour") not in _headings(html)


@pytest.mark.parametrize("line", ["All roads lead down to the water.", "The Mill"])
def test_other_italics_under_a_label_are_still_an_epigraph(line: str) -> None:
    """Also words that are the title of another page's bookmark."""
    html = _labelled(line)
    assert f"<blockquote>\n<p><em>{line}</em></p>\n</blockquote>" in html


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
