"""EB-503: a PDF that links its note numbers to its notes says itself which note belongs to which reference.

A book prints its notes by chapter at the back, each with a raised number and "[Return]" behind it. No route knew that
shape, so none of the notes was linked. The PDF's own links name the note of every reference: the number under the link
and the words before it give the reference in the converted book, the words behind the number at the link's target give
the note. Only a pair whose words agree is linked.

EB-506: a number that such a link names can stand in the converted text as a plain figure ("river.7"). A scan's text layer
gives every letter one size, or the raised number is as large as the small type before it. Behind the words that stand
before it in the PDF it is raised, and then linked as any other.

Every book here is invented.
"""
from __future__ import annotations

import html as html_module
import re
import sys
from pathlib import Path

import fitz
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import extract_tts_text as ett  # noqa: E402
from test_pipeline import note_link_faults  # noqa: E402

FILL = "<p>" + "The road went on through the hills and nobody counted the days. " * 4 + "</p>\n"


def _quiet(_message: str) -> None:
    pass


def _key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _link(page: int, num: int, before: str, note_page: int, behind: str, attached: bool = True) -> dict:
    """A note link as _read_note_links gives it."""
    return {"page": page, "num": num, "before": _key(before)[-ett._NOTE_LINK_WORDS:], "attached": attached,
            "note_page": note_page, "behind": _key(behind)[:ett._NOTE_LINK_WORDS]}


def _run(html: str, links: list[dict], route=None) -> str:
    out = route(html, links, _quiet) if route else ett._link_endnotes(html, _quiet, links)
    assert note_link_faults(out) == ([], [])
    assert _plain(out) == _plain(html), "the text must stay as printed"
    return out


def _by_the_pdf(html: str, links: list[dict]) -> str:
    """The route alone: without it, an older one would link the only reference of these small books."""
    return _run(html, links, ett._link_notes_by_the_pdf)


