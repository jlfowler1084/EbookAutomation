"""EB-482: the printed lines of a paragraph stay together, and pieces of the text are no headings.

The extractor started a paragraph wherever the type changed from one line to the next, and took the pieces for
headings. The rules for lines are in ``tools/printed_lines.py`` (tests/test_printed_lines.py). Here invented books go
through the extractor, and invented paragraphs through the three steps that follow: the one that joins a sentence over a
page turn, the one that makes headings, and the one that links footnotes.
"""

import re
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

LEFT, RIGHT, PITCH = 72, 523, 14           # the page is 595 pt wide: a full line has its middle in the page's middle
PLAIN, BOLD, ITALIC = "tiro", "tibo", "tiit"
TEXT = ("the mill stood by the river for a hundred years and nobody in the valley could say who had built it, or why "
        "the bridge beside it was so much older than the road that led there from the hills ").split()


def _quiet(*_args, **_kw):
    pass


def _put(page, y, text, font=PLAIN, size=11, x0=LEFT, x1=None):
    """A line of print; with x1 it is stretched to that edge, as a full line is."""
    stretch = 1 if x1 is None else (x1 - x0) / fitz.get_text_length(text, fontname=font, fontsize=size)
    page.insert_text((x0, y), text, fontsize=size, fontname=font, morph=(fitz.Point(x0, y), fitz.Matrix(stretch, 1)))


def _paragraph(page, y, first, lines=5, last="and so it was.", size=11, fonts=(), pitch=PITCH):
    """``lines`` full lines from the word ``first`` on, then a short last line."""
    words = [first, *TEXT * 9]
    for i in range(lines):
        _put(page, y + i * pitch, " ".join(words[i * 15:(i + 1) * 15]), dict(fonts).get(i, PLAIN), size, x1=RIGHT)
    _put(page, y + lines * pitch, last, size=size)
    return y + (lines + 2) * pitch


def _book(path, build=None, pages=4):
    doc = fitz.open()
    for n in range(pages):
        page, y = doc.new_page(), 90
        for k in range(4):
            y = _paragraph(page, y, f"Paragraph{n}{k}")
    if build:
        build(doc)
    doc.save(path)
    doc.close()
    return str(path)


def _paras(path, page=None):
    paras, _ = ett.extract_with_pdfminer_html(path, _quiet)
    return [p for p in paras if not p.get("is_page_marker") and p.get("text", "").strip()
            and page in (None, p["page_number"])]


def _bare(text):
    return re.sub(r"<[^>]+>", "", text)


def test_a_change_of_the_rules_changes_the_converters_fingerprint():
    """The cache and the bench know by it which code made a book."""
    from text_layer_bench import pipeline_hash
    source = Path(ett.__file__).read_text(encoding="utf-8")
    assert "printed_lines.py" in source.split("def _compute_pipeline_hash")[1].split("\ndef ")[0]
    assert pipeline_hash(Path(ett.__file__).parent) == ett._PIPELINE_HASH


# ---------------------------------------------------------------- from lines to paragraphs

def test_the_short_last_line_stays_with_its_paragraph(tmp_path):
    paras = _paras(_book(tmp_path / "book.pdf"))
    assert [p["text"].split()[0] for p in paras] == [f"Paragraph{n}{k}" for n in range(4) for k in range(4)]
    assert all(p["text"].endswith("so it was.") and p["line_count"] == 6 for p in paras)


def test_a_line_in_italics_does_not_cut_its_paragraph(tmp_path):
    def title_in_italics(doc):
        _paragraph(doc.new_page(), 90, "Titles", fonts={2: ITALIC, 3: ITALIC}.items())
    paras = _paras(_book(tmp_path / "book.pdf", title_in_italics), page=5)
    assert len(paras) == 1 and not paras[0]["is_italic"]
    assert paras[0]["text"].count("<em>") >= 1 and paras[0]["text"].startswith("Titles the mill")
    lines = [" ".join(["Titles", *TEXT * 9][i * 15:(i + 1) * 15]) for i in range(5)]
    marked = " ".join(re.findall(r"<em>(.*?)</em>", paras[0]["text"]))
    assert marked == " ".join(lines[2:4])
    assert [ln["italic"] for ln in paras[0]["_edge_lines"]] == [False, False, True, True, False, False]  # EB-458 builds
    # the paragraph again from these lines, without the page's head


