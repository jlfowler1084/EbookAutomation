"""EB-511: a note without a full stop behind its number ("12 Text") is a note whatever its text opens with.

Behind such a number the linker knew only a letter A-Z, a double quotation mark and a tag. A note that opens with a single
quotation mark, a letter with an accent or a numbered book of the Bible ("9 2 Peter 1.4.") was not seen, and its reference
stayed without a link. What else stands behind a number at the start of a paragraph is no note: the end of a sentence that
was cut in two ("3 (1027a 8)."), a row of a table, a line of code, a speck of the scan.

Every book here is invented.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402

WHO = "abbot baker cooper dyer farmer glover hatter mason".split()
CHAPTERS = "old new last".split()


def _link(html: str) -> str:
    """The linked text, after a look at every link in it."""
    out = ett._link_endnotes(html, lambda _msg: None)
    ids = Counter(re.findall(r'\bid="([^"]+)"', out))
    assert [i for i, n in ids.items() if n > 1] == []
    assert [t for t in re.findall(r'href="#([^"]+)"', out) if t not in ids] == []
    return out


def _leads_to(out: str) -> dict[str, str]:
    """{who says it: who the opened note is of}, for "The <who> says<sup>N</sup>" and notes that end "of the <who>."."""
    found = {}
    for m in re.finditer(r'The ([\w ]+) says<sup><a id="([^"]+)" href="#([^"]+)">(\d+)</a></sup>', out):
        note = re.search(rf'<a id="{m[3]}"></a><a href="#{m[2]}">{m[4]}\.?</a>(.*?)</p>', out)
        assert note, f"the note of reference {m[4]} ({m[1]}) does not lead back"
        found[m[1]] = re.search(r"of the ([\w ]+)\.$", re.sub(r"<[^>]+>", "", note[1]))[1]
    return found


def _texts(names: list[str]) -> list[str]:
    return [f"<p>The {who} says<sup>{n}</sup> so.</p>\n" for n, who in enumerate(names, start=1)]


def _notes(names: list[str], opening: str) -> list[str]:
    """Every third note opens as given, the others with a plain word."""
    return [f"<p>{n} {opening if n % 3 == 0 else 'Letter '}of the {who}.</p>\n" for n, who in enumerate(names, start=1)]


def _block(notes: str) -> str:
    return f'<hr class="footnote-separator">\n<div class="footnotes">\n{notes}</div>\n'


def _footnote_blocks(opening: str) -> str:
    return "".join(text + _block(note) for text, note in zip(_texts(WHO), _notes(WHO, opening)))


def _at_the_back(opening: str) -> str:
    return "<h1>One</h1>\n" + "".join(_texts(WHO)) + "<h1>Notes</h1>\n" + "".join(_notes(WHO, opening))


def _at_the_back_for_each_chapter(opening: str) -> str:
    names = [[f"{chapter} {who}" for who in WHO] for chapter in CHAPTERS]
    return ("".join(f"<h1>Of the {c}</h1>\n" + "".join(_texts(own)) for c, own in zip(CHAPTERS, names))
            + "<h1>Notes</h1>\n" + "".join("".join(_notes(own, opening)) for own in names))


def _after_each_chapter(opening: str) -> str:
    names = [[f"{chapter} {who}" for who in WHO] for chapter in CHAPTERS]
    return "".join(f"<h1>Chapter {c}</h1>\n" + "".join(_texts(own)) + "".join(_notes(own, opening))
                   for c, own in enumerate(names, start=1))


BOOKS = pytest.mark.parametrize("book", [_footnote_blocks, _at_the_back, _at_the_back_for_each_chapter,
                                         _after_each_chapter], ids=lambda book: book.__name__.strip("_"))


@BOOKS
@pytest.mark.parametrize("opening", [
    "‘A Life’ ", "'A Life' ", "‘“A Life”, a study’ ", "‘[A] life’ ", "‘<em>A Life</em>’ ", "Élan ", "Über life ",
    "Ζωή ", "1 Cor. 3.1, ", "2 Peter 1.4, "])
def test_a_note_is_found_whatever_its_text_opens_with(book: Callable[[str], str], opening: str) -> None:
    html = book(opening)
    out = _link(html)
    says = re.findall(r"The ([\w ]+) says", html)
    assert _leads_to(out) == {who: who for who in says}
    assert out.count(opening) == html.count(opening)        # nothing of the note's text is lost


@BOOKS
@pytest.mark.parametrize("opening", ["Letter ", "“A Life” ", '"A Life" ', "<em>A Life</em> "])
def test_the_notes_that_were_known_are_still_found(book: Callable[[str], str], opening: str) -> None:
    html = book(opening)
    assert _leads_to(_link(html)) == {who: who for who in re.findall(r"The ([\w ]+) says", html)}


@pytest.mark.parametrize("line", [
    "(1027a 8).", "(1931).", "(May 2013): 165.", "[1931].", "1969 2606 53.5", "10", "10 8 6 4 2", "1 0 1 0", "'", "' = 1 .",
    "‘", "’", "{", "}", ". . . 577", "$ 5", ": 3-7"])
def test_what_else_stands_behind_a_number_is_no_note(line: str) -> None:
    """Its reference is there and open, as that of a real note would be."""
    blocks = [text + _block(f"<p>{n} Letter of the {who}.</p>\n")
              for n, (text, who) in enumerate(zip(_texts(WHO), WHO), start=1)]
    blocks[2] = _texts(WHO)[2] + _block(f"<p>3 {line}</p>\n")
    out = _link("".join(blocks))
    assert _leads_to(out) == {who: who for who in WHO if who != "cooper"}
    assert f"<p>3 {line}</p>" in out


@pytest.mark.parametrize("line", ["4 men went home.", "4 études went home.", "4 (or five) went home."])
def test_after_a_chapter_a_sentence_in_small_letters_is_no_note(line: str) -> None:
    """It stands where the first chapter's note 4 is missing, so nothing but its first letter tells it from that note."""
    html = _after_each_chapter("‘A Life’ ")
    missing = f"<p>4 Letter of the {CHAPTERS[0]} {WHO[3]}.</p>\n"
    assert html.count(missing) == 1
    out = _link(html.replace(missing, f"<p>{line}</p>\n"))
    assert f"<p>{line}</p>" in out
    assert _leads_to(out) == {f"{c} {who}": f"{c} {who}" for c in CHAPTERS for who in WHO
                              if (c, who) != (CHAPTERS[0], WHO[3])}
