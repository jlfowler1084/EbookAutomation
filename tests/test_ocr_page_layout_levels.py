"""EB-466, EB-472: the level of a chapter in a book read by OCR, and chapters numbered in words.

All text is invented. A page of the book is one string; the printed contents come first."""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_page_layout import _structure, layout_book, render_book_body  # noqa: E402

LONG = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")
WORDS = ("One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen Seventeen "
         "Eighteen Nineteen Twenty Twenty-one Twenty-two Twenty-three").split()


def layout(*pages):
    return layout_book("\n\n".join(f"<<PAGE:{n}>>\n{text}" for n, text in enumerate(pages, 1)))


def levels(*pages):
    """(level, text) of every heading but the contents' own."""
    return [(b.level, b.text) for b in layout(*pages).blocks if b.kind == "heading" and b.text != "Contents"]


def entries(*pages):
    """(css class, text) of every line of the printed contents, and whether it leads to a heading."""
    html = render_book_body(layout(*pages))
    return [(css.replace("contents-entry", "").strip(), re.sub(r"<[^>]+>", "", text), 'href="#sec_' in text)
            for css, text in re.findall(r'<p class="(contents-entry[^"]*)">(.*?)</p>', html)]


# ── Chapters numbered in words under sections (EB-466) ────────────────────


UNDER_SECTIONS = (
    "## Contents\n\nIntroduction 1\nSection I\nThe Valley\nFrom 1840 to 1869\nOne\nThe Old Mill 5\nTwo\nThe Long Road 9",
    "Three\nThe Wheel 12\n## Section II\n## The River\n## 1870 to 1899\nFour\nThe Bridge:\nApril to June 1870 21\nFive\nThe Ferry 30",
    f"## Introduction\n\n{LONG}",
    "## Section I\n## The Valley\nFrom 1840 to 1869",
    f"One\n## The Old Mill\n{LONG}",
    f"## Two\n## The Long Road\n{LONG}\n\n## Tolls\n\n{LONG}",
    f"Three\n## The Wheel\n{LONG}",
    "## Section II\n## The River\n1870 to 1899",
    f"Four\n## The Bridge\nApril to June 1870\n{LONG}",
    f"## Five\n## The Ferry\n{LONG}",
)


def test_chapters_numbered_in_words_stand_below_their_sections():
    assert levels(*UNDER_SECTIONS) == [
        (1, "Introduction"), (1, "Section I. The Valley"), (2, "One. The Old Mill"), (2, "Two. The Long Road"),
        (3, "Tolls"), (2, "Three. The Wheel"), (1, "Section II. The River"), (2, "Four. The Bridge"),
        (2, "Five. The Ferry")]


def test_a_section_is_found_by_its_number_when_the_contents_says_more_of_it():
    pages = [page.replace("From 1840 to 1869", "From the First Settlers of the Valley to the Great Flood of 1869")
             for page in UNDER_SECTIONS]
    assert (1, "Section I. The Valley") in levels(*pages)


def test_the_contents_of_such_a_book_lists_every_chapter():
    got = entries(*UNDER_SECTIONS)
    assert [e for e in got if e[2]] == [
        ("", "Introduction", True), ("", "Section I. The Valley From 1840 to 1869", True), ("", "One. The Old Mill", True),
        ("", "Two. The Long Road", True), ("", "Three. The Wheel", True), ("", "Section II. The River", True),
        ("", "Four. The Bridge: April to June 1870", True), ("", "Five. The Ferry", True)]
    assert [text for _, text, linked in got if not linked] == ["1870 to 1899"]
    report = layout(*UNDER_SECTIONS).report
    assert (report["contents_entries"], report["contents_matched"]) == (8, 8)


