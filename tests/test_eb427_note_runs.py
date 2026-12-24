"""EB-427: notes in one block at the back of the book, numbered again from 1 for each chapter.

Strategy 5 (`_link_inline_note_paragraphs`) had looked for a note only up to the next chapter heading, so a book
that has its chapters (EB-383 F2) and its notes at the back linked almost nothing. EB-427 paired the k-th run of
references with the k-th run of notes, and only when both sides had as many runs. Since EB-450 references and notes
are matched all at once and in order, and what EB-427 asked for has to hold all the same: a note or a reference that
could not be read never shifts the chapters after it onto the wrong notes.

Every book here is invented.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "tools"))

from extract_tts_text import _link_endnotes, _link_inline_note_paragraphs  # noqa: E402

_PAD = "<p>" + ("The long argument of this chapter goes on and on without a single mark. " * 8) + "</p>\n"
_PAD_PARAGRAPHS = 100          # about 57,000 characters a chapter


def _quiet(_msg: str) -> None:
    pass


def _chapter(c: int, refs: list[int], pad: int = _PAD_PARAGRAPHS) -> str:
    """One chapter: an h1, its references spread through padded prose."""
    out = [f"<h1>Chapter {c}</h1>\n"]
    per = max(1, pad // max(1, len(refs)))
    for n in refs:
        out.append(f"<p>The claim of chapter {c} needs its note<sup>{n}</sup> and goes on.</p>\n")
        out.append(_PAD * per)
    return "".join(out)


def _notes(c: int, numbers: list[int]) -> str:
    return "".join(f"<p>{n}. Note c{c} n{n}, a citation of a source.</p>\n" for n in numbers)


_SIZES = (6, 5, 7, 6, 5, 8, 6, 7)       # 50 references; the last chapter holds 14% of them


def _back_block_book(sizes=_SIZES, *, skip_refs=None, skip_notes=None, extra_notes=None,
                     notes_for=None) -> str:
    """Chapters, then one block of notes with no heading, each chapter's numbered from 1."""
    skip_refs = skip_refs or {}
    skip_notes = skip_notes or {}
    extra_notes = extra_notes or {}
    body, block = [], []
    for c, size in enumerate(sizes, start=1):
        refs = [n for n in range(1, size + 1) if n not in skip_refs.get(c, ())]
        body.append(_chapter(c, refs))
        if notes_for is None or c in notes_for:
            nums = [n for n in range(1, size + 1) if n not in skip_notes.get(c, ())]
            nums += list(range(size + 1, size + 1 + extra_notes.get(c, 0)))
            block.append(_notes(c, nums))
    return "".join(body) + "<p>Back matter begins here.</p>\n" + "".join(block)


def _run(html: str):
    log: list[str] = []
    total = len(re.findall(r"<sup>\d{1,4}</sup>", html))
    out = _link_inline_note_paragraphs(html, total, log.append)
    return out, log


_REF = re.compile(r'<sup><a id="noteref_(?P<uid>[^"]+)" href="#footnote_[^"]+">(?P<n>\d+)</a></sup>')


def _links(out: str) -> list[tuple[int, int, int, int]]:
    """(chapter of the reference, its number, chapter of the note it reaches, that note's number)."""
    heads = [m.start() for m in re.finditer(r"<h1>", out)]
    found = []
    for m in _REF.finditer(out):
        ref_ch = sum(1 for h in heads if h < m.start())
        note = re.search(r'<a id="footnote_%s"></a><a href="#noteref_%s">(\d+)\.</a> Note c(\d+) n(\d+)'
                         % (re.escape(m.group("uid")), re.escape(m.group("uid"))), out)
        assert note, f"reference {m.group('uid')} has no note"
        found.append((ref_ch, int(m.group("n")), int(note.group(2)), int(note.group(3))))
    return found


def _own_run(links) -> bool:
    return all(rc == nc and rn == nn for rc, rn, nc, nn in links)


# ── the ticket's two tests ───────────────────────────────────────────────────

def test_a_book_with_chapters_and_one_notes_block_at_the_back_links_its_notes() -> None:
    html = _back_block_book()
    out, log = _run(html)
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)
    assert any("50 of 50 references linked" in line for line in log)


