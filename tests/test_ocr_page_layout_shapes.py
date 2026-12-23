"""EB-412: books of other shapes than the one the page layout was built on.

Each case lost, moved or broke text before. All text is invented."""

import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_page_layout import layout_book, render_book_body  # noqa: E402

LONG = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")


def book(*pages):
    return "\n\n".join(f"<<PAGE:{n}>>\n{text}" for n, text in enumerate(pages, 1))


def html_of(*pages):
    return render_book_body(layout_book(book(*pages)))


def strip(html):
    return re.sub(r"<[^>]+>", "", html)


def headings(html):
    return [strip(m) for m in re.findall(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", html, re.S)]


def lines(html):
    """Text of every paragraph and heading, in order."""
    return [strip(m[1]).strip() for m in re.findall(r"<(p|h[1-6])\b[^>]*>(.*?)</\1>", html, re.S)]


# ── Scene breaks ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("stars", ["***", "* * *", "*", "⁂", "---"])
@pytest.mark.parametrize("page", ["He went home.\n\n{}", "{}\n\nHe went home.", "He went home.\n\n{}\n\nIt rained."])
def test_a_scene_break_is_kept_and_does_not_stop_the_book(stars, page):
    html = html_of(page.format(stars), LONG)
    assert 'class="scene-break"' in html
    assert "He went home." in lines(html)


# ── Notes ─────────────────────────────────────────────────────────────────


def test_a_page_of_endnotes_is_printed_in_order():
    html = html_of("The mill was sold.", "## Notes\n\n[^1]: Smith, p. 4.\n[^2]: Jones, p. 9.\n[^3]: Ibid.",
                   "[^4]: Brown, p. 2.\n[^5]: Green, p. 7.", "[^6]: White, p. 1.\n\n## Index\n\n" + LONG)
    got = lines(html)
    assert got[1:8] == ["Notes", "1. Smith, p. 4.", "2. Jones, p. 9.", "3. Ibid.", "4. Brown, p. 2.",
                        "5. Green, p. 7.", "6. White, p. 1."]
    assert got[8] == "Index"


def test_endnotes_keep_their_chapters():
    html = html_of(LONG, "## Notes\n\n## The Mill\n\n[^1]: Smith.\n[^2]: Jones.\n\n## The Road\n\n[^1]: Brown.\n[^2]: Green.")
    assert lines(html)[1:] == ["Notes", "The Mill", "1. Smith.", "2. Jones.", "The Road", "1. Brown.", "2. Green."]


def test_verse_numbers_at_the_start_of_a_line_are_text():
    html = html_of("## The First Book\n\n" + LONG, "¹ In the beginning was the mill.\n\n² And the mill stood by the river.")
    text = strip(html)
    assert "In the beginning was the mill." in text and "And the mill stood by the river." in text


def test_a_paragraph_under_a_heading_is_no_rest_of_a_note():
    html = html_of("The mill was sold.[^1]\n\n[^1]: Ibid., p. 4", "## Chapter 2\n\nThe bridge was begun in the spring.")
    got = lines(html)
    assert "1. Ibid., p. 4" in got
    assert got.index("The bridge was begun in the spring.") == got.index("Chapter 2") + 1


def test_the_next_page_is_no_rest_of_a_note_without_a_final_stop():
    html = html_of("The mill was sold.[^1]\n\n[^1]: Ibid., p. 4",
                   f"{LONG}\n\nHe asked what it was worth, and they said,\n\nThe bridge fell.")
    assert "1. Ibid., p. 4" in lines(html)


def test_text_below_a_finished_note_is_text():
    html = html_of("One thing was sure.[^1]\n\n[^1]: See the parish book.\n\nThe bridge fell.", LONG)
    assert "The bridge fell." in lines(html) and "1. See the parish book." in lines(html)


def test_a_note_to_a_chapter_title_is_printed():
    layout = layout_book(book("## CHAPTER I.[^1]\n\nThe mill was sold.\n\n[^1]: First printed in 1860."))
    html = render_book_body(layout)
    assert headings(html) == ["Chapter I"]
    assert "1. First printed in 1860." in lines(html)


@pytest.mark.parametrize("sign", ["*", "†", "‡"])
@pytest.mark.parametrize("form", ["{0} See the book.", "{0}See the book.", "[^{0}]: See the book."])
def test_a_note_with_a_sign_for_a_number(sign, form):
    ref = f"[^{sign}]" if form.startswith("[") else sign
    html = html_of(f"It was sold{ref} and the\n\n{form.format(sign)}", "bridge fell.")
    assert lines(html) == ["It was sold1 and the bridge fell.", "1. See the book."]


def test_a_star_in_italics_is_no_note():
    html = html_of("It was *sold* and the\n\n*See* the book.", "The bridge fell.")
    assert "footnote" not in html and "<em>sold</em>" in html


def test_a_note_cited_in_two_chapters_is_printed_once():
    html = html_of("The mill was sold.[^1]\n\n## Chapter 2\n\nThe bridge fell.[^1]\n\n[^1]: See the parish book.")
    ids = re.findall(r'id="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    assert html.count("See the parish book.") == 1


@pytest.mark.parametrize("unit", ["m²", "km²", "cm³"])
def test_a_squared_unit_is_no_note(unit):
    html = html_of(f"The yard had 40 {unit} of stone.[^2]\n\n[^2]: See the parish book.")
    assert f"40 {unit} of stone" in html


def test_a_note_in_a_table_is_linked():
    html = html_of("| Corn | 4[^1] |\n| Rye | 5 |\n\n[^1]: By weight.\n")
    assert "[^" not in html and 'href="#footnote_fn_1"' in html


# ── Titles that only look like page headers ───────────────────────────────


def test_chapters_close_together_keep_their_titles():
    html = html_of("## Chapter 1\n\nThe mill was sold.", "It burned.", "## Chapter 2\n\nThe bridge fell.", LONG,
                   "## Chapter 3\n\nThe road was closed.")
    assert headings(html) == ["Chapter 1", "Chapter 2", "Chapter 3"]


@pytest.mark.parametrize("title", ["Figure {}. The mill from the south", "## Table {}", "## January {}", "## Psalm {}"])
def test_numbered_lines_at_page_tops_are_not_headers(title):
    pages = [f"{title.format(n)}\n\n{LONG}" for n in (4, 5, 8, 9, 12)]
    text = strip(html_of(LONG, LONG, *pages))
    for n in (4, 5, 8, 9, 12):
        assert title.format(n).lstrip("# ") in text


def test_a_speaker_at_the_top_of_a_page_is_not_a_header():
    scene = "{}.\n\nWho is there?\n\n{}.\n\nIt is the miller.\n\n{}.\n\nCome in."
    html = html_of(*[scene.format(*names) for names in (
        ("MILLER", "SMITH", "MILLER"), ("SMITH", "MILLER", "SMITH"), ("MILLER", "SMITH", "MILLER"),
        ("SMITH", "MILLER", "SMITH"), ("MILLER", "SMITH", "MILLER"))])
    assert len(re.findall(r"miller\.?<|smith\.?<", html, re.I)) >= 15


def test_a_header_is_still_dropped_when_its_number_was_misread():
    pages = [f"*The Old Mill.* {n}\n\n{LONG}" for n in range(101, 112)]
    pages[5] = f"*The Old Mill.* 1066\n\n{LONG}"
    assert "The Old Mill" not in html_of(*pages)


def test_chapters_headed_by_a_number_alone():
    pages = ["## 1\n\nThe mill was sold.", "It burned.\n\n2", "It rained.\n\n3", "## 2\n\nIt froze.\n\n4", "It thawed.\n\n5"]
    html = html_of(*pages)
    assert headings(html) == ["1", "2"]


def test_a_marked_page_number_in_mid_sentence_is_dropped():
    pages = [f"{n}\n\n{LONG}" for n in range(11, 18)]
    pages[3] = "14\n\nThe mill was sold and the"
    pages[4] = "## 15\n\nbridge fell."
    html = html_of(*pages)
    assert "The mill was sold and the bridge fell." in lines(html) and headings(html) == []


def test_an_italic_sentence_at_a_page_top_is_not_a_header():
    html = html_of("The mill was sold and the", "*The miller said that he would never leave the valley again.*\n\nbridge fell.", LONG)
    assert "he would never leave the valley again" in html


def test_titles_that_differ_in_one_word_are_two_titles():
    pages = ["## Understanding bits\n\nThe mill was sold.", LONG, "## Understanding lists\n\nIt burned.", LONG, "## Understanding bins\n\nIt rained."]
    assert headings(html_of(LONG, *pages, LONG)) == ["Understanding bits", "Understanding lists", "Understanding bins"]


def test_a_title_before_a_text_that_starts_in_lower_case_stays():
    html = html_of(LONG, "## The Old Mill\n\nthe mill stood by the river for a hundred years.", f"The Old Mill\n\n{LONG}", LONG)
    assert headings(html) == ["The Old Mill"]


def test_an_introduction_after_a_list_without_a_stop_stays():
    html = html_of(LONG, "SSP Secretary of Public Mills", f"## Introduction\n\nit began with a mill. {LONG}", LONG, LONG)
    assert headings(html) == ["Introduction"]


def test_a_section_named_like_its_chapter_some_pages_on_stays():
    html = html_of(LONG, f"## The Old Mill\n\n{LONG}", LONG, LONG, LONG, f"## The Old Mill\n\n{LONG}", LONG)
    assert headings(html) == ["The Old Mill", "The Old Mill"]


def test_a_line_repeated_at_two_page_tops_is_text():
    line = "price = ask( 'What does the mill cost' )"
    html = html_of(LONG, f"{line}\n\n{LONG}", LONG, f"{line}\n\n{LONG}", LONG)
    assert strip(html).count("What does the mill cost") == 2


def test_a_numeral_at_a_page_foot_is_not_a_printers_mark():
    pages = [LONG] * 30
    for at, numeral in ((3, "II"), (9, "IV"), (14, "VI"), (27, "IX")):
        pages[at] = f"{LONG}\n\n{numeral}"
    text = lines(html_of(*pages))
    assert [x for x in text if x in ("II", "IV", "VI", "IX")] == ["II", "IV", "VI", "IX"]


def test_printers_marks_follow_the_sheets():
    pages = [LONG] * 70
    for at, letter in ((16, "B"), (32, "C"), (48, "D"), (64, "E")):
        pages[at] = f"{LONG}\n\n{letter}"
    assert not [x for x in lines(html_of(*pages)) if len(x) == 1]


def test_a_list_repeated_on_the_next_page_is_kept():
    steps = "Wake the miller in the morning = Open the sluice of the mill = Carry up the first of the corn = Start the wheel"
    html = html_of(f"{steps}\n\n{LONG}", f"{steps} = Sweep the floor of the mill once the corn is ground\n\n{LONG}")
    assert strip(html).count("Open the sluice") == 2


def test_section_numbers_set_apart_from_their_titles():
    html = html_of("## SECTION I.\n\n## Definitions\n\nThe mill was sold.", LONG, "## SECTION II.\n\n## Terms\n\nIt burned.")
    text = " ".join(headings(html))
    assert "Section I" in text and "Definitions" in text and "Section II" in text


# ── Contents ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("gap", ["\n", "\n\n"])
def test_contents_without_page_numbers(gap):
    html = html_of(gap.join(["## Contents", "The Old Mill", "The Long Road", "The Bridge"]),
                   "## The Old Mill\n\nThe mill was sold.", "The Old Mill\n\nIt burned.",
                   "## The Long Road\n\nThe road was closed.", "The Long Road\n\nIt rained.", f"## The Bridge\n\n{LONG}")
    assert headings(html) == ["Contents", "The Old Mill", "The Long Road", "The Bridge"]
    assert len(re.findall(r'class="contents-entry"><a href="#sec_', html)) == 3


def test_contents_with_a_numeral_above_each_title():
    html = html_of("## The Mill and Other Tales\n\n## by A. Neighbour\n\n## Contents\n\nI.\n\nThe Old Mill\n\nII.\n\nThe Long Road",
                   f"## I. THE OLD MILL\n\n{LONG}", f"## II. THE LONG ROAD\n\n{LONG}")
    assert re.findall(r'class="contents-entry"><a href="#sec_\d+">([^<]+)<', html) == ["I. The Old Mill", "II. The Long Road"]
    assert lines(html)[:3] == ["The Mill and Other Tales", "by A. Neighbour", "Contents"]


def test_unnumbered_chapters_under_numbered_parts():
    html = html_of("## Contents\n\nPART ONE\n\nThe Old Mill 2\n\nThe Long Road 4\n\nPART TWO\n\nThe Bridge 6",
                   "## The Old Mill\n\nThe mill was sold.", f"The Old Mill\n\n{LONG}", "## The Long Road\n\nIt was closed.",
                   f"The Long Road\n\n{LONG}", "## The Bridge\n\nIt fell.", f"The Bridge\n\n{LONG}")
    assert headings(html) == ["Contents", "The Old Mill", "The Long Road", "The Bridge"]


def test_text_on_the_contents_page_is_not_contents():
    html = html_of(f"## Contents\n\nThe Mill 1\nThe Road 2\n\n## The Mill\n\nIt was sold.[^1]\n\n{LONG}\n\n[^1]: A note.",
                   f"## The Road\n\n{LONG}")
    assert headings(html) == ["Contents", "The Mill", "The Road"]
    assert LONG in lines(html) and "1. A note." in lines(html)


def test_contents_over_several_pages_are_one_list():
    html = html_of("## TABLE OF CONTENTS.\n\nPREFACE, 4\n\n## CHAPTER I.\n\nTHE MILL.\n\nOf its Owners, 5",
                   "vi\n## *Table of Contents.*\n\n## CHAPTER II.\n\nTHE ROAD.\n\nOf its Tolls.\nOf its Bridges, 6",
                   "## *Table of Contents.*\n\n## CHAPTER III.\n\nTHE BRIDGE, 7", f"## PREFACE.\n\n{LONG}",
                   f"## CHAPTER I.\n\n## THE MILL.\n\n{LONG}", f"## CHAPTER II.\n\n## THE ROAD.\n\n{LONG}",
                   f"## CHAPTER III.\n\n## THE BRIDGE.\n\n{LONG}")
    assert headings(html) == ["Contents", "Preface", "Chapter I. The Mill", "Chapter II. The Road", "Chapter III. The Bridge"]
    assert len(re.findall(r'class="contents-entry"', html)) == 4


def test_a_year_that_ends_a_contents_line_is_part_of_the_title():
    html = html_of("## Contents\n\nThe Crash of 1929\nThe Long Road 4\nThe Bridge 5", LONG, LONG,
                   f"## The Long Road\n\n{LONG}", f"## The Bridge\n\n{LONG}")
    assert "The Crash of 1929" in lines(html)


def test_a_subtitle_of_years_is_not_a_shelf_mark():
    assert "1914 to 1918" in lines(html_of("## THE GREAT WAR\n\n1914 to 1918", f"## PREFACE\n\n{LONG}"))


# ── Short lines, lists and repeated sentences ─────────────────────────────


def test_index_lines_stay_lines():
    html = html_of("## INDEX\n\nMill, 4, 17\nMiller, 5\nmoney, 8\nRiver, 5\nRoad, 9", "Rye, 4\nSalt, 11\nstone, 3")
    assert lines(html) == ["Index", "Mill, 4, 17", "Miller, 5", "money, 8", "River, 5", "Road, 9", "Rye, 4", "Salt, 11",
                           "stone, 3"]


def test_verse_keeps_its_lines():
    html = html_of(f"{LONG}\n\nThe mill stood by the water,\nand the wheel went round;\nThe miller had a daughter\n"
                   f"whom nobody had found.\n\n{LONG}")
    assert re.search(r"by the water,\s*(<br/>|</p>)", html)


def test_the_same_source_in_two_notes_is_kept_twice():
    source = "Police officer of the town, interview by the author, in the mill by the river, March 2011."
    html = html_of(f"63. {source}\n\n64. Smith, Mills.", f"71. {source}\n\n72. Jones, Rivers, and a good deal more about it.")
    assert html.count(source) == 2


def test_a_caption_on_a_page_of_its_own_does_not_cut_a_sentence():
    html = html_of("The mill was sold and the", "Fig. 3. The mill.", "bridge fell.")
    assert lines(html) == ["The mill was sold and the bridge fell.", "Fig. 3. The mill."]


# ── Markup, size, accounting ──────────────────────────────────────────────


@pytest.mark.parametrize("text", ["**The *mill** was* sold.", "*The **mill* was** sold.", "***The mill* was** sold."])
def test_crossed_emphasis_gives_nested_tags(text):
    stack = []
    for closing, name in re.findall(r"<(/?)(em|strong)>", html_of(text)):
        if closing:
            assert stack and stack.pop() == name
        else:
            stack.append(name)
    assert not stack


def test_a_thousand_index_pages_take_seconds():
    pages = ["\n".join(f"Entry {n} {i}, {n + i}" for i in range(60)) for n in range(1000)]
    began = time.time()
    layout_book(book(*pages))
    assert time.time() - began < 20


def test_text_that_is_neither_printed_nor_listed_as_dropped_is_counted():
    layout = layout_book(book(f"12 *The Old Mill.*\n\n{LONG}", f"*The Old Mill.* 13\n\n{LONG}", f"14 *The Old Mill.*\n\n{LONG}"))
    assert layout.report["unaccounted_lines"] == 0


# ── Found on pages 140 to 320 of the first scan ───────────────────────────


@pytest.mark.parametrize("cut", ["The repair of the thirty-sixth wheel of the", "In the spring of that year the miller,",
                                 "The mill was let that year to Johann"])
def test_a_short_last_line_goes_on_in_the_next_page_though_that_starts_with_a_capital(cut):
    html = html_of(f"{LONG}\n\n{cut}", f"Council of the parish met twice. {LONG}")
    assert f"{cut} Council of the parish met twice." in strip(html)


@pytest.mark.parametrize("last", ["The Old Mill by the River", "JOHN SMITH"])
def test_a_short_display_line_at_a_page_end_stays_alone(last):
    html = html_of(f"{LONG}\n\n{last}", f"Council of the parish met twice. {LONG}")
    assert f"{last} Council" not in strip(html)


def test_the_rest_of_a_note_in_two_paragraphs_does_not_cut_the_sentence():
    html = html_of(
        f"{LONG}[^1]\n\n[^1]: Smith wrote of the decay of the",
        f"{LONG} It had made every English mill\n\nChurch through gifts bought in the town.\nCf. *Archiv*, xx. 140. He confirms it."
        f"\n[^1] Jones, *Mills*, p. 3.",
        f"tributary to the town; and that was that. {LONG}")
    text = strip(html)
    assert "every English mill tributary to the town" in text
    assert "the decay of the Church through gifts bought in the town. Cf. Archiv, xx. 140. He confirms it." in text


@pytest.mark.parametrize("read, meant", [
    ("the story was in- vented by the miller", "invented"), ("a miracle-mon- gering crowd", "miracle-mongering"),
    ("he sup-plements the account", "supplements"), ("multa in-veni spiritui", "inveni"),
    ("a two- and three-storied mill", "two- and three-storied"), ("a like-minded man", "like-minded"),
    ("the arch-miller of the town", "arch-miller"), ("the dungeon-air of the cellar", "dungeon-air"),
    ("helter-skelter they ran", "helter-skelter"), ("the ex-pectatives of the town", "expectatives"),
    ("the ex-miller and his co-heirs", "ex-miller"), ("the re-paganizing of the town", "re-paganizing"), ("see pages lxxxiii-xc there", "lxxxiii-xc"),
    ("the kretisch-mykenische Kunst", "kretisch-mykenische")])
def test_a_line_end_hyphen_inside_a_line(read, meant):
    assert meant in strip(html_of(f"{LONG} And {read}. Every man of a like mind was minded to say so."))


def test_without_the_spelling_list_only_hyphens_the_book_explains_are_taken_out(monkeypatch):
    import ocr_page_layout
    monkeypatch.setattr(ocr_page_layout, "_dictionary", frozenset)
    text = strip(html_of(f"{LONG} The contro-versy sup-plements the other controversy."))
    assert "The controversy sup-plements the other controversy." in text


def test_empty_note_numbers_after_the_notes_are_left_out():
    html = html_of(f"{LONG}[^1] He also sold it.[^2]\n\n[^1] Smith, *Mills*.\n[^2] Jones, *Rivers*.\n\n[^1]: \n[^2]:", LONG)
    notes = re.findall(r'<p id="footnote_fn_\d+"><a href="#noteref_fn_\d+">(\d+)</a>\. (.*?)</p>', html)
    assert [(n, strip(t)) for n, t in notes] == [("1", "Smith, Mills."), ("2", "Jones, Rivers.")]
    assert html.count('id="footnote_') == 2


def test_a_reference_to_an_empty_note_is_not_a_link_to_nothing():
    html = html_of(f"{LONG}[^1]\n\n[^1]:", LONG)
    assert "footnote_" not in html


def test_a_page_header_that_shortens_the_section_title_below_it_is_dropped():
    html = html_of(f"## The Law of the Mill\n\n{LONG}", f"## Custom of the River.\n\n## § II.—*Custom of the River and the Road compared.*\n\n{LONG}",
                   LONG)
    assert headings(html) == ["The Law of the Mill", "§ II.—Custom of the River and the Road compared"]


def test_a_chapter_title_above_its_first_section_stays():
    html = html_of("## Contents\n\nThe Mill 2\nThe Road 3", f"## The Mill\n\n## § 1. The Mill and its Wheel\n\n{LONG}",
                   f"## The Road\n\n## § 2. The Stones\n\n{LONG}")
    assert headings(html)[1:] == ["The Mill", "§ 1. The Mill and its Wheel", "The Road", "§ 2. The Stones"]


# ── One style of quotation mark; small type ───────────────────────────────


def curled(text):
    """The text as printed in a book that has curly marks on another page."""
    html = html_of(f"He read “The Mill” and the miller’s “Rules.” {LONG}", text)
    return lines(html)[-1]


@pytest.mark.parametrize("read, printed", [
    ('He said, "It is sold."', "He said, “It is sold.”"),
    ('The "*Curia*" met; ("so it was").', "The “Curia” met; (“so it was”)."),
    ('He wrote:—"It is sold," and left.', "He wrote:—“It is sold,” and left."),
    ("The miller's and the Popes' mills.", "The miller’s and the Popes’ mills."),
    ("\"He says, 'It is sold.'\" So it was.", "“He says, ‘It is sold.’” So it was."),
    ("'Tis sold, in '69, they said.", "’Tis sold, in ’69, they said."),
    ('A board of 5" and 6" was cut.', 'A board of 5" and 6" was cut.'),
    ('He said, " It is sold." So he left.', "He said, “It is sold.” So he left."),
    ('He observed—" It is sold," and left.', "He observed—“It is sold,” and left."),
])
def test_straight_marks_become_curly_where_the_book_has_both(read, printed):
    assert curled(read) == printed


def test_a_quotation_with_a_note_closes():
    html = html_of(f"He read “The Mill” and “Rules.” {LONG}", 'He said, "It is sold."[^1]\n\n[^1]: "So" Smith.')
    assert re.search(r"“It is sold\.”<sup>", html) and "“So” Smith." in strip(html)


def test_a_book_with_straight_marks_only_keeps_them():
    assert '"It is sold."' in strip(html_of(f'He said, "It is sold." {LONG}'))


def test_a_table_keeps_its_attributes():
    html = html_of(f"“The Mill” and “Rules” {LONG}", '<table><tr><td colspan="2">Mill</td></tr></table>')
    assert 'colspan="2"' in html


def test_no_space_after_the_dash_of_a_section_number():
    assert headings(html_of(f"## § II.— The Wheel\n\n{LONG}")) == ["§ II.—The Wheel"]


# ── A book with unnumbered plates, bare chapter numbers and notes set close together ──────────────────


def test_page_numbers_are_dropped_where_unnumbered_plates_shift_them_often():
    pages, number = [], 0
    for leaf in range(60):
        if leaf % 6 == 5:                               # a plate, counted by nobody
            pages.append("")
            continue
        number += 1
        pages.append(f"{number}\nThe Old Mills.\n\n{LONG}" if number % 2 == 0 else f"The Wheel.\n{number}\n\n{LONG}")
    assert not [line for line in lines(html_of(*pages)) if re.fullmatch(r"\d+|The Old Mills\.|The Wheel\.", line)]


def test_a_page_number_between_two_plates_fits_between_its_neighbours():
    pages, number = [], 0
    for leaf in range(60):
        if leaf in (20, 22, 24, 26, 28, 30, 32):        # every other leaf is a plate
            pages.append("")
            continue
        number += 1
        pages.append(f"{number}\nThe Old Mills.\n\n{LONG}")
    assert not [line for line in lines(html_of(*pages)) if re.fullmatch(r"\d+|The Old Mills\.", line)]


def test_a_page_header_and_number_above_the_chapter_that_gives_the_header():
    html = html_of("## Contents\n\nCHAPTER I.\nTHE WHEEL.\nOn wheels. 1-4\n\nCHAPTER II.\nTHE STONES.\nOn stones. 5-9",
                   *(f"{n}\nThe Old Mills.\n\n{LONG}" if n % 2 == 0 else f"The Wheel.\n{n}\n\n{LONG}" for n in range(1, 5)),
                   f"The Stones.\n5\n\nCHAPTER II.\n\nTHE STONES.\n\n{LONG}",
                   *(f"{n}\nThe Old Mills.\n\n{LONG}" if n % 2 == 0 else f"The Stones.\n{n}\n\n{LONG}" for n in range(6, 10)))
    assert "The Stones." not in lines(html) and "5" not in lines(html)
    assert "Chapter II. The Stones" in headings(html)


@pytest.mark.parametrize("title, merged", [
    ("THE WHEEL AND THE STONES.", "Chapter I. The Wheel and the Stones"),
    ("INTRODUCTORY.", "Chapter I. Introductory"),
])
def test_a_title_in_capitals_below_a_bare_chapter_number(title, merged):
    html = html_of(f"CHAPTER I.\n\n{title}\n\nOf wheels.—Of stones.—Of the river.\n\n{LONG}\n\n{LONG}", LONG)
    assert headings(html) == [merged]
    assert lines(html)[1] == "Of wheels.—Of stones.—Of the river."


def test_a_title_below_a_bare_chapter_number_that_the_contents_names():
    html = html_of("## Contents\n\nCHAPTER I. The Wheel 1\nCHAPTER II. The Stones 2",
                   f"CHAPTER I.\n\nThe Wheel.\n\n{LONG}", f"CHAPTER II.\n\nThe Stones.\n\n{LONG}")
    assert headings(html)[1:] == ["Chapter I. The Wheel", "Chapter II. The Stones"]


@pytest.mark.parametrize("first", ["The miller was old.", LONG, "IN THE YEAR 1840,"])
def test_the_text_below_a_bare_chapter_number_is_no_title(first):
    html = html_of(f"CHAPTER I.\n\n{first}\n\n{LONG}", LONG)
    assert headings(html) == ["Chapter I"]


def test_contents_descriptions_run_on_over_lines_and_pages():
    html = html_of(
        "## Contents\n\nCHAPTER I.\nTHE WHEEL.\n"
        "Of wheels great and small, and of the men who made them for the Millers of the\n"
        "Valley.—The oldest wheel of all.—Why it stopped, and how it was set going by the\n"
        "Miller's Daughter . . . . . . 1–28\n\nCHAPTER II.\nTHE STONES.\n"
        "Of the stones; from where they",
        "came to the valley.—Their price. . . . . 29-47\n\nCHAPTER III.\nTHE RIVER.\nOf the river. . . . 48-61",
        f"CHAPTER I.\n\nTHE WHEEL.\n\n{LONG}", f"CHAPTER II.\n\nTHE STONES.\n\n{LONG}", f"CHAPTER III.\n\nTHE RIVER.\n\n{LONG}")
    got = [strip(m) for m in re.findall(r'<p class="contents-entry[^>]*>(.*?)</p>', html)]
    assert got == [
        "Chapter I. The Wheel",
        "Of wheels great and small, and of the men who made them for the Millers of the Valley.—The oldest wheel of "
        "all.—Why it stopped, and how it was set going by the Miller's Daughter",
        "Chapter II. The Stones", "Of the stones; from where they came to the valley.—Their price",
        "Chapter III. The River", "Of the river"]


def test_contents_descriptions_are_judged_by_the_lines_of_their_own_page():
    html = html_of(
        "## Contents\n\nCHAPTER I.\nTHE WHEEL.\n" + "Of wheels great and small, and of the men who made them.—" * 5 + "Why. 1-28",
        "vi\nTable of Contents.\n\nCHAPTER II.\nTHE STONES.\nOf the stones, and of the carts that brought them over the bridge in the year of the\n"
        "Flood.—Their price.—Who paid it. . . . . 29-47\n\nCHAPTER III.\nTHE RIVER.\nOf the river. . . . . 48-61",
        f"CHAPTER I.\n\nTHE WHEEL.\n\n{LONG}", f"CHAPTER II.\n\nTHE STONES.\n\n{LONG}", f"CHAPTER III.\n\nTHE RIVER.\n\n{LONG}")
    assert ("Of the stones, and of the carts that brought them over the bridge in the year of the Flood.—Their price.—"
            "Who paid it") in lines(html)


@pytest.mark.parametrize("second", ["² Jones, p. 9.", "^2 Jones, p. 9.", "[^2]: Jones, p. 9."])
def test_two_notes_on_one_line(second):
    html = html_of(f"The mill¹ was sold.² {LONG}\n\n¹ Smith, p. 4. {second}\n³ Brown, p. 1.", LONG)
    assert "1. Smith, p. 4." in lines(html) and "2. Jones, p. 9." in lines(html)
    assert html.count('href="#footnote_fn_') == 2


def test_a_number_within_a_note_that_is_not_the_next_one_stays():
    html = html_of(f"The mill¹ was sold. {LONG}\n\n¹ Smith, p. 4, ed. ³ Jones, p. 9.", LONG)
    assert html.count('id="footnote_fn_') == 1


def test_note_marks_read_as_apostrophes_are_links():
    html = html_of(f"The mill was sold.' The millers' wheel stood still.' {LONG}\n\n¹ Smith, p. 4.\n² Jones, p. 9.", LONG)
    assert html.count('href="#footnote_fn_') == 2
    assert "The mill was sold.1 The millers' wheel stood still.2" in strip(html)


def test_note_marks_read_as_apostrophes_between_marks_that_were_read():
    html = html_of(f"The mill¹ was sold.' It stood³ still. {LONG}\n\n¹ Smith, p. 4.\n² Jones, p. 9.\n³ Brown.", LONG)
    assert html.count('href="#footnote_fn_') == 3


@pytest.mark.parametrize("text", [
    "He said, 'The mill is sold.' It was not.",         # a closing quotation mark
    "The mill was sold.' It stood still.' It rained.'",  # three marks, two notes
])
def test_apostrophes_that_need_not_be_note_marks_stay(text):
    html = html_of(f"{text} {LONG}\n\n¹ Smith, p. 4.\n² Jones, p. 9.", LONG)
    assert 'href="#footnote_fn_' not in html and text in strip(html)


def test_a_note_without_a_mark_leads_to_its_page():
    html = html_of(LONG, f"{LONG}\n\n¹ Smith, p. 4.", LONG)
    assert '<a href="#page_2">1</a>. Smith, p. 4.' in html and 'id="page_2"' in html


def test_notes_whose_number_was_read_as_a_caret():
    html = html_of(f"The mill¹ was sold.² It stood³ still. {LONG}\n\n^ Smith, p. 4. ^ Jones, p. 9.\n^ Brown, p. 1.", LONG)
    assert html.count('href="#footnote_fn_') == 3
    assert lines(html)[-3:] == ["1. Smith, p. 4.", "2. Jones, p. 9.", "3. Brown, p. 1."]


NOTED = [f"The mill¹ was sold. {LONG}\n\n¹ Smith, p. {n}." for n in range(12)]       # a book with notes at the foot


@pytest.mark.parametrize("foot, found", [
    ("1 Smith, p. 4.\n2 Jones, p. 9.", ["1. Smith, p. 4.", "2. Jones, p. 9."]),
    ("1 Smith, p. 4.", ["1. Smith, p. 4."]),
    ("1 Smith, p. 4.\n2 c. 9.", ["1. Smith, p. 4.", "2. c. 9."]),
    ("¹ Smith, p. 4.\n2 Jones, p. 9.", ["1. Smith, p. 4.", "2. Jones, p. 9."]),
])
def test_notes_with_a_plain_number_in_a_book_with_notes(foot, found):
    html = html_of(*NOTED, f"The mill¹ was sold. {LONG} It was\n{foot}", "old. The new owner took the wheel down.")
    assert "It was old." in strip(html)
    notes = [strip(m) for m in re.findall(r'<p id="footnote_fn_\d+">(.*?)</p>', html)][12:]
    assert [re.sub(r"^\d+", "", n) for n in notes] == [re.sub(r"^\d+", "", n) for n in found]


@pytest.mark.parametrize("pages", [
    [f"{LONG}\n\n^py"],                                                               # a line of code
    [f"{LONG}\n\n1 Smith, p. 4."],                                                    # no book with notes
    NOTED + [f"{LONG}\n\n1 Cor. xv. 22."],                                            # a book of the Bible
    NOTED + [f"{LONG}\n\n1 wheel was sold, and\n\n{LONG}\n\n{LONG}\n\n{LONG}"],       # text goes on below
])
def test_a_line_with_a_number_that_is_no_note(pages):
    html = html_of(*pages)
    assert html.count('id="footnote_fn_') == (12 if len(pages) > 1 else 0)


def test_a_speck_above_the_page_header():
    html = html_of(*(f"{'.' if n == 5 else ''}\nThe Old Mills.\n{n}\n\n{LONG}" for n in range(1, 9)))
    assert "The Old Mills." not in lines(html) and "." not in lines(html)


def test_a_page_number_with_a_letter_in_it():
    html = html_of(*(f"{'r38' if n == 138 else n}\nThe Old Mills.\n\n{LONG}" for n in range(132, 144)))
    assert not [line for line in lines(html) if "Old Mills" in line]


def test_the_column_title_pages_is_no_part_of_an_entry():
    html = html_of("## Contents\n\n## CHAPTER I.\n### THE WHEEL.\nOf wheels.—Of the men who made them. PAGES 1-2\n\n"
                   "## CHAPTER II.\n### THE STONES.\nOf the stones.—Their price. 3-4", f"1\n\n{LONG}", f"2\n\n{LONG}")
    assert lines(html)[1:5] == ["Chapter I. The Wheel", "Of wheels.—Of the men who made them",
                                "Chapter II. The Stones", "Of the stones.—Their price"]


def test_a_description_in_the_contents_does_not_make_a_heading():
    html = html_of(
        "## Contents\n\nCHAPTER I.\nTHE WHEEL.\nOf wheels.—Of the men who made them. . . . 1-2\n\n"
        "CHAPTER II.\nTHE STONES.\nOf the stones.—Their price. . . . 3-4",
        f"1\n\nCHAPTER I.\n\nTHE WHEEL.\n\nOf wheels.—Of the men who made them.\n\n{LONG}", f"2\n\n{LONG}",
        f"3\n\nCHAPTER II.\n\nTHE STONES.\n\nOf the stones.—Their price.\n\n{LONG}", f"4\n\n{LONG}")
    assert headings(html) == ["Contents", "Chapter I. The Wheel", "Chapter II. The Stones"]


@pytest.mark.parametrize("pages", [
    [f"{LONG} It stood by the\n\nFIG. 7.—The Mill.\n\nRiver Ouse at York and was sold."],
    [f"{LONG} It stood by the", "FIG. 7.—The Mill.\n\nRiver Ouse at York and was sold."],
    [f"{LONG} It stood by the\n\nFIG. 7.—The Mill.\n\nFIG. 8.—The Wheel.", "River Ouse at York and was sold."],
])
def test_captions_inside_a_sentence_follow_its_paragraph(pages):
    got = lines(html_of(*pages, LONG))
    assert got[0] == f"{LONG} It stood by the River Ouse at York and was sold."
    assert got[1] == "FIG. 7.—The Mill."


def test_the_text_below_captions_goes_on_where_it_stopped_above_them():
    got = lines(html_of("The mill had two\n\nFIG. 7.—The Mill.\n\nFIG. 8.—The Wheel.", "rows of windows.", LONG))
    assert got[:3] == ["The mill had two rows of windows.", "FIG. 7.—The Mill.", "FIG. 8.—The Wheel."]


@pytest.mark.parametrize("title, below", [
    ("The Mill after 1840 (simplified)", "Figure 3. The Mill.\n\nNote: The wheel is not shown."),  # a title, not a sentence
    (f"{LONG} It stood by the", "Figure 3.1.\n\nMills, Wheels and Stones, 1840–50"),             # a title below it
    (f"{LONG} It stood by the", "Figure 3.1 shows that the wheel was sold.\n\nThe mill was sold."),  # no caption
])
def test_text_around_a_figure_that_is_no_interrupted_sentence(title, below):
    assert lines(html_of(f"{title}\n\n{below}", LONG))[:3] == [title, *below.split("\n\n")]


def test_a_caption_after_a_finished_paragraph_stays_where_it_is():
    got = lines(html_of("The mill stood by the river.\n\nFIG. 7.—The Mill.\n\nIt was sold.", LONG))
    assert got[:3] == ["The mill stood by the river.", "FIG. 7.—The Mill.", "It was sold."]


# ── Pictures ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("picture", ["<!-- Image (268, 413, 461, 471) -->", "[Image of a mill with a wheel]",
                                     "[Illustration: a mill]", "[Map Image]"])
def test_a_picture_note_of_the_model_is_not_printed(picture):
    layout = layout_book(book(f"The mill stood by the river.\n\n{picture}\n\nIt was sold.", LONG))
    assert lines(render_book_body(layout)) == ["The mill stood by the river.", "It was sold.", LONG]
    assert layout.report["picture_pages"] == [1] and layout.report["unaccounted_lines"] == 0


@pytest.mark.parametrize("cut, rest, whole", [
    ("It stood by the", "river in York.", "It stood by the river in York."),
    ("It was a corn-", "mill in York.", "It was a corn-mill in York."),
])
def test_a_picture_does_not_cut_a_sentence(cut, rest, whole):
    html = html_of(f"{cut}\n\n<!-- Image (1, 2, 3, 4) -->\n\n{rest}", f"A corn-mill is a mill. {LONG}")
    assert lines(html)[0] == whole


def test_a_picture_mark_above_the_page_header_does_not_hide_it():
    pages = [f"{n}\n*The Old Mills.*\n\n{LONG}" for n in range(1, 9)]
    pages[4] = f"<!-- Image (1, 2, 3, 4) -->\n{pages[4]}"
    assert not [line for line in lines(html_of(*pages)) if "Old Mills" in line]


def test_a_caption_marked_as_a_title_is_no_heading():
    html = html_of(f"## CHAPTER I.\n\n{LONG}\n\n### FIG. 7.—The Mill.\n\n{LONG}", LONG)
    assert headings(html) == ["Chapter I"]
    assert '<p class="caption">FIG. 7.—The Mill.</p>' in html


def test_captions_are_counted_as_pictures_that_are_missing_but_tables_are_not():
    layout = layout_book(book(f"{LONG}\n\nFIG. 7.—The Mill.", LONG, f"{LONG}\n\nTable 3. Prices of corn."))
    assert layout.report["picture_pages"] == [1]


def test_a_paragraph_that_talks_about_a_figure_is_no_caption():
    """EB-414: the text may begin a paragraph with a figure it discusses; a caption is a short label."""
    layout = layout_book(book(LONG, f"Fig. 32 is from a Greek miniature of the tenth century. {LONG}"))
    assert layout.report["picture_pages"] == []


def test_a_label_and_an_inscription_beside_a_picture_do_not_cut_the_sentence():
    html = html_of(f"{LONG} It was built by the\n\nThe Mill.\n\nFIG. 7.—The Mill.\n\n“Built in the year of the flood.”\n\n"
                   "river in York.", LONG)
    assert lines(html)[:4] == [f"{LONG} It was built by the river in York.", "The Mill.", "FIG. 7.—The Mill.",
                               "“Built in the year of the flood.”"]


def test_a_note_goes_on_below_its_pictures_when_the_text_goes_on_over_the_page():
    html = html_of(f"{LONG} This wheel¹ was made by the\n\n¹ Smith, p. 9.\n\nHere are two wheels :\n\n"
                   "FIG. 6.—The wheel and its stones.\n\nand the wheel of York. It is the older one, p. 12.",
                   f"miller of York, when he was young. {LONG}")
    assert lines(html)[0] == f"{LONG} This wheel1 was made by the miller of York, when he was young. {LONG}"
    assert "and the wheel of York" in html.split('class="footnotes"')[1]


# ── The list of illustrations ─────────────────────────────────────────────


def _book_with_a_list_of_illustrations():
    return ("## TABLE OF CONTENTS.\n\n## CHAPTER I.\n### THE WHEEL.\nOf wheels.—Of their makers. 1-3\n\n"
            "## CHAPTER II.\n### THE STONES.\nOf the stones.—Their price. 4-6",
            "## LIST OF ILLUSTRATIONS.\n\n1. The old Mill. . . . . *Smith*. 1\n2. Wheel and Axle. . . . . *Jones*. 2",
            "## List of Illustrations.\n\n3. The Stone of York. . . . . *Smith*. 5\n4. The Miller. . . . . *Jones*. 6",
            f"1\n\n## CHAPTER I.\n\n## THE WHEEL.\n\n{LONG}", f"2\n\n{LONG}\n\nFIG. 2.—Wheel and Axle.\n\n{LONG}",
            f"3\n\n{LONG}", f"4\n\n## CHAPTER II.\n\n## THE STONES.\n\n{LONG}", f"5\n\n{LONG}", f"6\n\n{LONG}")


def test_the_list_of_illustrations_has_one_heading_and_links():
    layout = layout_book(book(*_book_with_a_list_of_illustrations()))
    html = render_book_body(layout)
    assert headings(html) == ["Contents", "List of Illustrations", "Chapter I. The Wheel", "Chapter II. The Stones"]
    assert layout.report["contents_entries"] == layout.report["contents_matched"] == 2
    assert '<p class="contents-entry"><a href="#page_5">2. Wheel and Axle Jones</a></p>' in html


# ── Page numbers and marks ────────────────────────────────────────────────


def test_two_numbered_pages_near_each_other_are_enough_to_know_the_count():
    pages = [LONG] * 30
    pages[10], pages[14] = f"56\n*The Old Mills.*\n\n{LONG}", f"60\n*The Old Mills.*\n\n{LONG}"
    assert not {"56", "60"} & set(lines(html_of(*pages)))


def test_the_roman_numbers_of_a_short_preface():
    html = html_of("## PREFACE.\n\nThe mill stood by the river and", "XVI\n*Preface.*\n\nnobody could say",
                   "*Preface.*\nxvii\n\nwho had built it, or when, for the", "xviii\n## *Preface.*\n\nbooks were burned.",
                   f"## CHAPTER I.\n\n{LONG}", LONG)
    assert lines(html)[:2] == ["Preface", "The mill stood by the river and nobody could say who had built it, or when, "
                                          "for the books were burned."]


def test_the_number_of_a_printed_sheet_is_no_text():
    pages = [f"*The Old Mills.* {n}\n\n{LONG}" for n in range(1, 41)]
    pages[16] = f"17\n*The Old Mills.*\n\n{LONG} It was a\n3"      # sheets of eight pages
    pages[17] = f"*The Old Mills.* 18\n\nlarge mill. {LONG}"
    pages[19] = f"*The Old Mills.* 20\n\n{LONG}\n\n3"               # no sheet begins here
    got = lines(html_of(*pages))
    assert f"{LONG} It was a large mill. {LONG}" in got and "3" in got


@pytest.mark.parametrize("text", ["It was sold.” ^1", "It was sold.” [^1]", "It was sold.”^1"])
def test_a_note_mark_after_a_space(text):
    html = html_of(f"“{LONG} {text}\n\n^1 Smith, *Mills of York*, p. 9.", LONG)
    assert html.count('href="#footnote_fn_') == 1
    assert "sold.”<sup>" in html


# ── Title pages ───────────────────────────────────────────────────────────


def test_the_book_title_above_the_first_chapter_is_not_given_again():
    pages = ["## THE OLD MILLS\n\nBY\n\nJOHN SMITH\n\n1876", f"## PREFACE.\n\n{LONG}",
             f"## THE OLD MILLS.\n\n---\n\n## CHAPTER I.\n\n## THE WHEEL.\n\n{LONG}"]
    pages += [f"{n}\n*The Old Mills.*\n\n{LONG}" for n in range(2, 9)]
    assert headings(html_of(*pages)) == ["Preface", "Chapter I. The Wheel"]


def test_a_part_title_above_its_first_chapter_stays():
    pages = ["## MILLS OF YORK\n\nBY\n\nJOHN SMITH\n\n1876", f"## PREFACE.\n\n{LONG}",
             f"## THE OLD MILLS.\n\n## CHAPTER I.\n\n## THE WHEEL.\n\n{LONG}"]
    pages += [f"{n}\n*The Old Mills.*\n\n{LONG}" for n in range(2, 9)]
    assert "The Old Mills" in headings(html_of(*pages))


def test_a_dedication_in_capitals_is_set_in_lines():
    html = html_of("## THE OLD MILLS\n\nBY\n\nJOHN SMITH\n\n1876",
                   "TO THE\n\nHONOUR OF THE MILLERS OF YORK:\n\nIN MEMORY OF\n\nLUCIUS H. STONE,\n\nLATE OF YORK;\n\n"
                   "AND IN GRATITUDE TO\n\nOTHER BELOVED MEMBERS OF HIS FAMILY,\n\nWHO HAVE AIDED THE LABOUR OF MANY YEARS\n\n"
                   "AND OF MANY LONG NIGHTS AT THE OLD MILL,\n\nTHIS WORK IS DEDICATED,\n\nBY THE AUTHOR.",
                   f"## CHAPTER I.\n\n{LONG}", LONG)
    assert html.count('class="display"') == 15


# ── Emphasis the model made up ────────────────────────────────────────────


def test_bold_in_a_few_sentences_of_a_long_book_is_a_misreading():
    html = html_of("He was a **poor** miller.¹\n\n¹ **Smith**, p. 9.", *[f"{LONG}\n\n{LONG}"] * 60)
    assert "<strong>" not in html and "He was a poor miller." in html


@pytest.mark.parametrize("pages", [
    ["He was a **poor** miller."] + [LONG] * 5,                     # too short a book to tell
    [f"The **wheel** turns. {LONG}"] * 10 + [LONG] * 110,           # a book that sets its terms in bold
])
def test_bold_that_may_be_printed_stays(pages):
    assert "<strong>" in html_of(*pages)


# ── More of a book with pictures ──────────────────────────────────────────


def test_a_caption_in_two_lines_is_one():
    html = html_of(f"{LONG}\n\nFig. 30.—The old form\nof the Mill.\n“Built in 1640.”", LONG)
    assert '<p class="caption">Fig. 30.—The old form of the Mill.</p>' in html
    assert "“Built in 1640.”" in lines(html)


def test_a_caption_after_the_number_of_its_picture():
    html = html_of(f"{LONG}\n\nFIG. 26.\n\n3. FIG. 27.—The Wheel and its Stones.\n\n{LONG}", LONG)
    assert '<p class="caption">3. FIG. 27.—The Wheel and its Stones.</p>' in html


def test_text_set_beside_a_picture_is_one_paragraph():
    html = html_of(f"{LONG} The wheel and the two stones extended as\n\nfar as the old bridge.\n\nIt was sold.", LONG)
    assert lines(html)[:2] == [f"{LONG} The wheel and the two stones extended as far as the old bridge.", "It was sold."]


def test_short_lines_on_one_page_are_not_run_together():
    got = lines(html_of(f"The wheel,\n\nthe stones,\n\nthe bridge.\n\n{LONG}", LONG))
    assert got[:3] == ["The wheel,", "the stones,", "the bridge."]


def test_a_sentence_goes_on_below_labels_and_a_caption_and_over_the_page():
    below = f"OF THE MILL and of the bridge. {LONG} {LONG} It was the"
    html = html_of(f"{LONG} In all of them there is the BURNING\n\nI\n\nII\n\nIV\n\nFIG. 38.—The Fire.\n\n{below}",
                   "last of its kind.", LONG)
    assert lines(html)[0] == f"{LONG} In all of them there is the BURNING {below} last of its kind."


def test_the_title_page_keeps_the_title_that_the_page_headers_repeat():
    pages = ["## THE OLD MILLS\n\nOR THE\n\n## Wheels and Stones of York\n\nBY\n\nJOHN SMITH\n\n1876",
             "KF 14940\n\nC\n\nCOPYRIGHTED BY JOHN SMITH, 1875.", "TO THE\n\nMILLERS OF YORK\n\nBY THE AUTHOR.",
             f"## TABLE OF CONTENTS.\n\nCHAPTER I.\nTHE WHEEL. . . . 1\n\nCHAPTER II.\nTHE STONES. . . . 5"]
    pages += [f"{n}\n*The Old Mills.*\n\n{'## CHAPTER ' + {1: 'I.', 5: 'II.'}[n] if n in (1, 5) else ''}\n\n{LONG}"
              for n in range(1, 25)]
    html = html_of(*pages)
    assert lines(html)[:10] == ["THE OLD MILLS", "OR THE", "Wheels and Stones of York", "BY", "JOHN SMITH", "1876",
                                "C", "COPYRIGHTED BY JOHN SMITH, 1875.", "TO THE", "MILLERS OF YORK"]
    assert html.count('class="display"') == 11
    assert "The Old Mills." not in lines(html)


def test_descriptions_in_a_contents_without_sections_are_not_set_in_twice():
    html = html_of(*_book_with_a_list_of_illustrations())
    assert 'contents-section">Of wheels' in html and "contents-sub" not in html


@pytest.mark.parametrize("code", ["print( ‘Hello World!’ )", "a = 8 b = 2", "python.org/downloads", "enctype=”multipart/form-data”"])
def test_program_code_below_a_sentence_without_a_stop_stays_alone(code):
    text = f"{LONG} Next, precisely type the following statement into the empty text editor window"
    assert lines(html_of(f"{text}\n\n{code}\n\nIt was sold.", LONG))[:2] == [text, code]


def _topic_book(line, after=f"It turned all day. {LONG}", before=LONG):
    return html_of("## Contents\n\n## CHAPTER I.\n### THE MILL.\nOf mills.—The great Wheel.—The Stones and their Price.\n—The Acts of the parish. 1-2\n\n"
                   "## CHAPTER II.\n### THE BRIDGE.\nOf bridges. 3", f"1\n\n## CHAPTER I.\n\n## THE MILL.\n\n{LONG}",
                   f"2\n\n{before}\n\n{line}\n\n{after}", f"3\n\n## CHAPTER II.\n\n## THE BRIDGE.\n\n{LONG}")


@pytest.mark.parametrize("line", ["*The great Wheel.*", "The great Wheel.", "*The Stones.*"])
def test_a_line_that_the_contents_names_as_a_topic_is_a_sub_heading(line):
    assert f'">{line.strip("*.")}</h3>' in _topic_book(line)


@pytest.mark.parametrize("line, after, before", [
    ("*Acts, xvii. 23.*", "It was sold. " + LONG, LONG),                # a source, not a topic
    ("*John Smith.*", "It was sold. " + LONG, LONG),                    # the contents does not name it
    ("*The great Wheel.*", "turned all day.", LONG),                     # inside a sentence
    ("The great Wheel.", "It turned all day. " + LONG, f"{LONG} He saw"),
    ("Mills.", "It was sold. " + LONG, LONG),                            # too little to tell
])
def test_other_short_lines_are_no_sub_headings(line, after, before):
    assert "<h3" not in _topic_book(line, after, before)


def test_a_title_has_no_space_before_its_colon():
    assert headings(html_of(f"## CHAPTER IV.\n\n## THE MILL : ITS WHEEL.\n\n{LONG}", LONG)) == ["Chapter IV. The Mill: Its Wheel"]


def test_a_header_made_of_a_chapter_title_that_was_read_as_bold_text():
    contents = ("## Contents\n\n## CHAPTER I.\n### THE MILL.\nOf mills. 1\n\n## CHAPTER II.\n### THE BRIDGE: ITS STONES.\nOf bridges. 5")
    title = "## CHAPTER II.\n\n**THE BRIDGE: ITS STONES.**\n\n*Of bridges and their makers.*"
    html = html_of(contents, f"1\n\n## CHAPTER I.\n\n## THE MILL.\n\n{LONG}", LONG, LONG, LONG, f"{title}\n\n{LONG}", LONG,
                   "FIG. 2.—The Bridge.", *[f"*The Bridge: its Stones.*\n\n{LONG}", LONG] * 5)
    assert "The Bridge: its Stones." not in lines(html)
    assert headings(html)[1:] == ["Chapter I. The Mill", "Chapter II. The Bridge: Its Stones"]


def test_a_sentence_goes_on_for_two_lines_below_a_caption_and_then_over_the_page():
    html = html_of(f"{LONG} This is the tenth letter of the\n\nFIG. 45.—The Letter.\n\nHebrew alphabet, and stood for the old and",
                   "venerated name of the mill.", LONG)
    assert lines(html)[0] == (f"{LONG} This is the tenth letter of the Hebrew alphabet, and stood for the old and venerated "
                              "name of the mill.")


def test_an_inscription_above_its_caption_does_not_cut_the_sentence():
    html = html_of(f"{LONG} The inscription tells the story of the newly\n\nFL. IOVINA. QVAE. VIXIT.\nANNIS. TRIBVS. D. XXXII. DEPOS\n"
                   "NEOFITA. IN PACE. XI. KAL. OCTOB\n\nFIG. 48.—The Stone.", "built mill. It was sold.", LONG)
    assert lines(html)[0] == f"{LONG} The inscription tells the story of the newly built mill. It was sold."


@pytest.mark.parametrize("line, found", [("*Of the Wheel and the great Stones.*", True), ("*The Wheel of Fortune.*", False),
                                         ("Of the Wheel and the great Stones.", False)])
def test_an_italic_line_that_mostly_agrees_with_a_topic_is_a_sub_heading(line, found):
    contents = ("## Contents\n\n## CHAPTER I.\n### THE MILL.\nOf mills.—The Wheel and the Stones.—The Price. 1-2\n\n"
                "## CHAPTER II.\n### THE BRIDGE.\nOf bridges. 3")
    html = html_of(contents, f"1\n\n## CHAPTER I.\n\n## THE MILL.\n\n{LONG}", f"2\n\n{LONG}\n\n{line}\n\nIt turned. {LONG}",
                   f"3\n\n## CHAPTER II.\n\n## THE BRIDGE.\n\n{LONG}")
    assert ("<h3" in html) == found


PLATE_CONTENTS = "## Contents\n\n" + "\n".join(f"{word} {i * 4 + 1}" for i, word in enumerate(
    ["The Mill", "The Bridge", "The Weir", "The Ford", "The Lock"]))


def test_a_title_alone_on_a_page_of_plates_is_not_a_heading_and_does_not_cut_the_sentence():
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{LONG}", f"{LONG} The wheel was found during the",
                   "FIG. 4.—The great Whee", "ANNO DOMINI MDCC\n\n## 8 The Wheel. Its Paddles shown",
                   f"Great Flood of the year. {LONG}", f"5\n\n## The Bridge\n\n{LONG}")
    assert headings(html) == ["Contents", "The Mill", "The Bridge"]
    assert any("found during the Great Flood of the year." in line for line in lines(html))
    assert html.count('class="caption"') == 3