def test_a_paragraph_in_several_sizes_keeps_those_of_its_first_and_last_line(tmp_path):
    def uneven(doc):
        page = doc.new_page()
        for i, size in enumerate((12, 11, 11, 11, 10)):
            _put(page, 90 + PITCH * i, " ".join(TEXT[i:i + 15]), size=size, x1=RIGHT)
    (para,) = _paras(_book(tmp_path / "book.pdf", uneven), page=5)
    assert (para["font_size"], para["_first_size"], para["_last_size"]) == (11, 12, 10)


def test_a_paragraph_all_in_italics_is_marked_as_one(tmp_path):
    def all_italics(doc):
        _paragraph(doc.new_page(), 90, "Slanted", fonts={i: ITALIC for i in range(5)}.items(), last="")
    paras = _paras(_book(tmp_path / "book.pdf", all_italics), page=5)
    assert len(paras) == 1 and paras[0]["is_italic"] and "<em>" not in paras[0]["text"]


def test_a_paragraph_goes_on_into_the_foot_of_the_page(tmp_path):
    def long_page(doc):
        _paragraph(doc.new_page(), 500, "Whole", lines=19)            # to 766 of 842 pt; the notes' zone is the last 15%
    paras = _paras(_book(tmp_path / "book.pdf", long_page), page=5)
    assert len(paras) == 1 and paras[0]["text"].endswith("so it was.")


def test_the_line_distance_is_learnt_from_the_whole_book(tmp_path):
    """Two titles close together on the first page: how far apart its lines are is told by the pages behind it."""
    doc = fitz.open()
    page = doc.new_page()
    for i in range(12):
        _put(page, 90 + 20 * i, f"Of the {i + 1}th mill, and of the miller who had it from his father", x1=RIGHT)
    for n in range(3):
        _paragraph(doc.new_page(), 90, f"Paragraph{n}", lines=20)
    path = tmp_path / "book.pdf"
    doc.save(path)
    assert len(_paras(str(path), page=1)) == 12


def test_a_line_that_the_book_repeats_stands_alone(tmp_path):
    def links_back(doc):
        for page in doc:
            _put(page, 90 + 5 * PITCH + PITCH, "[Back]")              # under the last line of the first paragraph
            _put(page, 90 + 5 * PITCH, "and so it was, as they said, and as the whole of the valley told it.", x1=RIGHT)
    paras = _paras(_book(tmp_path / "book.pdf", links_back, pages=6))
    assert sum(p["text"] == "[Back]" for p in paras) == 6


# ---------------------------------------------------------------- a sentence over a page turn

BODY = 11.0


def _para(text, page, size=BODY, **extra):
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text), "line_count": 6, **extra}


def _rejoined(*paras):
    ett.rejoin_html_fragments(list(paras), BODY, _quiet)
    return [p["text"] for p in paras if p["text"]]


OPEN = "The mill stood by the river for a hundred years, and nobody in the valley " * 3 + "could say who"
NOTE = "12. See the minutes of the lodge for that year, which the miller kept in his own hand, as his father had done."


def test_a_sentence_goes_on_over_the_notes_at_the_foot_of_the_page():
    assert _rejoined(_para(OPEN, 1), _para(NOTE, 1, 9.0), _para(NOTE, 1, 9.0), _para("had built it.", 2)) == [
        OPEN + " had built it.", NOTE, NOTE]


def test_the_notes_that_were_looked_past_are_looked_at_in_their_turn():
    first, rest = "12. See the minutes of the lodge for that year, which the miller kept in", "his own hand."
    assert _rejoined(_para(OPEN, 1), _para(first, 1, 10.0), _para("The valley is wide.", 2),
                     _para("Its road is old, and", 2, 10.0), _para("so is the bridge.", 2, 10.0)) == [
        OPEN, first, "The valley is wide.", "Its road is old, and so is the bridge."]
    assert rest not in first


def test_a_note_may_begin_in_small_letters():
    note = "ibid., and see the minutes of the lodge for that year, which the miller kept in his own hand, as they say."
    assert _rejoined(_para(OPEN, 1), _para(note, 1, 9.0), _para("had built it.", 2)) == [OPEN + " had built it.", note]


@pytest.mark.parametrize("between", [
    _para(NOTE, 2, 9.0),                            # small type at the head of the next page: a quotation, a caption
    _para(NOTE, 1, 9.0, _starts_entry=True),        # an entry of a list in columns
])
def test_other_small_type_is_no_note(between):
    assert len(_rejoined(_para(OPEN, 1), dict(between), _para("had built it.", 2))) == 3


