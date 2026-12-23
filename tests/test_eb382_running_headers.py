"""EB-382 D1: running headers that A2 missed.

A2 (`_mark_a2_running_headers`) marks a repeated line only when it is on 5 pages or more and on 10% of the
book's pages, and FIX 3 in `format_paragraphs_as_html` also needs 5 pages. Three kinds of header got through:

1. A header in small type over a short chapter: Twelve Steps kept "STEP NINE" on pages 84-87. Rule: a line in the
   top or bottom margin band, smaller than body type and not a footnote, printed the same (page number and spaces
   aside) on 3 pages or more, each within 2 pages of the last.
2. A header in body type whose page number is the page's own, welded to the first line of the page: Versluis
   "The wellMELVILLE 93 known", Pegis "THE SUMMA CONTRA GENTILES 4 be subject", Israelology. Rule: a title in
   capitals and a number at the start of a paragraph in the margin band, where the number is the PDF page less
   the same offset on 3 pages or more. The header is taken off the paragraph, or the paragraph is marked when the
   header is all of it. A lone label ("CHAPTER 3", "ART. 2") is never such a title.
3. A page number spaced out by letter spacing: Codex "1 02 CODEX MAGICA" on 126 pages. A2 now strips a run of
   numbers, not just one, before it groups the lines.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import extract_tts_text  # noqa: E402
from extract_tts_text import (  # noqa: E402
    _mark_a2_running_headers,
    extract_with_pdfminer_html,
    format_paragraphs_as_html,
    rejoin_html_fragments,
)

BODY = 12.0
PAGES = 300


def _quiet(_message: str) -> None:
    pass


def _line(text: str, page: int, *, size: float = 9.0, margin: bool = True, heading=None,
          footnote: bool = False) -> dict:
    line = {"text": text, "page_number": page, "is_page_marker": False, "heading_level": heading,
            "_margin_zone": margin, "font_size": size}
    if footnote:
        line["is_footnote"] = True
    return line


def _marked(lines: list[dict]) -> list[bool]:
    """Run A2 over the lines inside a 300-page book of plain body paragraphs; say which lines it marked."""
    body = [_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                  pg, size=BODY, margin=False) for pg in range(1, PAGES + 1)]
    _mark_a2_running_headers(body + lines, _quiet, BODY)
    return [bool(line.get("_is_a2_running_header")) for line in lines]


# --- 1. a small-type header over a few pages: marked ---------------------------------------------------------

def test_a_header_on_three_pages_in_a_row_is_marked() -> None:
    assert _marked([_line("STEP NINE", pg) for pg in (84, 85, 86)]) == [True] * 3


def test_a_header_on_the_left_hand_pages_only_is_marked() -> None:
    lines = [_line(f"MELVILLE {pg}", pg) for pg in (102, 104, 106)]
    assert _marked(lines) == [True] * 3


def test_a_header_with_its_page_number_first_is_marked() -> None:
    lines = [_line(f"{pg} Notes to Chapter Three", pg) for pg in (210, 211, 212)]
    assert _marked(lines) == [True] * 3


def test_a_letter_spaced_header_split_differently_on_each_page_is_one_header() -> None:
    lines = [_line(text, pg) for text, pg in (("STEPNI NE", 84), ("STEPN INE", 85), ("STEP NINE", 86))]
    assert _marked(lines) == [True] * 3


def test_a_header_with_a_spaced_out_page_number_is_one_header() -> None:
    lines = [_line(text, pg) for text, pg in (("BAPHLES ME! 1 03", 97), ("BAPHLES ME!", 99), ("BAPHLES ME! 1 05", 101))]
    assert _marked(lines) == [True] * 3


# --- 1. not marked ---------------------------------------------------------------------------------------

def test_an_unnumbered_line_in_body_type_is_left_to_the_other_filters() -> None:
    # A chapter title can be set in body type at the top of its page, above its own running headers.
    assert _marked([_line("Introduction", pg, size=BODY) for pg in (12, 13, 14)]) == [False] * 3


def test_a_footnote_is_not_marked() -> None:
    assert _marked([_line("2 Ibid.", pg, size=7.5, footnote=True) for pg in (105, 106, 107)]) == [False] * 3

def test_a_line_outside_the_margin_band_is_not_marked() -> None:
    assert _marked([_line("STEP NINE", pg, margin=False) for pg in (84, 85, 86)]) == [False] * 3


def test_a_line_on_two_pages_is_not_marked() -> None:
    assert _marked([_line("STEP NINE", pg) for pg in (84, 85)]) == [False] * 2


def test_a_line_repeated_far_apart_is_not_marked() -> None:
    """A heading such as "Notes" at the end of each chapter repeats, but chapters apart."""
    assert _marked([_line("Notes", pg) for pg in (40, 80, 120)]) == [False] * 3


def test_a_gap_of_three_pages_breaks_the_run() -> None:
    assert _marked([_line("STEP NINE", pg) for pg in (84, 86, 89)]) == [False] * 3


def test_a_line_larger_than_body_type_is_not_marked() -> None:
    assert _marked([_line("STEP NINE", pg, size=16.0) for pg in (84, 85, 86)]) == [False] * 3


def test_a_heading_is_not_marked() -> None:
    assert _marked([_line("STEP NINE", pg, heading=2) for pg in (84, 85, 86)]) == [False] * 3


def test_a_long_line_is_not_marked() -> None:
    text = "The same sentence of body text printed at the top of three pages running on"
    assert _marked([_line(text, pg) for pg in (84, 85, 86)]) == [False] * 3


def test_a_label_inside_its_page_is_not_marked() -> None:
    # CSAPP: a figure's labels ("Physical page", "(DRAM)") repeat on pages 842-845, in the margin band but under the
    # running header and the caption. A running header is among the first or last two paragraphs of its page.
    body = [_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                  pg, size=BODY, margin=False) for pg in range(1, PAGES + 1)]
    labels = []
    for pg in (842, 843, 844):
        label = _line("Physical page", pg, size=8.5)
        labels.append(label)
        body += [_line(f"Section 9.3 VM as a Tool for Caching {pg - 34}", pg, size=9.5),
                 _line(f"Figure 9.{pg - 838}", pg, size=9.5), label,
                 _line("A second paragraph of body text below the figure, long enough to be prose here.", pg,
                       size=BODY, margin=False),
                 _line("A third paragraph of body text below the figure, long enough to be prose too.", pg,
                       size=BODY, margin=False)]
    _mark_a2_running_headers(body, _quiet, BODY)
    assert [bool(label.get("_is_a2_running_header")) for label in labels] == [False] * 3


def test_a_line_without_letters_is_not_marked() -> None:
    assert _marked([_line("* * *", pg) for pg in (84, 85, 86)]) == [False] * 3


def test_without_a_body_size_nothing_new_is_marked() -> None:
    lines = [_line("STEP NINE", pg) for pg in (84, 85, 86)]
    body = [_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                  pg, size=BODY, margin=False) for pg in range(1, PAGES + 1)]
    _mark_a2_running_headers(body + lines, _quiet)
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [False] * 3


# --- 2. a header numbered with its page, standalone or welded -------------------------------------------------

BODY_TEXT = "known preference of the brethren for their figures and their old rites goes on"


def _run(lines: list[dict]) -> list[dict]:
    body = [_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                  pg, size=BODY, margin=False) for pg in range(1, PAGES + 1)]
    _mark_a2_running_headers(body + lines, _quiet, BODY)
    return lines


def test_headers_welded_to_the_first_line_of_their_pages_are_taken_off() -> None:
    # Versluis: the header is on the left-hand pages only, its number is the page less 7.
    lines = _run([_line(f"MELVILLE {pg - 7} {BODY_TEXT}", pg, size=BODY) for pg in (100, 104, 106)]
                 + [_line(f"MELVILLE {pg - 7}", pg, size=BODY) for pg in (102,)])
    assert [line["text"] for line in lines[:3]] == [BODY_TEXT] * 3
    assert not any(line.get("_is_a2_running_header") for line in lines[:3])
    assert lines[3].get("_is_a2_running_header")


def test_standalone_numbered_headers_far_apart_are_marked() -> None:
    lines = _run([_line(f"MELVILLE {pg - 7}", pg, size=BODY) for pg in (102, 108, 110)])
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [True] * 3


def test_a_long_title_before_its_number_is_taken_off() -> None:
    lines = _run([_line(f"THE SUMMA CONTRA GENTILES {pg - 36} be subject to the divine ruling, as all things are", pg,
                        size=BODY) for pg in (40, 42, 44)])
    assert [line["text"] for line in lines] == ["be subject to the divine ruling, as all things are"] * 3


def test_a_number_before_the_title_is_taken_off() -> None:
    lines = _run([_line(f"{pg - 16} ENGAGING AGAIN WITH THE SCRIPTURES {BODY_TEXT}", pg, size=BODY) for pg in (40, 42, 44)])
    assert [line["text"] for line in lines] == [BODY_TEXT] * 3


def test_a_number_that_is_not_the_page_is_left() -> None:
    texts = [f"MELVILLE {n} {BODY_TEXT}" for n in (12, 3, 40)]
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (100, 104, 106))])
    assert [line["text"] for line in lines] == texts


@pytest.mark.parametrize("label", ["CHAPTER", "ART.", "FIGURE"])
def test_a_label_numbered_one_a_page_is_left(label: str) -> None:
    # Atomic Habits: the notes of each chapter fill one page, so "CHAPTER 3" ... step with the page.
    texts = [f"{label} {pg - 194} {BODY_TEXT}" for pg in (197, 198, 199)]
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (197, 198, 199))])
    assert [line["text"] for line in lines] == texts


def test_a_numbered_header_on_two_pages_is_left() -> None:
    texts = [f"MELVILLE {pg - 7} {BODY_TEXT}" for pg in (100, 102)]
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (100, 102))])
    assert [line["text"] for line in lines] == texts


def test_a_numbered_header_outside_the_margin_band_is_left() -> None:
    texts = [f"MELVILLE {pg - 7} {BODY_TEXT}" for pg in (100, 102, 104)]
    lines = _run([_line(t, pg, size=BODY, margin=False) for t, pg in zip(texts, (100, 102, 104))])
    assert [line["text"] for line in lines] == texts


# EB-461: Wilsonianism's scan spaces its heads out and sets a stroke before the number: "I N D E X / 2 2 9".

@pytest.mark.parametrize("head", ["INDEX / {}", "I N D E X / {}", "{} / I N D E X", "IND EX | {}", "I N D E X {}"])
def test_a_header_with_a_stroke_before_its_page_number_is_marked(head: str) -> None:
    lines = _run([_line(head.format(" ".join(str(pg - 9)) if pg % 2 else pg - 9), pg, size=BODY)
                  for pg in (217, 220, 224)])
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [True] * 3


def test_a_header_once_in_body_type_is_marked_by_its_copies_in_small_type() -> None:
    # Wilsonianism p.224: the only copy the scan gives in the book's own type. It became a heading.
    small = [_line(f"{pg - 9} / I N D E X", pg, size=7.0) for pg in (217, 219, 221)]
    lines = _run(small + [_line("INDEX / 215", 224, size=BODY)])
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [True] * 4


@pytest.mark.parametrize("texts", [
    ("I N D E X / 1 2", "I N D E X / 3", "I N D E X / 4 0"),                      # not the page's number
    ("C H A P T E R 3", "C H A P T E R 4", "C H A P T E R 5"),                    # a label in its own sequence
    ("I N D E X / 208 and what follows it", "I N D E X / 209 and what follows it", "I N D E X / 210 and more"),
])
def test_a_spaced_out_line_that_is_no_numbered_header_is_left(texts: tuple[str, ...]) -> None:
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (217, 218, 219))])
    assert [line["text"] for line in lines] == list(texts)
    assert not any(line.get("_is_a2_running_header") for line in lines)


def test_a_title_in_lower_case_is_left() -> None:
    texts = [f"Melville {pg - 7} {BODY_TEXT}" for pg in (100, 102, 104)]
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (100, 102, 104))])
    assert [line["text"] for line in lines] == texts


FIRST_LINE = "It is possible to know a cause from its effect in several ways. First,"


def _welded_book(look: dict, size: float, before: str | None = None) -> list[dict]:
    """A book with "THE SUMMA CONTRA GENTILES n" welded to the first line of pages 40, 42 and 44 (n = page - 36), the
    joined line dressed in the header's look; before, if given, is the last paragraph of the page ahead of each."""
    plain = {"is_bold": False, "is_italic": False, "is_centered": False, "is_all_caps": False}
    paras = []
    for pg in range(1, PAGES + 1):
        paras.append({"text": "", "page_number": pg, "is_page_marker": True})
        if pg in (40, 42, 44):
            line = _line(f"THE SUMMA CONTRA GENTILES {pg - 36} {FIRST_LINE}", pg, size=size)
            line.update(plain, char_count=len(line["text"]))
            line.update(look)
            paras.append(line)
        paras.append({**_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                              pg, size=BODY, margin=False), **plain})
        if before and pg + 1 in (40, 42, 44):
            paras.append({**_line(before, pg, size=BODY, margin=False), **plain})
    return paras