def test_a_short_last_page_with_a_title_of_its_own_keeps_it():
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{LONG}", "## What became of it\n\nThe mill was sold to the miller.",
                   f"5\n\n## The Bridge\n\n{LONG}")
    assert headings(html) == ["Contents", "The Mill", "What became of it", "The Bridge"]


def test_a_title_page_inside_the_book_that_the_contents_words_differently_is_not_a_plate():
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{LONG}", "## THE FUNDAMENTALS\n\n## Why small Wheels turn",
                   f"5\n\n## The Bridge\n\n{LONG}")
    assert len(headings(html)) == 5


def test_a_part_title_after_a_last_line_without_a_stop_is_not_a_plate():
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{LONG}\n\nYou can read the whole of the old account of it at the house of the miller: mill.com/old",
                   "## THE 2ND LAW: Build it twice", f"5\n\n## The Bridge\n\n{LONG}")
    assert len(headings(html)) == 4


def test_one_paragraph_is_interrupted_by_two_pictures():
    html = html_of(f"{LONG} It was the pride of the valley and of the\n\nFIG. 73.—The Wheel.\n\n"
                   f"Miller who had it built. {LONG} To what other\n\nFIG. 74.—The Weir.", "old mill can it be compared?", LONG)
    assert lines(html)[0] == (f"{LONG} It was the pride of the valley and of the Miller who had it built. {LONG} To what other "
                              "old mill can it be compared?")
    assert html.count('class="caption"') == 2


