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
