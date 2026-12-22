"""EB-427: notes in one block at the back of the book, numbered again from 1 for each chapter.

Strategy 5 (`_link_inline_note_paragraphs`) looks for a note only up to the next chapter heading, so a book
that has its chapters (EB-383 F2) and its notes at the back links almost nothing. The fallback pairs the
k-th run of references (numbering goes down at a chapter's start) with the k-th run of notes, and only when
both sides have the same number of runs and the runs end on the same number. A pass that gives each
reference "the next unused note with its number" lets one missed reference shift every later chapter onto
the wrong notes; the run pairing cannot.

Every book here is invented. A chapter is padded past the 40,000-character floor of the bounded window, so
the bounded pass cannot reach the block at the back, as in a real book.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "tools"))

import extract_tts_text as ex  # noqa: E402
from extract_tts_text import _link_endnotes, _link_inline_note_paragraphs  # noqa: E402

_PAD = "<p>" + ("The long argument of this chapter goes on and on without a single mark. " * 8) + "</p>\n"
_PAD_PARAGRAPHS = 100          # about 57,000 characters a chapter: past the 40,000 floor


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


def _bounded(html: str, monkeypatch) -> str:
    """What Strategy 5 gives with no fallback: the chapter-bounded pass alone."""
    monkeypatch.setattr(ex, "_pair_back_of_book_notes", lambda *a, **k: None, raising=False)
    out, _ = _run(html)
    monkeypatch.undo()
    return out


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
    assert any("paired with their own chapter" in line.lower() for line in log)


def test_notes_inside_each_chapter_still_link_nothing_across_chapters() -> None:
    parts = []
    for c, size in enumerate(_SIZES, start=1):
        parts.append(_chapter(c, list(range(1, size + 1))))
        parts.append(_notes(c, list(range(1, size + 1))))        # the cluster right after its chapter
    out, log = _run("".join(parts))
    links = _links(out)
    assert len(links) >= 0.2 * 50                                 # the bounded pass links well over 20%
    assert _own_run(links)
    assert not any("paired with their own chapter" in line.lower() for line in log)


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


def test_a_chapter_whose_notes_are_missing_from_the_block_keeps_the_bounded_result(monkeypatch) -> None:
    html = _back_block_book(notes_for=(1, 2, 3, 5, 6, 7, 8))
    out, log = _run(html)
    assert out == _bounded(html, monkeypatch)                     # 7 runs of notes against 8 of references
    assert any("runs differ" in line.lower() for line in log)


def test_a_run_of_notes_that_ends_far_from_its_references_keeps_the_bounded_result(monkeypatch) -> None:
    html = _back_block_book(extra_notes={2: 6})
    out, _ = _run(html)
    assert out == _bounded(html, monkeypatch)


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


# ── books the fallback must leave alone ──────────────────────────────────────

def test_exponents_and_numbered_steps_without_notes_link_nothing(monkeypatch) -> None:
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


def test_exponents_in_the_last_chapter_before_numbered_steps_gain_no_link(monkeypatch) -> None:
    parts = []
    for c in range(1, 3):
        parts.append(f"<h1>Chapter {c}</h1>\n")
        parts.append("<p>The area is x<sup>2</sup> and the volume x<sup>3</sup>.</p>\n" * 6)
        parts.append(_PAD * _PAD_PARAGRAPHS)
    parts.append("<p>Steps</p>\n")
    parts.append("".join(f"<p>{n}. Mix the paste and wait a minute.</p>\n" for n in range(1, 26)))
    html = "".join(parts)
    out, log = _run(html)
    assert out == _bounded(html, monkeypatch)                     # no notes block: the fallback adds nothing
    assert not any("paired with their own chapter" in line.lower() for line in log)


def test_a_per_page_footnote_book_keeps_exactly_its_links(monkeypatch) -> None:
    pages = []
    for p in range(1, 31):
        pages.append(f"<p>Page {p} text with a reference<sup>{p}</sup> in it.</p>\n")
        pages.append(f"<p><sup>{p}</sup> Footnote text of page {p}.</p>\n")
    html = "".join(pages)
    with_fallback = _link_endnotes(html, _quiet)
    monkeypatch.setattr(ex, "_pair_back_of_book_notes", lambda *a, **k: None, raising=False)
    without = _link_endnotes(html, _quiet)
    assert with_fallback == without
    assert len(_REF.findall(with_fallback)) + with_fallback.count('<a id="noteref_') > 0


def test_a_book_with_notes_in_each_chapter_gives_the_same_html_with_and_without_the_fallback(monkeypatch) -> None:
    parts = []
    for c, size in enumerate(_SIZES, start=1):
        parts.append(_chapter(c, list(range(1, size + 1))))
        parts.append(_notes(c, list(range(1, size + 1))))
    html = "".join(parts)
    out, _ = _run(html)
    monkeypatch.setattr(ex, "_pair_back_of_book_notes", lambda *a, **k: None, raising=False)
    plain, _ = _run(html)
    assert out == plain


# ── through the whole linker ─────────────────────────────────────────────────

def test_the_whole_linker_links_a_back_block_to_its_own_chapters() -> None:
    out = _link_endnotes(_back_block_book(), _quiet)
    links = _links(out)
    assert len(links) == 50
    assert _own_run(links)


# ── the run splitting itself ─────────────────────────────────────────────────

@pytest.mark.parametrize("numbers, expected", [
    ([1, 2, 3, 1, 2, 1, 2, 3, 4], [[1, 2, 3], [1, 2], [1, 2, 3, 4]]),
    ([2, 2, 2], [[2, 2, 2]]),
    ([], []),
])
def test_references_split_where_the_numbering_goes_down(numbers, expected) -> None:
    split = getattr(ex, "_split_runs", None)
    assert split is not None
    assert [[n for _, n in run] for run in split([(i, n) for i, n in enumerate(numbers)])] == expected
