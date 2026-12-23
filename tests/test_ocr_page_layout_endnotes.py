"""EB-468: notes printed together at the end of a chapter or of the book are linked to their marks.

Before, a mark was linked only to a note at the foot of its own page or the next one, so a book with
endnotes had next to no links. All text is invented."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_page_layout import _fill_between, _pair_endnotes, _sure_pairs, layout_book, render_book_body  # noqa: E402

THINGS = ("mill bridge road church tavern orchard ferry barn well school forge market tower garden quarry harbour "
          "chapel meadow stable cellar").split()
KEEPERS = ("Adams Baker Carter Dyer Eaton Fowles Glover Harper Ingram Joyner Keeler Lister Mason Naylor Osler "
           "Parker Quiller Roper Sadler Turner").split()
TOWNS = "Ashby Barton Colne Denby Elton".split()


def book(*pages):
    return "\n\n".join(f"<<PAGE:{n}>>\n{text}" for n, text in enumerate(pages, 1))


def strip(html):
    return re.sub(r"<[^>]+>", "", html)


def sentence(number, town, mark=None):
    """A sentence of its own for every note, with its mark (another one if it was misread)."""
    mark = f"[^{number}]" if mark is None else mark
    return (f"The {THINGS[(number - 1) % 20]} at {TOWNS[town]} was sold to the parish in the year of the great flood, and "
            f"nobody there could say who had built it.{mark}")


def told(numbers, town=0, **misread):
    """The text of a page: one paragraph for each note, ``_3="1"`` for a 3 that was read as 1."""
    return "\n\n".join(sentence(n, town, f"[^{misread[f'_{n}']}]" if f"_{n}" in misread else None) for n in numbers)


def source(number, town=0):
    return f"{KEEPERS[(number - 1) % 20]}, *Records of {TOWNS[town]}*, folio {number + 40}."


def listed(numbers, town=0, style="{n}. {text}"):
    return "\n".join(style.format(n=n, text=source(n, town)) for n in numbers)


def links(html):
    """What each mark in the text leads to: (number shown, text of the note, whether the note leads back)."""
    found = []
    for name, target, shown in re.findall(r'<sup><a id="([^"]+)" href="#([^"]+)">([^<]+)</a></sup>', html):
        note = re.search(rf'<p[^>]* id="{re.escape(target)}"[^>]*>(.*?)</p>', html, re.S)
        assert note, f"the mark {shown} leads nowhere"
        first = re.sub(r"_\d+$", "", name) if name.count("_") > 2 else name
        found.append((shown, strip(note[1]), f'href="#{first}"' in note[1]))
    return found


def expected(numbers, town=0, style="{n}. {text}"):
    return [(str(n), strip(style.format(n=n, text=source(n, town).replace("*", ""))), True) for n in numbers]


def laid_out(*pages, **options):
    layout = layout_book(book(*pages))
    return layout, render_book_body(layout, **options)


# ── Where the notes stand ─────────────────────────────────────────────────


def test_endnotes_with_one_count_through_the_book_are_linked():
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 5)), "## The Road\n\n" + told(range(5, 9)),
                            "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == expected(range(1, 9))
    assert layout.report["notes"] == layout.report["notes_linked"] == layout.report["endnotes"] == 8
    assert layout.report["references_without_note"] == 0


def test_linked_endnotes_stay_where_the_book_prints_them():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 7)), "## The Road\n\nThe road was mended in the spring.",
                       "## Notes\n\n" + listed(range(1, 7)))
    assert "footnote-separator" not in html
    assert html.index("The road was mended") < html.index(">Notes</h") < html.index("Records of Ashby")
    assert html.count("Records of Ashby") == 6


@pytest.mark.parametrize("style", ["{n}. {text}", "{n} {text}", "{n}) {text}", "[^{n}]: {text}"])
def test_however_the_notes_are_numbered(style):
    _, html = laid_out("## The Mill\n\n" + told(range(1, 8)), "## Notes\n\n" + listed(range(1, 8), style=style))
    assert [(shown, back) for shown, _, back in links(html)] == [(str(n), True) for n in range(1, 8)]
    assert [KEEPERS[n - 1] in text for n, (_, text, _) in enumerate(links(html), 1)] == [True] * 7


def test_notes_that_begin_again_in_each_chapter_go_to_their_own_chapter():
    _, html = laid_out("## Chapter 1\n\n" + told(range(1, 7), 0), "## Chapter 2\n\n" + told(range(1, 6), 1),
                       "## Chapter 3\n\n" + told(range(1, 8), 2),
                       "## Notes\n\n## Chapter 1\n\n" + listed(range(1, 7), 0) + "\n\n## Chapter 2\n\n"
                       + listed(range(1, 6), 1), "## Chapter 3\n\n" + listed(range(1, 8), 2))
    assert links(html) == expected(range(1, 7), 0) + expected(range(1, 6), 1) + expected(range(1, 8), 2)


def test_notes_of_the_chapters_without_headings_between_them():
    _, html = laid_out("## Chapter 1\n\n" + told(range(1, 7), 0), "## Chapter 2\n\n" + told(range(1, 6), 1),
                       "## Notes\n\n" + listed(range(1, 7), 0) + "\n" + listed(range(1, 6), 1))
    assert links(html) == expected(range(1, 7), 0) + expected(range(1, 6), 1)


def test_notes_at_the_end_of_each_chapter_even_a_short_one():
    _, html = laid_out("## Introduction\n\n" + told(range(1, 4), 0) + "\n\nNOTES\n\n" + listed(range(1, 4), 0),
                       "## Chapter 1\n\n" + told(range(1, 8), 1), "## Notes\n\n" + listed(range(1, 8), 1),
                       "## Chapter 2\n\n" + told(range(1, 7), 2), "## Notes\n\n" + listed(range(1, 7), 2))
    assert links(html) == expected(range(1, 4), 0) + expected(range(1, 8), 1) + expected(range(1, 7), 2)


def test_a_new_chapter_of_notes_in_the_middle_of_a_page_of_plain_numbers():
    """The page before lists notes without marks, so "1 Smith" under "66 Jones" is the next note, no footnote."""
    pages = [f"The {thing} of the old parish stood there for a long time, as everybody knew.[^1]\n\n[^1]: See the {thing} book."
             for thing in THINGS[:11]]
    _, html = laid_out(*pages, "## Chapter 1\n\n" + told(range(1, 18), 0), "## Chapter 2\n\n" + told(range(1, 9), 1),
                       "## Notes\n\n" + listed(range(1, 9), 0, "{n} {text}"), listed(range(9, 16), 0, "{n} {text}"),
                       listed([16, 17], 0, "{n} {text}") + "\n2 The Last Resort\n" + listed(range(1, 9), 1, "{n} {text}"))
    # The unmarked title "2 The Last Resort" stays at the end of note 17, as it was printed under it.
    wanted = expected(range(1, 18), 0, "{n} {text}") + expected(range(1, 9), 1, "{n} {text}")
    got = links(html)[11:]
    assert len(got) == len(wanted)
    for (shown, text, back), (number, note, _) in zip(got, wanted):
        assert (shown, back) == (number, True) and text.replace(f"{shown}. ", f"{shown} ", 1).startswith(note)


def test_notes_on_the_page_after_the_text_are_not_that_pages_footnotes():
    """The last chapter's marks 1 to 8 stand right before the first chapter's notes 1 to 8."""
    _, html = laid_out("## Chapter 1\n\n" + told(range(1, 9), 0), "## Chapter 2\n\n" + told(range(1, 9), 1),
                       "## Notes\n\n## Chapter 1\n\n" + listed(range(1, 9), 0, "[^{n}]: {text}"),
                       "## Chapter 2\n\n" + listed(range(1, 9), 1, "[^{n}]: {text}"))
    assert links(html) == expected(range(1, 9), 0) + expected(range(1, 9), 1)


@pytest.mark.parametrize("title", ["## Notes", "NOTES", "**Endnotes**", "## Notes to Chapter 1"])
@pytest.mark.parametrize("style", ["{n}. {text}", "[^{n}]: {text}"])
def test_a_title_shows_that_even_a_short_list_holds_notes(title, style):
    _, html = laid_out("## The Mill\n\n" + told([1, 2]), "## The Road\n\n" + told([3]), f"{title}\n\n" + listed([1, 2, 3], style=style))
    assert links(html) == expected([1, 2, 3])


# ── Marks and notes that were lost or misread ─────────────────────────────


def test_a_mark_whose_note_is_missing_stays_plain_and_the_others_are_linked():
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 10)),
                            "## Notes\n\n" + listed([1, 2, 3, 4, 6, 7, 8, 9]))
    assert links(html) == expected([1, 2, 3, 4, 6, 7, 8, 9])
    assert "<sup>5</sup>" in html
    assert layout.report["references_without_note"] == 1


def test_a_note_whose_mark_was_not_read_is_counted_but_not_linked():
    layout, html = laid_out("## The Mill\n\n" + told([1, 2, 3, 5, 6, 7, 8]), "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == expected([1, 2, 3, 5, 6, 7, 8])
    assert layout.report["notes"] == 8 and layout.report["notes_linked"] == 7


def test_a_footnote_that_only_repeats_its_number_is_no_note():
    """The OCR model writes "[^3]: 3" at the foot of a page whose notes stand at the end of the book."""
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 5)) + "\n\n[^3]: 3\n[^4]: [^4]", "## The Road\n\n" + told(range(5, 9)),
                            "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == expected(range(1, 9))
    assert "footnote-separator" not in html
    assert layout.report["empty_notes"] == 2 and layout.report["notes"] == 8


def test_marks_read_as_one_are_taken_apart():
    text = told(range(1, 9)).replace("[^3]", "[^3, 4, 5]").replace("[^4]", "").replace("[^5]", "")
    _, html = laid_out("## The Mill\n\n" + text, "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == expected(range(1, 9))
    assert "3,4,5" in strip(html) and "[^" not in html


def test_a_sentence_that_ends_in_marks_read_as_one_is_finished():
    text = told([1, 2, 3, 5, 6, 7]).replace("[^3]", "").replace("[^7]", "[^7, 8]") + "\n\n[^7, 8]:"
    _, html = laid_out("## The Mill\n\n" + text, "Mills and roads were sold again that summer by the parish of Ashby.",
                       "## Notes\n\n" + listed(range(1, 9)))
    assert "Mills and roads were sold again that summer by the parish of Ashby." in [
        strip(text) for text in re.findall(r"<p>(.*?)</p>", html, re.S)]


def test_figures_in_a_mark_that_do_not_count_up_are_left_alone():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 7)) + " The list was kept.[^1, 4, 9]",
                       "## Notes\n\n" + listed(range(1, 7)))
    assert "[^1, 4, 9]" in strip(html)
    assert links(html) == expected(range(1, 7))


def test_misread_marks_between_marks_that_were_read_are_put_right():
    """11, 12 and 13 read as 1, 2 and 3: as many marks as notes between 10 and 14, so there is one way to pair them."""
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 11)), told(range(11, 17), _11="1", _12="2", _13="3"),
                            "## Notes\n\n" + listed(range(1, 17)))
    assert links(html) == expected(range(1, 17))
    assert layout.report["repaired_note_marks"] == 3


@pytest.mark.parametrize("misread", [{"_12": "2"}, {"_12": "1"}, {"_13": "3", "_14": "4"}, {"_12": "1", "_13": "3"}])
def test_a_mark_that_lost_a_figure_or_began_to_count_again_is_put_right(misread):
    _, html = laid_out("## The Mill\n\n" + told(range(1, 11)), told(range(11, 17), **misread), "## Notes\n\n" + listed(range(1, 17)))
    assert links(html) == expected(range(1, 17))


def test_a_mark_that_reads_as_something_else_is_not_put_right():
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 11)), told(range(11, 17), _13="10"),
                            "## Notes\n\n" + listed(range(1, 17)))
    assert links(html) == expected([n for n in range(1, 17) if n != 13])
    assert "<sup>10</sup>" in html and layout.report["references_without_note"] == 1


def test_misread_marks_are_not_put_right_when_their_number_does_not_fit():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 11)), told([11, 12, 14, 15, 16], _12="1"), "## Notes\n\n" + listed(range(1, 17)))
    assert links(html) == expected([n for n in range(1, 17) if n not in (12, 13)])


def test_marks_misread_at_the_end_of_a_chapter_do_not_take_the_next_chapters_notes():
    """1, 2 and 3 for 11, 12 and 13, with 14 after them: note 1 of the next chapter also stands after them."""
    _, html = laid_out("## Chapter 1\n\n" + told(range(1, 11), 0), told(range(11, 15), 0, _11="1", _12="2", _13="3"),
                       "## Chapter 2\n\n" + told(range(2, 9), 1),
                       "## Notes\n\n## Chapter 1\n\n" + listed(range(1, 15), 0) + "\n\n## Chapter 2\n\n" + listed(range(1, 9), 1))
    assert links(html) == expected(range(1, 15), 0) + expected(range(2, 9), 1)


def test_misread_marks_at_the_end_of_a_chapter_are_put_right():
    """18, 19 and 20 for 48, 49 and 50, and then mark 1 of the next chapter, whose notes begin again as well."""
    _, html = laid_out("## Chapter 1\n\n" + told(range(1, 12), 0), told(range(12, 15), 0, _12="2", _13="3", _14="4"),
                       "## Chapter 2\n\n" + told(range(1, 9), 1),
                       "## Notes\n\n## Chapter 1\n\n" + listed(range(1, 15), 0) + "\n\n## Chapter 2\n\n" + listed(range(1, 9), 1))
    assert links(html) == expected(range(1, 15), 0) + expected(range(1, 9), 1)


def test_marks_read_as_one_before_a_footnote_leave_it_a_footnote():
    layout, html = laid_out("## The Mill\n\nIt was sold in the spring.[^1]\n\n[^1, 2]: See the book of the mill.")
    assert layout.report["notes_linked"] == 1 and "1</a>. See the book of the mill." in html


def test_a_small_figure_in_a_heading_is_left_as_it_is():
    _, html = laid_out("## The Mill¹\n\n" + told(range(2, 9)), "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == expected(range(2, 9))
    assert ">The Mill¹</h1>" in html and not re.search("[\ue000\ue001]", html)


def test_two_columns_with_the_same_marks_both_lead_to_the_note():
    """Two versions of a text side by side, read one after the other."""
    page = told([5, 6]) + "\n\n" + told([5, 6]).replace("The ", "Our ")
    _, html = laid_out("## The Mill\n\n" + told(range(1, 5)), page, told(range(7, 11)), "## Notes\n\n" + listed(range(1, 11)))
    assert links(html) == expected([1, 2, 3, 4, 5, 6, 5, 6, 7, 8, 9, 10])
    assert len(set(re.findall(r'<a id="(noteref_[^"]+)"', html))) == 12


def test_marks_set_as_small_figures_are_linked_and_square_metres_are_not():
    text = told(range(1, 8))
    for n, small in enumerate("¹²³⁴⁵⁶⁷", 1):
        text = text.replace(f"[^{n}]", small)
    layout, html = laid_out("## The Mill\n\n" + text + "\n\nThe barn measured 40 m² in all.", "## Notes\n\n" + listed(range(1, 8)))
    assert links(html) == expected(range(1, 8)) and layout.report["references_without_note"] == 0
    assert "40 m²" in html


# ── What is no endnote ────────────────────────────────────────────────────

RULES = "\n\n".join(f"{n}. The {THINGS[n + 7]} shall be kept in repair by the tenant of it." for n in range(1, 5))


def test_a_numbered_list_in_the_text_does_not_take_the_marks():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 5)) + "\n\nThese were the rules of the parish:\n\n" + RULES,
                       told(range(5, 10)), "## Notes\n\n" + listed(range(1, 10)))
    assert links(html) == expected(range(1, 10))


def test_a_numbered_list_in_a_book_whose_footnotes_were_lost_is_no_list_of_notes():
    marks = [1, 2, 1, 1, 2, 3, 1, 2, 1, 1, 2, 3, 4, 1, 1, 2]
    pages = [f"The {THINGS[i]} of the old parish stood there for a long time, as everybody knew.[^{n}]" for i, n in enumerate(marks)]
    layout, html = laid_out(*pages, "These were the rules of the parish:\n\n" + RULES + "\n\n5. The rest is free.")
    assert links(html) == []
    assert layout.report["notes"] == 0 and layout.report["references_without_note"] == len(marks)


def test_a_few_marks_do_not_make_a_list_of_notes():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 5)), "## The Rules\n\n" + RULES)
    assert links(html) == []


def test_footnotes_and_endnotes_in_one_book():
    _, html = laid_out(f"## Preface\n\nThe book was written in the winter.[^1]\n\n[^1]: And finished in the spring.",
                       "## The Mill\n\n" + told(range(1, 9)), "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == [("1", "1. And finished in the spring.", True)] + expected(range(1, 9))


def test_a_book_without_marks_prints_its_endnotes_as_they_are():
    layout, html = laid_out("## The Mill\n\nThe mill was sold.", "## Notes\n\n" + listed(range(1, 9)))
    assert "footnote_" not in html and html.count("Records of Ashby") == 8
    assert layout.report["notes"] == 0


def test_without_notes_the_marks_go_and_the_list_stays_plain_text():
    _, html = laid_out("## The Mill\n\n" + told(range(1, 9)), "## Notes\n\n" + listed(range(1, 9)), with_notes=False)
    assert "<sup>" not in html and "note" not in re.sub(r">[^<]*<", "><", html)
    assert html.count("Records of Ashby") == 8


def test_a_note_that_ends_without_a_stop_does_not_take_in_the_next_note():
    """"3. Adams, Records" and "4. baker, Records": the count shows that the second line is no wrapped line."""
    def notes(numbers):
        return "\n".join(f"{n}. {KEEPERS[n - 1].lower()}, Records of the parish of {TOWNS[n % 5]}, folio and page" for n in numbers)

    layout, html = laid_out("## The Mill\n\n" + told(range(1, 11)), "## Notes\n\n" + notes(range(1, 11)))
    assert layout.report["notes_linked"] == 10
    assert [text.split(",")[0] for _, text, _ in links(html)] == [f"{n}. {KEEPERS[n - 1].lower()}" for n in range(1, 11)]


# At the top of a page.

@pytest.mark.parametrize("style", ["{n}. {text}", "{n} {text}", "[^{n}]: {text}"])
def test_a_note_that_opens_a_page_is_no_page_header_though_others_like_it_open_pages_nearby(style):
    """"10. Ibid., p. 77." over the next note: the pages around it begin with "Ibid., p. 38." and the like."""
    def notes(numbers):
        return "\n".join(style.format(n=n, text="Ibid., p. 77." if n % 5 == 1 else source(n)) for n in numbers)

    _, html = laid_out(*(told(range(n, n + 5)) for n in (1, 6, 11, 16)),
                    "## Notes\n\n" + notes(range(1, 6)), notes(range(6, 11)), notes(range(11, 16)), notes(range(16, 21)))
    assert [shown for shown, _, back in links(html) if back] == [str(n) for n in range(1, 21)]
    assert strip(html).count("Ibid., p. 77.") == 4


@pytest.mark.parametrize("header, style", [
    *((header, style) for header in ("{n} NOTES", "{n} Notes to the First Part", "NOTES {n}", "{n} THE PARISH")
      for style in ("{n}. {text}", "{n} {text}")), ("{n} Of the Parish", "{n}. {text}")])
def test_a_page_header_over_a_list_of_notes_still_goes(header, style):
    """Also on page 6, where the first note below the page number is note 7."""
    pages = [told(range(n, n + 6)) for n in (1, 7, 13, 19)]
    lists = [listed(range(n, n + 6), style=style) for n in (1, 7, 13, 19)]
    layout, html = laid_out(*pages, "## Notes\n\n" + lists[0], *(
        header.format(n=n) + "\n\n" + text for n, text in zip((6, 7, 8), lists[1:])))
    assert [(page, reason) for page, reason, _ in layout.dropped] == [(6, "header"), (7, "header"), (8, "header")]
    assert len(links(html)) == 24


def test_a_page_header_numbered_like_the_notes_goes_where_the_notes_do_not_go_on_from_it():
    lists = [listed(range(n, n + 5)) for n in (1, 6, 11, 16)]
    layout, html = laid_out(*(told(range(n, n + 5)) for n in (1, 6, 11, 16)), "## Notes\n\n" + lists[0], *(
        f"{n}. Of the Parish\n\n{text}" for n, text in zip((6, 7, 8), lists[1:])))
    assert [(page, reason) for page, reason, _ in layout.dropped] == [(6, "header"), (7, "header"), (8, "header")]
    assert len(links(html)) == 20


def test_the_layout_does_not_depend_on_the_order_of_a_set():
    """Three counts fit a page's figures equally well. Which two were taken for page numbers, and so which
    lines were left out, changed with Python's hash seed."""
    code = """if True:
        import sys
        sys.path.insert(0, sys.argv[1])
        from ocr_page_layout import layout_book
        words = "amber birch cedar daisy elder fennel ginger hazel iris juniper".split()
        text = "It was a long way to the river, and none of them had walked it before that summer came."
        pages = ["\\n\\n".join([*(f"{n + more} {words[n % 10]} {words[n % 7]} {words[(n + more) % 9]}"
                                 for more in (5, 9, 13)), text]) for n in range(1, 21)]
        layout = layout_book("\\n\\n".join(f"<<PAGE:{n}>>\\n{page}" for n, page in enumerate(pages, 1)))
        print(len(layout.dropped), hash(tuple(len(b.text) for b in layout.blocks)))
    """
    tools = str(Path(__file__).resolve().parent.parent / "tools")
    runs = [subprocess.Popen([sys.executable, "-c", code, tools], stdout=subprocess.PIPE, text=True,
                             env={**os.environ, "PYTHONHASHSEED": str(seed)}) for seed in range(6)]
    assert len({run.communicate(timeout=60)[0] for run in runs}) == 1