@pytest.mark.parametrize("last, found", [("and in the repre-", True), ("and in the end.", False)])
def test_the_first_note_lost_its_number_and_stands_below_a_sentence_that_the_page_cuts(last, found):
    layout = layout_book(book(f"The mill¹ was sold² to the miller. {LONG} It was seen in the town {last}\n\n"
                              "Smith's *Mills*, pt. I. pl. 6.\n² *Old Mills*, p. 311.", f"sentation of the year. {LONG}", LONG))
    assert [note.label for note in layout.notes.values()] == (["1", "2"] if found else ["2"])
    assert all(note.references for note in layout.notes.values())
    if found:
        assert "seen in the town and in the representation of the year." in strip(render_book_body(layout))


def test_a_picture_below_the_notes_is_not_part_of_the_last_note():
    layout = layout_book(book(f"The mill¹ was sold. {LONG}\n\n¹ *Round Towers*, pp. 296-8.\n\n<!-- Image (871, 573, 1371, 941) -->\n"
                              "FIG. 66.—The Wheel.", LONG))
    assert [note.text for note in layout.notes.values()] == ["*Round Towers*, pp. 296-8."]
    assert '<p class="caption">FIG. 66.—The Wheel.</p>' in render_book_body(layout)


@pytest.mark.parametrize("read, printed", [
    ("P ARHELIA is the term for it.", "PARHELIA is the term for it."), ("A MILL is the place for it.", "A MILL is the place for it."),
    ("I HAVE seen the mill.", "I HAVE seen the mill.")])
