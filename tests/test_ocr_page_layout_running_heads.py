"""EB-469: which of several lines with the same words is the title, and which are running heads.

All text is invented. A page of the book is one string. A title comes first; the pages after it repeat it."""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_page_layout import layout_book, render_book_body  # noqa: E402

LONG = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")
OPEN = LONG + " The miller sold his corn to the family of"          # the page ends inside a sentence
CONTENTS = "## Contents\n\nThe Old Mill 1\nThe Long Road 9\nEpilogue: The Last Flood 20\nBibliography 25\nIndex 31"
CHAPTERS = (f"## The Old Mill\n\n{LONG}", LONG, f"## The Long Road\n\n{LONG}", LONG)


def layout(*pages):
    return layout_book("\n\n".join(f"<<PAGE:{n}>>\n{text}" for n, text in enumerate(pages, 1)))


def titles(*pages):
    """(page, text) of every heading but the contents' own."""
    return [(b.page, b.text) for b in layout(*pages).blocks if b.kind == "heading" and b.text != "Contents"]


def text_of(*pages):
    """All text but the contents, without the marks that stand for page turns."""
    text = "\n".join(b.text for b in layout(*pages).blocks if b.kind != "contents")
    return re.sub("\ue000[^\ue001]*\ue001", "", text)


def books(year):
    """A page of a list of books, too full to be taken for a title page."""
    return "\n".join(f"{name}, John. *The Mills of York*. London, {year + i}." for i, name in enumerate(
        ("Adams", "Barker", "Cooper", "Dyer", "Fletcher", "Gray", "Hill", "Irving", "Jones", "King", "Lamb", "Moore")))


def index(letter):
    return "\n".join(f"{letter}{rest}, {i}, {i + 40}" for i, rest in enumerate(
        ("bbey", "corn", "dler", "ngine", "ord", "nchor", "pple", "rk", "sh", "unt") * 3, 3))


# ── The first copy is the title, the later ones are running heads ─────────


@pytest.mark.parametrize("contents", [(), (CONTENTS,)])
@pytest.mark.parametrize("left, right", [
    ("## BIBLIOGRAPHY", "## Bibliography"),                         # capitals on the left page only
    ("## BIBLIOGRAPHY", "## BIBLIOGRAPHY"), ("BIBLIOGRAPHY", "BIBLIOGRAPHY")])
def test_a_title_in_small_letters_stays_and_its_running_heads_in_capitals_go(contents, left, right):
    pages = [*contents, *CHAPTERS, f"## Bibliography\n\n{books(1801)}",
             *(f"{left if i % 2 else right}\n{books(1811 + 10 * i)}" for i in range(1, 7))]
    first = len(contents) + len(CHAPTERS) + 1
    assert titles(*pages)[-1] == (first, "Bibliography") and "BIBLIOGRAPHY" not in text_of(*pages)
    assert len(titles(*pages)) == 3


def test_a_running_head_on_the_last_page_of_a_short_section_goes():
    pages = [CONTENTS, *CHAPTERS, f"## Bibliography\n\n{books(1801)}", f"## BIBLIOGRAPHY\n{books(1811)}"]
    assert [t for t in titles(*pages) if "ibl" in t[1]] == [(6, "Bibliography")]


def test_a_running_head_many_pages_after_the_last_one_goes_when_the_contents_gives_the_title_once():
    """The model left the head out on the seven pages between."""
    pages = [CONTENTS, *CHAPTERS, f"## Index\n\n{index('A')}", *(f"## INDEX\n{index(x)}" for x in "BCD"),
             *(index(x) for x in "EFGHIJK"), f"## INDEX\n{index('L')}"]
    assert [t for t in titles(*pages) if t[1] == "Index"] == [(6, "Index")]


def test_a_short_line_that_repeats_far_away_stays_where_nothing_shows_a_running_head():
    pages = [CONTENTS, f"## The Old Mill\n\n{LONG}", f"## NOTES\n\n{books(1801)}", *[LONG] * 6,
             f"## NOTES\n\n{books(1811)}", LONG]
    assert [t for t in titles(*pages) if t[1] == "Notes"] == [(3, "Notes"), (10, "Notes")]