# ── The match itself: marks and notes as (place in the book, number) ──────


def places(numbers, first):
    return [(first + n, number) for n, number in enumerate(numbers)]


def test_a_mark_is_not_paired_where_two_matches_are_equally_good():
    assert _sure_pairs(places([1, 1], 0), places([1], 10)) == {}        # which of the two marks?
    assert _sure_pairs(places([1], 0), places([1, 1], 10)) == {}        # which of the two notes?
    assert _sure_pairs(places([1, 2, 1], 0), places([1, 2, 1], 10)) == {0: 0, 1: 1, 2: 2}


def test_a_note_does_not_stand_before_its_mark():
    assert _sure_pairs(places([1, 2, 3], 10), places([1, 2, 3], 0)) == {}


def test_a_mark_1_and_a_note_1_that_both_follow_the_last_chapter_belong_together():
    """Not the mark 1 further on, which follows a number that has no note."""
    assert _sure_pairs(places([5, 6, 1, 9, 1], 0), places([5, 6, 1], 10)) == {0: 0, 1: 1, 2: 2}


def test_a_misread_mark_lost_a_figure_and_did_not_gain_one():
    marks, notes = places([10, 21, 12], 0), places([10, 11, 12], 10)
    assert _fill_between(marks, notes, {0: 0, 2: 2}) == ({}, {})
    marks[1] = (1, 1)
    assert _fill_between(marks, notes, {0: 0, 2: 2}) == ({}, {1: 1})


