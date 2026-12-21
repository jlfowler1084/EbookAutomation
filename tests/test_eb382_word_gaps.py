"""EB-382 D2: where pdfminer puts a space inside a line.

pdfminer adds a space wherever the gap between two glyphs passes word_margin (0.05 of the glyph's size). A line
set with letter spacing (tracking, or justified by spacing out its letters) has gaps between letters just over
that, so its words come out split ("i s", "W i th"). The other way round, some books separate words by a gap of
under 0.1 of the size and no space character, which is why the margin is 0.05 and not pdfminer's 0.1.

Each test draws its line glyph by glyph, so every gap is known. pdfminer measures a gap against the glyph's
height, which for these fonts is the font size.

Lines in body type only: a letter-spaced heading is left as pdfminer splits it, for the heading passes (Phase 3e).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "tools"))

from extract_tts_text import _drop_letter_spacing_spaces, extract_with_pdfminer_html  # noqa: E402

fitz = pytest.importorskip("fitz")

BODY = 10
SENTENCE = "the key of the rituals is in the secret word within"
OTHER = "and nothing in it may be changed by any hand at all"


def _quiet(_msg: str) -> None:
    pass


def _draw(page, x: float, y: float, words: list[str], size: float, letter_gap: float,
          word_gap: float | None, tracked: dict[str, float | list[float]] | None = None) -> None:
    """Draw words glyph by glyph: letter_gap (a fraction of size) after every letter, or tracked[word] for the
    words named there (one gap, or a list of one gap per letter); between words a real space glyph (word_gap
    None) or an empty gap of word_gap * size with no space glyph."""
    for w, word in enumerate(words):
        if w:
            if word_gap is None:
                page.insert_text((x, y), " ", fontsize=size, fontname="helv")
                x += fitz.get_text_length(" ", fontname="helv", fontsize=size) + letter_gap * size
            else:
                x += word_gap * size
        gap = (tracked or {}).get(word, letter_gap)
        gaps = gap if isinstance(gap, list) else [gap] * len(word)
        for ch, after in zip(word, gaps):
            page.insert_text((x, y), ch, fontsize=size, fontname="helv")
            x += fitz.get_text_length(ch, fontname="helv", fontsize=size) + after * size


def _page_text(tmp_path: Path, lines: list[tuple]) -> str:
    """lines: (text, size, letter_gap, word_gap[, tracked]). Returns the extracted text of the page, spaces normalised."""
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    y = 120
    for text, size, letter_gap, word_gap, *tracked in lines:
        _draw(page, 72, y, text.split(), size, letter_gap, word_gap, *tracked)
        y += size * 2.2
    pdf = tmp_path / "gaps.pdf"
    doc.save(pdf)
    paras, _ = extract_with_pdfminer_html(str(pdf), _quiet)
    return " ".join(" ".join(p["text"] for p in paras if not p.get("is_page_marker")).split())


def _body(letter_gap: float, word_gap: float | None) -> list[tuple]:
    return [(SENTENCE, BODY, letter_gap, word_gap), (OTHER, BODY, letter_gap, word_gap)] * 3


# ── lines whose letters are spaced out ────────────────────────────────────────

def test_a_tracked_line_with_space_glyphs_reads_whole(tmp_path: Path) -> None:
    text = _page_text(tmp_path, _body(letter_gap=0.07, word_gap=None))
    assert SENTENCE in text
    assert OTHER in text


def test_a_tracked_line_with_gaps_for_word_spaces_reads_whole(tmp_path: Path) -> None:
    # No space glyphs at all (Crowley): the words are told apart by gap size alone.
    text = _page_text(tmp_path, _body(letter_gap=0.07, word_gap=0.3))
    assert SENTENCE in text
    assert OTHER in text


def test_a_tracked_line_among_plain_lines_reads_whole(tmp_path: Path) -> None:
    # A justified book spaces out the letters of some lines only (Knock): the rule is the line's, not the book's.
    lines = [(SENTENCE, BODY, 0.0, None), (OTHER, BODY, 0.0, None)] * 3 + [(SENTENCE, BODY, 0.08, None)]
    text = _page_text(tmp_path, lines)
    assert text.count(SENTENCE) == 4


def test_a_tracked_word_alone_on_its_line_reads_whole(tmp_path: Path) -> None:
    # A line with no other word space: its small gaps cut it into single letters, so they are letter gaps.
    lines = _body(letter_gap=0.0, word_gap=None) + [("tradition.", BODY, 0.07, None)]
    text = _page_text(tmp_path, lines)
    assert "tradition." in text


@pytest.mark.parametrize("word_gap", [0.3, None], ids=["wide-gaps", "space-glyphs"])
def test_one_spaced_out_word_in_a_line_reads_whole(tmp_path: Path, word_gap: float | None) -> None:
    # Words told apart by wide gaps or by space glyphs, and one word whose letters are spaced out: the line has
    # word spaces of its own, so the small gaps inside "rituals" are letter spacing.
    lines = [(SENTENCE, BODY, 0.0, word_gap, {"rituals": 0.08}), (OTHER, BODY, 0.0, word_gap)] * 3
    text = _page_text(tmp_path, lines)
    assert text.count(SENTENCE) == 3


# A straight apostrophe: the base-14 Helvetica the tests draw with has no curly one.
QUOTED = "they don't say a word of it within, as we know"


def test_a_tracked_word_with_an_apostrophe_reads_whole(tmp_path: Path) -> None:
    text = _page_text(tmp_path, [(QUOTED, BODY, 0.07, None)] * 3)
    assert text.count("don't") == 3


def test_a_tracked_word_before_a_comma_reads_whole(tmp_path: Path) -> None:
    text = _page_text(tmp_path, [(QUOTED, BODY, 0.07, None)] * 3)
    assert text.count("within,") == 3


def test_a_tracked_word_after_an_opening_mark_reads_whole(tmp_path: Path) -> None:
    # Block, Knock: a quotation or a bracket opens a narrow gap (under 0.1) before its first letter, as tracked letters
    # are spaced. An opening mark belongs to the word after it, so the space pdfminer added there goes too.
    line = 'a root meaning "to break through" (that is, to open)'
    tracked = {'"to': [0.08, 0.0, 0.0], "(that": [0.08, 0.0, 0.0, 0.0, 0.0]}
    text = _page_text(tmp_path, [(line, BODY, 0.0, None, tracked)] * 3)
    assert text.count('meaning "to break') == 3
    assert text.count("(that is") == 3


def _adobe_glyphs(words: list[str], letter_gap: float) -> list[tuple]:
    """The line builder's char_data for words in Adobe small capitals (U+F761-F77A), letter_gap (of the 10 pt size)
    between letters with a space pdfminer added, and a space glyph between words."""
    data, x = [], 72.0
    for w, word in enumerate(words):
        if w:
            data.append((" ", BODY, "F", x, 0.0, x + 3.0, 10.0))
            x += 3.0
        for i, ch in enumerate(word):
            if i:
                data.append((" ", 0, None, None, None, None, None))
                x += letter_gap * BODY
            data.append((chr(0xF761 + ord(ch) - ord("A")), BODY, "F", x, 0.0, x + 6.0, 10.0))
            x += 6.0
    return data


def test_a_tracked_line_in_adobe_small_capitals_reads_whole() -> None:
    # Versluis sets its running headers in an expert font's small capitals, letter-spaced ("TH E ESOTERIC"). They are
    # private-use characters until the encoding is normalised, which comes later: they are letters all the same.
    kept = _drop_letter_spacing_spaces(_adobe_glyphs(["ESOTERIC", "ORIGINS"], 0.07), BODY)
    view = "".join(e[0] for e in kept).translate({0xF761 + i: chr(ord("A") + i) for i in range(26)})
    assert view == "ESOTERIC ORIGINS"


# ── what must stay as it is ───────────────────────────────────────────────────

def test_the_space_after_a_bullet_is_kept(tmp_path: Path) -> None:
    # Dionysius's index: each entry starts with a bullet set a narrow gap (under 0.1) before its first word.
    # Letter spacing is inside a word; a bullet is not part of one. Joined, "•Actus" later passes for a word broken
    # over the page, and the rejoin took the first paragraph of the Latin index up over its heading. The base-14
    # Helvetica the tests draw with has no bullet, so a middle dot stands for it.
    entry = "·Deus movet sicut desideratum a Se Ipso"
    lines = [(entry, BODY, 0.0, None, {"·Deus": [0.08, 0.0, 0.0, 0.0, 0.0]})] * 3
    text = _page_text(tmp_path, lines)
    assert text.count("· Deus movet") == 3

def test_small_word_gaps_without_space_glyphs_stay_word_gaps(tmp_path: Path) -> None:
    # Why the margin is 0.05: plain letters, words 0.07 apart and no space glyph.
    text = _page_text(tmp_path, _body(letter_gap=0.0, word_gap=0.07))
    assert SENTENCE in text
    assert OTHER in text


def test_plain_lines_are_unchanged(tmp_path: Path) -> None:
    text = _page_text(tmp_path, _body(letter_gap=0.0, word_gap=None))
    assert SENTENCE in text


def test_a_short_line_of_single_letters_keeps_its_spaces(tmp_path: Path) -> None:
    lines = _body(letter_gap=0.0, word_gap=None) + [("x y z", BODY, 0.0, 0.3)]
    text = _page_text(tmp_path, lines)
    assert "x y z" in text


def test_a_word_spaced_out_unevenly_keeps_its_even_split(tmp_path: Path) -> None:
    # The glyph boxes of an OCR layer are uneven: in Wilsonianism's letter-spaced "INTRODUCTION" some letter gaps are
    # under 0.1 and some well over. Dropping only the small ones gave "I NT R O D UCTION", which no later pass mends,
    # and the chapter lost its heading. Three single letters in a row after the drop mean that: the line stays as
    # pdfminer split it, letter by letter, the form Phase 3e collapses.
    gaps = [0.32, 0.06, 0.26, 0.18, 0.35, 0.29, 0.07, 0.07, 0.07, 0.07, 0.07, 0.0]
    lines = _body(letter_gap=0.0, word_gap=None) + [("INTRODUCTION", BODY, 0.0, None, {"INTRODUCTION": gaps})]
    text = _page_text(tmp_path, lines)
    assert "I N T R O D U C T I O N" in text


def test_a_letter_spaced_heading_is_left_to_the_heading_passes(tmp_path: Path) -> None:
    # Only body type is changed: a heading set with letter spacing still comes out letter by letter, the form the
    # heading passes collapse (Phase 3e).
    lines = [("NOTES", 16, 0.08, None)] + _body(letter_gap=0.0, word_gap=None)
    text = _page_text(tmp_path, lines)
    assert "N O T E S" in text