def _plain(html: str) -> str:
    return " ".join(html_module.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def _led(out: str) -> list[tuple[str, str, str]]:
    """(words before the reference, its number, first words of the note it leads to), in the order of the text."""
    found = []
    for m in re.finditer(r'<sup><a id="noteref_[^"]*" href="#([^"]*)">(\d+)</a></sup>', out):
        note = out.index(f'<a id="{m[1]}"></a>')
        found.append((_plain(out[:m.start()][-60:].split(">")[-1]).split(".")[-2].split()[-1], m[2],
                      " ".join(_plain(out[note:note + 300]).split()[1:4])))
    return found


def _page(number: int, *paragraphs: str) -> str:
    return f'<a id="page_{number}"></a>\n' + "".join(f"<p>{p}</p>\n" for p in paragraphs)


def _book(note_pages: str) -> str:
    """Two chapters that both count their notes from 1; the second one's reference 2 could not be read."""
    return (_page(1, "The mill stood by the river.<sup>1</sup> It burned twice.<sup>2</sup> Then it was sold.<sup>3</sup>")
            + FILL + _page(2, "The bridge was built of oak.<sup>1</sup> It fell in a flood.z A new one came.<sup>3</sup>")
            + FILL + note_pages)


MILL = [(1, "The mill stood by the river.", "Parish book, first shelf."), (2, "It burned twice.", "Letter of the miller."),
        (3, "Then it was sold.", "Deed in the town hall.")]
BRIDGE = [(1, "The bridge was built of oak.", "Carpenters' bill of the year."), (2, "It fell in a flood.", "The flood list."),
          (3, "A new one came.", "Report to the council.")]


def _links(note_page: int = 8) -> list[dict]:
    return [_link(page, num, before, note_page, behind)
            for page, notes in ((1, MILL), (2, BRIDGE)) for num, before, behind in notes]


# ---- 1. which note a reference leads to ----------------------------------------------------------------------------

def test_raised_notes_by_chapter_at_the_back_are_linked_each_to_its_own() -> None:
    notes = _page(8, *(f"<sup>{num}</sup> {text} [Return]" for _, notes in ((1, MILL), (2, BRIDGE))
                       for num, _, text in notes))
    out = _run(_book(notes), _links())
    assert _led(out) == [("river", "1", "Parish book, first"), ("twice", "2", "Letter of the"), ("sold", "3", "Deed in the"),
                         ("oak", "1", "Carpenters' bill of"), ("came", "3", "Report to the")]
    assert out.count("[Return]") == 6
    # The note's number leads back, and a note without a reference in the text keeps its number as printed
    assert re.search(r'<p><sup><a id="(endnote_[^"]*)"></a><a href="#noteref_[^"]*">2</a></sup> Letter of', out)
    assert "<p><sup>2</sup> The flood list." in out


@pytest.mark.parametrize("opens", ["{}. ", "{} ", "<em>{}. ", "<strong>{}. ", "<sup>{}</sup> ", "<sup>{}</sup>"])
def test_a_note_is_known_by_its_words_however_its_number_is_printed(opens: str) -> None:
    closes = "</em>" if "<em>" in opens else "</strong>" if "<strong>" in opens else ""
    notes = _page(8, *(opens.format(num) + text + closes for notes in (MILL, BRIDGE) for num, _, text in notes))
    out = _run(_book(notes), _links())
    assert [(a, n) for a, n, _ in _led(out)] == [("river", "1"), ("twice", "2"), ("sold", "3"), ("oak", "1"), ("came", "3")]
    assert [note.split()[0] for *_, note in _led(out)] == ["Parish", "Letter", "Deed", "Carpenters'", "Report"]


def test_the_figures_of_a_note_count_as_words() -> None:
    """The 2 of a book's name, or of a verse just before, is not the note's number."""
    html = (_page(1, "They built an altar.<sup>2</sup> They tore it down.<sup>21</sup>") + FILL
            + _page(8, "1. Judges 6:2. 2. 2 Kings 17:9, with the old gloss.", "20. Genesis 6:21. 21. Miller, On the Hills."))
    out = _run(html, [_link(1, 2, "They built an altar.", 8, "2 Kings 17:9, with the old gloss."),
                      _link(1, 21, "They tore it down.", 8, "Miller, On the Hills.")])
    assert _led(out) == [("altar", "2", "2 Kings 17:9,"), ("down", "21", "Miller, On the")]


def test_signs_written_as_entities_are_no_words() -> None:
    html = _page(1, "It belonged to Reed &amp; Sons.<sup>1</sup>") + _page(8, "<sup>1</sup> &quot;Reed &amp; Sons&quot;, a bill.")
    assert _led(_by_the_pdf(html, [_link(1, 1, "It belonged to Reed & Sons.", 8, '"Reed & Sons", a bill.')])) == [
        ("Sons", "1", '"Reed & Sons",')]


def test_a_paragraph_over_page_turns_holds_the_references_of_all_its_pages() -> None:
    """Such a paragraph stands under the page it begins on, and the anchors of the next pages stand behind it."""
    html = ('<a id="page_1"></a>\n<p>The mill stood by the river. The road went on. It burned twice.<sup>2</sup></p>\n'
            '<a id="page_2"></a>\n<a id="page_3"></a>\n' + FILL + _page(8, "<sup>2</sup> Letter of the miller."))
    assert _led(_by_the_pdf(html, [_link(3, 2, "It burned twice.", 8, "Letter of the miller.")])) == [
        ("twice", "2", "Letter of the")]


def test_the_same_words_on_a_page_far_away_are_another_note() -> None:
    html = (_page(1, "So the book says.<sup>4</sup>") + _page(2, "Nothing.") + _page(3, "Nothing.") + _page(4, "Nothing.")
            + _page(8, "<sup>4</sup> Miller, On the Hills.") + _page(9, "Nothing.") + _page(10, "Nothing.")
            + _page(11, "<sup>4</sup> Miller, On the Hills."))
    out = _by_the_pdf(html, [_link(1, 4, "So the book says.", 11, "Miller, On the Hills.")])
    assert out.index('id="endnote_') > out.index('id="page_11"')
    # A reference that is not raised in the book leaves the same number, pages away, alone
    assert _led(_by_the_pdf(html, [_link(4, 4, "So the book says.", 11, "Miller, On the Hills.")])) == []


def test_no_link_when_the_words_disagree() -> None:
    html = _page(1, "The mill stood by the river.<sup>1</sup>") + _page(8, "<sup>1</sup> Parish book, first shelf.")
    assert _led(_by_the_pdf(html, [_link(1, 1, "The mill stood by the river.", 8, "A wholly different note.")])) == []
    assert _led(_by_the_pdf(html, [_link(1, 1, "Quite another sentence", 8, "Parish book, first shelf.")])) == []


def test_notes_that_begin_alike_are_told_apart_by_what_follows() -> None:
    title = "The songs of the river and of the hills around it, a new edition"
    html = (_page(1, "The mill stood by the river.<sup>1</sup>") + _page(2, "The bridge was built of oak.<sup>1</sup>")
            + _page(8, f"<sup>1</sup> {title}, the second leaf.", f"<sup>1</sup> {title}, the seventh leaf."))
    out = _by_the_pdf(html, [_link(2, 1, "The bridge was built of oak.", 8, f"{title}, the seventh leaf.")])
    assert "seventh" in _plain(out[out.index('<a id="endnote_'):]).split("leaf")[0]


def test_two_notes_with_the_same_words_on_a_page_are_not_guessed_at() -> None:
    html = (_page(1, "The mill stood by the river.<sup>1</sup>") + _page(2, "The bridge was built of oak.<sup>1</sup>")
            + _page(8, "<sup>1</sup> Ibid.", "Second chapter", "<sup>1</sup> Ibid.", "Second chapter"))
    out = _by_the_pdf(html, [_link(1, 1, "The mill stood by the river.", 8, "Ibid. Second chapter")])
    assert _led(out) == []


def test_a_figure_at_the_end_of_a_word_is_no_notes_number() -> None:
    html = (_page(1, "The mill stood by the river.<sup>7</sup>")
            + _page(8, "Shelf K7. Parish book, first part.", "<sup>7</sup> Parish book, first part."))
    out = _by_the_pdf(html, [_link(1, 7, "The mill stood by the river.", 8, "Parish book, first part.")])
    assert _led(out) == [("river", "7", "Parish book, first")]


def test_a_reference_is_never_taken_for_a_note() -> None:
    """The second link's words lead to the first one's reference; written over it, both would be broken."""
    html = (_page(1, "The mill stood by the river.<sup>1</sup> It burned twice.<sup>1</sup>")
            + _page(2, "<sup>1</sup> Parish book, first shelf."))
    out = _by_the_pdf(html, [_link(1, 1, "The mill stood by the river.", 2, "Parish book, first shelf."),
                             _link(1, 1, "It burned twice.", 1, "It burned twice.")])
    assert _led(out) == [("river", "1", "Parish book, first")]


def test_a_number_in_a_heading_is_no_note() -> None:
    """EB-507: "Later years 3. The new mill" was linked as note 3 and cut in two."""
    html = (_page(1, "Then it was sold.<sup>3</sup>") + _page(2, "The years went on.")
            + '<h2 id="heading_1">Later years 3. The new mill</h2>\n' + FILL)
    assert _by_the_pdf(html, [_link(1, 3, "Then it was sold.", 2, "The new mill")]) == html


def test_two_references_to_one_note_both_lead_to_it() -> None:
    html = (_page(1, "The mill stood by the river.<sup>1</sup> It burned twice.<sup>1</sup>")
            + _page(8, "<sup>1</sup> Parish book, first shelf."))
    out = _run(html, [_link(1, 1, "The mill stood by the river.", 8, "Parish book, first shelf."),
                      _link(1, 1, "It burned twice.", 8, "Parish book, first shelf.")])
    assert [note for *_, note in _led(out)] == ["Parish book, first"] * 2
    assert out.count('<a id="endnote_') == 1


# ---- 2. a note begins its own paragraph ----------------------------------------------------------------------------

def test_a_linked_note_inside_a_paragraph_begins_a_paragraph_of_its_own() -> None:
    notes = _page(8, "<sup>1</sup> Parish book,<br/>first shelf. [Return] <sup>2</sup> Letter of the miller. [Return] "
                     "<sup>3</sup> Deed in the town hall. [Return]")
    out = _run(_book(notes), _links()[:3])
    paragraphs = re.findall(r"<p>(.*?)</p>", out[out.index('id="page_8"'):], re.DOTALL)
    assert [_plain(p) for p in paragraphs] == ["1 Parish book, first shelf. [Return]", "2 Letter of the miller. [Return]",
                                               "3 Deed in the town hall. [Return]"]


def test_a_paragraph_is_not_cut_inside_italics() -> None:
    notes = _page(8, "<sup>1</sup> Parish book, <em>first shelf. 2 Letter of the miller.</em>")
    out = _run(_book(notes), _links()[:2])
    assert [n for _, n, _ in _led(out)] == ["1", "2"]
    assert out[out.index('id="page_8"'):].count("<p>") == 1


# ---- 3. when the PDF's links decide --------------------------------------------------------------------------------

def _plain_notes_book() -> str:
    """Notes "12. text" behind the text, which the order of the numbers links (EB-450)."""
    return ("".join(_page(n, f"What the miller said on day {n} has a source.<sup>{n}</sup>") + FILL for n in range(1, 31))
            + _page(40, *(f"{n}. Letter of day {n}, in the archive." for n in range(1, 31))))


def test_a_few_links_leave_the_book_to_the_other_routes() -> None:
    few = [_link(3, 3, "What the miller said on day 3 has a source.", 40, "Letter of day 3, in the archive.")]
    html = _plain_notes_book()
    assert _run(html, few) == _run(html, [])
    assert len(_led(_run(html, few))) == 30


def test_without_links_nothing_changes() -> None:
    html = _plain_notes_book()
    assert ett._link_endnotes(html, _quiet) == ett._link_endnotes(html, _quiet, [])


# ---- 4. EB-506: numbers that stand in the text as plain figures ----------------------------------------------------

RIVER = "The mill stood by the river."


def _raised(html: str, *links: dict) -> str:
    out = ett._raise_linked_marks(html, list(links), _quiet)
    assert re.sub("</?sup>", "", out) == re.sub("</?sup>", "", html), "nothing but the raising may change"
    return out


@pytest.mark.parametrize(("printed", "raised"), [
    ("The mill stood by the river.7 It burned in 7 days.", "The mill stood by the river.<sup>7</sup> It burned in 7 days."),
    ("<em>The mill stood by the river.7</em> It", "<em>The mill stood by the river.<sup>7</sup></em> It"),
    ("The mill stood by <em>the river.</em>7 It", "The mill stood by <em>the river.</em><sup>7</sup> It"),
    ("The mill stood by the river.” 7 It", "The mill stood by the river.” <sup>7</sup> It"),
])
def test_a_plain_figure_behind_the_words_of_the_link_is_raised(printed: str, raised: str) -> None:
    link = _link(1, 7, RIVER, 1, "Parish book, first shelf.")
    assert _raised(_page(1, printed), link) == _page(1, raised)


def test_a_mark_behind_a_figure_is_taken_off_it() -> None:
    html = _page(1, "In that spring the mill had 300021 sacks, 21 of them wet.")
    out = _raised(html, _link(1, 21, "In that spring the mill had 3000", 1, "Parish book, first shelf."))
    assert out == html.replace("300021", "3000<sup>21</sup>")


def test_no_figure_is_raised_twice() -> None:
    """A second link that covers only the last figure of the number."""
    html = _page(1, "The mill stood by the river.21 It burned twice.")
    out = _raised(html, _link(1, 21, RIVER, 1, "Parish book, first shelf."),
                  _link(1, 1, RIVER + "2", 1, "Deed in the town hall."))
    assert out == html.replace("21", "<sup>21</sup>")


@pytest.mark.parametrize("html", [
    _page(1, "The mill stood by the river.75 boats lay there."),                    # the first figure of a number
    _page(1, "The mill stood by the river.<sup>7</sup> They saw a river.7"),        # raised already
    _page(1, "The mill stood by the river.7 And: The mill stood by the river.7"),   # two places
    _page(4, "The mill stood by the river.7"),                                      # another page
    _page(1, "They came to a river.7"),                                             # other words
    _page(1, "The mill stood by the river.8"),                                      # another number
    _page(1, "The mill stood by the river.") + '<h2 id="7">Boats</h2>\n',           # the figure of a tag
    _page(1, "The mill stood by the river.&#7;"),                                   # the figure of a sign
])
def test_no_other_figure_is_raised(html: str) -> None:
    assert _raised(html, _link(1, 7, RIVER, 1, "Parish book, first shelf.")) == html


def test_the_first_figures_of_a_long_number_are_no_mark() -> None:
    html = _page(1, "The mill stood by the river.18835 boats lay there.")
    assert _raised(html, _link(1, 1883, RIVER, 1, "Parish book, first shelf.")) == html


def test_a_linked_number_that_stands_apart_is_no_mark() -> None:
    html = _page(1, "How the mill was built is told in chapter 7 of the book.")
    link = _link(1, 7, "How the mill was built is told in chapter", 1, "The building of the mill", attached=False)
    assert _raised(html, link) == html


def test_too_few_words_before_a_number_are_no_sign() -> None:
    """The mark is among the first words of its page."""
    html = _page(1, "the river.7 It burned twice.")
    assert _raised(html, _link(1, 7, "the river.", 1, "Parish book, first shelf.")) == html
    html = _page(1, "stood by the river.7 It burned twice.")
    assert "<sup>7</sup>" in _raised(html, _link(1, 7, "stood by the river.", 1, "Parish book, first shelf."))


def test_plain_marks_of_a_book_without_raised_figures_are_linked() -> None:
    html = (_page(1, "The mill stood by the river.1 It burned twice.1 2 Then it was sold.",
                  "1 Parish book, first shelf.", "2 Deed in the town hall.")
            + _page(2, "The bridge was built of oak.1", "1 Letter of the miller."))
    links = [_link(1, 1, RIVER, 1, "Parish book, first shelf. 2 Deed"),
             _link(1, 2, RIVER + "1 It burned twice.1", 1, "Deed in the town hall."),
             _link(2, 1, "The bridge was built of oak.", 2, "Letter of the miller.")]
    said: list[str] = []
    out = ett._link_endnotes(html, said.append, links)
    assert note_link_faults(out) == ([], [])
    assert _key(_plain(out)) == _key(_plain(html))
    assert [(num, note) for _, num, note in _led(out)] == [
        ("1", "Parish book, first"), ("2", "Deed in the"), ("1", "Letter of the")]
    assert any("3 note numbers" in m and "EB-506" in m for m in said)


# ---- 5. reading the links of a PDF ---------------------------------------------------------------------------------

LINES = [("The mill had 3000", "21", "sacks and a wheel of oak"), ("and it burned twice", "22", "in one summer"),
         ("", "23", "which nobody forgot")]
NOTES = [("21", "Parish book, first shelf. [Return]"), ("22", "22 letters of the miller. [Return]"),
         ("23", "Deed in the town hall. [Return]")]


def _pdf(path: Path) -> Path:
    """Page 1 a contents, page 2 the text with raised, linked numbers, page 3 nothing, page 4 the notes."""
    doc = fitz.open()
    for _ in range(4):
        doc.new_page()
    contents, text, notes = doc[0], doc[1], doc[3]
    link = {"kind": fitz.LINK_GOTO}

    def write(page: fitz.Page, x: float, y: float, words: str, size: float = 11) -> fitz.Rect:
        page.insert_text((x, y), words, fontsize=size, fontname="tiro")
        width = fitz.get_text_length(words, fontname="tiro", fontsize=size)
        return fitz.Rect(x, y - size, x + width, y + 2)

    area = write(contents, 72, 90, "The mill")
    contents.insert_link({**link, "from": area, "page": 1, "to": fitz.Point(72, 60)})
    marks = []
    for k, (before, num, after) in enumerate(LINES):
        y = 100 + 40 * k
        x = write(text, 72, y, before).x1 if before else 72
        marks.append(write(text, x, y - 4, num, 7))
        write(text, marks[-1].x1 + 3, y, after)
    for k, (num, words) in enumerate(NOTES):
        y = 120 + 30 * k
        own = write(notes, 72, y - 4, num, 7)
        write(notes, own.x1 + 3, y, words)
        text.insert_link({**link, "from": marks[k], "page": 3, "to": fitz.Point(72, y - 12)})
        notes.insert_link({**link, "from": own, "page": 1, "to": fitz.Point(72, marks[k].y0)})
    text.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(72, 90, 100, 102), "uri": "https://mill.example"})
    doc.save(path)
    doc.close()
    return path


