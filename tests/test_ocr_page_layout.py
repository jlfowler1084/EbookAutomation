"""EB-412: page layout of a whole book read by vision OCR.

Every text here is invented. The shapes (headers with and without numbers, signature letters,
hard-wrapped pages, notes in two notations) are the ones a real 458-page scan produced.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from ocr_page_layout import layout_book, render_book_body  # noqa: E402


def book(*pages, start=1):
    """Join raw page texts the way the OCR step does."""
    return "\n\n".join(f"<<PAGE:{n}>>\n{text}" for n, text in enumerate(pages, start))


def html_of(*pages, start=1):
    return render_book_body(layout_book(book(*pages, start=start)))


def headings(html):
    return [(m.group(1), re.sub(r"<[^>]+>", "", m.group(2)))
            for m in re.finditer(r"<(h[1-6])\b[^>]*>(.*?)</\1>", html, re.S)]


def paragraphs(html):
    return [re.sub(r"<[^>]+>", "", p).strip() for p in re.findall(r"<p\b[^>]*>(.*?)</p>", html, re.S)]


BODY = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")


def numbered_pages(header, count, first_printed=11, style="{n} *{h}*"):
    """Body pages that all carry the same header with their printed page number."""
    return [f"{style.format(n=first_printed + i, h=header)}\n\n{BODY}" for i in range(count)]


# ── Page headers ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("head", [
    "12 *The Old Mill.*",
    "*The Old Mill.* 12",
    "12\n## *The Old Mill.*",
    "## *The Old Mill.*\n\n12",
    "## The Old Mill.",
    "The Old Mill.",
    "I2\n*The Old Mill.*",
])
def test_a_page_header_is_neither_a_heading_nor_a_line_of_text(head):
    pages = numbered_pages("The Old Mill.", 5, first_printed=9)
    pages[3] = f"{head}\n\n{BODY}"
    html = html_of(*pages)
    assert headings(html) == []
    assert not [p for p in paragraphs(html) if "Old Mill" in p]
    assert "I2" not in html


def test_header_directly_followed_by_text_leaves_the_text():
    pages = numbered_pages("The Old Mill.", 5)
    pages[2] = "*The Old Mill.*\n13\nposes of the miller were never recorded by anyone in the parish books."
    html = html_of(*pages)
    assert "poses of the miller were never recorded" in html
    assert headings(html) == []


def test_a_header_seen_once_is_dropped_when_it_carries_the_expected_page_number():
    pages = numbered_pages("The Old Mill.", 6)
    pages[4] = f"*of the Parish Accounts.* 15\n\n{BODY}"
    html = html_of(*pages)
    assert "Parish Accounts" not in html


def test_a_header_that_cuts_a_sentence_is_dropped():
    pages = numbered_pages("The Old Mill.", 6)
    pages[2] = "13 *The Old Mill.*\n\nThe miller answered that he had never seen the book which the"
    pages[3] = "## *Parish Accounts*\n\nclerk was holding up before the whole of the meeting that night."
    html = html_of(*pages)
    assert "Parish Accounts" not in html
    assert "the book which the clerk was holding" in re.sub(r"<[^>]+>", "", html)


def reprinted_paper(count=10):
    """A paper reprinted in a collection (EB-432): the collection's first page gives its title in small letters; the
    paper's own pages carry its title in capitals, beside the page number on even pages and over it on odd ones."""
    pages = [f"## The old mills of York (1876)\n\nJohn Smith\n\n{BODY}"]
    for n in range(422, 421 + count):
        head = f"{n} THE OLD MILLS OF YORK." if n % 2 == 0 else f"THE OLD MILLS OF YORK.\n{n}"
        pages.append(f"{head}\n\n{BODY}")
    return pages