def test_the_number_may_be_a_figure_before_the_title():
    got = levels("## Contents\n\nSection I. The Valley\n1 The Old Mill 5\n2 The Long Road 9\nSection II. The River\n3 The Bridge 21",
                 "## Section I\n## The Valley", f"## 1\n## The Old Mill\n{LONG}", f"## 2\n## The Long Road\n{LONG}",
                 "## Section II\n## The River", f"## 3\n## The Bridge\n{LONG}")
    assert got == [(1, "Section I. The Valley"), (2, "1. The Old Mill"), (2, "2. The Long Road"),
                   (1, "Section II. The River"), (2, "3. The Bridge")]


@pytest.mark.parametrize("written", [str, str.upper, lambda word: word.replace("-", " ")])
def test_number_words_above_twenty(written):
    titles = [f"The {name} Mill" for name in
              "Amber Birch Cedar Dorset Elder Fallow Garnet Hazel Indigo Jasper Kestrel Linden Maple Nettle Orchard Poplar "
              "Quarry Rowan Sorrel Thistle Umber Violet Willow".split()]
    contents = "## Contents\n" + "".join(f"\n{written(word)}\n{title} {5 * n}" for n, (word, title) in
                                         enumerate(zip(WORDS, titles), 1))
    got = levels(contents, *(f"## {written(word)}\n## {title}\n{LONG}" for word, title in zip(WORDS, titles)))
    assert [level for level, _ in got] == [1] * 23
    assert [text.split(". ")[1] for _, text in got] == titles


def test_numbers_that_begin_again_in_every_section_are_details():
    got = levels("## Contents\n\nSection I. The Valley 3\n1 The Old Mill 3\n2 The Long Road 4\nSection II. The River 6\n"
                 "1 The Bridge 6\n2 The Ferry 8",
                 f"## Section I. The Valley\n{LONG}\n\n## The Old Mill\n{LONG}", f"## The Long Road\n{LONG}",
                 f"## Section II. The River\n{LONG}\n\n## The Bridge\n{LONG}", f"## The Ferry\n{LONG}")
    assert got == [(1, "Section I. The Valley"), (3, "The Old Mill"), (3, "The Long Road"),
                   (1, "Section II. The River"), (3, "The Bridge"), (3, "The Ferry")]


def test_unnumbered_lines_below_numbered_chapters_are_details():
    got = levels("## Contents\n\nCHAPTER I. The Valley 3\nThe Old Mill 3\nThe Long Road 4\nCHAPTER II. The River 6\nThe Bridge 6",
                 f"## CHAPTER I. The Valley\n{LONG}\n\n## The Old Mill\n{LONG}", f"## The Long Road\n{LONG}",
                 f"## CHAPTER II. The River\n{LONG}\n\n## The Bridge\n{LONG}")
    assert got == [(1, "CHAPTER I. The Valley"), (3, "The Old Mill"), (3, "The Long Road"),
                   (1, "CHAPTER II. The River"), (3, "The Bridge")]


def test_sections_below_chapters_stay_below_them():
    got = levels("## Contents\n\nCHAPTER I. The Valley 3\n§ 1. The Old Mill 3\n§ 2. The Long Road 4\nCHAPTER II. The River 6\n"
                 "§ 3. The Bridge 6",
                 f"## CHAPTER I. The Valley\n{LONG}\n\n## § 1. The Old Mill\n{LONG}", f"## § 2. The Long Road\n{LONG}",
                 f"## CHAPTER II. The River\n{LONG}\n\n## § 3. The Bridge\n{LONG}")
    assert [level for level, _ in got] == [1, 2, 2, 1, 2]


def test_a_numbered_title_goes_on_no_line_above_it():
    """A part's title and an author's name end where the next number of the count begins."""
    got = entries("## Contents\n\nPart I: The Valley\n1. The Old Mill 5\nA. Miller\n2. The Long Road 9\nB. Carter\n"
                  "Part II: The River\n3. The Bridge 21\nC. Mason\n4. The Years of the Flood, 1 to\n5 of the Queen 30",
                  LONG)
    assert [text for _, text, _ in got] == [
        "Part I: The Valley", "1. The Old Mill", "A. Miller", "2. The Long Road", "B. Carter", "Part II: The River",
        "3. The Bridge", "C. Mason", "4. The Years of the Flood, 1 to 5 of the Queen"]