@pytest.mark.parametrize("above, below", [
    (_para(OPEN, 1), _para("Had it been older, nobody would have asked who had built it at all.", 2)),    # a new sentence
    (_para(OPEN + ".", 1), _para("had built it.", 2)),                                                    # it has ended
    (_para(OPEN, 1, is_bold=True), _para("had built it.", 2, is_bold=True)),                              # a title
    (_para(OPEN, 1, 12.0), _para("had built it.", 2, 12.0)),                                              # larger than the text
])
def test_nothing_else_is_joined_over_the_notes(above, below):
    above, below = dict(above), dict(below)
    assert len(_rejoined(above, _para(NOTE, 1, 9.0), below)) == 3


def test_a_title_is_not_joined_over_the_text_of_its_page():
    """A page of a scan whose text is a little smaller than the book's: the title is no sentence that the text cuts."""
    title, text = "OF THE MILL AND OF THE VALLEY", OPEN * 4
    assert _rejoined(_para(title, 1, line_count=2), _para(text, 1, 9.0), _para("had built it.", 2)) == [
        title, text, "had built it."]


def test_a_page_with_long_notes_that_run_on_as_well_is_still_a_page_with_notes():
    notes = NOTE * 5 + " Of this the miller's son"
    assert _rejoined(_para(OPEN, 1), _para(notes, 1, 9.0), _para("had built it.", 2)) == [OPEN + " had built it.", notes]


def test_a_page_with_two_lines_over_its_notes_is_one_too():
    above = "And so it was, for nobody in the valley could say who"
    assert _rejoined(_para(above, 1), _para(NOTE * 4, 1, 9.0), _para("had built it.", 2)) == [
        above + " had built it.", NOTE * 4]


def test_a_page_number_among_the_notes_neither_stops_the_sentence_nor_joins_it():
    press = "Printed for the lodge of the valley by the press at the old mill, and sold there and by the bridge as well."
    assert _rejoined(_para(OPEN, 1), _para(NOTE, 1, 9.0), _para("118", 1), _para(press, 1, 9.0),
                     _para("had built it.", 2)) == [OPEN + " had built it.", NOTE, "118", press]
    assert _rejoined(_para(OPEN + ".", 1), _para(NOTE, 1, 9.0), _para("118", 1), _para(press, 1, 9.0),
                     _para("had built it.", 2)) == [OPEN + ".", NOTE, "118", press, "had built it."]


def test_a_page_number_at_the_foot_begins_no_paragraph():
    title = _para("(ii) The Mill (20:7-8a)", 2, line_count=1)
    assert _rejoined(_para(OPEN + ".", 1), _para("627", 1), dict(title)) == [OPEN + ".", "627", title["text"]]
    assert _rejoined(_para(OPEN + ".", 1), _para("627", 1), _para("had built it.", 2)) == [OPEN + ".", "627", "had built it."]
    assert _rejoined(_para("12", 1), _para("had built it.", 1)) == ["12 had built it."]             # a number of the text
    assert _rejoined(_para("12", 1, _column_text=True), _para("had built it.", 2)) == ["12 had built it."]


def test_the_lines_that_meet_say_whether_the_sizes_agree():
    """A paragraph has the size of most of its letters; its last line may have another one (a scan)."""
    above = _para(OPEN, 1, 11.5, _last_size=10.5)
    below = _para("had built it, and why it was so much older than the road.", 1, 10.0, _first_size=10.5)
    assert len(_rejoined(above, below)) == 1
    assert len(_rejoined(_para(OPEN, 1, 11.5), _para("had built it.", 1, 10.5))) == 2


def test_of_joined_paragraphs_the_last_line_of_the_second_counts():
    second = _para("had built it. " + OPEN, 2, _first_size=11.0, _last_size=9.5)
    third = _para("had built the road, and why it was so much older than the bridge and than the mill beside it.", 2, 9.5)
    assert len(_rejoined(_para(OPEN, 1), second, third)) == 1


def test_a_note_is_looked_past_also_when_the_line_above_it_is_as_small():
    above = _para(OPEN, 1, _last_size=9.0)
    assert _rejoined(above, _para(NOTE, 1, 9.0), _para("had built it.", 2)) == [OPEN + " had built it.", NOTE]


def test_a_notes_number_on_a_line_of_its_own_does_not_cut_a_sentence():
    """A scan's text layer sets a raised number between the lines; its sentence goes on on the same page."""
    assert _rejoined(_para(OPEN, 1), _para("47", 1, 6.0), _para("had built it.", 1)) == [OPEN + " had built it.", "47"]


def test_a_long_paragraph_is_joined_when_its_sentence_goes_on():
    long = "The mill stood by the river. " * 175 + "Nobody could say who"
    assert len(_rejoined(_para(long, 1), _para("had built it. " * 20, 2))) == 1
    assert len(_rejoined(_para(long + ".", 1), _para("had built it", 2))) == 2