def test_a_header_in_capitals_over_its_page_number_goes_when_the_page_goes_on_with_a_capital():
    pages = reprinted_paper()
    pages[5] = f"426 THE OLD MILLS OF YORK.\n\n{BODY}\n\nThe miller sold his corn to the family of"
    pages[6] = f"THE OLD MILLS OF YORK.\n427\n\nSmith, who kept the bridge and the toll that went with it.\n\n{BODY}"
    html = html_of(*pages)
    text = re.sub(r"<[^>]+>", "", html)
    assert "OLD MILLS" not in html and not re.search(r">\s*42\d\s*<", html)
    assert "the family of Smith, who kept the bridge" in text
    assert [text for _, text in headings(html)] == ["The old mills of York (1876)"]


@pytest.mark.parametrize("in_capitals, in_small_letters, header", [
    (0, 8, False), (4, 4, False), (5, 3, True), (8, 0, True)])
def test_a_line_in_capitals_over_its_page_number_is_a_header_when_most_pages_print_it_in_capitals(
        in_capitals, in_small_letters, header):
    """EB-432: the line is the title the other pages repeat only while at most half of them print it in capitals. It is
    the first of them: a later one repeats it, whatever its letters (EB-469)."""
    styles = ["{n} THE OLD MILLS OF YORK."] * in_capitals + ["{n} *The Old Mills of York.*"] * in_small_letters
    pages = [f"{style.format(n=422 + i)}\n\n{BODY}" for i, style in enumerate(styles)]
    pages.insert(0, f"THE OLD MILLS OF YORK.\n421\n\n{BODY}")
    html = html_of(*pages)
    assert ("OLD MILLS" not in html) == header


def test_a_title_in_capitals_before_headers_in_capitals_stays_a_heading():
    pages = reprinted_paper()[1:]
    pages[0] = f"## THE OLD MILLS OF YORK.\n\n{BODY}"
    pages[4] = f"## THE OLD MILLS OF YORK.\n\n{BODY}"     # a header whose number the OCR left out (EB-469)
    html = html_of(*pages)
    assert [text for _, text in headings(html)] == ["The Old Mills of York"]


def test_misread_header_is_still_recognised():
    pages = numbered_pages("The Old Mill.", 6)
    pages[3] = f"*Thc Old Mili.*\n\n{BODY}"
    html = html_of(*pages)
    assert "Mili" not in html


def test_a_chapter_title_that_later_pages_repeat_as_a_header_stays_a_heading():
    pages = [f"## CHAPTER II.\n\n## THE OLD MILL.\n\n{BODY}"] + numbered_pages("The Old Mill.", 5, first_printed=2)
    html = html_of(*pages)
    assert headings(html) == [("h1", "Chapter II. The Old Mill")]


def test_a_section_heading_under_the_page_header_stays():
    pages = numbered_pages("The Old Mill.", 6)
    pages[3] = f"*The Bridge.* 14\n\nIt was sold.\n\n## § II.—*The Bridge.*\n\n{BODY}"
    pages[4] = f"## *The Bridge.*\n\n{BODY}"
    html = html_of(*pages)
    assert [text for _, text in headings(html)] == ["§ II.—The Bridge"]


def test_chapter_number_equal_to_the_page_number_is_not_a_header():
    pages = [f"{BODY}\n\n{n}" for n in range(1, 8)]
    pages[4] = f"## CHAPTER 5\n\n{BODY}\n\n5"
    html = html_of(*pages)
    assert [text for _, text in headings(html)] == ["Chapter 5"]


# ── Foot of the page ──────────────────────────────────────────────────────


@pytest.mark.parametrize("mark", ["B", "*b*", "d.", "184\nA", "2 C", "Digitized by Google"])
def test_printers_marks_at_the_foot_are_dropped(mark):
    pages = numbered_pages("The Old Mill.", 5)
    pages[1] = pages[1] + f"\n\n{mark}"
    html = html_of(*pages)
    expected = html_of(*numbered_pages("The Old Mill.", 5))
    assert html == expected


def test_page_numbers_at_the_foot_are_dropped():
    html = html_of(*[f"{BODY}\n\n{n}" for n in range(21, 27)])
    assert paragraphs(html) == [BODY] * 6


# ── Joining across page turns ─────────────────────────────────────────────