def test_a_number_word_in_the_text_is_no_heading():
    """The contents must know the number and the title below it."""
    html = render_book_body(layout("## Contents\n\nThe Old Mill 3\nThe Long Road 4\nThe Bridge 5", f"## The Old Mill\n{LONG}",
                                   f"One\n\n## The Long Road\n{LONG}", f"## The Bridge\n{LONG}"))
    assert "<p>One</p>" in html


# ── Chapters that only the contents calls so (EB-472) ─────────────────────


def test_chapters_named_in_the_contents_only():
    got = levels("## Contents\n\nCHAPTER ONE\nThe Old Mill 3\nCHAPTER TWO\nThe Long Road 5\nCHAPTER THREE\nThe Bridge 7\n"
                 "CHAPTER FOUR\nThe Ferry 8\nNotes 9",
                 f"## The Old Mill\n{LONG}\n\n## The Wheel\n{LONG}", f"## The Long Road\n{LONG}\n\n## Tolls\n{LONG}",
                 f"## The Bridge\n{LONG}", f"## The Ferry\n{LONG}", "## Notes\n\nSmith, p. 4.")
    assert got == [(1, "The Old Mill"), (3, "The Wheel"), (1, "The Long Road"), (3, "Tolls"), (1, "The Bridge"),
                   (1, "The Ferry"), (1, "Notes")]


def test_chapters_named_in_the_contents_only_with_page_numbers():
    titles = "The Old Mill|The Long Road|The Bridge|The Ferry|The Tolls".split("|")
    pages = ["## Contents\n\n" + "\n".join(f"CHAPTER {n}\n{title} {6 * i + 1}" for i, (n, title) in enumerate(
        zip("ONE TWO THREE FOUR FIVE".split(), titles)))]
    for i, title in enumerate(titles):
        pages += [f"## {title}\n{LONG}\n\n{6 * i + 1}", f"{LONG}\n\n## The Wheel of {i + 3} Spokes\n{LONG}\n\n{6 * i + 2}"]
        pages += [f"{LONG}\n\n{6 * i + k}" for k in range(3, 7)]
    got = levels(*pages)
    assert [text for level, text in got if level == 1] == titles and all(level == 3 for level, text in got if "Wheel" in text)
    assert sum(linked for *_, linked in entries(*pages)) == 5


def test_parts_named_in_the_contents_only_stand_above_the_chapters():
    got = levels("## Contents\n\nPART ONE The Valley 2\nCHAPTER 1 The Old Mill 3\nCHAPTER 2 The Long Road 5\n"
                 "PART TWO The River 7\nCHAPTER 3 The Bridge 8",
                 "## The Valley", f"## The Old Mill\n{LONG}\n\n## The Wheel\n{LONG}", f"## The Long Road\n{LONG}",
                 "## The River", f"## The Bridge\n{LONG}")
    assert got == [(1, "The Valley"), (2, "The Old Mill"), (3, "The Wheel"), (2, "The Long Road"),
                   (1, "The River"), (2, "The Bridge")]


def test_a_part_that_prints_only_its_number_and_title():
    got = levels("## Contents\n\n*Foreword: On the Mills of the Valley* 1\nPART ONE THE VALLEY\n*One* The Old Mill 5\n*Two* The Long Road 9\n"
                 "PART TWO THE RIVER\n*Three* The Bridge 14\n*Four* The Ferry 18",
                 f"## On the Mills of the Valley\n{LONG}", "## I\n## THE VALLEY", f"## ⚡ 1 ⚡\n## The Old Mill\n{LONG}\n\n## *The Wheel*\n{LONG}",
                 f"## ⚡ 2 ⚡\n## The Long Road\n{LONG}", "## II\n## THE RIVER", f"## 3\n## The Bridge\n{LONG}",
                 f"## ⚡ 4 ⚡\n## The Ferry\n{LONG}")
    assert got == [(1, "On the Mills of the Valley"), (1, "I. The Valley"), (2, "1. The Old Mill"), (3, "The Wheel"),
                   (2, "2. The Long Road"), (1, "II. The River"), (2, "3. The Bridge"), (2, "4. The Ferry")]