# ── The title is not taken for a running head ─────────────────────────────


@pytest.mark.parametrize("title, listed", [
    ("Introduction", "Introduction 1"), ("Preface to the Second Edition", "Preface to the Second Edition 1")])
def test_a_title_the_contents_gives_stays_when_the_page_before_ends_without_a_full_stop(title, listed):
    contents = f"## Contents\n\n{listed}\nThe Old Mill 5\nThe Long Road 9"
    pages = [contents, "For my father\nand the men of the mill", f"## {title}\n\n{LONG}", f"## {title.upper()}\n{LONG}",
             *CHAPTERS]
    assert titles(*pages) == [(3, title), (5, "The Old Mill"), (7, "The Long Road")]


@pytest.mark.parametrize("head", ["34\n## Books Consulted", "## Books Consulted\n34", "Books Consulted"])
def test_the_first_running_head_with_a_page_number_or_without_a_mark_is_no_title(head):
    """The list is called something else where it begins. Its last line has no full stop."""
    numbered = [f"{n} *The Long Road*\n\n{LONG}" for n in range(29, 33)]
    pages = [CONTENTS, *CHAPTERS, *numbered, f"## Some Books in the Author's Library\n\n{books(1801)}\n*Zoller*, 1802",
             f"{head}\n{books(1811)}", *(f"{n} *Books Consulted*\n{books(1821)}" for n in range(35, 38))]
    assert "Books Consulted" not in text_of(*pages)


def test_a_running_head_far_behind_its_title_is_no_second_title():
    """The model left the head out on the first ten pages of the chapter."""
    pages = [CONTENTS, CHAPTERS[0], f"## The Long Road\n\n{LONG}", *[LONG] * 9, OPEN,
             f"## The Long Road\nSmith, who kept the bridge.\n\n{LONG}", *[f"*The Long Road*\n\n{LONG}"] * 3]
    assert titles(*pages) == [(2, "The Old Mill"), (3, "The Long Road")]
    assert "the family of Smith, who kept" in text_of(*pages)


def test_a_running_head_inside_a_sentence_goes_though_the_contents_gives_it():
    pages = [CONTENTS, f"## The Old Mill\n\n{OPEN}", f"## The Long Road\nsmith, who kept the bridge.\n\n{LONG}",
             f"## The Long Road\n\n{LONG}", f"*The Long Road*\n\n{LONG}"]
    assert "the family of smith, who kept" in text_of(*pages)


def test_a_line_the_contents_does_not_give_is_still_a_running_head_after_an_open_sentence():
    pages = [CONTENTS, f"## The Old Mill\n\n{OPEN}", f"## The Valley\nSmith, who kept the bridge.\n\n{LONG}",
             f"*The Valley*\n\n{LONG}", f"*The Valley*\n\n{LONG}"]
    assert "Valley" not in text_of(*pages) and "the family of Smith, who kept" in text_of(*pages)


@pytest.mark.parametrize("before", [LONG, OPEN])
def test_a_title_in_two_headings_that_the_contents_gives_as_one_line_stays(before):
    pages = [CONTENTS, *CHAPTERS[:3], before, f"## Epilogue:\n## The Last Flood\n\n{LONG}",
             *(f"## {'EPILOGUE' if i % 2 else 'Epilogue'}\n{LONG}" for i in range(1, 6))]
    assert [t for t in titles(*pages) if t[0] > 4] == [(6, "Epilogue: The Last Flood")]
    blocks = layout(*pages).blocks
    entry = next(b for b in blocks if b.kind == "contents" and b.text.startswith("Epilogue"))
    assert entry.anchor and entry.anchor == next(b.anchor for b in blocks if b.kind == "heading" and b.page == 6)


def test_the_note_to_the_second_line_of_a_title_is_kept():
    pages = [CONTENTS, *CHAPTERS, f"## Epilogue:\n## The Last Flood[^1]\n\n{LONG}\n\n[^1]: Told in the parish books."]
    html = render_book_body(layout(*pages))
    assert "Epilogue: The Last Flood</h1>" in html and "Told in the parish books." in html


