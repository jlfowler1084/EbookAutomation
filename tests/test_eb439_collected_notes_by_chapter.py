"""EB-439: notes under one "Notes" heading that are numbered again from 1 for each chapter.

The linker kept one anchor for each number, so the reference 3 of every chapter led to the first chapter's note 3. Now
references and notes are matched all at once and in order, and only a pair that every best match has gets a link. Notes
that are numbered once for the whole book are linked as before.

Every book here is invented.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as ett  # noqa: E402

_FILL = "<p>" + "The road went on through the hills and nobody counted the days. " * 6 + "</p>\n"


def _quiet(_msg: str) -> None:
    pass


def _chapter(who: str, numbers) -> str:
    return f"<h1>The part of {who}</h1>\n" + "".join(
        f"<p>What {who} says at {n} has a source.<sup>{n}</sup></p>\n{_FILL}" for n in numbers)


def _notes(who: str, numbers, stop: str = ".") -> str:
    return "".join(f"<p>{n}{stop} Letter {who} n{n}, in the archive.</p>\n" for n in numbers)


def _book(chapters: dict, notes: dict) -> str:
    return ("".join(_chapter(who, numbers) for who, numbers in chapters.items()) + "<h1>Notes</h1>\n"
            + "".join(notes.values() if isinstance(next(iter(notes.values())), str)
                      else (_notes(who, numbers) for who, numbers in notes.items()))
            + "<h1>Index</h1>\n<p>Archive, 4.</p>\n")


def _links(html: str) -> list[tuple[str, int, str, int]]:
    """(who has the reference, its number, whose note it leads to, that note's number); each link both ways."""
    found = []
    for m in re.finditer(r'What (\w+) says at \d+ has a source\.<sup><a id="([^"]+)" href="#([^"]+)">(\d+)</a></sup>',
                         html):
        note = re.search(rf'<a id="{re.escape(m[3])}"></a><a href="#([^"]+)">\d+\.?</a>\s*Letter (\w+) n(\d+)', html)
        assert note, f"{m[1]}'s reference {m[4]} leads to no note"
        assert note[1] == m[2], "the note leads back to another reference"
        found.append((m[1], int(m[4]), note[2], int(note[3])))
    return found


def _plain(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


SIZES = {"anna": range(1, 9), "boris": range(1, 5), "clara": range(1, 12)}


def test_each_reference_leads_to_its_own_chapters_note() -> None:
    html = _book(SIZES, SIZES)
    out = ett._link_endnotes(html, _quiet)
    assert _links(out) == [(who, n, who, n) for who, numbers in SIZES.items() for n in numbers]
    ids = re.findall(r'\bid="([^"]+)"', out)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'href="#([^"]+)"', out)) <= set(ids)
    assert _plain(out) == _plain(html)


def test_a_missed_reference_and_a_missing_note_move_no_other_link() -> None:
    chapters = {**SIZES, "anna": [1, 2, 4, 5, 6, 7, 8]}                 # anna's mark 3 was not read
    notes = {**SIZES, "boris": [1, 2, 4]}                               # boris's note 3 was not read
    links = _links(ett._link_endnotes(_book(chapters, notes), _quiet))
    assert all((who, n) == (whose, m) for who, n, whose, m in links)
    assert len(links) == 7 + 3 + 11


def test_notes_read_into_one_paragraph_are_linked_and_keep_their_text() -> None:
    joined = {who: "<p>" + " ".join(f"{n}. Letter {who} n{n}, in the archive." for n in numbers) + "</p>\n"
              for who, numbers in SIZES.items()}
    html = _book(SIZES, joined)
    out = ett._link_endnotes(html, _quiet)
    assert _links(out) == [(who, n, who, n) for who, numbers in SIZES.items() for n in numbers]
    assert _plain(out) == _plain(html)


def test_a_note_number_without_a_full_stop_is_linked_and_stays_without() -> None:
    html = _book(SIZES, {who: _notes(who, numbers, stop="") for who, numbers in SIZES.items()})
    out = ett._link_endnotes(html, _quiet)
    assert len(_links(out)) == 23
    assert _plain(out) == _plain(html)


def test_a_note_that_opens_in_italics_is_linked() -> None:
    notes = {who: "".join(f"<p><em>{n}. Letter {who} n{n}</em>, in the archive.</p>\n" for n in numbers)
             for who, numbers in SIZES.items()}
    out = ett._link_endnotes(_book(SIZES, notes), _quiet)
    assert _links(out) == [(who, n, who, n) for who, numbers in SIZES.items() for n in numbers]
    assert out.count("<em>") == out.count("</em>") == 23