def test_a_large_first_letter_of_a_word_that_the_book_has_only_there(read, printed):
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{read} {LONG}", f"5\n\n## The Bridge\n\n{LONG}")
    assert any(line.startswith(printed) for line in lines(html))


def test_a_line_end_hyphen_inside_a_compound_is_taken_out():
    html = html_of(f"The belief in the pre-exist-ence of the mill. The jack-in-the-box of the mother-in-law. {LONG}")
    assert lines(html)[0].startswith("The belief in the pre-existence of the mill. The jack-in-the-box of the mother-in-law.")


@pytest.mark.parametrize("caption", ["FIG. 8.—The Standard.", "\n> FIG. 8.—The Standard.", "\n> FIG. 8.—The Standard.\n\n> FIG. 9.—The Wheel."])
def test_a_picture_below_the_notes_does_not_cut_the_sentence(caption):
    html = html_of(f"The mill¹ was sold. {LONG} It shows the attributes of the old\n¹ *Round Towers*, pp. 296-8.\n{caption}",
                   f"mill and of the bridge. {LONG}", LONG)
    assert lines(html)[0].endswith(f"It shows the attributes of the old mill and of the bridge. {LONG}")
    assert "caption" in html and "&gt;" not in html


def test_a_large_first_letter_below_the_summary_of_a_chapter():
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n*The Wheel.—The Weir.—The Price of the Mill.*\n\nP ARHELIA is the term. {LONG}",
                   f"5\n\n## The Bridge\n\n{LONG}")
    assert any(line.startswith("PARHELIA is") for line in lines(html))