def test_a_title_in_two_headings_on_two_pages_is_one_and_keeps_the_place_of_the_second_page():
    html = render_book_body(layout(CONTENTS, *CHAPTERS, "## Epilogue:", f"## The Last Flood\n\n{LONG}"))
    assert "Epilogue: The Last Flood</h1>" in html and 'id="page_6"' in html and 'id="page_7"' in html


def test_a_title_that_shares_a_word_with_the_section_before_stays():
    contents = "## Contents\n\nThe Old Mill 1\nThe Long Road 9\nIndex of Modern Authors 20\nSubject Index 23"
    pages = [contents, *CHAPTERS, f"## Index of Modern Authors\n\n{index('A')}",
             f"## INDEX OF MODERN AUTHORS\n{index('B')}", f"## Subject Index\n\n{index('C')}", *(f"## SUBJECT INDEX\n{index(x)}" for x in "DEF")]
    assert titles(*pages)[2:] == [(6, "Index of Modern Authors"), (8, "Subject Index")]


def test_the_running_head_of_a_section_that_began_on_the_page_before_goes_though_the_contents_gives_it():
    contents = "## Contents\n\n§ I. The Old Mill 1\n§ II. The Bridge 9"
    pages = [contents, f"## § I.—The Old Mill.\n\n{LONG}", f"{LONG}\n\n## § II.—The Bridge.\n\n{LONG}",
             f"## *The Bridge.*\n\n{LONG}", LONG, f"*The Bridge.*\n\n{LONG}"]
    assert [page for page, _ in titles(*pages)] == [2, 3]


# ── Title pages and dividers ──────────────────────────────────────────────


@pytest.mark.parametrize("half_title", ["## THE VALLEY OF YORK\n\nA History", "## The Valley of York\n\nA History"])
def test_the_title_page_keeps_the_title_the_half_title_gave(half_title):
    title_page = "## THE VALLEY OF YORK\n\nA History\n\nJohn Smith\n\nLondon"
    text = text_of(half_title, "London\n1901", title_page, CONTENTS, *CHAPTERS)
    assert len(re.findall("the valley of york", text, re.I)) == 2


@pytest.mark.parametrize("title", ["## THE OLD MILLS", "## The Old Mills"])
def test_the_title_over_the_first_page_of_text_stays_after_a_half_title(title):
    pages = ["## THE OLD MILLS", "", f"{title}\n\n{LONG}", *[f"*The Old Mills*\n\n{LONG}"] * 4]
    assert [page for page, text in titles(*pages) if text == "The Old Mills"][-1] == 3


def test_a_title_in_capitals_after_a_divider_page_stays_among_running_heads_in_small_letters():
    corrections = "\n".join(f"Page {n}, line 4, for the word mill read the word bridge, as the author now asks."
                            for n in range(9))
    pages = [CONTENTS, f"## INTRODUCTION.\n\n{corrections}", LONG, f"## INTRODUCTION.\n\n{LONG}",
             *[f"*Introduction.*\n\n{LONG}"] * 5, *CHAPTERS]
    assert [page for page, text in titles(*pages) if text == "Introduction"] == [2, 4]


# ── Notes ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("head", [
    "## NOTES TO PAGES {}–{}", "NOTES TO PAGES {}–{}", "Notes to pages {} to {}", "## Notes to Pp. {}-{}"])
def test_the_head_that_names_the_pages_of_the_notes_goes_on_every_page(head):
    note = "{}. Smith, *The Mills of York*, p. {}, where the bridge is named."
    pages = [CONTENTS, *CHAPTERS, "## Notes\n\n" + "\n".join(note.format(i, i + 30) for i in range(1, 7)),
             *(head.format(9 * k, 9 * k + 8) + "\n\n" + "\n".join(note.format(i, i) for i in range(6 * k + 1, 6 * k + 7))
               for k in range(1, 4))]
    assert not re.search(r"notes to p", text_of(*pages), re.I) and (6, "Notes") in titles(*pages)


def test_a_sentence_about_the_notes_is_no_running_head():
    pages = [CONTENTS, *CHAPTERS, f"Notes to pages 9 to 17 were lost in the flood of that year.\n\n{LONG}", LONG]
    assert "Notes to pages 9 to 17 were lost" in text_of(*pages)