def joined(first, second, vocabulary=""):
    pages = numbered_pages("The Old Mill.", 6)
    pages[0] += f"\n\n{vocabulary}" if vocabulary else ""
    pages[2] = f"13 *The Old Mill.*\n\n{first}"
    pages[3] = f"*The Old Mill.* 14\n\n{second}"
    return re.sub(r"<[^>]+>", "", html_of(*pages))


def test_a_word_split_by_the_page_turn_is_whole_again():
    assert "by the authority of the parish." in joined("It was done by the autho-", "rity of the parish.")


def test_a_hyphen_that_belongs_to_the_word_is_kept():
    text = joined("They spoke of self-", "government in the valley.", "The word self-government was new to them.")
    assert "spoke of self-government in" in text


def test_a_word_split_inside_italics():
    pages = numbered_pages("The Old Mill.", 6)
    pages[2] = "13 *The Old Mill.*\n\nHe quoted the *Chroni-*"
    pages[3] = "*The Old Mill.* 14\n\n*cles* of the parish."
    html = html_of(*pages)
    assert re.sub(r'<a id="[^"]*"></a>', "", html).count("<em>Chronicles</em> of the parish.") == 1


def test_a_sentence_split_by_the_page_turn_is_one_paragraph():
    html = html_of("First the road was closed, and then the", "bridge fell into the river below.")
    assert paragraphs(html) == ["First the road was closed, and then the bridge fell into the river below."]


def test_a_finished_paragraph_is_not_joined_to_the_next_page():
    assert paragraphs(html_of("The road was closed.", "The bridge fell.")) == ["The road was closed.",
                                                                                "The bridge fell."]


def test_a_sentence_is_joined_over_a_blank_page():
    assert paragraphs(html_of("The road and the", "", "bridge fell.")) == ["The road and the bridge fell."]


def test_every_page_keeps_one_marker():
    html = html_of("The road and the", "", "bridge fell.", "Then it rained.")
    assert re.findall(r'id="page_(\d+)"', html) == ["1", "2", "3", "4"]


def test_hard_wrapped_lines_become_one_paragraph_without_stray_hyphens():
    page = ("The mill stood by the river for a hundred years and no-\n"
            "body in the valley could say who had built it, though\n"
            "some held that it was older than the bridge.\n"
            "The miller kept his own counsel in the matter and would\n"
            "not be drawn by anyone.")
    assert paragraphs(html_of(page)) == [
        "The mill stood by the river for a hundred years and nobody in the valley could say who had built it, "
        "though some held that it was older than the bridge.",
        "The miller kept his own counsel in the matter and would not be drawn by anyone."]


def test_long_lines_are_separate_paragraphs():
    assert paragraphs(html_of(f"{BODY}\n{BODY}")) == [BODY, BODY]


def test_a_short_capitalised_line_is_not_a_heading():
    html = html_of("It would indeed surprise us how Martin\ncame to own the mill at all.")
    assert headings(html) == []
    assert paragraphs(html) == ["It would indeed surprise us how Martin came to own the mill at all."]


# ── Headings ──────────────────────────────────────────────────────────────


def test_headings_carry_no_markup_and_nest():
    html = html_of(f"## *PREFACE.*\n\n{BODY}", f"## CHAPTER I.\n\n## THE MILL.\n\n## § I.—*The River.*\n\n{BODY}",
                   f"## § II.—*The Bridge.*\n\n{BODY}", f"## CHAPTER II.\n\n## THE ROAD.\n\n{BODY}")
    assert headings(html) == [("h1", "Preface"), ("h1", "Chapter I. The Mill"), ("h2", "§ I.—The River"),
                              ("h2", "§ II.—The Bridge"), ("h1", "Chapter II. The Road")]
    assert "*" not in html


def test_a_section_title_left_in_the_text_becomes_a_heading():
    html = html_of(f"## CHAPTER I.\n\n## THE MILL.\n\n{BODY}\n\n§ I.—*The River.*\n\n{BODY}")
    assert ("h2", "§ I.—The River") in headings(html)


