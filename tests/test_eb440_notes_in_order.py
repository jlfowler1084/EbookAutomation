"""EB-440, EB-450, EB-452: a reference leads to its own note, told by the page and by the order of the numbers.

Strategy 5 (`_link_inline_note_paragraphs`) gave each reference the next note with its number that was still free.
One note or reference that could not be read shifted all that followed: in a book with footnotes two links of three led
to a note on another page, and in one with notes after each chapter a tenth led back into the chapter before. Now
footnotes are paired page by page, and other notes all at once and in order.

Every book here is invented. "Note p3 n2" is the note of the reference 2 that p3 has.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402

FILL = "<p>" + ("The road went on through the hills and nobody counted the days. " * 8) + "</p>\n"


def _refs(who: str, numbers) -> str:
    return "".join(f"<p>What {who} says here has a source<sup>{n}</sup> at last.</p>\n{FILL}" for n in numbers)


def _notes(who: str, numbers, joined=()) -> str:
    """The notes of ``who``, one to a paragraph; those in ``joined`` go on in the paragraph of the note before."""
    out = ""
    for n in numbers:
        text = f"{n}. Note {who} n{n}, a letter in the archive."
        out = out[:-5] + f" {text}</p>\n" if n in joined and out else out + f"<p>{text}</p>\n"
    return out


def _book(pages) -> str:
    return "".join(f'<a id="page_{number}"></a>{page}' for number, page in enumerate(pages, 1))


def _chapter(who: str, refs, notes, joined=(), a_page: int = 4) -> list[str]:
    """The pages of a chapter with its notes after it."""
    refs = list(refs)
    pages = [_refs(who, refs[i:i + a_page]) for i in range(0, len(refs), a_page)]
    pages[0] = f"<h1>The part of {who}</h1>\n" + pages[0]
    return pages + [_notes(who, notes, joined)]


def _link(html: str, said=lambda _m: None) -> str:
    return pipeline._link_inline_note_paragraphs(html, len(re.findall(r"<sup>\d+</sup>", html)), said)


def _links(html: str) -> list[tuple[str, int, str, int]]:
    """(who has the reference, its number, whose note it leads to, that note's number)."""
    found = []
    for m in re.finditer(r'What (\w+) says[^<]*<sup><a id="noteref_([^"]+)" href="#footnote_\2">(\d+)</a></sup>', html):
        note = re.search(rf'<a id="footnote_{m[2]}"></a><a href="#noteref_{m[2]}">\d+\.</a> (?:Note (\w+) n(\d+))?', html)
        assert note, f"reference {m[2]} leads to no note"
        found.append((m[1], int(m[3]), note[1] or "no note", int(note[2] or 0)))
    assert len(found) == html.count('<sup><a id="noteref_')
    return found


def _own(links) -> bool:
    return bool(links) and all((who, n) == (whose, m) for who, n, whose, m in links)


# ---- footnotes ------------------------------------------------------------------------------------------------------

def test_footnotes_numbered_again_on_each_page_lead_to_their_own_page() -> None:
    html = _book([_refs(f"p{p}", (1, 2, 3)) + _notes(f"p{p}", (1, 2, 3)) for p in range(1, 13)])
    links = _links(_link(html))
    assert len(links) == 36 and _own(links)


def test_a_note_or_a_reference_that_is_lost_shifts_no_other_link() -> None:
    pages = []
    for p in range(1, 31):
        refs = [n for n in (1, 2, 3) if (p, n) not in ((4, 2), (11, 1), (17, 3))]
        notes = [n for n in (1, 2, 3) if (p, n) not in ((2, 1), (8, 3), (20, 2), (21, 2))]
        pages.append(_refs(f"p{p}", refs) + _notes(f"p{p}", notes))
    links = _links(_link(_book(pages)))
    assert len(links) == 90 - 3 - 4 and _own(links)


def test_a_footnote_carried_over_to_the_next_page() -> None:
    """The last note of a page is often printed under the next one, above that page's own notes."""
    pages = []
    for p in range(1, 21):
        numbers = range(3 * p - 2, 3 * p + 1)
        over = [3 * p - 3] if p % 5 == 1 and p > 1 else []
        here = [n for n in numbers if not (p % 5 == 0 and n == 3 * p)]
        pages.append(_refs("anna", numbers) + _notes("anna", [*over, *here]))
    links = _links(_link(_book(pages)))
    assert len(links) == 59 and _own(links)             # the last page has no page after it


def test_the_next_page_gives_no_note_to_a_reference_before_the_last_own_one() -> None:
    """On page 4 the note 1 could not be read, on page 5 the reference 1: they do not belong together."""
    pages = [_refs(f"p{p}", (2, 3) if p == 5 else (1, 2, 3)) + _notes(f"p{p}", (2, 3) if p == 4 else (1, 2, 3))
             for p in range(1, 13)]
    links = _links(_link(_book(pages)))
    assert len(links) == 36 - 2 and _own(links)


def test_a_raised_figure_without_a_note_on_its_page_stays_a_figure() -> None:
    """Verse numbers: the notes with these numbers stand on other pages."""
    pages = []
    for p in range(1, 21):
        verses = f"<p>And they went up<sup>{p % 9 + 4}</sup> and came down<sup>{p % 9 + 5}</sup> again.</p>\n"
        pages.append((verses if p % 4 else "") + _refs(f"p{p}", (1, 2)) + _notes(f"p{p}", (1, 2)))
    pages.append(_refs("last", range(1, 13)) + _notes("last", range(1, 13)))
    out = _link(_book(pages))
    links = _links(out)
    assert len(links) == 52 and _own(links)
    assert len(re.findall(r"<sup>\d+</sup>", out)) == 30


def test_a_numbered_list_on_the_next_pages_takes_no_footnote() -> None:
    pages = [_refs("anna", range(1, 6)) + _notes("anna", range(1, 6)),
             FILL + "".join(f"<p>{n}. The {n} thing to pack for the road.</p>\n" for n in range(1, 21))]
    assert _links(_link(_book(pages))) == [("anna", n, "anna", n) for n in range(1, 6)]


# ---- notes after each chapter, or at the back -----------------------------------------------------------------------

def test_no_reference_leads_back_into_the_chapter_before() -> None:
    """Notes joined in one paragraph, and references of the first chapter that could not be read: its notes 6 and 9
    were still free, and the next chapter's references 6 and 9 got them."""
    html = _book(_chapter("anna", [n for n in range(1, 25) if n not in (6, 9)], range(1, 25), joined=(6, 7, 9, 15))
                 + _chapter("boris", range(1, 25), range(1, 25), joined=(4, 6, 9, 16))
                 + _chapter("clara", range(1, 25), range(1, 25), joined=(2, 9, 21)))
    links = _links(_link(html))
    assert len(links) == 70 and _own(links)


def test_a_short_chapter_does_not_reach_the_next_chapters_note() -> None:
    """EB-450: the window ended 40,000 characters on, also behind a chapter of two pages."""
    html = _book(_chapter("anna", range(1, 13), range(1, 13)) + _chapter("boris", range(1, 6), range(1, 4))
                 + _chapter("clara", [n for n in range(1, 13) if n not in (4, 5)], range(1, 13)))
    links = _links(_link(html))
    assert len(links) == 12 + 3 + 10 and _own(links)


def test_a_numbered_list_before_the_notes_takes_no_reference() -> None:
    """Notes numbered once, at the back; a list with some of the same numbers stands in the middle of the text."""
    plain = "".join(f"<p>{n}. The {n} tablet that was found.</p>\n" for n in (2, 6, 8, 10, 11, 17, 21, 22, 26, 28))
    html = _book([_refs("anna", range(i, i + 4)) for i in range(1, 17, 4)] + ["<h2>The tablets</h2>\n" + plain]
                 + [_refs("anna", range(i, i + 4)) for i in range(17, 41, 4)] + [_notes("anna", range(1, 41))])
    links = _links(_link(html))
    assert len(links) == 40 and _own(links)


def test_a_numbered_bibliography_behind_the_last_notes() -> None:
    """Every chapter's numbers fit the notes of the chapter after it, and the last one's the bibliography, just as well.
    Its own notes stand before the next reference with the same number.  The last chapter has no such sign."""
    html = _book(_chapter("anna", range(1, 13), range(1, 13)) + _chapter("boris", range(1, 15), range(1, 15))
                 + _chapter("clara", range(1, 17), range(1, 17))
                 + ["".join(f"<p>{n}. Writer {n}, a book about the road.</p>\n" for n in range(1, 41))])
    links = _links(_link(html))
    assert _own(links)
    assert [who for who, *_ in links] == ["anna"] * 12 + ["boris"] * 14


@pytest.mark.parametrize("missing, linked", [("boris", []), ("clara", ["anna", "boris", "david"]),
                                             ("david", ["anna", "boris"])])
def test_a_chapter_whose_notes_are_missing_gets_no_others(missing: str, linked: list[str]) -> None:
    """Notes in one block at the back, and one of four chapters has none there.  The numbers cannot tell whose notes
    follow when two chapters are of one length: neither is linked."""
    sizes = {"anna": 8, "boris": 9, "clara": 8, "david": 9}
    pages = [_refs(who, range(1, size + 1)) for who, size in sizes.items()]
    html = _book([*pages, FILL, *(_notes(who, range(1, sizes[who] + 1)) for who in sizes if who != missing)])
    links = _links(_link(html))
    assert not links or _own(links)
    assert sorted({who for who, *_ in links}) == linked


def test_two_numbered_blocks_behind_one_chapter() -> None:
    """Boris has a numbered list as well as his notes, and the numbers cannot tell which is which."""
    boris = _chapter("boris", range(1, 9), range(1, 9)) + [_notes("the list of boris", range(1, 9))]
    html = _book(_chapter("anna", range(1, 15), range(1, 15)) + boris + _chapter("clara", range(1, 13), range(1, 13)))
    links = _links(_link(html))
    assert _own(links) and [who for who, *_ in links] == ["anna"] * 14 + ["clara"] * 12


def test_a_lost_note_is_not_replaced_from_another_chapter() -> None:
    """Anna's note 5 could not be read, and in the next chapter that has a note 5, its reference could not."""
    html = _book(_chapter("anna", range(1, 9), [n for n in range(1, 9) if n != 5])
                 + _chapter("boris", [n for n in range(1, 9) if n != 5], range(1, 9))
                 + _chapter("clara", range(1, 9), range(1, 9)))
    links = _links(_link(html))
    assert len(links) == 7 + 7 + 8 and _own(links)


def test_two_figures_against_the_order_of_their_notes_are_left_alone() -> None:
    """Boris's figures 7 and 3 have one numbered paragraph each, the other way round."""
    boris = [_refs("boris", (7, 3)), FILL, _notes("boris", (3, 7)), FILL]
    html = _book(_chapter("anna", range(1, 13), range(1, 13)) + boris + _chapter("clara", range(1, 13), range(1, 13)))
    links = _links(_link(html))
    assert _own(links) and [who for who, *_ in links] == ["anna"] * 12 + ["clara"] * 12


def test_the_page_numbers_of_an_index_are_no_notes() -> None:
    """The last chapter's notes could not be read, and the index has every number, with a full stop read for a comma."""
    index = "".join(f"<p>Harbour, {n}. {n + 1}, {n + 2}. {n + 3}. {n + 4}, 90. 91. {n + 60}-{n + 63}</p>\n"
                    f"<p>{n}. {n + 5}. {n + 9}, 88 Hills, the, 0. Little ones</p>\n" for n in range(1, 31))
    html = _book(_chapter("anna", range(1, 25), range(1, 25)) + [_refs("boris", range(0, 13)), FILL, index])
    links = _links(_link(html))
    assert _own(links) and [who for who, *_ in links] == ["anna"] * 24


def test_a_date_or_an_empty_note_is_not_the_note() -> None:
    """Of "5. 1919, a letter" and "9. 10. Note", neither the 5 nor the 9 has a text of its own."""
    html = _book([_refs("anna", range(1, 25)), FILL, _notes("anna", range(1, 25))])
    html = html.replace("Note anna n4, a letter", "Note anna n4, Aug. 5. 1919, a letter")
    html = html.replace("<p>9. Note anna n9, a letter in the archive.</p>\n<p>10. ", "<p>9. 10. ")
    links = _links(_link(html))
    assert _own(links) and [n for _, n, *_ in links] == [n for n in range(1, 25) if n != 9]


def test_there_is_no_note_0() -> None:
    """A raised letter read as 0, and one that ends a sentence in the notes."""
    html = _book([_refs("anna", range(1, 13)) + _refs("map", [0]) + _refs("anna", range(13, 25)), FILL,
                  _notes("anna", range(1, 25)).replace("n12, a letter", "n12, map 0. A letter")])
    links = _links(_link(html))
    assert _own(links) and [n for _, n, *_ in links] == list(range(1, 25))


def test_long_notes_each_on_a_page_of_its_own() -> None:
    pages = [_refs("anna", range(i, i + 4)) for i in range(1, 25, 4)]
    links = _links(_link(_book([*pages, *(_notes("anna", [n]) + FILL for n in range(1, 25))])))
    assert len(links) == 24 and _own(links)


def test_notes_joined_behind_the_end_of_another_note() -> None:
    """A page of notes begins in the middle of one: its paragraph does not begin with a number."""
    pages = [_refs("anna", range(i, i + 4)) for i in range(1, 41, 4)]
    first, second = _notes("anna", range(1, 21)), _notes("anna", range(21, 41), joined=(22, 23))
    html = _book([*pages, first, "<p>and in the same archive, p. 7. " + second[len("<p>"):]])
    links = _links(_link(html))
    assert len(links) == 40 and _own(links)


def test_a_single_numbered_paragraph_far_from_the_notes_is_no_note() -> None:
    """Note 1 could not be read, and "1. ..." stands alone in the text."""
    html = _book([_refs("anna", range(1, 9)), FILL, "<p>1. The first rule of the house.</p>\n" + FILL, FILL,
                  _refs("anna", range(9, 25)), _notes("anna", range(2, 25))])
    links = _links(_link(html))
    assert len(links) == 23 and _own(links)


def test_a_few_figures_that_fit_make_no_notes() -> None:
    """Exponents and a list of steps: 14 and 15 fit once each, among a hundred that do not."""
    text = "".join(f"<p>The area is x<sup>2</sup> and the volume x<sup>3</sup>, or 2<sup>{40 + i}</sup>.</p>\n"
                   for i in range(40))
    steps = "".join(f"<p>{n}. Mix the paste and wait a minute.</p>\n" for n in range(1, 26))
    html = _book([text, "<p>About 2<sup>14</sup> and 2<sup>15</sup> of them.</p>\n", FILL, steps])
    said: list[str] = []
    assert _link(html, said.append) == html
    assert any("belong together" in m for m in said)


def test_a_dozen_that_fit_among_hundreds_make_no_notes() -> None:
    """A book of formulas: twelve figures in a row happen to go up like the steps at its end."""
    text = "".join(f"<p>The area is x<sup>{70 + i % 9}</sup> here.</p>\n" for i in range(150))
    fit = "".join(f"<p>About 2<sup>{n}</sup> of them.</p>\n" for n in range(3, 15))
    steps = "".join(f"<p>{n}. Mix the paste and wait a minute.</p>\n" for n in range(1, 26))
    html = _book([text, fit, FILL, steps])
    assert _link(html) == html


def test_a_book_without_page_anchors_is_linked_in_order() -> None:
    html = re.sub(r'<a id="page_\d+"></a>', "", _book(
        _chapter("anna", range(1, 13), range(1, 13)) + _chapter("boris", range(1, 13), range(1, 13))))
    said: list[str] = []
    links = _links(_link(html, said.append))
    assert len(links) == 24 and _own(links)
    assert any("24 of 24 references linked, in order" in m for m in said)


def test_the_log_says_when_a_book_has_too_many_notes_to_pair(monkeypatch) -> None:
    """The matching takes references times notes; above its limit it gives nothing, which is not "no notes"."""
    html = _book(_chapter("anna", range(1, 25), range(1, 25)))
    said: list[str] = []
    assert len(_links(_link(html, said.append))) == 24 and not any("too many" in m for m in said)
    monkeypatch.setattr("ocr_page_layout._MOST_MATCHES", 25 * 24 - 1)       # 24 references and the mark before the 1
    said.clear()
    assert _link(html, said.append) == html
    assert any("[WARN]" in m and "24 references" in m and "too many" in m for m in said)


@pytest.mark.parametrize("numbers", [range(1, 20), []])
def test_too_few_numbered_paragraphs_are_no_notes(numbers) -> None:
    html = _book([_refs("anna", range(1, 20)), _notes("anna", numbers)])
    assert _link(html) == html


def test_only_the_marks_change() -> None:
    """The text stays as printed, notes in italics and notes joined in one paragraph included."""
    html = _book(_chapter("anna", range(1, 25), range(1, 25), joined=(6, 7, 9)) + _chapter("boris", range(1, 25), range(1, 25)))
    html = html.replace("<p>5. Note anna n5,", "<p><em>5. Note</em> anna n5,")
    out = _link(html)
    plain = lambda text: re.sub(r"<[^>]+>", "", text)
    assert plain(out) == plain(html) and out.count("<em>") == out.count("</em>") == 1
    assert out.count('<a id="footnote_') == out.count('<sup><a id="noteref_') == 48


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


def test_reference_and_note_keep_the_digits_they_are_printed_with() -> None:
    """A scan reads a raised 4 as "04"."""
    html = _book([_refs("anna", range(1, 25)), FILL, _notes("anna", range(1, 25))])
    html = html.replace("<sup>4</sup>", "<sup>04</sup>").replace("<p>7. Note", "<p>07. Note")
    out = _link(html)
    assert re.search(r'<a id="noteref_(\w+)" href="#footnote_\1">04</a></sup>', out)
    assert re.search(r'<a href="#noteref_\w+">4\.</a> Note anna n4,', out)
    assert re.search(r'<a id="noteref_(\w+)" href="#footnote_\1">7</a></sup>', out)
    assert re.search(r'<a href="#noteref_\w+">07\.</a> Note anna n7,', out)
