"""EB-458: a running head that shares its type with the text is taken off by its printed row.

Set in the type of the text and close above it, a page head comes out of the line builder as the first words of the
page's first paragraph ("The Old Mill 113 the river rises"), and a page foot as the last words of the last one. What
tells such a row is where it stands: the page's own number at one end of it, at the height and in the type size in which
other pages have theirs. The pages are invented and built with PyMuPDF; the extractor reads them as it reads a book.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

LEFT, TOP, LINE = 54, 100, 14
PAGES = 10


def _quiet(*_a, **_k) -> None:
    pass


def _lines(page: int) -> list[str]:
    """The text of a page: 30 full lines, each with its page and line in words that occur once in the book."""
    return [f"line {n} of leaf {page} says that the mill stood by the river for many years" for n in range(1, 31)]


def _book(path: Path, head=None, foot=None, title=None, pages: int = PAGES, size=11.0, first=None, last=None,
          drop=lambda n: 0, scrap=None) -> str:
    """head, foot: page -> the words of the row just above or below the text, over its middle, in the text's own type.
    size: their type size, or page -> size. drop: page -> how much lower than usual the head stands.
    scrap: page -> words set in 24 pt at the left end of the head's row."""
    doc = fitz.open()
    for page_no in range(1, pages + 1):
        page = doc.new_page(width=432, height=648)

        def put(y: float, text: str, s: float = 11.0, middle: bool = False) -> None:
            x = 216 - fitz.get_text_length(text, fontname="helv", fontsize=s) / 2 if middle else LEFT
            page.insert_text((x, y), text, fontname="helv", fontsize=s)

        if title and page_no in title:
            put(TOP - 30, title[page_no], 20.0)
        type_size = size(page_no) if callable(size) else size
        if head and head(page_no):
            put(TOP - LINE + drop(page_no), head(page_no), type_size, middle=True)
        if scrap and scrap(page_no):
            put(TOP - LINE, scrap(page_no), 24.0)
        lines = _lines(page_no)
        if first and first(page_no):
            lines[0] = first(page_no)
        if last and last(page_no):
            lines[-1] = last(page_no)
        for n, text in enumerate(lines):
            put(TOP + n * LINE, text)
        if foot and foot(page_no):
            put(TOP + len(lines) * LINE, foot(page_no), type_size, middle=True)
    doc.save(path)
    return str(path)


def _paras(pdf: str, take_off: bool = True) -> list[dict]:
    paras, _ = ett.extract_with_pdfminer_html(pdf, _quiet)
    if take_off:
        ett._take_off_running_heads(paras, _quiet)
    return [p for p in paras if not p.get("is_page_marker") and p.get("text", "").strip()]


def _text(paras: list[dict]) -> str:
    """What the book prints: the paragraphs that are not marked as running heads."""
    return " ".join(p["text"] for p in paras if not p.get("_is_a2_running_header"))


def _whole(text: str, pages: int = PAGES) -> bool:
    return all(line in text for page in range(1, pages + 1) for line in _lines(page))


def _mill(page: int) -> str:
    """Left-hand pages: number and book; right-hand pages: chapter and number. The PDF is 100 pages behind the print."""
    return f"{page + 100} The Old Mill" if page % 2 == 0 else f"Of Rivers {page + 100}"


def test_a_head_in_the_type_of_the_text_is_taken_off_the_first_paragraph(tmp_path: Path) -> None:
    pdf = _book(tmp_path / "b.pdf", head=_mill)
    assert any(p["text"].startswith("102 The Old Mill line 1") for p in _paras(pdf, take_off=False)), "not glued"
    text = _text(_paras(pdf))
    assert "Mill" not in text and "Of Rivers" not in text
    assert _whole(text)


def test_a_foot_is_taken_off_the_end_of_the_last_paragraph(tmp_path: Path) -> None:
    pdf = _book(tmp_path / "b.pdf", foot=lambda n: f"{n + 100} Chapter {n // 4 + 1}")
    assert any(p["text"].endswith("many years 102 Chapter 1") for p in _paras(pdf, take_off=False)), "not glued"
    text = _text(_paras(pdf))
    assert "Chapter" not in text
    assert _whole(text)