def test_captions_and_inscriptions_are_not_reported_as_broken_off():
    layout = layout_book(book(f"{LONG}\n\nREFRIGERI IANVARIVS ACATO PVS FELIX AN M LXVII A C F\n\nFIG. 18.—The Wheel and the Weir of the old",
                              LONG, LONG))
    assert layout.report["broken_off_pages"] == []


@pytest.mark.parametrize("read, printed", [("EARLY Roman mills were", "Early Roman mills were"), ("I N Rome they were", "In Rome they were"),
                                           ("NATO Council mills were", "NATO Council mills were")])
def test_small_capitals_before_a_word_with_a_capital(read, printed):
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n{read} early in the valley. {LONG}", f"5\n\n## The Bridge\n\n{LONG}")
    assert any(line.startswith(printed) for line in lines(html))


@pytest.mark.parametrize("short", ["Sts.", "St.", "Dr.", "Mrs.", "(Fig."])
def test_a_sentence_goes_on_after_a_short_form_at_the_end_of_a_page(short):
    assert lines(html_of(f"{LONG} It was sold in that year to {short}", f"Nereus the miller. {LONG}", LONG))[0].endswith(
        f"sold in that year to {short} Nereus the miller. {LONG}")


def test_a_sentence_goes_on_after_a_short_form_at_the_end_of_a_short_line():
    page = "\n".join(["The mill that stood by the river for", "many years was sold in the end to Sts.", "Paul and Peter, as the miller had it", "from the old",
                      "owner of the bridge and of the house,", "who went away and never came to it."])
    assert len(lines(html_of(page, LONG))) == 2