@pytest.mark.parametrize("look, size", [({"is_centered": True, "is_all_caps": True}, BODY + 0.5),
                                        ({"is_bold": True}, BODY)], ids=["centred", "bold"])
def test_the_first_line_left_after_its_header_is_body_text(look: dict, size: float) -> None:
    # Pegis: the line builder joins a centred header in capitals, half a point over body type, to the first line of its
    # page, and the joined line takes the header's look. Once the header is taken off, the 70 letters left are the
    # page's first line of body text; still dressed as the header, they were set as an h3. A bold header does the same.
    result = format_paragraphs_as_html(_welded_book(look, size), BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert html.count(FIRST_LINE) == 3
    assert not re.search(r"<h[1-6][^>]*>[^<]*It is possible", html)
    assert "SUMMA" not in html


def test_the_first_line_left_after_its_header_joins_the_sentence_it_goes_on_with() -> None:
    # The page rejoin leaves a short line in capitals alone, as a heading. With the header's capitals still on it,
    # the rest of a sentence broken over the page stayed a paragraph of its own.
    before = "and so the mind comes by the motion of things to the knowledge of that which moves them, for"
    paras = _welded_book({"is_all_caps": True}, BODY, before)
    _mark_a2_running_headers(paras, _quiet, BODY)
    rejoin_html_fragments(paras, BODY, _quiet)
    assert sum(f"{before} {FIRST_LINE}" in p["text"] for p in paras) == 3



NUMBERED_PAGES = (140, 154, 180)
UNNUMBERED_PAGES = (146, 148, 154, 156, 160, 166, 170, 176)


def _two_look_book(title_page: int | None = None) -> list[dict]:
    """A part whose running header "CEREMONIAL PRECEPTS" is printed two ways (Pegis, pages 903-943): numbered with its
    page in body type on three pages, and without a number, centred and larger, on eight, one of them a numbered page
    too. With title_page, the part's own title in the same words heads that page."""
    plain = {"is_bold": False, "is_italic": False, "is_centered": False, "is_all_caps": False}
    look = {**plain, "is_centered": True, "is_all_caps": True}
    paras = []
    for pg in range(1, PAGES + 1):
        paras.append({"text": "", "page_number": pg, "is_page_marker": True})
        if pg in NUMBERED_PAGES:
            paras.append({**_line(f"CEREMONIAL PRECEPTS {pg - 36}", pg, size=BODY), **plain})
        if pg in UNNUMBERED_PAGES or pg == title_page:
            paras.append({**_line("CEREMONIAL PRECEPTS", pg, size=BODY + 3.5, margin=pg != title_page), **look})
        paras.append({**_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                              pg, size=BODY, margin=False), **plain})
    return paras