def test_a_later_heading_with_the_title_of_a_chapter_stays_a_detail():
    got = levels("## Contents\n\nCHAPTER ONE\nThe Old Mill 3\nCHAPTER TWO\nThe Long Road 5\nCHAPTER THREE\nThe Bridge 7\n"
                 "CHAPTER FOUR\nThe Ferry 9\nCHAPTER FIVE\nThe Tolls 11",
                 f"## The Old Mill\n{LONG}", f"## The Long Road\n{LONG}\n\n## The Old Mill\n{LONG}", f"## The Bridge\n{LONG}",
                 f"## The Ferry\n{LONG}", f"## The Tolls\n{LONG}")
    assert got == [(1, "The Old Mill"), (1, "The Long Road"), (3, "The Old Mill"), (1, "The Bridge"), (1, "The Ferry"),
                   (1, "The Tolls")]


# ── Edited collections: a title, a subtitle and an author to every chapter ─


COLLECTION = (
    "## Contents\n\nPart I: The Valley\n1. The Old Mill: Its Builders and Owners, 21\n*Anna Reed*\n2. The Long Road, 23\n*John Marsh*",
    "vi CONTENTS\n\nPart II: The River\n3. The Bridge: A Study in Stone, 27\n*Mary Field*\n4. The Ferry, 29\n*Tom Barley*\n"
    "Index of Places, 31",
    "## Part I\n## The Valley",
    f"## 1\n## The Old Mill\n### Its Builders and Owners\n*Anna Reed*\n\n{LONG}",
    f"{LONG}\n\n22",
    f"## Two\n## The Long Road\n*John Marsh*\n\n{LONG}",
    f"{LONG}\n\n## The Old Mill and Its Builders\n\n{LONG}\n\n24",
    "## Part II\n## The River",
    f"## 3\n## The Bridge\nA Study in Stone\n*Mary Field*\n\n{LONG}",
    f"{LONG}\n\n28",
    f"## 4\n## The Ferry\n*Tom Barley*\n\n{LONG}",
    f"{LONG}\n\n30",
    "## Index of Places\n\nMill, 21\nRoad, 23\n\n31",
)


def collection_headings():
    return [(b.level, b.text) for b in layout(*COLLECTION).blocks if b.kind == "heading"]


def test_an_authors_name_is_not_part_of_the_entry_for_the_index():
    listed = [text for _, text, _ in entries(*COLLECTION)]
    assert "Tom Barley" in listed and "Index of Places" in listed


def test_the_running_head_of_the_contents_is_no_entry():
    listed = [text for _, text, _ in entries(*COLLECTION)]
    assert "John Marsh" in listed and not any("CONTENTS" in text for text in listed)


def test_a_title_that_wraps_before_a_word_like_notes_is_one_entry():
    pages = ("## Contents\n\n1. The Old Mill 5\n2. The River and the\nNotes of a Ferryman 7\n3. The Bridge 9",
             f"## 1. The Old Mill\n{LONG}", f"## 2. The River and the Notes of a Ferryman\n{LONG}", f"## 3. The Bridge\n{LONG}")
    assert "2. The River and the Notes of a Ferryman" in [text for _, text, _ in entries(*pages)]


def test_an_entry_with_a_subtitle_leads_to_the_heading_with_its_number():
    leads = {text: linked for _, text, linked in entries(*COLLECTION)}
    assert leads["1. The Old Mill: Its Builders and Owners"] and leads["3. The Bridge: A Study in Stone"]


def test_a_chapter_is_a_chapter_with_or_without_its_subtitle():
    found = {text: level for level, text in collection_headings()}
    assert [found[t] for t in ("1. The Old Mill", "Two. The Long Road", "3. The Bridge", "4. The Ferry")] == [2, 2, 2, 2]