@pytest.mark.parametrize("mark, kept", [("12", False), ("72", False), ("75", True), ("7", True)])
def test_the_number_of_a_printed_sheet_with_one_figure_misread(mark, kept):
    pages = [f"{n}\n\n{LONG}" + (f"\n\n{mark}" if n == 89 else "") for n in range(80, 100)]
    assert (mark in lines(html_of(*pages))) == kept


def test_two_captions_with_an_inscription_between_them_do_not_cut_the_sentence():
    html = html_of(f"{LONG} Surely this mill must\n\nFIG. 140.—The Ship and Dove.\n\nFIRMIA VICTORIAQVE VIXIT ANNIS\nLXV\n"
                   "FIG. 141.—Ship and Lighthouse.", f"have been a part of the town also. {LONG}", LONG)
    assert lines(html)[0] == f"{LONG} Surely this mill must have been a part of the town also. {LONG}"
    assert html.count('class="caption"') == 2


def test_a_caption_that_follows_a_line_directly_stands_by_itself():
    html = html_of(f"{LONG}\n\nFIG. 145.\n\nCorinthian Coins.\nFIG. 146.", f"{LONG} It is shown in\nFig. 146. It is of the old time.", LONG)
    assert html.count('class="caption"') == 2
    assert any("It is shown in Fig. 146. It is of the old time." in line for line in lines(html))


def test_a_quotation_mark_of_markdown_without_a_space():
    html = html_of(f"{LONG} It stood at the old town and was as long\n\n>FIG. 65.—The Wheel.\n\n>FIG. 66.—The Weir.",
                   f"as the bridge. {LONG}\n\n>Here lies the miller.", LONG)
    assert lines(html)[0] == f"{LONG} It stood at the old town and was as long as the bridge. {LONG}"
    assert "&gt;" not in html and "<blockquote><p>Here lies the miller.</p></blockquote>" in html


@pytest.mark.parametrize("line", [">>> print(a)", ">= is the sign for it", ">5 means more than five"])
def test_signs_of_a_program_are_no_quotation(line):
    html = html_of(f"{LONG}\n\n{line}\n\n{LONG}", LONG)
    assert "<blockquote>" not in html and line.replace(">", "&gt;") in html


def test_the_name_of_a_picture_without_a_number_does_not_cut_the_sentence():
    contents = ("## Contents\n\n## CHAPTER I.\n### THE MILL.\nOf mills.—Wheels in old Windows.—The Price. 1-2\n\n"
                "## CHAPTER II.\n### THE BRIDGE.\nOf bridges. 3")
    contents += "\n\n## LIST OF ILLUSTRATIONS.\n\n1. The Wheel. *Smith*. 1\n2. Wheels in old Windows. *Art Journal*. 2\n3. The Weir. *Jones*. 3"
    html = html_of(contents, f"{LONG} It was seen in all of the old towns of the",
                   "Wheels in old Windows.", "river and of the valley. The bridge was built by another hand in a later year.",
                   "When the flood came to the house of the miller it was said that he turned the water into the wine of",
                   "FIG. 20.—The Miller.", "eter. The Weir and the Wheel.",
                   "the valley. Nobody has ever seen a wheel of that age in any of the other countries.")
    text = " ".join(lines(html))
    assert headings(html) == ["Contents", "List of Illustrations"]
    assert "old towns of the river and of the valley." in text and "wine of the valley." in text
    assert html.count('class="caption"') == 3


def test_a_short_page_that_belongs_to_the_text_stays_in_it():
    html = html_of(LONG, f"{LONG} It was seen in all of the old towns of the", "river. It stood there for a year, and then in the",
                   f"valley. {LONG}", LONG)
    assert "old towns of the river. It stood there for a year, and then in the valley." in " ".join(lines(html))