def test_notes_inside_each_chapter_are_linked_in_their_own_chapter() -> None:
    parts = []
    for c, size in enumerate(_SIZES, start=1):
        parts.append(_chapter(c, list(range(1, size + 1))))
        parts.append(_notes(c, list(range(1, size + 1))))        # the cluster right after its chapter
    out, _ = _run("".join(parts))
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)


# ── the guard ────────────────────────────────────────────────────────────────

def test_a_missing_first_reference_still_pairs_every_other_link_in_its_own_run() -> None:
    out, _ = _run(_back_block_book(skip_refs={2: (1,)}))
    links = _links(out)
    assert len(links) == 49
    assert _own_run(links)


def test_a_missing_note_inside_a_run_does_not_shift_later_links() -> None:
    out, _ = _run(_back_block_book(skip_notes={1: (5,)}))
    links = _links(out)
    assert len(links) == 49                                       # the reference with no note stays unlinked
    assert _own_run(links)


def test_a_chapter_whose_notes_are_missing_from_the_block_gets_no_other_chapters() -> None:
    out, _ = _run(_back_block_book(notes_for=(1, 2, 3, 5, 6, 7, 8)))
    links = _links(out)
    assert _own_run(links)
    # Chapter 5 has five notes, and chapter 4's references 1 to 5 fit them as well: neither is linked
    assert {chapter for chapter, *_ in links} == {1, 2, 3, 6, 7, 8}


def test_notes_without_a_reference_at_the_end_of_a_run_do_not_shift_the_next_chapter() -> None:
    out, _ = _run(_back_block_book(extra_notes={2: 6}))
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)


def test_one_note_more_than_the_references_still_pairs() -> None:
    out, _ = _run(_back_block_book(extra_notes={2: 1}))
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)


def test_a_stray_restart_in_a_run_of_notes_is_not_a_chapter() -> None:
    # "Vol. 1." inside a note, mid-run: it is not followed by 2, 3, so it starts no run.
    html = _back_block_book().replace("Note c2 n5, a citation of a source.",
                                      "Note c2 n5, see 1. a volume and then 2000. the year.")
    out, _ = _run(html)
    links = _links(out)
    assert len(links) == 50                                       # the stray "1." starts no run
    assert _own_run(links)


# ── books without such notes ─────────────────────────────────────────────────

def test_exponents_and_numbered_steps_without_notes_link_nothing() -> None:
    parts = []
    for c in range(1, 4):
        parts.append(f"<h1>Chapter {c}</h1>\n")
        parts.append("<p>The area is x<sup>2</sup> and the volume x<sup>3</sup>.</p>\n" * 6)
        parts.append(_PAD * _PAD_PARAGRAPHS)
    parts.append("<h1>Method</h1>\n")
    parts.append("".join(f"<p>{n}. Mix the paste and wait a minute.</p>\n" for n in range(1, 26)))
    html = "".join(parts)
    out, _ = _run(html)
    assert _REF.search(out) is None


def test_exponents_in_the_last_chapter_before_numbered_steps_gain_no_link() -> None:
    parts = []
    for c in range(1, 3):
        parts.append(f"<h1>Chapter {c}</h1>\n")
        parts.append("<p>The area is x<sup>2</sup> and the volume x<sup>3</sup>.</p>\n" * 6)
        parts.append(_PAD * _PAD_PARAGRAPHS)
    parts.append("<p>Steps</p>\n")
    parts.append("".join(f"<p>{n}. Mix the paste and wait a minute.</p>\n" for n in range(1, 26)))
    html = "".join(parts)
    out, _ = _run(html)
    assert out == html


def test_footnotes_that_begin_with_a_raised_number_are_linked_as_before() -> None:
    """Strategy 3 links them; Strategy 5 finds no paragraph that begins with "N." here."""
    html = "".join(f"<p>Page {p} text with a reference<sup>{p}</sup> in it.</p>\n"
                   f"<p><sup>{p}</sup> Footnote text of page {p}.</p>\n" for p in range(1, 31))
    assert _run(html)[0] == html
    assert _link_endnotes(html, _quiet).count('<a id="noteref_') == 30


# ── through the whole linker ─────────────────────────────────────────────────

def test_the_whole_linker_links_a_back_block_to_its_own_chapters() -> None:
    out = _link_endnotes(_back_block_book(), _quiet)
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)