def test_a_section_with_the_words_of_a_chapter_title_stays_below_it():
    assert (3, "The Old Mill and Its Builders") in collection_headings()


def test_the_index_stays_a_heading_of_the_first_level():
    assert (1, "Index of Places") in collection_headings()


def test_the_number_of_the_first_chapter_does_not_run_on_from_the_page_before():
    pages = ("## Contents\n\nSection I\nThe Valley\nOne\nThe Old Mill 5\nTwo\nThe Long Road 9\nSection II\nThe River\nThree\nThe Wheel 12",
             "## Section I\n## The Valley\nFrom the first settlers until about 1869", "", f"One\n## The Old Mill\n{LONG}",
             f"Two\n## The Long Road\n{LONG}", "## Section II\n## The River", f"Three\n## The Wheel\n{LONG}")
    assert (2, "One. The Old Mill") in levels(*pages)


def test_a_lone_figure_above_a_title_the_contents_does_not_number_goes_on_with_the_text():
    html = render_book_body(layout(f"## The Old Mill\n{LONG}\n\nThe miller paid the toll in the year", f"1869\n## The Long Road\n{LONG}",
                                   f"{LONG}\n\nThe ferryman counted the boats and there were", f"22\n## The Bridge\n{LONG}"))
    assert "there were 22" in re.sub(r"<[^>]+>", "", html)


def test_the_page_header_of_a_part_is_no_heading_on_its_last_page():
    text = f"{LONG} " * 3
    pages = ["## Contents\n\nPart I: The Lower Valley\n1. The Old Mill, 1\nPart II: The Upper River\n2. The Bridge, 47",
             "## Part I\n## The Lower Valley", f"1\n## The Old Mill\n{text}"]
    pages += [f"{n} THE LOWER VALLEY\n\n{text}" if n in (6, 12, 18, 24) else
              f"THE OLD MILL {n}\n\n{text}" if n % 6 == 3 else text for n in range(2, 40)]
    pages += [f"{text}\n\n## NOTES\n\n1. A mill book of the year.\n2. A road book of the year."] + [
        f"## THE LOWER VALLEY\n\n3. {LONG} {LONG}\n4. {LONG} {LONG}",
        "## Part II\n## The Upper River", f"2\n## The Bridge\n{text}"]
    assert [t for _, t in levels(*pages) if "Lower" in t or "LOWER" in t] == ["Part I. The Lower Valley"]


def test_a_chapter_with_the_title_of_an_earlier_section_is_a_heading():
    """That section's header stood on two pages, and the chapter's stands on its own pages."""
    text = f"{LONG} " * 3
    pages = ["## Contents\n\n1. The Old Mill, 1\n2. The Long Road, 21\n3. The Bridge, 41"]
    pages += [f"## 1. The Old Mill\n{text}\n\n1"] + [f"THE BRIDGE {n}\n\n{text}" if n in (5, 7) else f"{text}\n\n{n}" for n in range(2, 21)]
    pages += [f"## 2. The Long Road\n{text}\n\n21"] + [f"{text}\n\n{n}" for n in range(22, 41)]
    pages += [f"## THE BRIDGE\n\n{text}\n\n41"] + [f"THE BRIDGE {n}\n\n{text}" if n % 2 else f"{text}\n\n{n}" for n in range(42, 50)]
    assert "The Bridge" in [text for _, text in levels(*pages)]


def test_a_title_that_the_contents_gives_to_every_part_is_a_heading_every_time():
    parts = list(zip("I II III IV V VI".split(), "Valley River Mill Bridge Road Ferry".split()))
    pages = ["## Contents\n\n" + "\n".join(f"Part {n}: The {name}, {10 * i + 1}\nCommentary, {10 * i + 6}" for i, (n, name) in enumerate(parts))]
    for i, (n, name) in enumerate(parts):
        pages += [f"## Part {n}\n## The {name}"] + [f"{LONG}\n\n{10 * i + k}" for k in range(2, 6)]
        pages += [f"## COMMENTARY\n\n{LONG}\n\n{10 * i + 6}"] + [f"{LONG}\n\n{10 * i + k}" for k in range(7, 11)]
    assert sum(text.lower() == "commentary" for _, text in levels(*pages)) == 6