def test_the_notes_of_each_chapter_keep_their_heading():
    chapter = [LONG] * 4 + [f"{LONG}\n\n## NOTES\n\n{books(1801)}"]
    pages = [CONTENTS, *chapter * 3]
    assert [page for page, text in titles(*pages) if text == "Notes"] == [6, 11, 16]


# ── Heads and page numbers (EB-487) ───────────────────────────────────────


def filled(n):
    """A page too full to be taken for a title page."""
    return " ".join(f"In the year {1700 + 10 * n + i} the miller sold {n + i + 2} sacks of corn at the fair." for i in range(8))


def test_a_head_below_the_page_number_goes_though_title_pages_have_its_words_inside():
    """Lines that stand inside pages as often as on top of them are speakers' names; under a number is on top."""
    front = [f"{who}\n\nof York\n\nTHE OLD MILL\n\nA Story of the Flood" for who in ("John Barker", "Thomas Dyer", "Henry Lamb")]
    pages = [*front, *(f"{n}\nTHE OLD MILL\n\n{filled(n)}" for n in range(4, 14))]
    assert text_of(*pages).count("THE OLD MILL") == 3


def test_a_long_roman_page_number_goes_with_the_head_below_it():
    numbers = ["xxxii", "xxxiii", "xxxiv", "xxxv", "xxxvi", "xxxvii", "xxxviii", "xxxix"]
    pages = [f"{number}\nThe Old Mill\n\n{filled(n)}" for n, number in enumerate(numbers, 32)]
    text = text_of(*pages)
    assert "xx" not in text and "Old Mill" not in text


def test_a_long_roman_page_number_goes_from_the_foot_and_tells_the_page():
    numbers = ["lxxxvi", "lxxxvii", "lxxxviii", "lxxxix"]
    text = text_of(*(f"{filled(n)}\n\n{number}" for n, number in enumerate(numbers, 86)))
    assert "lxxx" not in text


def test_a_name_that_is_spoken_inside_pages_stays_below_a_page_number():
    scene = "BARKER\n\nThe water rises in the yard.\n\nDYER\n\nThen shut the gate and call the men."
    pages = [f"{n}\n{scene}\n\n{scene}" for n in range(1, 9)]
    assert text_of(*pages).count("BARKER") == 16


def test_a_chapter_number_without_a_mark_stays_when_other_parts_have_the_same_far_away():
    """Chapter II, two pages before it, is another title and not the one it repeats."""
    pages = []
    for part in ("One", "Two", "Three", "Four"):
        pages += [f"## Part {part}\n\n{filled(len(pages) + 1)}"]
        for chapter, length in (("I", 8), ("II", 2), ("III", 4)):
            pages += [f"Chapter {chapter}\n\n{filled(len(pages) + 1)}", *(filled(len(pages) + i) for i in range(2, length + 1))]
    assert [t for _, t in titles(*pages)].count("Chapter III") == 4


@pytest.mark.parametrize("head, stays", [
    ("Additional Books", False), ("## Additional Books", True), ("Chapter II", True), ("and sold the sheep", True)])
def test_a_line_over_the_number_of_its_page_is_a_head_unless_it_is_marked_as_a_title(head, stays):
    pages = [f"{n}\n{filled(n)}" for n in range(1, 9)]
    pages[5] = f"{head}\n6\n\n{filled(6)}"
    assert (head.strip("# ") in text_of(*pages)) == stays


def test_a_line_over_the_number_of_its_page_is_a_head_also_when_pages_have_it_inside():
    """The title in the middle of page 3 and the list at the back do not make a speaker's name of it."""
    pages = [f"{n}\n{filled(n)}" for n in range(1, 13)]
    pages[2] = f"3\n{filled(3)}\n\nPREFACE OF THE CLERK\n\n{filled(3)}"
    pages[5] = f"Preface of the Clerk\n6\n\n{filled(6)}"
    pages[10] = f"11\n{filled(11)}\n\nPreface of the Clerk\n\n{filled(11)}"
    assert text_of(*pages).lower().count("preface of the clerk") == 2