def test_a_sentence_that_mentions_a_section_is_not_a_heading():
    html = html_of(f"{BODY}\n\n§ 4 of the statute says that the miller pays for the bridge and for the road as well.")
    assert headings(html) == []


def test_a_title_page_gives_no_headings():
    html = html_of("## THE OLD MILL\n\n## BY A MILLER\n\nLONDON\n1870", f"## PREFACE.\n\n{BODY}")
    assert headings(html) == [("h1", "Preface")]
    assert "THE OLD MILL" in html


def test_chapter_numerals_stay_in_capitals():
    html = html_of(f"## CHAPTER III.\n\n## THE MILL.\n\n{BODY} See vol. iii. of the parish book, and iii. again.")
    assert headings(html) == [("h1", "Chapter III. The Mill")]


def test_a_publishers_page_with_dotted_lines_gives_no_headings():
    html = html_of("## THE MILL", "## PRINTERS\n\n**London** . . . . . . *River Place.*\n**Oxford** . . . . . . *High Street.*\n"
                   "**York** . . . . . . *Mill Street.*\n**Bath** . . . . . . *Long Street.*", f"## PREFACE.\n\n{BODY}")
    assert headings(html) == [("h1", "Preface")]
    assert ". . ." not in html


def test_printers_imprint_at_the_end_is_not_a_heading():
    html = html_of(f"## CHAPTER I.\n\n{BODY}", "## OXFORD: A. PRINTER,\nPRINTER TO THE PARISH.")
    assert headings(html) == [("h1", "Chapter I")]


def test_a_title_repeated_before_the_text_starts_is_one_heading():
    html = html_of(f"## PREFACE.\n\n{BODY}", "## INTRODUCTION.", "", f"## INTRODUCTION.\n\n{BODY}")
    assert [text for _, text in headings(html)] == ["Preface", "Introduction"]


def test_raw_tags_never_reach_the_reader():
    html = html_of("<table><tr><td>Flour</td><td>12</td></tr><tr><td>Bran</td><td>3</td></tr></table>")
    assert "&lt;" not in html
    assert "<td>Flour</td>" in html


def test_text_is_escaped():
    assert "Smith &amp; Son &lt;millers&gt;" in html_of("It was sold to Smith & Son <millers> in the spring of the year.")


def test_a_hyphen_from_a_line_end_kept_inside_a_line_is_taken_out():
    html = html_of("There was a contro-versy about the mill, and the contro-versy was long.",
                   "The controversy had no end, and no controversy ever had.", "Every controversy ends.")
    text = " ".join(paragraphs(html))
    assert "contro-versy" not in text and text.count("controversy") == 5


def test_a_bare_ending_after_a_hyphen_is_part_of_the_word():
    html = html_of("The council made a resolu-tion about the mill. He was a fire-ment of sorts; the fire was out.")
    assert "a resolution about the mill" in html and "fire-ment" in html


@pytest.mark.parametrize("kept,other", [
    ("to-day", "He came today. It was today."),             # both parts are words: two spellings, not a fault
    ("co-operate", "They cooperate. We cooperate."),
    ("Anglo-Saxon", "It was an AngloSaxon mill, an AngloSaxon bridge."),
])
def test_a_hyphen_that_belongs_to_the_word_stays(kept, other):
    html = html_of(f"He said {kept} in the mill, and to the miller a day was a day.", other)
    assert kept in html


TITLE_PAGE = "## THE OLD MILL\n## BY A NEIGHBOUR\n*SECOND EDITION*\nSMITH AND SON\n1870"


def display(html):
    return [re.sub(r"<[^>]+>", "", p) for p in re.findall(r'<p class="display">(.*?)</p>', html)]


def test_a_library_shelf_mark_on_the_title_page_is_not_part_of_the_book():
    html = html_of(f"{TITLE_PAGE}\n110 j 273", f"## PREFACE.\n\n{BODY}")
    assert display(html)[-1] == "1870"
    assert "273" not in re.sub(r"<[^>]+>", "", html)


