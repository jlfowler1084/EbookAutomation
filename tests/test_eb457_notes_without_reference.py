"""EB-457: a paragraph that begins with a number is a note only when a reference in the text points to it.

The linker gave every numbered paragraph of the notes a link back to its reference, also when there was none: a year or a
page number at the start of an index entry or of a turned-over line. The link led nowhere, and the number got a full stop
it does not have in the book.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402


def _quiet(_msg: str) -> None:
    pass


def _dead_links(html: str) -> list[str]:
    ids = set(re.findall(r'\bid="([^"]+)"', html))
    return [t for t in re.findall(r'href="#([^"]+)"', html) if t not in ids]


COLLECTED = (
    "<h1>One</h1>\n<p>First point.<sup>1</sup> Second point.<sup>2</sup> Third point.<sup>3</sup></p>\n"
    "<h1>Notes</h1>\n<p>1. The first note.</p>\n<p>2 The second note.</p>\n<p><em>3. The third</em> note.</p>\n"
    "<p>7. A note whose reference was not read.</p>\n<p>1926 Law on weights and measures.</p>\n")

BY_CHAPTER = "".join(
    f"<h1>Chapter {c}</h1>\n<p>A point.<sup>1</sup> A second.<sup>2</sup> A third.<sup>3</sup></p>\n"
    f"<p>1. Note one of {c}.</p>\n<p>2. Note two of {c}.</p>\n<p>3 Note three of {c}.</p>\n"
    f"<p>4. A note without a reference in {c}.</p>\n<p>1931 Report of the board of {c}.</p>\n" for c in ("1", "2"))


def test_every_link_of_the_collected_notes_leads_somewhere() -> None:
    out = ett._link_endnotes(COLLECTED, _quiet)
    assert _dead_links(out) == []
    assert set(re.findall(r'id="endnote_(\d+)"', out)) == {"1", "2", "3"}
    assert set(re.findall(r'href="#endnote_(\d+)"', out)) == {"1", "2", "3"}


def test_a_numbered_paragraph_without_a_reference_stays_as_printed() -> None:
    out = ett._link_endnotes(COLLECTED, _quiet)
    assert "<p>7. A note whose reference was not read.</p>" in out
    assert "<p>1926 Law on weights and measures.</p>" in out


def test_every_link_of_the_notes_by_chapter_leads_somewhere() -> None:
    out = ett._link_endnotes(BY_CHAPTER, _quiet)
    assert _dead_links(out) == []
    assert len(re.findall(r'<sup><a id="noteref_', out)) == 6
    assert "<p>4. A note without a reference in 1.</p>" in out
    assert "<p>1931 Report of the board of 2.</p>" in out


def test_notes_none_of_which_has_a_reference_get_no_link() -> None:
    html = ("<h1>One</h1>\n<p>A point.<sup>9</sup></p>\n<h1>Notes</h1>\n"
            "<p>1. The first note.</p>\n<p>2. The second note.</p>\n<p>3. The third note.</p>\n")
    assert ett._link_endnotes(html, _quiet) == html