def test_the_edge_of_the_next_page_in_the_picture_of_an_empty_one_is_left_out():
    layout = layout_book(book(LONG, f"{LONG} It was seen in the", "ristia\ninting\ncovers\neds\nld r\nied t\nexist\nIf t\ny, a\neath\nols",
                              f"old towns. {LONG}", LONG))
    html = render_book_body(layout)
    assert "ristia" not in html and "It was seen in the old towns." in " ".join(lines(html))
    assert layout.report["dropped_page_edge"] == 11 and layout.report["unaccounted_lines"] == 0


def test_a_hyphen_between_two_words_that_make_no_word_together_stays():
    html = html_of(f"{LONG} The child was newly-\nbaptized and the peo-\nple were glad of the sup-\nport of it.", f"It was the newly-", f"baptized one. {LONG}")
    text = " ".join(lines(html))
    assert "newly-baptized and the people were glad of the support" in text and "the newly-baptized one" in text


def test_the_name_of_a_picture_in_the_list_of_illustrations_is_no_heading():
    contents = PLATE_CONTENTS + "\n\n## LIST OF ILLUSTRATIONS.\n\n1. The Wheel. 1\n2. Wheels in old Windows. 3\n3. The Weir. 7"
    pages = [f"1\n\n## The Mill\n\n{LONG}", f"2\n\n{LONG} It was seen in all of the old towns of the",
             "3\n\nWheels in old Windows.", f"4\n\nriver and of the valley. {LONG}", f"5\n\n## The Bridge\n\n{LONG}",
             *[f"{n}\n\n{LONG}" for n in range(6, 12)]]
    html = html_of(contents, *pages)
    assert "Wheels in old Windows" not in headings(html)
    assert "old towns of the river and of the valley." in " ".join(lines(html))


def test_the_labels_of_a_picture_below_the_notes_go_with_it():
    html = html_of(*NOTED, f"The mill¹ was sold. {LONG} It was seen in all of the old towns of the\n\n"
                   "¹ Smith, p. 4.\n\nThe Old Wheel.\nThe Weir.\nFIG. 3.—The New Wheel.", f"river and the valley. {LONG}")
    body, notes = html.split('class="footnotes"')
    assert "The Old Wheel." in body and "The Weir." in body and "The New Wheel." in body
    assert "The Old Wheel." not in notes and "The Weir." not in notes
    assert "old towns of the river and the valley." in " ".join(lines(body))


def test_a_second_paragraph_of_a_note_above_a_picture_stays_in_the_note():
    html = html_of(*NOTED, f"The mill¹ was sold. {LONG} It was seen in all of the old towns of the\n\n¹ Smith, p. 4.\n\n"
                   "He says in the same place that the wheel was taken down by the new owner.\n\nFIG. 3.—The New Wheel.",
                   f"river and the valley. {LONG}")
    body, notes = html.split('class="footnotes"')
    assert "He says in the same place" in notes and "The New Wheel." in body


def test_a_page_header_that_was_not_read_on_the_pages_around_it():
    pages = [f"## The Mill\n\n{LONG}"] + [
        f"{n}\n*Old Towns and Mills.*\n\n{LONG}" if n % 2 == 0 else f"*The Mill.* {n}\n\n{LONG}" for n in range(2, 39)]
    for n in (28, 32, 34):                              # nothing read at the head of three left pages
        pages[n - 1] = LONG
    pages += [f"*Books Consulted.* {n}\n\n{LONG}" for n in range(39, 46)]
    html = html_of(*pages)
    assert headings(html) == ["The Mill"] and "Old Towns and Mills" not in html


ENTRIES = [f"{name}, {n}; in the old towns, {n + 7}; near the bridge, {n + 30}." for n, name in enumerate(
    ["Anvil", "Barrow", "Bridge", "Canal", "Dam", "Eel", "Ferry", "Gate", "Hopper", "Iron", "Jetty", "Kiln"], 20)]


def bold(entries):
    return [re.sub(r"^(\w+)", r"**\1**", entry) for entry in entries]


@pytest.mark.parametrize("pages_in_bold, kept", [((0, 3), False), ((0, 1, 2, 3, 4), True)])
def test_bold_on_single_pages_of_an_index_is_not_print(pages_in_bold, kept):
    text = [f"{LONG}\n\n{LONG} This is page {n} of it.\n\nThe owner of the mill was {'**glad**' if n == 9 else 'glad'} of it."
            for n in range(1, 61)]
    index = ["\n\n".join(bold(ENTRIES) if n in pages_in_bold else ENTRIES) for n in range(5)]
    html = html_of(*text, "## Index\n\n" + index[0], *index[1:])
    assert ("<strong>Anvil</strong>" in html) == kept and ("<strong>glad</strong>" in html) == kept


@pytest.mark.parametrize("title, level", [
    ("SOME BOOKS", 1), ("BOOKS CONSULTED", 1), ("LIST OF AUTHORITIES", 1), ("WORKS CITED IN THIS VOLUME", 1),
    ("SOME BOOKS OF THE MILLER", 3), ("THE BOOKS", 3)])
def test_the_list_of_the_books_used_is_no_part_of_the_last_chapter(title, level):
    html = html_of(PLATE_CONTENTS, f"1\n\n## The Mill\n\n## CHAPTER I.\n\n{LONG}", LONG, f"5\n\n## CHAPTER II.\n\n{LONG}", LONG,
                   f"## {title}\n\n*Smith.* Round Towers. York, 1832.\n*Jones.* Old Mills. Bath, 1841.", LONG)
    found = re.search(r"<h(\d)[^>]*>(?:<[^>]+>)*" + title, html, re.I)
    assert found and int(found[1]) == level


def test_a_picture_between_the_notes_and_the_rest_of_the_sentence():
    html = html_of(*NOTED, f"The mill¹ was sold. {LONG} It was seen in all of the old towns,\n\n¹ Smith, p. 4.\n\n"
                   f"FIG. 3.—The New Wheel.\n\nsome of which are on the river. {LONG}", LONG)
    body, notes = html.split('class="footnotes"')
    assert '<p class="caption">FIG. 3.—The New Wheel.</p>' in body and "New Wheel" not in notes
    assert "old towns, some of which are on the river." in " ".join(lines(body))


# ── Pictures cut from the scans (EB-414) ──────────────────────────────────────


def picture(name):
    return {"path": f"images/{name}.jpg", "width": 300, "height": 200}


def figures_and_lines(html):
    """Each picture as [name] and the text of each paragraph and heading, in order."""
    found = re.findall(r'<figure><img src="images/([^"]+)\.jpg".*?</figure>|<(p|h[1-6])\b[^>]*>(.*?)</\2>', html, re.S)
    return [f"[{name}]" if name else strip(text).strip() for name, _, text in found]


def test_a_picture_goes_just_before_its_caption():
    layout = layout_book(book(f"The mill was sold. {LONG}\n\nFIG. 3.—The Mill.\n\nIt stood on the river.", LONG))
    html = render_book_body(layout, {1: [picture("mill")]})
    assert figures_and_lines(html)[:4] == [f"The mill was sold. {LONG}", "[mill]", "FIG. 3.—The Mill.", "It stood on the river."]


def test_two_pictures_on_a_page_each_go_before_their_own_caption():
    layout = layout_book(book(f"The mill was sold. {LONG}\n\nFIG. 3.—The Mill.\n\nIt stood on the river.\n\n"
                              "FIG. 4.—The Wheel.\n\nIt turned all day.", LONG))
    html = render_book_body(layout, {1: [picture("mill"), picture("wheel")]})
    assert figures_and_lines(html)[1:6] == ["[mill]", "FIG. 3.—The Mill.", "It stood on the river.", "[wheel]",
                                            "FIG. 4.—The Wheel."]


def test_more_pictures_than_captions_all_go_before_the_first_caption():
    layout = layout_book(book(f"The mill was sold. {LONG}\n\nFIGS. 3, 4.—The Mill and its Wheel.\n\nIt stood on the river.", LONG))
    html = render_book_body(layout, {1: [picture("mill"), picture("wheel")]})
    assert figures_and_lines(html)[1:4] == ["[mill]", "[wheel]", "FIGS. 3, 4.—The Mill and its Wheel."]


def test_a_picture_without_a_caption_never_cuts_a_paragraph():
    layout = layout_book(book(f"The mill was sold. {LONG} It stood", f"on the river. {LONG}", LONG))
    html = render_book_body(layout, {1: [picture("mill")]})
    assert "[mill]" in figures_and_lines(html)
    assert f"The mill was sold. {LONG} It stood on the river. {LONG}" in figures_and_lines(html)


def test_the_page_where_the_text_begins():
    from ocr_page_layout import first_text_page

    layout = layout_book(book("THE MILL\n\nA HISTORY", "CONTENTS\n\nChapter I. The River . . . 3", f"CHAPTER I.\n\nTHE RIVER\n\n{LONG}", LONG))
    assert first_text_page(layout) == 3


def test_the_next_papers_part_heading_on_the_last_page_of_an_offprint_does_not_start_the_reading():
    from ocr_page_layout import first_text_page

    pages = (f"THE MILL\n\n{LONG}", LONG, LONG, LONG, LONG,
             f"{LONG}\n\nTHE RIVER SURVEY\n\nPart IV.—The Upper Reaches\n\n{LONG}")   # a paper reprinted alone
    layout = layout_book(book(*pages))
    assert first_text_page(layout) is None               # EB-431: it was 6, the next paper's Part IV; no page is front matter
    html = render_book_body(layout)
    assert "start-reading" not in html                   # the Kindle opens at the beginning
    assert len(headings(html)) == 1                      # the Part IV is still a heading of the book


# ── A map inside a sentence, its lettering read by the OCR (EB-425) ──────────────────────────
# The Pivot's maps: a bare figure mark above the map, the words printed inside it (places, the date, the scale,
# the engraver), then its title in capitals below it; the sentence stops above the map and goes on below it.

MAP_WORDS = "A.D. 1190\nR U S S I A\nMILES\n500\nSmith & Sons, Ltd.\nThe Mill Institute."
MAP_TITLE = "THE MILLS OF THE VALLEY\nAT THE TIME OF THE FLOOD,\n(AFTER THE OLD ATLAS.)"
BROKEN, GOES_ON = f"{LONG} The forest reached from the old", f"bridge to the weir, and the mill stood in it. {LONG}"
WHOLE = f"{LONG} The forest reached from the old bridge to the weir, and the mill stood in it. {LONG}"
TITLE = "THE MILLS OF THE VALLEY AT THE TIME OF THE FLOOD, (AFTER THE OLD ATLAS.)"


@pytest.mark.parametrize("mark, caption", [("Fig. 2", f"Fig. 2 {TITLE}"), ("Fig.3.", f"Fig.3. {TITLE}"),
                                           ("[Map Image]", TITLE)])