def test_a_header_printed_two_ways_never_becomes_a_heading() -> None:
    # FIX 3 keeps the first copy of a running header as a heading and drops the rest. Marking the numbered copies took
    # them out before FIX 3 saw them, so the first copy left to it was an unnumbered one, centred and larger: an h3.
    result = format_paragraphs_as_html(_two_look_book(), BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert "CEREMONIAL" not in html


def test_a_title_ahead_of_its_marked_running_headers_is_kept() -> None:
    result = format_paragraphs_as_html(_two_look_book(title_page=130), BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert re.findall(r"<h[1-6][^>]*>([^<]*)</h[1-6]>", html) == ["CEREMONIAL PRECEPTS"]
    assert html.count("CEREMONIAL") == 1


def test_a_small_header_then_a_larger_copy_never_becomes_a_heading() -> None:
    # Rule 1's copies count for FIX 3 as rule 2's do: "STEP NINE" in small type over pages 84-87, then once more
    # centred and larger, is a running header on five pages, and no copy of it is a heading.
    plain = {"is_bold": False, "is_italic": False, "is_centered": False, "is_all_caps": False}
    paras = []
    for pg in range(1, PAGES + 1):
        paras.append({"text": "", "page_number": pg, "is_page_marker": True})
        if 84 <= pg <= 87:
            paras.append({**_line("STEP NINE", pg), **plain, "is_all_caps": True})
        elif pg == 89:
            paras.append({**_line("STEP NINE", pg, size=BODY + 3, margin=False), **plain,
                          "is_centered": True, "is_all_caps": True})
        paras.append({**_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                              pg, size=BODY, margin=False), **plain})
    result = format_paragraphs_as_html(paras, BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert "STEP NINE" not in html


def test_a_section_title_under_its_own_header_is_kept() -> None:
    # Deadsea: the section "The Essene Year" opens on page 49, its title set centred and large just under the page's
    # running header in the same words, and the header goes on over pages 51-57. Rule 1 marks the header's copies. A
    # marked copy stands in for later copies of its header on later pages, not for the title on its own page.
    plain = {"is_bold": False, "is_italic": False, "is_centered": False, "is_all_caps": False}
    paras = []
    for pg in range(1, PAGES + 1):
        paras.append({"text": "", "page_number": pg, "is_page_marker": True})
        if pg in (49, 51, 53, 55, 57):
            paras.append({**_line("The Essene Year", pg), **plain})
        if pg == 49:
            paras.append({**_line("The Essene Year", pg, size=BODY + 2.5), **plain, "is_centered": True})
        paras.append({**_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                              pg, size=BODY, margin=False), **plain})
    result = format_paragraphs_as_html(paras, BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert re.findall(r"<h[1-6][^>]*>([^<]*)</h[1-6]>", html) == ["The Essene Year"]
    assert html.count("The Essene Year") == 1


def test_a_section_title_after_headers_the_frequency_rule_marks_is_kept() -> None:
    # Israelology: the running header "ISRAELOLOGY" stands on every other page, and the frequency rule (A2 before
    # EB-382) marks every copy. A section titled "2. Israelology" follows one of them. Those copies were never FIX 3's
    # to count, so the title is still the first copy FIX 3 sees, and is kept.
    plain = {"is_bold": False, "is_italic": False, "is_centered": False, "is_all_caps": False}
    paras = []
    for pg in range(1, PAGES + 1):
        paras.append({"text": "", "page_number": pg, "is_page_marker": True})
        if 20 <= pg <= 100 and pg % 2 == 0:
            paras.append({**_line("ISRAELOLOGY", pg, size=BODY), **plain, "is_centered": True, "is_all_caps": True})
        if pg == 36:
            paras.append({**_line("2. Israelology", pg, size=BODY, margin=False), **plain,
                          "is_centered": True, "is_bold": True})
        paras.append({**_line(f"An ordinary paragraph of body text on page {pg} that runs on well past sixty letters.",
                              pg, size=BODY, margin=False), **plain})
    result = format_paragraphs_as_html(paras, BODY, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    assert re.findall(r"<h[1-6][^>]*>([^<]*)</h[1-6]>", html) == ["2. Israelology"]
    assert "ISRAELOLOGY" not in html

# --- 1 and 2 in Adobe expert-font glyphs -------------------------------------------------------------------

def _adobe(text: str) -> str:
    """Capitals as Adobe small capitals (U+F761-F77A) and digits as old-style figures (U+F730-F739).

    Versluis prints its headers in an expert font. The first A2 call (STEP 1a2) comes before the encoding is
    normalised (STEP 1c2), so there "MELVILLE 93" is eleven private-use characters, and an ASCII pattern sees
    no title and no number. Unmarked, the header is joined to the next page's first line by the rejoin.
    """
    return "".join(chr(0xF761 + ord(c) - ord("A")) if "A" <= c <= "Z"
                   else chr(0xF730 + ord(c) - ord("0")) if c.isdigit() else c for c in text)


@pytest.mark.parametrize(("title", "pages"), [("MELVILLE", (100, 102, 104, 106)), ("POE", (80, 82, 84, 86))])
def test_a_header_in_adobe_small_capitals_numbered_with_its_page_is_marked(title: str,
                                                                            pages: tuple[int, ...]) -> None:
    lines = _run([_line(_adobe(f"{title} {pg - 7}"), pg, size=BODY) for pg in pages])
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [True] * len(pages)


def test_a_header_in_adobe_small_capitals_welded_to_its_page_is_taken_off() -> None:
    body = "known preference of the brethren for figures  and their old rites"
    lines = _run([_line(_adobe(f"MELVILLE {pg - 7}") + " " + body, pg, size=BODY) for pg in (100, 102, 104)])
    assert [line["text"] for line in lines] == [body] * 3


def test_adobe_old_style_figures_that_are_not_the_page_are_left() -> None:
    texts = [_adobe(f"MELVILLE {n}") for n in (12, 3, 40)]
    lines = _run([_line(t, pg, size=BODY) for t, pg in zip(texts, (100, 104, 106))])
    assert [bool(line.get("_is_a2_running_header")) for line in lines] == [False] * 3


def test_a_small_header_in_adobe_small_capitals_is_marked() -> None:
    # No page number, so rule 2 cannot reach it: rule 1 has to read the small capitals as letters.
    assert _marked([_line(_adobe("STEP NINE"), pg) for pg in (84, 85, 86)]) == [True] * 3


# --- 3. a page number spaced out ---------------------------------------------------------------------------

def test_a_header_with_its_page_number_spaced_out_is_marked() -> None:
    # Codex: "1 02 CODEX MAGICA" on every left-hand page; 30 pages of 300 pass A2's own 5-page, 10% rule.
    pages = range(10, 70, 2)
    lines = _run([_line(f"{(pg + 92) // 100} {(pg + 92) % 100:02d} CODEX MAGICA", pg, size=BODY) for pg in pages])
    assert lines[0]["text"] == "1 02 CODEX MAGICA"
    assert all(line.get("_is_a2_running_header") for line in lines)


# --- through the extractor -------------------------------------------------------------------------------

def _pdf(tmp_path: Path, header: str, header_pages: tuple[int, ...], welded: bool) -> Path:
    """Eight pages: a chapter opening titled "Step Nine", then body pages, a running header on some.

    `header` may hold "{n}" for the page number (the page plus 100). FIX 3 counts a line on 5 pages or more, the
    chapter title included, so the header is on at most 3 pages here, as in the books that keep theirs. A small
    header stands apart; a welded one is in body type just above the first line, which the line builder joins to.
    """
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    sentence = ("The steps are read slowly and the meaning of each word is weighed with care before the "
                "reader turns to the next of them. ")
    for page_no in range(1, 9):
        page = doc.new_page(width=432, height=648)
        if page_no in header_pages:
            text = header.format(n=page_no + 100)
            if welded:  # centred over the text block, as the full lines of the body are
                width = fitz.get_text_length(text, fontname="helv", fontsize=12)
                page.insert_text((216 - width / 2, 88), text, fontname="helv", fontsize=12)
            else:
                page.insert_text((180, 40), text, fontname="helv", fontsize=9)
        if page_no == 1:
            page.insert_text((60, 80), "Step Nine", fontname="helv", fontsize=20)
        box = fitz.Rect(54, 120 if page_no == 1 else 90, 378, 600)
        page.insert_textbox(box, sentence * 9, fontname="helv", fontsize=12)
    path = tmp_path / "steps.pdf"
    doc.save(path)
    return path


@pytest.mark.parametrize(("header", "pages", "welded"),
                         [("STEP NINE", (2, 3, 4), False), ("MELVILLE {n}", (2, 4, 6), False),
                          ("MELVILLE {n}", (2, 4, 6), True)],
                         ids=["three-pages-in-a-row", "left-hand-pages", "welded-to-the-first-line"])
def test_the_running_header_is_gone_from_the_book(tmp_path: Path, header: str, pages: tuple[int, ...],
                                                  welded: bool) -> None:
    para_dicts, body_size = extract_with_pdfminer_html(str(_pdf(tmp_path, header, pages, welded)), _quiet)
    if welded:
        assert any(p.get("text", "").startswith("MELVILLE 102 The steps") for p in para_dicts), "not welded"
    _mark_a2_running_headers(para_dicts, _quiet, body_size)
    para_dicts = rejoin_html_fragments(para_dicts, body_size, _quiet)
    result = format_paragraphs_as_html(para_dicts, body_size, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    text = re.sub(r"<[^>]+>", " ", html)
    assert re.findall(header.split()[0], text) == [], "the running header is still in the book"
    assert "Step Nine" in text
    assert text.count("reader turns to the next of them") == 8 * 9


def test_a_header_welded_into_a_word_broken_over_the_page_is_taken_off(tmp_path: Path, monkeypatch) -> None:
    # Versluis "reincarnaPOE 79 tion": the page ends in a broken word, and the header is welded to the first line of
    # the next. It has to come off before the pages are rejoined (STEP 1a2); after that it is inside a paragraph.
    fitz = pytest.importorskip("fitz")
    monkeypatch.setattr(extract_tts_text, "text_llm_enabled", lambda: False)
    sentence = ("The steps are read slowly and the meaning of each word is weighed with care before the "
                "reader turns to the next of them. ")
    doc = fitz.open()
    for page_no in range(1, 7):
        page = doc.new_page(width=432, height=648)
        if page_no in (2, 4, 6):
            text = f"MELVILLE {page_no + 100}"
            width = fitz.get_text_length(text, fontname="helv", fontsize=12)
            page.insert_text((216 - width / 2, 88), text, fontname="helv", fontsize=12)
        # Each page says its number: the pipeline drops a paragraph repeated word for word.
        opening = "" if page_no == 1 else f"ter that follows on page {page_no}. "
        page.insert_textbox(fitz.Rect(54, 90, 378, 600),
                            opening + sentence * 6 + f"Page {page_no} goes on to the next chap-",
                            fontname="helv", fontsize=12)
    pdf = tmp_path / "broken.pdf"
    doc.save(pdf)
    output = tmp_path / "broken.html"
    extract_tts_text.process_kindle_html(str(pdf), str(output), _quiet, no_cache=True, extract_images=False,
                                         skip_footnotes=True)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", output.read_text(encoding="utf-8")))
    assert "MELVILLE" not in text
    assert [n for n in range(2, 7) if f"next chapter that follows on page {n}." in text] == [2, 3, 4, 5, 6]
