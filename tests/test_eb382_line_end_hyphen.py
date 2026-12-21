"""EB-382 D5: a word broken by a hyphen at the end of a line is joined back as the book prints it.

Before: the pdfminer path removed the hyphen and then joined its lines with a space ("chal-" + "lenge" gave
"chal lenge"); the column path and the page-fragment rejoin removed the hyphen without a space, so a compound
broken at its own hyphen lost it ("self-" + "made" gave "selfmade", "1914-" + "1918" gave "19141918").

One rule now decides every join (``_join_broken_line``):
- before a lower-case letter: if the two halves make a dictionary word, the hyphen goes ("challenge",
  "essay"); if they do not but each half is a word, it was a compound's own hyphen and stays ("self-made",
  "twenty-first"); otherwise the hyphen goes (a word the dictionary does not know);
- before a capital or a digit, the hyphen stays and nothing is put between ("anti-Semitism", "1914-1918",
  "COVID-19");
- a hyphen with a space before it, or a double hyphen, is a dash, not a broken word: the lines join as before.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
CODE_ROOT = TESTS_DIR.parent
sys.path.insert(0, str(CODE_ROOT / "tools"))

import extract_tts_text as ett  # noqa: E402
from extract_tts_text import (  # noqa: E402
    _flush_line_group,
    extract_with_pdfminer_html,
    rejoin_html_fragments,
)

LINES = ["The chal-", "lenge of the self-", "made man came in 1914-", "1918 to the anti-",
         "Semitic town and wrote an es-", "say on it."]
JOINED = "The challenge of the self-made man came in 1914-1918 to the anti-Semitic town and wrote an essay on it."


def _quiet(_msg: str) -> None:
    pass


# ── the rule ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("left, right, expected", [
    ("The chal-", "lenge of it", "The challenge of it"),
    ("in his es-", "say on", "in his essay on"),
    ("the cre-", "ating, the", "the creating, the"),
    ("Chal-", "lenges remain", "Challenges remain"),
    ("a self-", "made man", "a self-made man"),
    ("a self-", "made.", "a self-made."),
    ("the twenty-", "first century", "the twenty-first century"),
    ("a long-", "term plan", "a long-term plan"),
    ("the well-", "known name", "the well-known name"),
    ("the zorb-", "lingham went", "the zorblingham went"),
    ("the anti-", "Semitism of", "the anti-Semitism of"),
    ("from 1914-", "1918 the", "from 1914-1918 the"),
    ("the COVID-", "19 cases", "the COVID-19 cases"),
    ("the 19th-", "century church", "the 19th-century church"),   # a number is never soft-hyphenated
    ("a 3-", "year plan", "a 3-year plan"),
    ("a NATO-", "led force", "a NATO-led force"),                 # nor is an abbreviation in capitals
    ("THE CHAL-", "LENGE OF", "THE CHALLENGE OF"),                # a word in capitals breaks like any other
])
def test_a_broken_word_is_joined_as_printed(left: str, right: str, expected: str) -> None:
    assert ett._join_broken_line(left, right) == expected


@pytest.mark.parametrize("left, right", [
    ("the end -", "and then"),   # a spaced hyphen is a dash
    ("a dash--", "and so"),      # so is a double hyphen
    ("no break", "here"),
    ("-", "x marks it"),
    ("the end-", "(see below)"),  # nothing word-like follows
])
def test_not_a_broken_word(left: str, right: str) -> None:
    assert ett._join_broken_line(left, right) is None


# ── each place that joins lines uses it ───────────────────────────────────────

def test_lines_of_one_paragraph_join_without_a_space() -> None:
    lines = [{"text": t, "size": 11.0, "bold": False, "italic": False, "centered": False, "page": 1,
              "y0": 600 - i * 14, "x0": 54, "x1": 380, "font": "Times-Roman"} for i, t in enumerate(LINES)]
    paras: list[dict] = []
    _flush_line_group(lines, paras)
    assert paras[0]["text"] == JOINED


def test_a_page_fragment_rejoin_keeps_a_compound_hyphen() -> None:
    def para(text: str, page: int) -> dict:
        return {"text": text, "page_number": page, "font_size": 12.0, "is_bold": False, "is_italic": False,
                "is_all_caps": False, "is_centered": False, "char_count": len(text)}

    paragraphs = [para("It was a self-", 1), para("made man who came in 1914-", 2),
                  para("1918 and met the chal-", 3), para("lenge.", 4)]
    rejoin_html_fragments(paragraphs, 12.0, _quiet)
    assert [p["text"] for p in paragraphs if p["text"]] == [
        "It was a self-made man who came in 1914-1918 and met the challenge."]


def _hyphen_pdf(tmp_path: Path, two_columns: bool) -> Path:
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    for col in range(2 if two_columns else 1):
        x = 54 + col * 280
        for i, line in enumerate(LINES * 3):
            page.insert_text((x, 120 + i * 14), line, fontsize=10)
    pdf = tmp_path / ("columns.pdf" if two_columns else "single.pdf")
    doc.save(pdf)
    return pdf


@pytest.mark.parametrize("two_columns", [False, True], ids=["pdfminer", "columns"])
def test_a_real_page_reads_the_broken_words_whole(tmp_path: Path, two_columns: bool) -> None:
    pdf = _hyphen_pdf(tmp_path, two_columns)
    paras, _ = extract_with_pdfminer_html(str(pdf), _quiet, force_columns=two_columns)
    flat = " ".join(" ".join(p["text"] for p in paras if not p.get("is_page_marker")).split())
    for wanted in ("challenge", "self-made", "1914-1918", "anti-Semitic", "essay"):
        assert wanted in flat
    for unwanted in ("chal lenge", "selfmade", "self made", "19141918", "1914- 1918", "es say"):
        assert unwanted not in flat