def test_tags_do_not_hide_how_a_sentence_ends_and_begins():
    assert _rejoined(_para(OPEN + " <em>of the lodge</em>", 1), _para("<em>had</em> built it, " + OPEN, 2)) == [
        OPEN + " <em>of the lodge</em> <em>had</em> built it, " + OPEN]
    assert len(_rejoined(_para(OPEN + " <em>had built it.</em>", 1), _para("The bridge is older.", 2))) == 2


def test_a_chapter_label_in_old_style_figures_is_a_label():
    """Some fonts keep such figures in the private range; they become ordinary ones only later."""
    assert ett._is_structural_label("Chapter \uf733") and ett._is_structural_label("Chapter \uf731\uf732")
    assert not ett._is_structural_label("Chapter \uf733 of the report")


# ---------------------------------------------------------------- headings

def _html(*paras):
    pages = [q for before, p in zip([None, *paras], paras) for q in (
        *([{"is_page_marker": True, "text": "", "page_number": p["page_number"]}]
          if not before or before["page_number"] != p["page_number"] else []), p)]
    filler = [_para(OPEN + " had built it.", n) for n in range(30, 60)]
    html = ett.format_paragraphs_as_html([*pages, *filler], BODY, bookmarks=[], log=_quiet)
    return html[0] if isinstance(html, tuple) else html


@pytest.mark.parametrize("size", [9.0, 11.0, 11.5])
def test_a_piece_of_a_table_or_of_the_text_is_no_heading(size):
    cell = _para("Wheels and stones", 20, size, is_bold=True, line_count=1)
    assert re.search(r"<h\d[^>]*>Wheels and stones</h\d>", _html(dict(cell)))
    assert re.search(r"<p[^>]*><strong>Wheels and stones</strong></p>", _html(dict(cell, _no_heading=True)))


def test_larger_type_is_still_a_heading():
    title = _para("Wheels and stones", 20, 14.0, is_bold=True, is_centered=True, line_count=1, _no_heading=True)
    assert re.search(r"<h\d[^>]*>Wheels and stones</h\d>", _html(title))


def test_a_bold_table_makes_no_headings_and_a_section_title_does(tmp_path):
    def table(doc):
        page = doc.new_page()
        _paragraph(page, 90, "Before")
        _put(page, 210, "3.1", BOLD)
        _put(page, 210, "Wheels and Stones", BOLD, x0=110)
        _paragraph(page, 240, "Between")
        for row, cells in enumerate((("Valley", "Mills"), ("Upper", "Seven"), ("Lower", "Three"))):
            for column, cell in enumerate(cells):
                _put(page, 380 + 14 * row, cell, BOLD, x0=150 + 160 * column)
    out = tmp_path / "book.html"
    ett.process_kindle_html(_book(tmp_path / "book.pdf", table), str(out), _quiet, no_cache=True, extract_images=False)
    headings = [_bare(h) for h in re.findall(r"<h[1-6][^>]*>(.*?)</h[1-6]>", out.read_text(encoding="utf-8"), re.S)]
    assert any("Wheels and Stones" in h for h in headings)
    assert not any(cell in h for h in headings for cell in ("Valley", "Mills", "Upper", "Seven", "Lower", "Three"))


# ---------------------------------------------------------------- footnotes whose number moved with its sentence

def _page(number, text, notes="", block=True):
    foot = f'<hr class="footnote-separator">\n<div class="footnotes">\n{notes}\n</div>\n' if block else ""
    return f'<a id="page_{number}"></a>\n{text}\n{foot}'


def _links(paras, link=ett._link_footnote_divs):
    """{the word before a note number: the text of the note it leads to}, of paragraphs joined over their page turns."""
    paras = [dict(p) for p in paras]
    ett.rejoin_html_fragments(paras, BODY, _quiet)
    out = link(_html(*(p for p in paras if p["text"])), 99, _quiet)
    notes = {m[1]: m[2].strip() for m in re.finditer(r'<a id="(footnote_[^"]+)"></a><a href="[^"]+">\d+\.?</a>(?:</sup>)? ([^<]+)', out)}
    return {m[1]: notes[m[2]] for m in re.finditer(r'(\w+)<sup><a id="[^"]+" href="#([^"]+)">', out)}


def _note(number, who, page, **extra):
    return _para(f"{number}. Of the {who}.", page, 9.0, is_footnote=True, **extra)


ABBOT = _para(OPEN + " of the abbot<sup>1</sup> had built it, and what the", 1)


