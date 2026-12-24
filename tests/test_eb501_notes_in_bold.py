"""EB-501: a note printed in bold ("<p><strong>12. text") is a note like any other.

The linker knew only plain and italic notes. In one book two notes of three are set in bold: their references got no
link, and where a whole chapter's notes seemed to be missing its references went to the next chapter's notes, or to
the numbered bibliography behind them.

Every book here is invented.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as ett  # noqa: E402

FILL = "<p>" + "The road went on through the hills and nobody counted the days. " * 6 + "</p>\n"
BOLD, ITALIC = ("<strong>", "</strong>"), ("<strong><em>", "</em></strong>")
PLAIN = ("", "")


def _quiet(_msg: str) -> None:
    pass


def _chapter(who: str, numbers) -> str:
    return f"<h1>The part of {who}</h1>\n" + "".join(
        f"<p>What {who} says here has a source<sup>{n}</sup> at last.</p>\n{FILL}" for n in numbers)


def _notes(who: str, numbers, face=BOLD, stop: str = ".") -> str:
    return "".join(f"<p>{face[0]}{n}{stop} Letter {who} n{n}, in the archive.{face[1]}</p>\n" for n in numbers)


def _links(html: str) -> list[tuple[str, int, str, int]]:
    """(who has the reference, its number, whose note it leads to, that note's number); each link both ways."""
    found = []
    for m in re.finditer(r'What (\w+) says here has a source<sup><a id="([^"]+)" href="#([^"]+)">(\d+)</a></sup>', html):
        note = re.search(rf'<a id="{re.escape(m[3])}"></a><a href="#([^"]+)">\d+\.</a>(?:\s|</?em>|</?strong>)*'
                         r'(?:Letter|Study) (\w+) n(\d+)', html)
        assert note, f"{m[1]}'s reference {m[4]} leads to no note"
        assert note[1] == m[2], "the note leads back to another reference"
        found.append((m[1], int(m[4]), note[2], int(note[3])))
    return found


def _plain(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _well_nested(html: str) -> bool:
    """No tag of a paragraph is left open or closed out of turn, and none stands empty."""
    if re.search(r"<(strong|em)>\s*</\1>", html):
        return False
    for para in re.findall(r"<p>(.*?)</p>", html, re.S):
        stack = []
        for close, tag in re.findall(r"<(/?)(\w+)[^>]*>", para):
            if not close:
                stack.append(tag)
            elif not stack or stack.pop() != tag:
                return False
        if stack:
            return False
    return True


SIZES = {"anna": range(1, 10), "boris": range(1, 8), "clara": range(1, 13), "dora": range(1, 7)}
ALL = [(who, n, who, n) for who, numbers in SIZES.items() for n in numbers]


def _notes_after_each_chapter(faces: dict) -> str:
    return "".join(_chapter(who, numbers) + _notes(who, numbers, faces.get(who, PLAIN)) for who, numbers in SIZES.items())


def _notes_at_the_back(faces: dict) -> str:
    return ("".join(_chapter(who, numbers) for who, numbers in SIZES.items()) + "<h1>Notes</h1>\n"
            + "".join(_notes(who, numbers, faces.get(who, PLAIN)) for who, numbers in SIZES.items())
            + "<h1>Index</h1>\n<p>Archive, 4.</p>\n")


BOOKS = pytest.mark.parametrize("book", [_notes_after_each_chapter, _notes_at_the_back])
FACES = pytest.mark.parametrize("face", [BOLD, ITALIC], ids=["bold", "bold italic"])


@BOOKS
@FACES
def test_notes_in_bold_are_linked_like_plain_ones(book, face) -> None:
    html = book(dict.fromkeys(SIZES, face))
    out = ett._link_endnotes(html, _quiet)
    assert _links(out) == ALL
    assert _plain(out) == _plain(html)
    assert _well_nested(out)


@BOOKS
@FACES
def test_a_chapter_whose_notes_alone_are_bold_gets_its_own_and_not_the_next_ones(book, face) -> None:
    out = ett._link_endnotes(book({"clara": face}), _quiet)
    assert _links(out) == ALL


def test_references_do_not_go_to_a_bibliography_behind_the_bold_notes() -> None:
    """Some of its lines begin with a number: the volume or the year before was broken off there."""
    books = "<h1>Bibliography</h1>\n" + "".join(f"<p>{n}. Study dora n{n + 100}, in print.</p>\n" for n in (2, 3, 5, 6))
    html = _notes_after_each_chapter({"dora": BOLD}) + books
    assert _links(ett._link_inline_note_paragraphs(html, len(ALL), _quiet)) == ALL


def test_the_note_stays_bold_its_number_as_well() -> None:
    out = ett._link_inline_note_paragraphs(_notes_after_each_chapter(dict.fromkeys(SIZES, BOLD)), len(ALL), _quiet)
    assert re.search(r'<p><strong><a id="footnote_\w+"></a><a href="#noteref_\w+">7\.</a> Letter anna n7, in the '
                     r'archive\.</strong></p>', out)


def test_only_the_italics_that_open_a_bold_note_move_behind_its_number() -> None:
    html = _notes_after_each_chapter(dict.fromkeys(SIZES, BOLD))
    html = html.replace("<p><strong>7. Letter anna n7,", "<p><strong><em>7. Letter</em> anna n7,")
    out = ett._link_inline_note_paragraphs(html, len(ALL), _quiet)
    assert re.search(r'<p><strong><a id="footnote_\w+"></a><a href="#noteref_\w+">7\.</a> <em>Letter</em> anna n7,', out)
    assert _plain(out) == _plain(html) and _well_nested(out)


def test_a_page_number_alone_on_the_last_line_of_a_bold_note_is_no_note() -> None:
    """A line "298." that ends the note before it: nothing follows the full stop."""
    html = _notes_after_each_chapter(dict.fromkeys(SIZES, BOLD))
    html = html.replace("<p><strong>4. Letter boris n4, in the archive.</strong></p>\n", "")
    html = html.replace("<p><strong>3. Letter boris n3, in the archive.</strong></p>\n",
                        "<p><strong>3. Letter boris n3, in the archive, p.</strong></p>\n<p><strong>4.</strong></p>\n")
    links = _links(ett._link_inline_note_paragraphs(html, len(ALL), _quiet))
    assert links == [link for link in ALL if link[:2] != ("boris", 4)]


@FACES
@pytest.mark.parametrize("stop", [".", ""], ids=["full stop", "no full stop"])
def test_notes_numbered_once_for_the_whole_book_of_which_some_are_bold(face, stop) -> None:
    """The plain ones alone would do for the linker: the bold ones must not be left out."""
    chapters = {"anna": range(1, 13), "boris": range(13, 25), "clara": range(25, 41)}
    html = ("".join(_chapter(who, numbers) for who, numbers in chapters.items()) + "<h1>Notes</h1>\n"
            + "".join(_notes(who, numbers, face if who == "boris" else PLAIN, stop) for who, numbers in chapters.items()))
    out = ett._link_endnotes(html, _quiet)
    assert _links(out) == [(who, n, who, n) for who, numbers in chapters.items() for n in numbers]
    assert _plain(out).replace(".", "") == _plain(html).replace(".", "") and _well_nested(out)


def test_numbered_tips_in_bold_are_not_taken_for_notes() -> None:
    """A book of advice: each chapter ends with bold numbered tips, and a few raised figures have no note."""
    figures = "".join(f"<p>So it grew by a power<sup>{n}</sup> of two.</p>\n{FILL}" for n in (2, 10, 3, 2, 37, 2, 8, 4, 64, 2, 3, 9))
    tips = "".join(f"<h1>Part {part}</h1>\n{FILL}" + "".join(
        f"<p><strong>{n}. Make it easy.</strong> Begin with two minutes.</p>\n" for n in range(1, 5)) for part in range(1, 8))
    html = figures + tips
    assert ett._link_endnotes(html, _quiet) == html


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