@pytest.mark.parametrize("read, notes", [([10, 2, 3, 14], [10, 12, 13, 14]), ([10, 1, 2, 14], [10, 11, 12, 14])])
def test_misread_marks_are_not_put_right_where_a_note_is_missing(read, notes):
    assert _fill_between(places(read, 0), places(notes, 10), {0: 0, 3: 3}) == ({}, {})


def test_a_list_with_few_of_its_numbers_marked_holds_no_notes():
    marks = [1, 2, 3, 28, 29, 30]
    assert _pair_endnotes(places(marks, 0), places(range(1, 31), 50), [])[0] == {}
    assert len(_pair_endnotes(places(marks, 0), places([1, 2, 3, 27, 28, 29, 30], 50), [])[0]) == 6


def test_a_list_holds_no_notes_when_most_marks_among_its_own_belong_to_none_of_it():
    marks = [number for n in range(1, 7) for number in (n, 40, 50)]
    assert _pair_endnotes(places(marks, 0), places(range(1, 7), 50), [])[0] == {}


def test_the_small_number_before_a_note_and_a_mark_that_is_no_number():
    """The first is no mark, the second is one without a note."""
    small = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
    notes = "\n\n".join(f"{str(n).translate(small)} {source(n)}" for n in range(1, 13))
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 13)) + "\n\nThe barn was sold as well.[^a]", "## Notes\n\n" + notes)
    assert layout.report["notes_linked"] == 12 and layout.report["references_without_note"] == 1
    assert "<sup>a</sup>" in html


def test_a_book_too_large_to_match_keeps_its_marks_as_figures(monkeypatch):
    monkeypatch.setattr("ocr_page_layout._MOST_MATCHES", 63)
    layout, html = laid_out("## The Mill\n\n" + told(range(1, 9)), "## Notes\n\n" + listed(range(1, 9)))
    assert links(html) == [] and layout.report["references_without_note"] == 8


def test_a_very_large_book_is_laid_out_quickly():
    """2,400 marks and as many notes: the match looks at every mark with every note."""
    import time
    chapters = 40
    text = ["\n\n".join(f"The {THINGS[n % 20]} at {TOWNS[c % 5]} was sold in the year {1000 + c * 60 + n}.[^{n}]" for n in range(1, 61))
            for c in range(chapters)]
    notes = [f"{n}. {KEEPERS[n % 20]}, book {c}, folio {n}." for c in range(chapters) for n in range(1, 61)]
    pages = ["\n".join(notes[at:at + 47]) for at in range(0, len(notes), 47)]
    begun = time.perf_counter()
    layout = layout_book(book(*text, "## Notes\n\n" + pages[0], *pages[1:]))
    assert layout.report["notes_linked"] == 60 * chapters
    assert time.perf_counter() - begun < 60