def test_the_printers_imprint_behind_the_title_page_is_set_line_by_line():
    html = html_of(TITLE_PAGE, "LEEDS : T. MASON,\nPRINTER TO THE TOWN, AND TO THE COLLEGE.", f"## PREFACE.\n\n{BODY}")
    assert display(html)[-2:] == ["LEEDS : T. MASON,", "PRINTER TO THE TOWN, AND TO THE COLLEGE."]


# ── Notes ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("ref,note", [
    ("[^1]", "[^1]: See the parish book, p. 4."),
    ("[^1]", "[^1] See the parish book, p. 4."),
    ("¹", "¹ See the parish book, p. 4."),
    ("<sup>1</sup>", "[^1]: See the parish book, p. 4."),
    ("^1", "[^1] See the parish book, p. 4."),
    ("^1", "^1 See the parish book, p. 4."),
])
def test_a_note_is_linked_both_ways(ref, note):
    html = html_of(f"The mill was sold.{ref} Then it burned.\n\n{note}")
    target = re.search(r'id="(noteref_fn_1)"[^>]*href="#(footnote_fn_1)"', html)
    assert target, html
    assert 'id="footnote_fn_1"' in html and 'href="#noteref_fn_1"' in html
    assert "See the parish book, p. 4." in html
    assert "[^" not in html


def test_notes_do_not_stand_in_the_way_of_a_sentence():
    html = html_of("The mill was sold[^1] and the\n\n[^1]: See the parish book.", "bridge fell.")
    assert paragraphs(html)[0] == "The mill was sold1 and the bridge fell."


def test_each_page_restarts_its_note_numbers_but_the_section_counts_on():
    html = html_of("One.[^1] Two.[^2]\n\n[^1]: First.\n[^2]: Second.", "Three.[^1]\n\n[^1]: Third.",
                   f"## CHAPTER II.\n\nFour.[^1]\n\n[^1]: Fourth.")
    refs = re.findall(r'<a id="noteref_fn_\d+"[^>]*>(\d+)</a>', html)
    assert refs == ["1", "2", "3", "1"]
    assert html.index("Third.") < html.index("Chapter II") < html.index("Fourth.")


def test_a_note_that_runs_on_to_the_next_page_is_one_note():
    html = html_of("The mill was sold.[^1]\n\n[^1]: The book says that it was let to a",
                   "The bridge fell.\n\ncousin of the miller for a year.")
    assert "let to a cousin of the miller for a year." in re.sub(r"<[^>]+>", "", html)
    assert paragraphs(html)[1] == "The bridge fell."


def test_a_carried_over_note_that_was_given_a_number_of_its_own_is_still_one_note():
    html = html_of("The mill was sold.[^1]\n\n[^1]: The book says that it was let to a cou-",
                   "The bridge fell.[^1]\n\n[^1]: sin of the miller for a year.\n[^1] See the parish book.")
    text = re.sub(r"<[^>]+>", "", html)
    assert "let to a cousin of the miller for a year." in text
    assert [p for p in paragraphs(html) if "parish book" in p] == ["2. See the parish book."]


def test_a_note_in_lower_case_after_a_finished_note_keeps_its_own_number():
    html = html_of("The mill was sold.[^1]\n\n[^1]: The book says so.",
                   "The bridge fell.[^1]\n\n[^1]: ibid. p. 4.")
    assert [p for p in paragraphs(html) if "ibid" in p] == ["2. ibid. p. 4."]


def test_a_note_that_breaks_off_after_an_abbreviation_is_carried_over():
    html = html_of("The mill was sold.[^1]\n\n[^1]: It was given by the vicar of St.",
                   "The bridge fell, and when the\n\nMartin's church. He took it for a year.", "miller came it was gone.")
    assert "vicar of St. Martin's church. He took it for a year." in re.sub(r"<[^>]+>", "", html)
    assert paragraphs(html)[1] == "The bridge fell, and when the miller came it was gone."