def test_the_number_of_a_note_goes_over_the_page_turn_with_its_sentence():
    """Each page counts its notes from 1: the baker's is the first of its own page, where the sentence ended in print."""
    assert _links([ABBOT, _note(1, "abbot", 1), _para("baker<sup>1</sup> had paid for it.", 2),
                   _para("The cooper<sup>2</sup> had paid nothing.", 2), _note(1, "baker", 2), _note(2, "cooper", 2)]) == {
        "abbot": "Of the abbot.", "baker": "Of the baker.", "cooper": "Of the cooper."}


def test_it_goes_over_two_page_turns_and_over_a_page_without_text():
    baker = "baker<sup>1</sup> had paid for it, " + OPEN
    assert _links([ABBOT, _note(1, "abbot", 1), _para(baker, 2), _note(1, "baker", 2),
                   _para("of the coopers<sup>1</sup> had paid.", 4), _note(1, "cooper", 4)]) == {
        "abbot": "Of the abbot.", "baker": "Of the baker.", "coopers": "Of the cooper."}


def test_a_number_that_did_not_go_over_the_page_turn_is_no_reference_to_the_next_page():
    """The abbot's note cannot be read, and neither can the baker's number."""
    abbot = _para(OPEN + " of the abbot<sup>1</sup> had built it.", 1)
    assert _links([abbot, _note(2, "miller", 1), _para("The baker had paid for it.", 2), _note(1, "baker", 2)]) == {}


def test_a_note_far_behind_its_number_is_found_on_the_page_the_number_came_from():
    """Notes that begin with a raised number, in the text: long ones stand between the number and its note."""
    def note(number, who, page, more=""):
        return _para(f"<sup>{number}</sup> Of the {who}.{more}", page, 9.0)
    paras = [ABBOT, note(1, "abbot", 1, " He was old." * 500), _para("baker<sup>2</sup> had paid for it.", 2),
             note(2, "baker", 2)]
    assert _links(paras, ett._link_per_page_footnotes) == {
        "abbot": "Of the abbot." + " He was old." * 500, "baker": "Of the baker."}
    far = [_para(OPEN + " of the abbot<sup>2</sup> had built it.", 1), *paras[1:2], note(2, "baker", 2)]
    assert _links(far, ett._link_per_page_footnotes) == {}
    # each page counts from 1, and the abbot's number cannot be read
    each = [_para(ABBOT["text"].replace("<sup>1</sup>", ""), 1), note(1, "abbot", 1),
            _para("baker<sup>1</sup> had paid for it.", 2), note(1, "baker", 2)]
    assert _links(each, ett._link_per_page_footnotes) == {"baker": "Of the baker."}


def test_a_note_on_the_page_of_its_number_is_found_behind_all_that_came_from_the_next_page():
    paras = [ABBOT, _para("<sup>1</sup> Of the abbot.", 1, 9.0), _para("baker had paid for it." + " It was old." * 500, 2)]
    assert _links(paras, ett._link_per_page_footnotes) == {"abbot": "Of the abbot."}


def test_nothing_of_it_is_left_in_the_book(tmp_path):
    def over_the_turn(doc):
        for first, rows in (("Before", range(50, 54)), ("after", range(0, 3))):
            page = doc.new_page()
            for row in rows:
                _put(page, 72 + 14 * row, " ".join([first, *TEXT[:13]]), x1=RIGHT)
        _put(page, 72 + 14 * 3, "as the miller said")
        _put(page, 72 + 14 * 3 - 4, "7", size=6, x0=72 + fitz.get_text_length("as the miller said", "tiro", 11))
    out = tmp_path / "book.html"
    ett.process_kindle_html(_book(tmp_path / "book.pdf", over_the_turn), str(out), _quiet, no_cache=True, extract_images=False)
    html = out.read_text(encoding="utf-8")
    assert re.search(r"Before[^<]*after[^<]*as the miller said<sup>7</sup></p>", html)


def test_of_footnote_blocks_and_notes_in_order_the_better_one_is_taken():
    """A third of the notes stand in blocks at the foot, which had been enough to stop looking."""
    names = "abbot baker cooper dyer farmer glover hatter mason miller potter sawyer tanner".split() * 4
    html = "".join(
        _page(n, f"<p>The {who}<sup>{n}</sup> went.</p>", f"<p>{n}. Of the {who}.</p>") if n % 3 == 0 else
        _page(n, f"<p>The {who}<sup>{n}</sup> went.</p>\n<p>{n}. Of the {who}.</p>", block=False)
        for n, who in enumerate(names, 1))
    out = ett._link_endnotes(html, _quiet)
    assert len(re.findall(r'<sup><a id="noteref_', out)) == len(names)
