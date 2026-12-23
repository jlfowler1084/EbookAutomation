"""EB-451: the last chapter's references are not linked to the first chapters' notes at the back.

Strategy 5 (`_link_inline_note_paragraphs`) looks for a note up to the next chapter heading. After the last
heading that is the whole rest of the book, so the last chapter's reference 1 found the first "1." of a notes
block that is numbered again for each chapter: the first chapter's note. No link is better than a wrong one.

Every book here is invented.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "tools"))

from extract_tts_text import _link_inline_note_paragraphs, _notes_blocks_by_chapter  # noqa: E402

_FILL = "<p>" + ("The road went on through the hills and nobody counted the days. " * 8) + "</p>\n"


class _Book:
    """Puts a book together page by page, so that every page has its anchor as the extractor writes it."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.page = 0

    def new_page(self) -> "_Book":
        self.page += 1
        self.parts.append(f'<a id="page_{self.page}"></a>')
        return self

    def add(self, html: str) -> "_Book":
        self.parts.append(html)
        return self

    def refs(self, who: str, numbers, fill: int = 3) -> "_Book":
        """One page for each reference."""
        for n in numbers:
            self.new_page().add(f"<p>What {who} says here has a source<sup>{n}</sup> at last.</p>\n" + _FILL * fill)
        return self

    def notes(self, who: str, numbers) -> "_Book":
        return self.add("".join(f"<p>{n}. Note {who} n{n}, a letter in the archive.</p>\n" for n in numbers))

    def html(self) -> str:
        return "".join(self.parts)


def _links(html: str) -> list[tuple[str, int, str, int]]:
    """(who has the reference, its number, whose note it leads to, that note's number)."""
    total = len(re.findall(r"<sup>\d{1,4}</sup>", html))
    out = _link_inline_note_paragraphs(html, total, lambda _m: None)
    found = []
    for m in re.finditer(r'What (\w+) says[^<]*<sup><a id="noteref_([^"]+)"[^>]*>(\d+)</a></sup>', out):
        note = re.search(r'<a id="footnote_%s"></a><a href="[^"]*">\d+\.</a> Note (\w+) n(\d+)' % re.escape(m[2]), out)
        assert note, f"reference {m[2]} leads to no note"
        found.append((m[1], int(m[3]), note[1], int(note[2])))
    return found


def _chapters(sizes: dict[str, int], fill: int = 30) -> _Book:
    book = _Book()
    for who, size in sizes.items():
        book.add(f"<h1>The part of {who}</h1>\n").refs(who, range(1, size + 1), fill)
    return book


def test_the_last_chapter_is_not_linked_to_the_first_chapters_notes() -> None:
    book = _chapters({"anna": 8, "boris": 9, "clara": 8, "david": 7})
    book.new_page().notes("anna", range(1, 9)).notes("boris", range(1, 10)).notes("david", range(1, 8))
    assert _links(book.html()) == []                    # clara's notes are missing: the runs cannot be paired


def test_a_reference_misread_inside_the_notes_does_not_hide_the_block() -> None:
    book = _chapters({"anna": 14, "boris": 9, "david": 12})
    book.new_page().notes("anna", range(1, 6))
    book.add("<p>A line with a raised figure<sup>4</sup> among the notes.</p>\n").notes("anna", range(6, 15))
    book.new_page().notes("david", range(1, 13))
    assert _links(book.html()) == []


def test_a_book_without_page_anchors_is_treated_the_same() -> None:
    book = _chapters({"anna": 8, "boris": 9, "clara": 8, "david": 7})
    book.notes("anna", range(1, 9)).notes("boris", range(1, 10)).notes("david", range(1, 8))
    assert _links(re.sub(r'<a id="page_\d+"></a>', "", book.html())) == []


def test_it_does_not_depend_on_how_many_references_were_linked() -> None:
    """Two thirds of the references are linked, so the fallback for books with almost no link never runs."""
    book = _Book()
    for who in ("anna", "boris"):
        book.add(f"<h1>The part of {who}</h1>\n").refs(who, range(1, 13), 2).new_page().notes(who, range(1, 13))
    book.add("<h1>The part of clara</h1>\n").refs("clara", range(1, 13), 2)
    book.new_page().notes("david", range(1, 13)).notes("emma", range(1, 13)).notes("fritz", range(1, 13))
    links = _links(book.html())
    assert [link for link in links if link[0] == "clara"] == []
    assert len(links) == 24 and all(who == whose and n == m for who, n, whose, m in links)


def test_one_run_of_notes_at_the_back_is_still_linked() -> None:
    """Numbered straight through the book: the last chapter's notes are the only ones with these numbers."""
    book = _Book().add("<h1>The part of anna</h1>\n").refs("anna", range(1, 25), 2)
    book.new_page().notes("anna", range(1, 25))
    assert _links(book.html()) == [("anna", n, "anna", n) for n in range(1, 25)]


def test_the_last_run_of_the_block_is_still_linked() -> None:
    """The chapter's own numbers go on where the first run ends, so only the last run has them."""
    book = _Book().add("<h1>The part of anna</h1>\n").refs("anna", range(10, 25), 2)
    book.new_page().notes("boris", range(1, 9)).notes("anna", range(1, 25))
    assert _links(book.html()) == [("anna", n, "anna", n) for n in range(10, 25)]


def test_notes_after_each_chapter_of_a_book_without_headings_are_still_linked() -> None:
    book = _Book()
    people = ("anna", "boris", "clara")
    for who in people:
        book.refs(who, range(1, 10), 1).new_page().notes(who, range(1, 10))
    assert _links(book.html()) == [(who, n, who, n) for who in people for n in range(1, 10)]


def test_a_reference_that_stands_among_the_notes_is_still_linked() -> None:
    """Each note is printed on the page after its reference, and most of the references could not be read."""
    book = _Book()
    for who, read in (("anna", (5, 8)), ("boris", range(1, 11))):
        for n in range(1, 11):
            book.new_page()
            if n in read:
                book.add(f"<p>What {who} says here has a source<sup>{n}</sup> at last.</p>\n")
            book.add(_FILL).notes(who, [n - 1] if n > 1 else [])
        book.new_page().notes(who, [10])
    links = _links(book.html())
    assert links[:2] == [("anna", 5, "anna", 5), ("anna", 8, "anna", 8)]
    assert links[2:] == [("boris", n, "boris", n) for n in range(1, 11)]


def test_a_footnote_on_its_own_page_is_still_linked_when_a_numbered_list_follows() -> None:
    book = _Book().add("<h1>The part of anna</h1>\n")
    book.new_page().add("".join(f"<p>What anna says here has a source<sup>{n}</sup> at last.</p>\n" for n in range(1, 6)))
    book.notes("anna", range(1, 6))
    book.new_page().add(_FILL + "".join(f"<p>{n}. The {n} thing to pack for the road.</p>\n" for n in range(1, 21)))
    assert _links(book.html()) == [("anna", n, "anna", n) for n in range(1, 6)]


def test_a_block_is_found_from_its_first_run_to_the_start_of_its_last() -> None:
    def run(at: int) -> list[tuple[int, int]]:
        return [(at + n, n) for n in range(1, 6)]

    text = [201, 202, 203, 204]                         # references of the run that begins at 211
    notes = run(0) + run(10) + run(20) + run(210) + run(400) + run(410)
    refs = [*text, 301, 302, 303, 304]                  # and of the one that begins at 401
    assert _notes_blocks_by_chapter(notes, refs) == [(1, 21), (401, 411)]
    assert _notes_blocks_by_chapter(run(0), refs) == []
    assert _notes_blocks_by_chapter([], refs) == []