def test_the_links_from_a_number_to_its_note_are_read(tmp_path) -> None:
    """The raised 21 stands against the figure 3000, and the PDF gives both as one word. The 23 opens a line."""
    links = ett._read_note_links(str(_pdf(tmp_path / "book.pdf")), _quiet)
    before = ["".join(LINES[0][:1]), "".join(LINES[0]) + LINES[1][0], "".join(LINES[0]) + "".join(LINES[1])]
    behind = ["".join(num + words for num, words in NOTES[k:])[2:] for k in range(3)]
    assert links == [_link(2, 21 + k, before[k], 4, behind[k], attached=k < 2) for k in range(3)]


def test_a_footnotes_link_back_up_its_page_is_no_note_link(tmp_path) -> None:
    """The reference begins a line, as the footnote does."""
    doc = fitz.open()
    page = doc.new_page()
    for y, words in ((100, "The mill stood by the river"), (114, "5 and it burned twice."), (700, "5 Letter of the miller.")):
        page.insert_text((72, y), words, fontsize=11)
    mark, own = sorted(page.search_for("5"), key=lambda area: area.y0)
    for area, target in ((mark, own), (own, mark)):
        page.insert_link({"kind": fitz.LINK_GOTO, "from": area, "page": 0, "to": fitz.Point(72, target.y0)})
    doc.save(tmp_path / "book.pdf")
    assert ett._read_note_links(str(tmp_path / "book.pdf"), _quiet) == [
        _link(1, 5, "The mill stood by the river", 1, "Letter of the miller.", attached=False)]


