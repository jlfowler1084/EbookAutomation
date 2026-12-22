"""EB-428: one-line notes set in a row are one paragraph each, so every note number starts a paragraph.

A notes section set with a hanging indent puts each note number at the left edge and indents the lines after it.
Two one-line notes in a row share a font, a left edge and normal spacing, so they became one paragraph and the note
linker saw only the number that started it. The rule is for note contexts only (the bottom 15% of a page, or type
smaller than the book's body): numbered lines in body type are never split. The pages here are invented.
"""

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

BODY = 11
NOTE = 9
LEFT = 72
INDENT = 90


def _body_page(first_words="Plain prose"):
    """A page of full-width body prose, which fixes the book's body type at 11 pt."""
    return [(LEFT, 100 + i * 14, f"{first_words} line {i} of body text set in the size of the book's body.", BODY)
            for i in range(10)]


def _write_pdf(path, pages):
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page()
        for x, y, text, size in lines:
            page.insert_text((x, y), text, fontname="helv", fontsize=size)
    doc.save(path)


def _paragraphs(path):
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda message: None)
    return [p["text"] for p in paras if p["text"]]


def _full_line(size, prefix):
    """A line that runs to the right edge of the text (about 450 pt wide)."""
    words = prefix
    while fitz.get_text_length(words + " alpha", fontname="helv", fontsize=size) < 450:
        words += " alpha"
    return words


def _notes_page(entries, size=NOTE, top=100, step=12):
    """entries: (x, text) per line, one line each, from the top of the page."""
    return [(x, top + i * step, text, size) for i, (x, text) in enumerate(entries)]


def _notes(paras):
    return [p for p in paras if p[:1].isdigit()]


def test_one_line_notes_in_small_type_are_one_paragraph_each(tmp_path):
    pdf = tmp_path / "a.pdf"
    page = _notes_page([(LEFT, "1. Short note."), (LEFT, "2. Another short note."), (LEFT, "3. A third one.")])
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    assert _notes(_paragraphs(pdf)) == ["1. Short note.", "2. Another short note.", "3. A third one."]


def test_a_note_with_an_indented_second_line_stays_whole_and_the_next_note_starts_a_paragraph(tmp_path):
    pdf = tmp_path / "b.pdf"
    page = _notes_page([(LEFT, "3. A long note that goes on"), (INDENT, "to a second indented line."),
                        (LEFT, "4. Next."), (LEFT, "5. And one more.")])
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    assert _notes(_paragraphs(pdf)) == ["3. A long note that goes on to a second indented line.",
                                         "4. Next.", "5. And one more."]


def test_notes_in_the_footnote_zone_split_the_same_way(tmp_path):
    pdf = tmp_path / "c.pdf"
    # the bottom 15% of an 842 pt page starts at 715; the notes are in the body's own size
    page = _body_page()[:6] + [(LEFT, 740, "1 First footnote.", BODY), (LEFT, 752, "2 Second footnote.", BODY)]
    _write_pdf(pdf, [_body_page(), page])
    paras = _paragraphs(pdf)
    assert "1 First footnote." in paras and "2 Second footnote." in paras


def test_a_body_line_that_begins_with_a_number_that_is_not_the_next_note_is_not_split(tmp_path):
    pdf = tmp_path / "d.pdf"
    page = _notes_page([(LEFT, "1. Short note."), (LEFT, "1984 was the year of the thing.")])
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    assert "1. Short note. 1984 was the year of the thing." in _paragraphs(pdf)


def test_a_previous_line_that_runs_the_full_width_is_not_a_note_end(tmp_path):
    pdf = tmp_path / "e.pdf"
    full = _full_line(NOTE, "2. A note whose first line runs to the right edge")
    # set at x=36 so that the full line is not centred on the page, which would break the paragraph by itself
    page = _notes_page([(36, "1. Short note."), (36, full), (36, "3. Starts at the left edge.")])
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    paras = _paragraphs(pdf)
    assert any(p.startswith("2. A note whose") and p.endswith("3. Starts at the left edge.") for p in paras)


def test_numbered_steps_in_body_type_are_unchanged(tmp_path):
    pdf = tmp_path / "f.pdf"
    page = [(LEFT, 100, "1. Open the file.", BODY), (LEFT, 114, "2. Save it.", BODY),
            (LEFT, 128, "3. Close it.", BODY)]
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    assert "1. Open the file. 2. Save it. 3. Close it." in _paragraphs(pdf)


def test_an_ordinary_paragraph_with_a_first_line_indent_is_unchanged(tmp_path):
    pdf = tmp_path / "g.pdf"
    page = [(INDENT, 100, "An indented first line of prose in body type that", BODY),
            (LEFT, 114, "goes on over a second line.", BODY),
            (INDENT, 128, "A second paragraph starts here.", BODY)]
    _write_pdf(pdf, [_body_page(), _body_page(), page])
    paras = _paragraphs(pdf)
    assert "An indented first line of prose in body type that goes on over a second line. A second paragraph " \
           "starts here." in paras


def test_table_rows_and_listing_line_numbers_in_small_type_are_not_notes(tmp_path):
    pdf = tmp_path / "h.pdf"
    page = _notes_page([(LEFT, "1 1969 2606 53.5"), (LEFT, "2 1970 2711 54.1"), (LEFT, "3 1971 2800 55.0")])
    _write_pdf(pdf, [_body_page(), _body_page(), _body_page(), page])
    assert "1 1969 2606 53.5 2 1970 2711 54.1 3 1971 2800 55.0" in _paragraphs(pdf)