def test_the_rest_of_a_note_that_goes_on_with_a_capital_as_the_next_page_does():
    html = html_of("The mill was sold.[^1]\n\n[^1]: *Book of Mills* (York, 1583), p. 17; *Book of*",
                   "The bridge fell.[^1] In the valley, as late as 1713, Miller\n\n*Stones* (York, 1561), p. 171, and in "
                   "other places.\n\n[^1] See the parish book.", "**Andrews** of York sold the stones.")
    assert "p. 17; Book of Stones (York, 1561), p. 171, and in other places." in re.sub(r"<[^>]+>", "", html)
    assert paragraphs(html)[1] == "The bridge fell.2 In the valley, as late as 1713, Miller Andrews of York sold the stones."


def test_the_report_names_the_pages_where_a_paragraph_stops_in_mid_sentence():
    layout = layout_book(book("The mill was sold by the old\n\n* * *\n\nIt rained.", f"He said:\n\n“{BODY}”", "The End"))
    assert layout.report["broken_off_pages"] == []
    layout = layout_book(book("The bridge fell.", "The mill was sold by the old\n\nIt rained all day.", BODY))
    assert layout.report["broken_off_pages"] == [2]


def test_the_rest_of_a_note_set_straight_under_the_text_is_not_joined_to_it():
    long = BODY + " It was said in the valley that the whole of it had been let on the grada-"
    html = html_of("The mill was sold.[^1]\n\n[^1]: The book says that it was let by",
                   f"{long}\nthe miller, who had it from his father.", "tion of rents that his father had kept.")
    text = re.sub(r"<[^>]+>", "", html)
    assert "let on the gradation of rents that his father had kept." in text
    assert "let by the miller, who had it from his father." in text


def test_a_line_break_inside_a_sentence_is_no_note():
    long = BODY + " It was said in the valley that the whole of it had been let"
    html = html_of("The mill was sold.[^1]\n\n[^1]: The book says so.", f"{long}\nto the miller, who had it from his father.",
                   "He kept it for a year.")
    assert "had been let to the miller, who had it from his father." in re.sub(r"<[^>]+>", "", html)


def test_a_quotation_introduced_at_the_foot_of_a_page_starts_its_own_paragraph():
    html = html_of("In the parish book for that year of the great flood we read—", "“The mill was sold.”")
    assert len(paragraphs(html)) == 2


def test_text_after_a_note_in_the_middle_of_a_page_stays_text():
    html = html_of(f"The mill was sold.[^1]\n\n[^1]: See the book.\n\n*Sept.* 10, 1869.\n\n## PREFACE.\n\n{BODY}")
    assert [text for _, text in headings(html)] == ["Preface"]
    assert BODY in paragraphs(html)


def test_a_reference_without_a_note_is_left_as_plain_superscript():
    html = html_of("The mill was sold.[^3] Then it burned.")
    assert "<sup>3</sup>" in html
    assert "href" not in html


# ── Printed contents ──────────────────────────────────────────────────────

CONTENTS = ("## TABLE OF CONTENTS.\n\nPREFACE, . . . . . . . . . 1\n\n## CHAPTER I.\n\n## THE MILL.\n\nPAGE\n"
            "SECT. 1.—*The River*, . . . . . . 2\nSECT. 2.—*The Bridge and the*\n*Road*, . . . . . . 3")


def contents_book():
    return (CONTENTS, f"## PREFACE.\n\n{BODY}\n\n1",
            f"## CHAPTER I.\n\n## THE MILL.\n\n## § I.—*The River.*\n\n{BODY}\n\n2",
            f"## § II.—*The Bridge.*\n\n{BODY}\n\n3")


def test_the_printed_contents_becomes_a_list_of_links():
    html = html_of(*contents_book())
    assert ". . ." not in html
    entries = re.findall(r'<p class="contents-entry[^"]*"><a href="#([^"]+)">(.*?)</a></p>', html)
    assert [re.sub(r"<[^>]+>", "", text) for _, text in entries] == [
        "Preface", "Chapter I. The Mill", "§ 1.—The River", "§ 2.—The Bridge and the Road"]
    for target, _ in entries:
        assert f'id="{target}"' in html