@pytest.mark.parametrize(("under", "at_target", "is_one"), [
    ("7", (86, "7 boats lay there."), True),
    ("7", (86, "8 boats lay there."), False),       # another number
    ("7", (400, "7 boats lay there."), False),      # far below the target
    ("7", (86, "7 ff."), False),                    # hardly a word behind it
    ("page 7", (86, "7 boats lay there."), False),  # the link stands on words
])
def test_a_note_link_leads_from_a_number_to_a_line_that_begins_with_it(tmp_path, under, at_target, is_one) -> None:
    doc = fitz.open()
    for _ in range(2):
        doc.new_page()
    text, notes = doc[0], doc[1]
    text.insert_text((72, 100), "see page 7", fontsize=11)
    text.insert_link({"kind": fitz.LINK_GOTO, "from": text.search_for(under)[0], "page": 1, "to": fitz.Point(72, 74)})
    notes.insert_text((72, 60), "The harbour", fontsize=11)
    notes.insert_text((72, at_target[0]), at_target[1], fontsize=11)
    doc.save(tmp_path / "book.pdf")
    assert ett._read_note_links(str(tmp_path / "book.pdf"), _quiet) == (
        [_link(1, 7, "see page", 2, "boats lay there.", attached=False)] if is_one else [])


def test_the_number_nearest_to_the_links_target_is_the_note(tmp_path) -> None:
    """The line above may begin with the same figure: "May / 2, 1883, in the town hall"."""
    doc = fitz.open()
    for _ in range(2):
        doc.new_page()
    text, notes = doc[0], doc[1]
    text.insert_text((72, 100), "They built an altar. 2", fontsize=11)
    text.insert_link({"kind": fitz.LINK_GOTO, "from": text.search_for("2")[0], "page": 1, "to": fitz.Point(72, 111)})
    for k, words in enumerate(("1. Deed of the ninth of May", "2, 1883, in the town hall.", "2. Letter of the miller.")):
        notes.insert_text((72, 93 + 14 * k), words, fontsize=11)
    doc.save(tmp_path / "book.pdf")
    assert ett._read_note_links(str(tmp_path / "book.pdf"), _quiet) == [
        _link(1, 2, "They built an altar.", 2, "Letter of the miller.", attached=False)]