def test_a_page_number_whose_figures_stand_apart_counts(tmp_path: Path) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: f"1 {n // 10} {n % 10} The Old Mill")))
    assert "Mill" not in text and _whole(text)


def test_a_head_that_lost_its_number_goes_with_the_others(tmp_path: Path) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: "The Old Mill" if n == 7 else f"{n + 100} The Old Mill")))
    assert "Mill" not in text and _whole(text)


@pytest.mark.parametrize("misread", ["lO7 The Old Mill", "l O7 The Old Mill", "The Old Mill 1O7", "The Old Mill 1 Q$",
                                     "xvi The Old Mill"])
def test_a_head_whose_number_is_misread_goes_with_the_others(tmp_path: Path, misread: str) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: misread if n == 7 else f"{n + 100} The Old Mill")))
    assert "Mill" not in text and _whole(text)


def test_a_long_word_beside_the_heads_words_is_no_misread_number(tmp_path: Path) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf",
                              head=lambda n: "Below The Old Mill" if n == 7 else f"{n + 100} The Old Mill")))
    assert text.count("Below The Old Mill") == 1 and _whole(text)


def test_a_large_scrap_in_its_row_does_not_make_a_head_large(tmp_path: Path) -> None:
    """A scan's mark read as a letter in 24 pt: the row's size is that of its words."""
    paras = _paras(_book(tmp_path / "b.pdf", head=lambda n: f"{n + 100} The Old Mill", scrap=lambda n: n == 7 and "!"))
    assert "Mill" not in _text(paras) and _whole(_text(paras))


def test_a_title_with_its_own_number_stays(tmp_path: Path) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: "3 The Old Mill" if n == 7 else f"{n + 100} The Old Mill",
                              size=lambda n: 14.0 if n == 7 else 11.0)))
    assert text.count("3 The Old Mill") == 1 and _whole(text)


def test_a_label_where_the_heads_have_one_stays(tmp_path: Path) -> None:
    """The heads say "102 Chapter 1"; "Chapter 2" at the top of page 7 opens that chapter."""
    text = _text(_paras(_book(tmp_path / "b.pdf",
                              head=lambda n: "Chapter 2" if n == 7 else f"{n + 100} Chapter {1 if n < 7 else 2}")))
    assert text.count("Chapter 2") == 1 and "Chapter 1" not in text and _whole(text)


def test_a_head_that_stands_apart_is_marked(tmp_path: Path) -> None:
    paras = _paras(_book(tmp_path / "b.pdf", head=_mill, size=8.0))
    heads = [p for p in paras if re.search("Mill|Rivers", p["text"]) and "line" not in p["text"]]
    assert len(heads) == PAGES and all(p.get("_is_a2_running_header") for p in heads)
    assert all(p.get("_header_copy_fix3_saw") for p in heads), "a copy left on a later page would become a heading"
    assert _whole(_text(paras))


def test_the_number_goes_with_the_words_of_its_head(tmp_path: Path) -> None:
    """The number stands at the left margin, apart from the words: two paragraphs, one printed row."""
    doc = fitz.open(_book(tmp_path / "words.pdf", head=lambda n: "The Old Mill", size=8.0))
    for page_no, page in enumerate(doc, 1):
        page.insert_text((LEFT, TOP - LINE), str(page_no + 100), fontname="helv", fontsize=8)
    doc.save(tmp_path / "b.pdf")
    paras = _paras(str(tmp_path / "b.pdf"))
    assert sum(p["text"].strip().isdigit() for p in paras) == PAGES, "not apart"
    text = _text(paras)
    assert not re.search(r"\b1[01]\d\b", text) and "Mill" not in text and _whole(text)


def test_a_head_of_a_page_scanned_askew_goes_with_the_others(tmp_path: Path) -> None:
    """Its own page's number: it may stand a little lower, in type that the scan made larger."""
    pdf = _book(tmp_path / "b.pdf", head=_mill, size=lambda n: 13.0 if n == 6 else 8.0, drop=lambda n: -9 if n == 6 else 0)
    assert "Mill" not in _text(_paras(pdf))