def test_a_raised_figure_inside_a_note_is_no_reference() -> None:
    """Also when the text's own last reference was not read: the figure in the note before it must not take its note."""
    notes = {who: "".join(f"<p>{n}. Letter {who} n{n}, folio 7<sup>{n + 1}</sup> of the book.</p>\n" for n in numbers)
             for who, numbers in SIZES.items()}
    out = ett._link_endnotes(_book({**SIZES, "clara": range(1, 11)}, notes), _quiet)
    assert len(_links(out)) == 22 and "noteref_23_" not in out
    assert len(re.findall(r"folio 7<sup>\d+</sup> of", out)) == 23


def test_no_link_where_it_is_open_which_chapters_notes_are_missing() -> None:
    """Two chapters of the same size, the notes of one of them: whose they are cannot be told."""
    out = ett._link_endnotes(_book({"anna": range(1, 9), "boris": range(1, 7), "clara": range(1, 7),
                                    "david": range(1, 12)},
                                   {"anna": range(1, 9), "clara": range(1, 7), "david": range(1, 12)}), _quiet)
    links = _links(out)
    assert {who for who, *_ in links} == {"anna", "david"}
    assert all((who, n) == (whose, m) for who, n, whose, m in links)
    assert len(links) == 8 + 11


@pytest.mark.parametrize("text", ["sent on {after}. November", "sent on {own}. November", "from vol. 5. It is torn"])
def test_a_number_inside_a_note_is_no_note(text) -> None:
    """A date inside note 28, "29. November", had taken the reference 29 from the note 29 that follows it.
    (A "1." is always taken for a note: it may be the next chapter's first.)"""
    notes = {who: "".join(f"<p>{n}. Letter {who} n{n}, {text.format(own=max(n, 2), after=n + 1)}.</p>\n"
                          for n in numbers) for who, numbers in SIZES.items()}
    html = _book(SIZES, notes)
    out = ett._link_endnotes(html, _quiet)
    assert _links(out) == [(who, n, who, n) for who, numbers in SIZES.items() for n in numbers]
    assert _plain(out) == _plain(html)


def test_a_chapters_first_note_may_stand_behind_another_chapters() -> None:
    """Notes of short chapters run on in one paragraph: "1. ... 1. ... 2. ..." are three notes of two chapters."""
    chapters = {"anna": [1], "boris": [1, 2], "clara": [1, 2], "david": range(1, 6), "erika": range(1, 4)}
    joined = {"all": "<p>1. Letter anna n1, a. 1. Letter boris n1, b.</p>\n"
                     "<p>2. Letter boris n2, c. 1. Letter clara n1, d. 2. Letter clara n2, e. "
                     "1. Letter david n1, f.</p>\n"
                     + _notes("david", range(2, 6)) + _notes("erika", range(1, 4))}
    links = _links(ett._link_endnotes(_book(chapters, joined), _quiet))
    assert links == [(who, n, who, n) for who, numbers in chapters.items() for n in numbers]


ONCE = ("<h1>One</h1>\n<p>A point.<sup>1</sup> A second.<sup>2</sup> The first again.<sup>1</sup> A third.<sup>3</sup> "
        "The second again.<sup>2</sup></p>\n<h1>Notes</h1>\n<p>1. The first source.</p>\n<p>2. The second source.</p>\n"
        "<p>3. The third source, in parts: 1. The road. 2. The mill. 3. The ford.</p>\n")


def test_notes_numbered_once_are_linked_by_their_number_as_before() -> None:
    """A list of sources that the text cites again and again: every mark 2 leads to source 2, and each has its own id
    (EB-502). The numbered list inside a source is no second chapter."""
    out = ett._link_endnotes(ONCE, _quiet)
    assert re.findall(r'<sup><a id="noteref_(\w+)" href="#endnote_(\d+)">(\d+)</a></sup>', out) == [
        ("1", "1", "1"), ("2", "2", "2"), ("1_2", "1", "1"), ("3", "3", "3"), ("2_2", "2", "2")]


def test_a_note_keeps_the_space_after_its_number() -> None:
    assert _plain(ett._link_endnotes(ONCE, _quiet)) == _plain(ONCE)
    by_chapter = "".join(
        f"<h1>Chapter {c}</h1>\n<p>A point.<sup>1</sup> A second.<sup>2</sup> A third.<sup>3</sup></p>\n"
        f"<p>1. Note one of {c}.</p>\n<p>2. Note two of {c}.</p>\n<p>3. Note three of {c}.</p>\n" for c in ("1", "2"))
    out = ett._link_endnotes(by_chapter, _quiet)
    assert out.count('<sup><a id="noteref_') == 6
    assert _plain(out) == _plain(by_chapter)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