def _one_mark(path: Path, *text: tuple[float, float, str, float], area: str, note: str, note_size: float = 11,
              to_y: float = 74) -> list[dict]:
    """The note links of a book with this text on page 1, a link on `area` (its last place), and one note on page 2."""
    doc = fitz.open()
    for _ in range(2):
        doc.new_page()
    for x, y, words, size in text:
        doc[0].insert_text((x, y), words, fontsize=size, fontname="tiro")
    doc[0].insert_link({"kind": fitz.LINK_GOTO, "from": doc[0].search_for(area)[-1], "page": 1,
                        "to": fitz.Point(72, to_y)})
    num, words = note.split(" ", 1)
    doc[1].insert_text((72, 100), num, fontsize=note_size, fontname="tiro")
    doc[1].insert_text((76, 100), words, fontsize=11, fontname="tiro")
    doc.save(path)
    doc.close()
    return ett._read_note_links(str(path), _quiet)


@pytest.mark.parametrize(("to_y", "is_one"), [(74, True), (40, False)])
def test_a_target_is_near_by_the_height_of_the_line_not_of_its_small_number(tmp_path, to_y, is_one) -> None:
    """EB-506: the link leads two lines above the note, whose number is 4 pt high."""
    links = _one_mark(tmp_path / "book.pdf", (72, 100, "The mill stood by the river.7", 11), area="7",
                      note="7 Parish book, first shelf.", note_size=4, to_y=to_y)
    assert links == ([_link(1, 7, "The mill stood by the river.", 2, "Parish book, first shelf.")] if is_one else [])