def test_a_title_at_the_height_of_the_heads_stays(tmp_path: Path) -> None:
    """Israelology's "APPENDIX I" stands where the heads stand, but in larger type and without a number."""
    pdf = _book(tmp_path / "b.pdf", head=lambda n: "The Old Mill" if n == 3 else f"{n + 100} The Old Mill",
                size=lambda n: 11.0 if n == 3 else 8.5)
    assert [p["page_number"] for p in _paras(pdf) if "Mill" in p["text"] and not p.get("_is_a2_running_header")] == [3]


def test_a_note_with_the_pages_number_is_no_foot_among_bare_page_numbers(tmp_path: Path) -> None:
    """Pegis: note 21 at the foot of page 21, where chapter openings have their page number. The heads are at the top."""
    pdf = _book(tmp_path / "b.pdf", head=_mill, size=8.0,
                foot=lambda n: "107 See the old book on rivers" if n == 7 else str(n + 100))
    assert "See the old book on rivers" in _text(_paras(pdf))


def test_the_title_that_the_heads_repeat_stays(tmp_path: Path) -> None:
    pdf = _book(tmp_path / "b.pdf", head=lambda n: None if n == 1 else f"{n + 100} The Old Mill", title={1: "The Old Mill"})
    paras = _paras(pdf)
    assert [p["page_number"] for p in paras if "Mill" in p["text"] and not p.get("_is_a2_running_header")] == [1]


def test_a_book_with_one_numbered_item_a_page_keeps_its_items(tmp_path: Path) -> None:
    items = ["Drink Water", "Walk Home", "Sleep Early", "Read Aloud", "Bake Bread", "Plant Trees", "Write Letters",
             "Learn Names", "Mend Socks", "Sing Songs"]
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: f"{n} {items[n - 1]}")))
    assert all(item in text for item in items)


@pytest.mark.parametrize("label", ["Chapter", "DAY", "Psalm"])
def test_a_label_with_its_number_is_no_head(tmp_path: Path, label: str) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: f"{label} {n}")))
    assert all(f"{label} {n}" in text for n in range(1, PAGES + 1))


def test_a_number_that_is_not_the_pages_own_is_text(tmp_path: Path) -> None:
    years = [1914, 1871, 1902, 1848, 1789, 1815, 1933, 1688, 1756, 1862]
    text = _text(_paras(_book(tmp_path / "b.pdf", first=lambda n: f"{years[n - 1]} was a hard year at the mill")))
    assert all(f"{y} was a hard year at the mill" in text for y in years)


def _row(page: int, text: str, y: float = 600.0, size: float = 9.0, place: str = "top") -> dict:
    return {"place": place, "n": 0, "y": y, "size": size, "page": page, "text": text}


def _taken(rows: list[dict]) -> list[str]:
    heads = ett._running_head_rows(rows)
    return [row["text"] for row in rows if id(row) in heads]


def test_rows_with_the_pages_number_at_no_common_height_are_text() -> None:
    assert _taken([_row(n, f"{n + 100} The Old Mill", y=600 - 8 * n) for n in range(1, PAGES + 1)]) == []


@pytest.mark.parametrize("text", ["107 Of Mills and Rivers", "The Old Mill"])
def test_a_row_far_from_the_height_of_the_heads_is_text(text: str) -> None:
    heads = [_row(n, f"{n + 100} The Old Mill") for n in range(1, 7)]
    assert text in _taken([*heads, _row(7, text, y=591)])
    assert text not in _taken([*heads, _row(7, text, y=570)])


def test_a_long_row_is_text() -> None:
    long = " ".join(["the mill stood by the river"] * 5)
    assert _taken([_row(n, f"{n + 100} {long}") for n in range(1, PAGES + 1)]) == []


def test_a_scans_hidden_courier_does_not_become_code_again(tmp_path: Path) -> None:
    """EB-430 took such a layer for no code; the paragraph that is built again keeps to that."""
    doc = fitz.open()
    for n in range(1, PAGES + 1):
        page = doc.new_page(width=432, height=648)
        for row, text in enumerate([f"{n + 100} The Old Mill", *(f"line {i} of leaf {n} by the river" for i in range(1, 21))]):
            page.insert_text((LEFT, TOP + row * LINE), text, fontname="cour", fontsize=11)
    doc.save(tmp_path / "b.pdf")
    paras, _ = ett.extract_with_pdfminer_html(str(tmp_path / "b.pdf"), _quiet)
    glued = [p for p in paras if "Mill" in p.get("text", "") and "line 1 " in p["text"]]
    assert len(glued) == PAGES and all(p["is_monospace"] for p in glued), "not glued"
    for p in paras:
        p["is_monospace"] = False
    ett._take_off_running_heads(paras, _quiet)
    assert not any(p["is_monospace"] or "Mill" in p["text"] or "\n" in p["text"] for p in glued)