def test_contents_lines_are_not_headings():
    html = html_of(*contents_book())
    assert [text for _, text in headings(html)] == ["Contents", "Preface", "Chapter I. The Mill", "§ I.—The River",
                                                    "§ II.—The Bridge"]


def test_the_report_compares_the_headings_with_the_printed_contents():
    layout = layout_book(book(*contents_book()))
    assert layout.report["contents_entries"] == 4
    assert layout.report["contents_matched"] == 4


def test_the_report_names_a_section_that_has_no_heading():
    pages = list(contents_book())
    pages[3] = f"{BODY}\n\n3"
    report = layout_book(book(*pages)).report
    assert report["contents_matched"] == 3


def test_a_contents_page_with_one_entry_is_still_contents():
    pages = list(contents_book())
    pages.insert(1, "viii\n## *Table of Contents.*\n\nPAGE\n\n**SECT. 3.**—*The Progress of the Mill in the Twelfth and Thir-*\n"
                    "*teenth Centuries*, . . . . . . 9")
    html = html_of(*pages)
    assert [text for _, text in headings(html)].count("Contents") == 1
    assert "Table of Contents" not in html
    assert "§ 3.—The Progress of the Mill in the Twelfth and Thirteenth Centuries" in html


def test_contents_with_sub_entries_and_a_chapter_title_that_carries_the_page():
    contents = ("## *TABLE OF CONTENTS.*\n\nPREFACE, . . . . . . i\nINTRODUCTION—\nHow the Mill was built, . . . 1\n"
                "(1.) The Wheel, . . . 1\n\n## CHAPTER I.\n\n**THE RIVER,** . . . . . 2\nThe “Ford,” . . . 2")
    pages = (contents, f"## PREFACE.\n\n{BODY}", f"## INTRODUCTION.\n\n{BODY}\n\n1",
             f"## CHAPTER I.\n\n## THE RIVER.\n\n{BODY}\n\n2", f"{BODY}\n\n3")
    layout = layout_book(book(*pages))
    entries = [(b.role, b.text) for b in layout.blocks if b.kind == "contents"]
    assert entries == [("matter", "PREFACE"), ("matter", "INTRODUCTION"), ("sub", "How the Mill was built"),
                       ("sub", "(1.) The Wheel"), ("chapter", "CHAPTER I. THE RIVER"), ("sub", "The “Ford”")]
    assert layout.report["contents_entries"] == layout.report["contents_matched"] == 3
    html = render_book_body(layout)
    assert '<a href="#page_4">The “Ford”</a>' in html
    assert ">Chapter I. The River</a>" in html


# ── Letters of another alphabet ───────────────────────────────────────────


def test_a_lookalike_letter_inside_a_latin_word_is_replaced():
    html = html_of("The mill\u0435r of Nov\u0430 said nothing about the sale of the mill that year. \u041c\u0438\u0440.")
    assert "The miller of Nova said" in html
    assert "\u041c\u0438\u0440." in html


# ── Pages that show part of another page ──────────────────────────────────


def test_text_showing_under_a_slip_is_not_given_twice():
    covered = "entertain opposite hopes of the mill and wish the parish to sell the bridge as soon as the winter is over"
    html = html_of(f"## PREFACE.\n\n{BODY}", f"## ERRATA.\n\nPage 4, for mill read hill.\n\n{covered}, and so",
                   f"## INTRODUCTION.\n\n{BODY} Others", f"{covered}, and so the matter rested for a year. {BODY}")
    text = re.sub(r"<[^>]+>", "", html)
    assert text.count("entertain opposite hopes") == 1
    assert "Others entertain opposite hopes" in text


# ── Nothing lost ──────────────────────────────────────────────────────────


def test_no_body_word_is_lost():
    pages = [f"{n} *The Old Mill.*\n\nParagraph {n} speaks of item{n} and of thing{n}.[^1]\n\n[^1]: Source{n}."
             for n in range(11, 31)]
    text = re.sub(r"<[^>]+>", " ", html_of(*pages))
    for n in range(11, 31):
        for word in (f"item{n}", f"thing{n}", f"Source{n}"):
            assert text.count(word) == 1