@pytest.mark.parametrize("stray", ["1", "*"])
def test_a_stray_sign_on_the_spot_of_the_mark_is_not_part_of_the_number(tmp_path, stray) -> None:
    """EB-506: a scan's text layer had the 1 of the first note once more under the mark 2 of the second, or a star, and
    behind it a space on the same spot."""
    words = "The mill stood by the river."
    x = 72 + fitz.get_text_length(words, fontname="tiro", fontsize=11)
    links = _one_mark(tmp_path / "book.pdf", (72, 100, words, 11), (x, 100, stray, 11), (x, 100, " ", 8),
                      (x, 100, "2", 8), area="2", note="2 Parish book, first shelf.")
    assert links == [_link(1, 2, words + stray, 2, "Parish book, first shelf.")]


def test_a_number_of_two_figures_is_read_whole(tmp_path) -> None:
    links = _one_mark(tmp_path / "book.pdf", (72, 100, "The mill stood by the river.12", 11), area="12",
                      note="2 Parish book, first shelf.")
    assert links == []


@pytest.mark.parametrize(("words", "attached"), [
    ("The mill stood by the river.7", True), ("The mill stood by the river7", True), ("The river (the mill)7", True),
    ("The mill stood by the river 7", False), ("The mill stood by the river [7]", False),
    ("The mill stood by the river (7)", False), ("7", False)])