def test_four_pages_do_not_make_a_head(tmp_path: Path) -> None:
    text = _text(_paras(_book(tmp_path / "b.pdf", head=lambda n: f"{n + 100} The Old Mill" if n <= 4 else None)))
    assert text.count("The Old Mill") == 4


def test_a_page_number_alone_on_its_row_is_left_to_the_page_number_step(tmp_path: Path) -> None:
    paras = _paras(_book(tmp_path / "b.pdf", foot=lambda n: str(n + 100), size=8.0))
    alone = [p for p in paras if p["text"].strip().isdigit()]
    assert len(alone) == PAGES and not any(p.get("_is_a2_running_header") for p in alone)


def test_a_page_number_glued_to_the_text_is_taken_off(tmp_path: Path) -> None:
    pdf = _book(tmp_path / "b.pdf", foot=lambda n: str(n + 100))
    assert any(p["text"].endswith("many years 102") for p in _paras(pdf, take_off=False)), "not glued"
    text = _text(_paras(pdf))
    assert not re.search(r"\b1[01]\d\b", text) and _whole(text)


def test_the_paragraph_keeps_what_was_found_out_about_it(tmp_path: Path) -> None:
    paras, _ = ett.extract_with_pdfminer_html(_book(tmp_path / "b.pdf", head=_mill), _quiet)
    glued = next(p for p in paras if p.get("text", "").startswith("102 The Old Mill line 1"))
    glued["is_footnote"] = True
    ett._take_off_running_heads(paras, _quiet)
    assert glued["text"].startswith("line 1 of leaf 2") and glued["is_footnote"] and glued["_margin_zone"]
    assert glued["char_count"] == len(glued["text"]) and glued["line_count"] == 30
    assert not any("_edge_lines" in p for p in paras)


def test_the_book_comes_out_without_heads_and_its_sentences_run_over_the_page_turn(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ett, "text_llm_enabled", lambda: False)
    output = tmp_path / "b.html"
    ett.process_kindle_html(_book(tmp_path / "b.pdf", head=_mill), str(output), _quiet, no_cache=True,
                            extract_images=False, skip_footnotes=True)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", output.read_text(encoding="utf-8")))
    assert "Mill" not in text and "Of Rivers" not in text
    assert _whole(text)
    assert all(f"for many years line 1 of leaf {n}" in text for n in range(2, PAGES + 1))


@pytest.mark.parametrize("second, level", [
    ("Reading the Rivers in the Light of the Hills", "h1"),     # the same words turned round: a title of its own
    ("Reading the Hills in the Light of the Rivers", "p"),      # the title page's title over the text again
])
def test_a_title_with_the_words_of_the_title_before_it_in_another_order_is_no_repeat(second: str, level: str) -> None:
    """With the page heads out of the text, no false heading stands between a chapter's title and its section's."""
    body = "The river rises in the hills and runs down to the sea through seven villages and one town. " * 3

    def para(text: str, page: int, size: float = 11.0) -> dict:
        return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
                "is_all_caps": False, "is_centered": size > 11, "char_count": len(text)}

    paras: list[dict] = []
    for page, title in ((1, "The Sea"), (60, "Reading the Hills in the Light of the Rivers"), (120, second), (180, "The Road")):
        paras += [{"is_page_marker": True, "page_number": page, "text": ""}, para(title, page, 24.0)]
        paras += [para(body, page), para(body, page)]
    html, _ = ett.format_paragraphs_as_html(paras, 11.0, [], lambda _m: None)
    found = [m[1] for m in re.finditer(r"<(h[1-6]|p)[^>]*>([^<]*)</\1>", html) if m[2] == second]
    assert found[-1] == level