def test_a_sentence_broken_by_a_map_is_whole_and_the_words_inside_the_map_are_left_out(mark, caption):
    layout = layout_book(book(f"{BROKEN}\n\n{mark}\n{MAP_WORDS}\n{MAP_TITLE}\n\n{GOES_ON}", LONG))
    html = render_book_body(layout)
    assert lines(html)[:3] == [WHOLE, caption, LONG]
    assert f'<p class="caption">{caption}</p>' in html
    assert layout.report["dropped_picture_words"] == 6
    assert layout.report["unaccounted_lines"] == 0 and layout.report["broken_off_pages"] == []
    assert sorted(why for _, why, _ in layout.dropped if why == "picture_words") == ["picture_words"] * 6
    assert layout.report["picture_pages"] == [1]


@pytest.mark.parametrize("pages", [
    (BROKEN, f"Fig. 2\n{MAP_WORDS}\n{MAP_TITLE}\n\n{GOES_ON}", LONG),        # the map at the top of the next page
    (f"{BROKEN}\n\nFig. 2\n{MAP_WORDS}\n{MAP_TITLE}", GOES_ON, LONG),        # the map at the foot of the page
])
def test_a_map_at_a_page_turn_inside_the_sentence(pages):
    layout = layout_book(book(*pages))
    assert lines(render_book_body(layout))[:2] == [WHOLE, f"Fig. 2 {TITLE}"]
    assert layout.report["dropped_picture_words"] == 6 and layout.report["unaccounted_lines"] == 0


def test_a_name_in_capitals_just_above_the_title_is_the_maps_and_a_title_line_has_three_words():
    layout = layout_book(book(f"{BROKEN}\n\nFig. 4\n{MAP_WORDS}\nTHE WEIR\nTHE RIVER AND ITS MILLS\nEQUAL AREA DRAWING\n\n{GOES_ON}",
                              LONG))
    assert lines(render_book_body(layout))[:2] == [WHOLE, "Fig. 4 THE RIVER AND ITS MILLS EQUAL AREA DRAWING"]
    assert [text for _, why, text in layout.dropped if why == "picture_words"][-1] == "THE WEIR"
    assert layout.report["dropped_picture_words"] == 7


def test_the_map_cut_from_the_scan_goes_after_the_whole_sentence_and_before_its_title():
    layout = layout_book(book(f"{BROKEN}\n\nFig. 2\n{MAP_WORDS}\n{MAP_TITLE}\n\n{GOES_ON}", LONG))
    html = render_book_body(layout, {1: [picture("map")]})
    assert figures_and_lines(html)[:3] == [WHOLE, "[map]", f"Fig. 2 {TITLE}"]


@pytest.mark.parametrize("pages, kept", [
    ((f"{BROKEN}\n\n{MAP_WORDS}\n{MAP_TITLE}\n\n{GOES_ON}",), "R U S S I A"),     # no figure mark, no picture note
    ((f"{BROKEN}\n\nFig. 6\n\nThe Mill.\n\nFIG. 7.—The Mill.\n\nD. M. FELICI FILIO SVO\n\n{GOES_ON}",),
     "FIG. 7.—The Mill."),                                                         # a caption with its own title
    ((f"{BROKEN}\n\nFig. 2\n{MAP_WORDS}\nThe mills of the valley\n\n{GOES_ON}",), "R U S S I A"),  # no title in capitals
    ((f"{BROKEN}\n\nFig. 2\n{MAP_WORDS}\n{MAP_TITLE}\n\nBridges were few. {LONG}",), "R U S S I A"),  # the sentence does not go on
    ((f"{BROKEN}\n\nFig. 2\n{MAP_WORDS}", f"{MAP_TITLE}\n\n{GOES_ON}"), "R U S S I A"),  # lines on two pages: no one picture
])
def test_short_lines_inside_a_sentence_that_are_not_a_maps_lettering_stay(pages, kept):
    layout = layout_book(book(*pages, LONG))
    assert layout.report.get("dropped_picture_words", 0) == 0
    assert kept in " ".join(lines(render_book_body(layout)))       # printed, not left out


# ── A page headed Contents that lists nothing (EB-465) ────────────────────────


LISTING = "## Contents\n\nThe Old Mill 5\nThe Long Road 6\nThe Bridge 7"


def test_a_page_headed_contents_that_lists_nothing_gives_way_to_the_one_that_does():
    """The word of the contents page showed through on the page before it, a dedication."""
    pages = ("## THE VALLEY", "## Contents\n\n*To Ann and Tom,*\n*in lieu of a letter*", "", LISTING,
             f"## The Old Mill\n\n{LONG}", f"## The Long Road\n\n{LONG}", f"## The Bridge\n\n{LONG}")
    layout = layout_book(book(*pages))
    html = render_book_body(layout)
    assert layout.report["contents_entries"] == layout.report["contents_matched"] == 3
    assert headings(html).count("Contents") == 1
    assert [h for h in headings(html) if h != "Contents"][-3:] == ["The Old Mill", "The Long Road", "The Bridge"]
    assert "To Ann and Tom," in strip(html) and "in lieu of a letter" in strip(html)
    assert strip(html).index("in lieu of a letter") < strip(html).index("Contents")
    assert (2, "contents_head", "## Contents") in layout.dropped
    assert layout.report["unaccounted_lines"] == 0


def test_contents_without_page_numbers_stay_when_no_other_page_lists_more():
    html = html_of("## Contents\n\nThe Old Mill\n\nThe Long Road", f"## The Old Mill\n\n{LONG}", f"## The Long Road\n\n{LONG}")
    assert headings(html) == ["Contents", "The Old Mill", "The Long Road"]
    assert len(re.findall(r'class="contents-entry"><a href="#sec_', html)) == 2


def test_the_first_of_two_real_contents_pages_stays_the_contents():
    layout = layout_book(book("## Contents\n\nThe Old Mill 3\nThe Long Road 4", "## Part One", f"## The Old Mill\n\n{LONG}",
                              f"## The Long Road\n\n{LONG}", "## Contents\n\nThe Wheel 6\nThe Stones 7"))
    assert [b.text for b in layout.blocks if b.kind == "contents"] == ["The Old Mill", "The Long Road"]


def test_a_first_contents_page_with_page_numbers_stays_although_no_title_comes_back():
    layout = layout_book(book("## Contents\n\nThe Old Mill 3\nThe Long Road 4\nThe Bridge 5", LONG, LONG,
                              "## Contents\n\nThe Wheel 6\nThe Stones 7\nThe Race 8", LONG, LONG))
    assert [b.text for b in layout.blocks if b.kind == "contents"][:3] == ["The Old Mill", "The Long Road", "The Bridge"]


def test_a_contents_page_stays_when_the_next_one_is_far_back_in_the_book():
    """The contents of a second book bound in with the first."""
    pages = ["## Contents\n\nOf mills\nOf roads"] + [LONG] * 45 + ["## Contents\n\nThe Wheel 48\nThe Stones 49\nThe Race 50", LONG]
    layout = layout_book(book(*pages))
    assert [b.text for b in layout.blocks if b.kind == "contents"][:2] == ["Of mills", "Of roads"]


def test_a_contents_page_in_words_only_stays_when_a_later_list_names_other_things():
    """A list further on that shares no title with the first page is not the contents of this book."""
    layout = layout_book(book("## Contents\n\nThe Old Mill\n\nThe Long Road\n\nThe Bridge", f"## The Old Mill\n\n{LONG}",
                              f"## The Long Road\n\n{LONG}", f"## The Bridge\n\n{LONG}", "## Contents\n\nWheels 6\nStones 7"))
    assert [b.text for b in layout.blocks if b.kind == "contents"][:3] == ["The Old Mill", "The Long Road", "The Bridge"]


# ── Page numbers of the contents in a book that hardly shows its own (EB-465) ─


def few_numbers_book():
    """191 pages. The text has no page numbers. Ten plates after printed page 100 move the count from 2 to 12. Only
    the notes at the back show numbers: their own on every other page, and between them the numbers of the notes."""
    pages = {n: LONG for n in range(1, 192)}
    pages[1] = "## THE VALLEY"
    pages[2] = "## Contents\n\nThe Old Mill 1\nThe Ferry 51\nThe Long Road 71\nThe Weir 130\nThe Bridge 141\nNotes 161"
    pages[3], pages[73] = f"## The Old Mill\n\n{LONG}", f"## The Long Road\n\n{LONG}"
    pages.update({n: "" for n in range(103, 113)})
    pages[153], pages[173] = f"## The Bridge\n\n{LONG}", "## Notes\n\n1. Smith, p. 4.\n2. Jones, p. 9."
    for i, n in enumerate(range(174, 191, 2)):
        pages[n] = f"{n - 12} THE VALLEY\n\n{LONG}"
        pages[n + 1] = "\n".join(f"{k}. Ibid., p. {k + 40}." for k in range(3 + 3 * i, 6 + 3 * i))
    return book(*(pages[n] for n in sorted(pages)))


def test_contents_find_their_headings_by_title_where_no_page_number_is_near():
    html = render_book_body(layout_book(few_numbers_book()))
    links = dict(re.findall(r'class="contents-entry"><a href="#([^"]+)">([^<]+)</a>', html))
    ids = {title: target for target, title in links.items()}
    for title in ("The Old Mill", "The Long Road", "The Bridge", "Notes"):
        assert re.search(rf'<h[1-6][^>]*id="{ids[title]}"[^>]*>{title}<', html), title


def test_a_contents_entry_without_a_heading_gets_no_link_rather_than_a_wrong_one():
    html = render_book_body(layout_book(few_numbers_book()))
    assert "The Ferry" in strip(html)
    assert not re.search(r"<a [^>]*>The Ferry</a>", html)


def test_a_contents_entry_without_a_heading_leads_to_its_page_where_page_numbers_are_near():
    """The nearest page that shows its number is 32 printed pages on, behind the plates."""
    assert '<a href="#page_142">The Weir</a>' in render_book_body(layout_book(few_numbers_book()))


def test_contents_lead_to_the_chapters_and_not_to_their_notes_at_the_back():
    """The notes repeat every heading of the book; no page number tells the two apart."""
    pages = ("## THE VALLEY",
             "## Contents\n\nPART ONE THE HILLS 1\nOne The Old Mill 3\nPART TWO THE PLAIN 30\nTwo The Long Road 32\nNotes 60",
             "## I\n\n## THE HILLS", f"## The Old Mill\n\n{LONG}", LONG, "## II\n\n## THE PLAIN", f"## The Long Road\n\n{LONG}", LONG,
             "## Notes\n\n## Part One\n\n## Chapter One: The Old Mill\n\nSmith, page four of the first book.",
             "## Part Two\n\n## Chapter Two: The Long Road\n\nJones, page nine of the second book.")
    html = render_book_body(layout_book(book(*pages)))
    links = re.findall(r'class="contents-[a-z]+"><a href="#([^"]+)"', html)
    page, at = 0, {}
    for m in re.finditer(r'id="page_(\d+)"|<h[1-6][^>]*id="(sec_\d+)"', html):
        page, at[m[2]] = int(m[1] or page), int(m[1] or page)
    assert [at[target] for target in links] == [3, 4, 6, 7, 9]