def test_a_mark_stands_right_behind_a_word_or_a_sign(tmp_path, words, attached) -> None:
    """EB-506: "Chapter 7" and "[7]" can be linked too, and are no note marks."""
    links = _one_mark(tmp_path / "book.pdf", (72, 100, words, 11), area="7", note="7 Parish book, first shelf.")
    assert [link["attached"] for link in links] == [attached]


def test_a_file_that_cannot_be_read_gives_no_links_and_a_warning(tmp_path) -> None:
    broken = tmp_path / "book.pdf"
    broken.write_bytes(b"no pdf at all")
    said: list[str] = []
    assert ett._read_note_links(str(broken), said.append) == []
    assert any("[WARN]" in m for m in said)


def test_only_a_pdf_is_read(tmp_path) -> None:
    """PyMuPDF opens an EPUB as well, and gives it pages of its own."""
    book = _pdf(tmp_path / "book.pdf")
    assert ett._read_note_links(str(book.rename(tmp_path / "book.epub")), _quiet) == []


# ---- 6. a whole book -----------------------------------------------------------------------------------------------

def _whole_book(path: Path, mark: float = 7, rise: float = 4) -> Path:
    """Two chapters of three pages, two notes a page, the numbers from 1 in each; the notes by chapter at the back.
    mark, rise: the type size of the note numbers, and how far they stand above the line."""
    doc = fitz.open()
    places = []

    def write(page: fitz.Page, x: float, y: float, words: str, size: float = 11, font: str = "tiro") -> fitz.Rect:
        page.insert_text((x, y), words, fontsize=size, fontname=font)
        return fitz.Rect(x, y - size, x + fitz.get_text_length(words, fontname=font, fontsize=size), y + 2)

    for name in ("Mills", "Bridges"):
        for n in range(3):
            page = doc.new_page()
            if n == 0:
                write(page, 72, 80, name, 18, "tibo")
            for block in range(5):
                y = 130 + 100 * block
                for k, words in enumerate((f"In the spring of {1900 + 10 * n + block} they counted the {name.lower()} again,",
                                           "all along the river and up into the hills, and they wrote",
                                           "down what they found in the book of the parish, where")):
                    write(page, 72, y + 14 * k, words)
                last = write(page, 72, y + 42, f"it can be read by any man who asks for shelf {'abcdefghijklmno'[n * 5 + block]}.")
                if block < 2:
                    num = 2 * n + block + 1
                    places.append((name, num, page.number, write(page, last.x1, y + 42 - rise, str(num), mark)))
    notes = {}
    for name in ("Mills", "Bridges"):
        page = doc.new_page()
        write(page, 72, 80, f"Notes to {name}", 14, "tibo")
        for num in range(1, 7):
            y = 110 + 18 * num
            own = write(page, 72, y - rise, str(num), mark)
            write(page, own.x1 + 3, y, f"{name} book of the parish, leaf {num * 7}, where the count is given. [Return]")
            notes[name, num] = (page.number, y - 12)
    for name, num, page, area in places:
        to, y = notes[name, num]
        doc[page].insert_link({"kind": fitz.LINK_GOTO, "from": area, "page": to, "to": fitz.Point(72, y)})
    doc.save(path)
    doc.close()
    return path


@pytest.mark.parametrize(("mark", "rise"), [
    (7, 4),
    (11, 0),    # EB-506: a text layer in one size
    (11, 4),    # EB-506: raised, but as large as the words before it (a quotation in small type, "C.E." in small capitals)
])
def test_a_converted_book_links_every_reference_to_the_note_its_pdf_names(tmp_path, mark, rise) -> None:
    pdf = _whole_book(tmp_path / "book.pdf", mark, rise)
    said: list[str] = []
    ett.process_kindle_html(str(pdf), str(tmp_path / "book.html"), said.append, no_cache=True, extract_images=False)
    out = (tmp_path / "book.html").read_text(encoding="utf-8")
    assert note_link_faults(out) == ([], [])
    led = [(num, note) for _, num, note in _led(out)]
    assert led == [(str(num), f"{name} book of") for name in ("Mills", "Bridges") for num in range(1, 7)]
    assert any("12 of 12" in m and "EB-503" in m for m in said)