# ── What the rules must leave alone ───────────────────────────────────────


def numbered(first, *texts):
    """Pages with their printed number at the foot."""
    return [f"{text}\n\n{n}" for n, text in enumerate(texts, first)]


def test_a_number_word_of_two_words_is_read_whole():
    assert _structure("Chapter Twenty-one. The Old Mill") == ("chapter", 21, "The Old Mill")


@pytest.mark.parametrize("above, below", [
    ("4. The Years of the Flood, 1 to", "5 of the Queen"), ("4. The Boats, the Nets,", "5 Oars and a Sail"),
    ("4. The Laws that were made", "5 of them by night"), ("4. The Murder at Number", "12 Elm Street"),
    ("4. The House Where", "I Was Born")])
def test_a_title_that_wraps_before_a_number_is_one_entry(above, below):
    got = entries(f"## Contents\n\n1. The Old Mill 5\n2. The Long Road 9\n3. The Bridge 21\n{above}\n{below} 30\n5. The Ferry 41", LONG)
    assert [text for _, text, _ in got][3:] == [f"{above} {below}", "5. The Ferry"]


def test_a_chapter_number_above_an_introduction_belongs_to_it():
    got = entries("## Contents\n\nOne\nIntroduction to the Mill 5\nTwo\nThe Long Road 9\nThree\nThe Bridge 21", LONG)
    assert [text for _, text, _ in got] == ["One. Introduction to the Mill", "Two. The Long Road", "Three. The Bridge"]


def test_a_title_may_begin_with_the_next_number_of_the_count():
    got = entries("## Contents\n\nOne\nTwo Brothers 5\nTwo\nThe Long Road 9\nThree\nThe Bridge 21\nFour\nThe Ferry 30", LONG)
    assert [text for _, text, _ in got] == ["One. Two Brothers", "Two. The Long Road", "Three. The Bridge", "Four. The Ferry"]


def test_numbers_that_begin_again_in_every_part():
    got = entries("## Contents\n\nPart I: The Valley\n1. The Old Mill 5\n2. The Long Road 9\nPart II: The River\n1. The Bridge 21\n"
                  "2. The Ferry 30", LONG)
    assert [text for _, text, _ in got] == ["Part I: The Valley", "1. The Old Mill", "2. The Long Road", "Part II: The River",
                                            "1. The Bridge", "2. The Ferry"]


def test_a_second_volume_goes_on_with_the_count_of_the_first():
    got = levels("## Contents\n\nSection IV\nThe Valley\nTen\nThe Old Mill 5\nEleven\nThe Long Road 9\nSection V\nThe River\n"
                 "Twelve\nThe Bridge 21\nThirteen\nThe Ferry 30\nFourteen\nThe Tolls 41",
                 "## Section IV\n## The Valley", f"Ten\n## The Old Mill\n{LONG}", f"Eleven\n## The Long Road\n{LONG}",
                 "## Section V\n## The River", f"Twelve\n## The Bridge\n{LONG}", f"Thirteen\n## The Ferry\n{LONG}",
                 f"Fourteen\n## The Tolls\n{LONG}")
    assert got == [(1, "Section IV. The Valley"), (2, "Ten. The Old Mill"), (2, "Eleven. The Long Road"), (1, "Section V. The River"),
                   (2, "Twelve. The Bridge"), (2, "Thirteen. The Ferry"), (2, "Fourteen. The Tolls")]


def test_titles_that_only_begin_with_a_number_stay_as_printed():
    titles = ["Three Brothers", "Nine Elms", "The Ferry", "Two Roads", "Forty Days"]
    got = entries("## Contents\n\n" + "\n".join(f"{t} {5 * n}" for n, t in enumerate(titles, 1)), LONG)
    assert [text for _, text, _ in got] == titles


def test_numbered_details_of_sections_below_chapters_stay_details():
    got = entries("## Contents\n\nCHAPTER I. The Valley 3\n§ 1. Of Mills 3\n1. The Old Mill 3\n2. The Wheel 4\n§ 2. Of Roads 5\n"
                  "3. The Long Road 5\nCHAPTER II. The River 6\n§ 3. Of Bridges 6\n4. The Bridge 6", LONG)
    assert [css for css, _, _ in got] == ["", "contents-section", "contents-sub", "contents-sub", "contents-section", "contents-sub",
                                          "", "contents-section", "contents-sub"]


def test_numbered_appendices_after_the_sections_make_no_parts_of_them():
    got = entries("## Contents\n\nSection I. Of Mills 3\nSection II. Of Roads 9\nSection III. Of Bridges 15\n1. A Table of Tolls 21\n"
                  "2. A Table of Boats 22\n3. A Table of Wheels 23", LONG)
    assert [text for _, text, _ in got][:3] == ["§ I. Of Mills", "§ II. Of Roads", "§ III. Of Bridges"]


def test_a_section_with_its_title_and_page_below_it():
    got = entries("## Contents\n\n## Section I\nThe Valley 3\nOne\nThe Old Mill 5\nTwo\nThe Long Road 9\n## Section II\nThe River 19\n"
                  "Three\nThe Bridge 21", LONG)
    assert [text for _, text, _ in got] == ["Section I. The Valley", "One. The Old Mill", "Two. The Long Road", "Section II. The River",
                                            "Three. The Bridge"]


def test_sections_below_parts_are_no_parts():
    got = levels("## Contents\n\nPart I. The Valley 3\n§ 1. The Old Mill 3\n§ 2. The Long Road 4\nPart II. The River 6\n§ 3. The Bridge 6",
                 f"## Part I. The Valley\n{LONG}\n\n## § 1. The Old Mill\n{LONG}", f"## § 2. The Long Road\n{LONG}",
                 f"## Part II. The River\n{LONG}\n\n## § 3. The Bridge\n{LONG}")
    assert [level for level, _ in got] == [1, 3, 3, 1, 3]


def test_sections_that_only_the_text_has_are_no_parts():
    got = levels("## Contents\n\nPart I. The Valley 3\nPart II. The River 6\nPart III. The Hills 9",
                 f"## Part I. The Valley\n{LONG}\n\n## § 1. The Old Mill\n{LONG}", f"## § 2. The Long Road\n{LONG}",
                 f"## Part II. The River\n{LONG}\n\n## § 3. The Bridge\n{LONG}", f"## Part III. The Hills\n{LONG}")
    assert [level for level, _ in got] == [1, 3, 3, 1, 3, 1]


def test_a_chapter_whose_entry_has_a_misread_page_keeps_its_level():
    pages = ["## Contents\n\nPart I. The Valley 1\nThe Old Mill 2\nThe Long Road 25\nPart II. The River 7\nThe Bridge 8\nThe Ferry 10"]
    pages += numbered(1, "## Part I. The Valley", f"## The Old Mill\n{LONG}", LONG, LONG, f"## The Long Road\n{LONG}", LONG,
                      "## Part II. The River", f"## The Bridge\n{LONG}", LONG, f"## The Ferry\n{LONG}", *[LONG] * 20)
    assert (2, "The Long Road") in levels(*pages)


def test_a_second_introduction_keeps_its_level():
    got = levels("## Contents\n\nIntroduction 2\nThe Old Mill 3\nThe Long Road 4\nThe Bridge 5\nThe Ferry 6",
                 f"## Introduction\n{LONG}", f"## The Old Mill\n{LONG}", f"## The Long Road\n{LONG}\n\n## Introduction\n{LONG}",
                 f"## The Bridge\n{LONG}", f"## The Ferry\n{LONG}")
    assert [level for level, text in got if text == "Introduction"] == [1, 1]


def test_a_short_heading_is_not_the_title_that_begins_with_its_word():
    pages = ["## Contents\n\nThe Old Mill 1\nNotes on the Ferry and Its Men 6\nThe Bridge 9\nThe Tolls 12\nThe Weir 15"]
    pages += numbered(1, f"## The Old Mill\n{LONG}", LONG, LONG, LONG, f"{LONG}\n\n## Notes\n\n{LONG}",
                      f"## Notes on the Ferry and Its Men\n{LONG}", LONG, LONG, f"## The Bridge\n{LONG}", LONG, LONG,
                      f"## The Tolls\n{LONG}", LONG, LONG, f"## The Weir\n{LONG}", LONG)
    html = render_book_body(layout(*pages))
    target = re.search(r'href="#(sec_\d+)"[^>]*>Notes on the Ferry', html).group(1)
    assert re.search(rf'id="{target}"[^>]*>Notes on the Ferry', html)


def test_without_a_page_a_title_is_not_found_by_its_first_words():
    html = render_book_body(layout("## Contents\n\nThe Old Mill\nThe Long Road and the People of the Upper Valley\nThe Bridge\nThe Ferry\nThe Tolls",
                                   f"## The Old Mill\n{LONG}\n\n## The Long Road\n{LONG}",
                                   f"## The Long Road and the People of the Upper Valley\n{LONG}", f"## The Bridge\n{LONG}",
                                   f"## The Ferry\n{LONG}", f"## The Tolls\n{LONG}"))
    target = re.search(r'href="#(sec_\d+)"[^>]*>The Long Road and', html).group(1)
    assert re.search(rf'id="{target}"[^>]*>The Long Road and', html)


def test_a_first_chapter_that_is_called_introduction():
    pages = ["## Contents\n\nPART ONE The Valley 1\nCHAPTER ONE\nIntroduction 2\nCHAPTER TWO\nThe Long Road 5\nPART TWO The River 7\n"
             "CHAPTER THREE\nThe Bridge 8"]
    pages += numbered(1, "## The Valley", f"## Introduction\n{LONG}", LONG, LONG, f"## The Long Road\n{LONG}", LONG, "## The River",
                      f"## The Bridge\n{LONG}", LONG)
    assert levels(*pages) == [(1, "The Valley"), (2, "Introduction"), (2, "The Long Road"), (1, "The River"), (2, "The Bridge")]


def test_an_introduction_to_a_part_is_not_the_title_of_the_part():
    got = entries("## Contents\n\nPART ONE\nIntroduction 2\nThe Old Mill 5\nPART TWO\nIntroduction 8\nThe Bridge 12", LONG)
    assert [text for _, text, _ in got].count("Introduction") == 2


def test_an_index_below_a_chapter_without_a_title_is_not_its_title():
    got = entries("## Contents\n\nCHAPTER ONE 2\nCHAPTER TWO 5\nCHAPTER THREE 8\nIndex 12", LONG)
    assert [text for _, text, _ in got] == ["Chapter One", "Chapter Two", "Chapter Three", "Index"]


def test_a_title_of_every_part_that_is_also_its_page_header():
    parts = list(zip("I II III IV V VI".split(), "Valley River Mill Bridge Road Ferry".split()))
    pages = ["## Contents\n\n" + "\n".join(f"Part {n}: The {name}, {20 * i + 1}\nCommentary, {20 * i + 4}" for i, (n, name) in enumerate(parts))]
    for i, (n, name) in enumerate(parts):
        at = 20 * i
        pages += [f"## Part {n}\n## The {name}"] + numbered(at + 2, LONG, LONG) + [f"## COMMENTARY\n\n{LONG}\n\n{at + 4}"]
        pages += [f"COMMENTARY {at + k}\n\n{LONG}" if k % 2 else f"{at + k} THE BOOK OF THE {name.upper()}\n\n{LONG}" for k in range(5, 12)]
        pages += numbered(at + 12, *[LONG] * 9)
    assert sum(text.lower() == "commentary" for _, text in levels(*pages)) == 6
