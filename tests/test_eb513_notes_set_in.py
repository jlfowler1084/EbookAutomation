"""EB-513: a footnote whose first line is set in begins a paragraph, also when the note before it fills its last line.

EB-428 looks for the next number at the notes' left edge. Many books set the first line of a note in, like a paragraph's,
so their notes were never found there, and a note was joined to the one before it unless that one's last line happened to
count as centred. What tells such a line is the page: a raised number with its value stands in the text above, and the
numbers of the notes go up. The pages here are invented.
"""

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

BODY = 11
NOTE = 8
LEFT = 72
SET_IN = 80
WIDTH = 450


def _full(size, prefix):
    """A line that runs to the right edge of the text."""
    words = prefix
    while fitz.get_text_length(words + " alpha", fontname="helv", fontsize=size) < WIDTH:
        words += " alpha"
    return words


def _write(path, notes, marks, *, size=NOTE):
    """Pages of prose, and one whose text has the raised numbers ``marks`` over ``notes``: (x, text) for each line."""
    doc = fitz.open()
    for number in range(4):
        page = doc.new_page()
        for i in range(12):
            page.insert_text((LEFT, 100 + i * 14), _full(BODY, f"Prose of page {number} line {i}"), fontname="helv",
                             fontsize=BODY)
    page = doc.new_page()
    for i in range(max(12, len(marks))):
        text = _full(BODY, f"Prose with a note line {i}")[:-12]
        page.insert_text((LEFT, 100 + i * 14), text, fontname="helv", fontsize=BODY)
        if i < len(marks):
            x = LEFT + fitz.get_text_length(text, fontname="helv", fontsize=BODY)
            page.insert_text((x, 96 + i * 14), str(marks[i]), fontname="helv", fontsize=6)
    for i, (x, text) in enumerate(notes):
        page.insert_text((x, 560 + i * 10), text, fontname="helv", fontsize=size)
    doc.save(path)


def _paragraphs(path):
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda message: None)
    return [p["text"] for p in paras if p["text"]]


def _starts(path, *words):
    """Which of these words begin a paragraph."""
    paras = _paragraphs(path)
    return [word for word in words if any(p.startswith(word) for p in paras)]


def test_a_note_set_in_begins_a_paragraph_after_a_full_line(tmp_path):
    notes = [(SET_IN, _full(NOTE, "1 Miller, History of Mills,")), (LEFT, _full(NOTE, "and the rest of the note")),
             (SET_IN, _full(NOTE, "2 Baker, History of Bread,")), (LEFT, "ends here."), (SET_IN, "3 Cook, ibid., 9.")]
    _write(tmp_path / "a.pdf", notes, [1, 2, 3])
    assert _starts(tmp_path / "a.pdf", "1 Miller", "2 Baker", "3 Cook") == ["1 Miller", "2 Baker", "3 Cook"]


def test_a_line_of_a_note_that_begins_with_a_figure_no_raised_number_has_goes_on(tmp_path):
    notes = [(SET_IN, _full(NOTE, "1 Miller, History of Mills,")), (LEFT, _full(NOTE, "17 April in the Mill Journal,")),
             (LEFT, "20 July in the last one.")]
    _write(tmp_path / "b.pdf", notes, [1, 2])
    assert _starts(tmp_path / "b.pdf", "1 Miller", "17 April", "20 July") == ["1 Miller"]


def test_a_line_of_a_note_whose_figure_is_also_a_raised_number_goes_on(tmp_path):
    """Note 5 cites "3 Kings" at the start of a line, and the text has a raised 3: the notes are past 3 by then."""
    notes = [(SET_IN, "3 Cook, ibid., 9."), (SET_IN, "4 Baker, ibid., 11."), (SET_IN, _full(NOTE, "5 Miller, Mills,")[:-1] + "."),
             (LEFT, _full(NOTE, "3 Kings and others,"))]
    _write(tmp_path / "c.pdf", notes, [3, 4, 5])
    assert _starts(tmp_path / "c.pdf", "3 Cook", "4 Baker", "5 Miller", "3 Kings") == ["3 Cook", "4 Baker", "5 Miller"]


def test_a_later_number_at_the_start_of_a_line_does_not_take_the_place_of_its_note(tmp_path):
    """Note 1 has a line that begins "3 Kings", and the notes 2 and 3 follow."""
    notes = [(SET_IN, _full(NOTE, "1 Miller, Mills,")[:-1] + "."), (LEFT, _full(NOTE, "3 Kings and others,")),
             (SET_IN, _full(NOTE, "2 Baker, Bread,")), (SET_IN, "3 Cook, ibid., 9.")]
    _write(tmp_path / "d.pdf", notes, [1, 2, 3])
    assert _starts(tmp_path / "d.pdf", "1 Miller", "3 Kings", "2 Baker", "3 Cook") == ["1 Miller", "2 Baker", "3 Cook"]


def test_text_in_body_type_is_never_divided(tmp_path):
    notes = [(SET_IN, _full(BODY, "1 Miller had a mill and")), (LEFT, _full(BODY, "2 Bakers came to him"))]
    _write(tmp_path / "e.pdf", notes, [1, 2], size=BODY)
    assert _starts(tmp_path / "e.pdf", "2 Bakers") == []


def _line_with_a_raised_2(path, x, y, text, size):
    """Add a line that ends in a raised 2 to the page of the notes."""
    doc = fitz.open(path)
    doc[4].insert_text((x, y), text, fontname="helv", fontsize=size)
    doc[4].insert_text((x + fitz.get_text_length(text, fontname="helv", fontsize=size), y - 3), "2", fontname="helv",
                       fontsize=size / 2)
    doc.saveIncr()
    doc.close()


def test_a_raised_number_inside_the_notes_is_no_reference(tmp_path):
    """Only a number in larger type than the notes' asks for a note; here the raised 2 stands in the first note."""
    path, size = tmp_path / "f.pdf", 9.5        # a raised figure is told only in lines of 9 pt or more
    _write(path, [(LEFT, ""), (LEFT, _full(size, "and Mill Kings.")[:-1] + "."), (LEFT, _full(size, "2 Kings and others,"))],
           [1], size=size)
    _line_with_a_raised_2(path, SET_IN, 560, _full(size, "1 Miller, History of Mills,")[:-8], size)
    assert any("<sup>2</sup>" in text for text in _paragraphs(path))
    assert _starts(path, "1 Miller", "2 Kings") == ["1 Miller"]


def test_a_raised_number_in_a_quotation_set_in_small_type_asks_for_its_note(tmp_path):
    """The quotation is smaller than the book's text, as notes are, and larger than the notes."""
    path = tmp_path / "q.pdf"
    _write(path, [(SET_IN, _full(NOTE, "1 Miller, History of Mills,")), (LEFT, _full(NOTE, "and Mill Kings.")),
                  (SET_IN, _full(NOTE, "2 Baker, ibid., 9."))], [1])
    _line_with_a_raised_2(path, LEFT, 400, _full(9.5, "A quotation in smaller type")[:-8], 9.5)
    assert _starts(path, "1 Miller", "2 Baker") == ["1 Miller", "2 Baker"]


def test_a_line_at_the_edge_under_an_unfinished_one_goes_on(tmp_path):
    """The page calls for note 1, whose own number is lost in the scan, and note 7 has a line that begins "1 Samuel"."""
    notes = [(SET_IN, "I Miller, ibid., 9."), (SET_IN, _full(NOTE, "7 Baker, History of Bread, and")),
             (LEFT, "1 Samuel in the middle.")]
    _write(tmp_path / "g.pdf", notes, [1, 7])
    assert _starts(tmp_path / "g.pdf", "7 Baker", "1 Samuel") == ["7 Baker"]


def test_a_line_at_the_edge_that_a_raised_number_calls_for_goes_on_when_the_one_above_is_unfinished(tmp_path):
    """As before, but the numbers would fit in order: the raised 8 has no note, and note 7 has a line "8 Samuel"."""
    notes = [(SET_IN, _full(NOTE, "7 Baker, History of Bread, and")), (LEFT, "8 Samuel in the middle.")]
    _write(tmp_path / "h.pdf", notes, [7, 8])
    assert _starts(tmp_path / "h.pdf", "7 Baker", "8 Samuel") == ["7 Baker"]


def test_a_note_set_in_begins_a_paragraph_also_when_the_one_above_ends_without_a_stop(tmp_path):
    notes = [(SET_IN, _full(NOTE, "7 Baker, History of Bread")), (LEFT, _full(NOTE, "and Butter, 9")),
             (SET_IN, "8 Cook, ibid., 9"), (SET_IN, "9 Miller, ibid., 11")]
    _write(tmp_path / "i.pdf", notes, [7, 8, 9])
    assert _starts(tmp_path / "i.pdf", "7 Baker", "8 Cook", "9 Miller") == ["7 Baker", "8 Cook", "9 Miller"]


def test_a_note_begins_a_paragraph_also_when_its_raised_number_stands_twice_in_the_text(tmp_path):
    notes = [(SET_IN, _full(NOTE, "7 Baker, History of Bread,")), (LEFT, _full(NOTE, "and Butter.")),
             (SET_IN, _full(NOTE, "8 Cook, ibid., 9.")), (SET_IN, "9 Miller, ibid., 11.")]
    _write(tmp_path / "j.pdf", notes, [7, 8, 8, 9])
    assert _starts(tmp_path / "j.pdf", "7 Baker", "8 Cook", "9 Miller") == ["7 Baker", "8 Cook", "9 Miller"]


def test_several_notes_of_one_page_may_have_the_same_number(tmp_path):
    notes = [(SET_IN, _full(NOTE, "1 Baker, History of Bread,")), (LEFT, _full(NOTE, "and Butter.")),
             (SET_IN, _full(NOTE, "1 Cook, ibid., 9."))]
    _write(tmp_path / "k.pdf", notes, [1, 1])
    assert _starts(tmp_path / "k.pdf", "1 Baker", "1 Cook") == ["1 Baker", "1 Cook"]


def _row(tmp_path, gap):
    """Two pieces of one printed row, ``gap`` points apart, the second beginning with the page's raised number."""
    first = "1 Baker, ibid., 9."
    notes = [(SET_IN, first)]
    _write(tmp_path / "row.pdf", notes, [1, 2])
    doc = fitz.open(tmp_path / "row.pdf")
    x = SET_IN + fitz.get_text_length(first, fontname="helv", fontsize=NOTE) + gap
    doc[4].insert_text((x, 560), "2 Cook, ibid., 11.", fontname="helv", fontsize=NOTE)
    doc.saveIncr()
    doc.close()
    return _starts(tmp_path / "row.pdf", "1 Baker", "2 Cook")


def test_notes_set_side_by_side_in_one_row_are_a_paragraph_each(tmp_path):
    assert _row(tmp_path, gap=3 * NOTE) == ["1 Baker", "2 Cook"]


def test_a_piece_of_a_row_a_word_space_behind_the_piece_before_goes_on(tmp_path):
    assert _row(tmp_path, gap=1.17 * NOTE) == ["1 Baker"]


def _footnotes(path):
    """The first words of the paragraphs taken for footnotes."""
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda message: None)
    return [" ".join(p["text"].split()[:2]) for p in paras if p.get("is_footnote")]


def test_a_note_called_for_is_a_footnote_also_high_on_the_page(tmp_path):
    """In type not much smaller than the text's, only the bottom of the page said so. A note that stands alone above it
    (it had been one paragraph with the notes below) was then left out of the page's footnotes, and lost its link."""
    notes = [(SET_IN, _full(10, "1 Miller, History of Mills,")), (LEFT, _full(10, "and the rest of the note")),
             (SET_IN, _full(10, "2 Baker, History of Bread,")), (LEFT, "ends here.")]
    _write(tmp_path / "f.pdf", notes, [1, 2], size=10)
    assert _footnotes(tmp_path / "f.pdf") == ["1 Miller,", "2 Baker,"]


def test_a_numbered_line_that_no_raised_number_calls_for_is_no_footnote_there(tmp_path):
    notes = [(SET_IN, _full(10, "1 Miller, History of Mills,")), (LEFT, _full(10, "and the rest of the note")),
             (SET_IN, _full(10, "2 Baker, History of Bread,")), (LEFT, "ends here.")]
    _write(tmp_path / "g.pdf", notes, [], size=10)
    assert _footnotes(tmp_path / "g.pdf") == []


def test_what_stands_under_a_note_called_for_belongs_to_the_notes(tmp_path):
    """A paragraph between two notes that is no footnote cuts the page's footnotes in two, and only the first half was
    linked."""
    notes = [(SET_IN, _full(10, "1 Miller, History of Mills,")), (200, "(Autumn), 258."),
             (SET_IN, _full(10, "2 Baker, History of Bread,")), (LEFT, "ends here.")]
    _write(tmp_path / "h.pdf", notes, [1, 2], size=10)
    assert _footnotes(tmp_path / "h.pdf") == ["1 Miller,", "(Autumn), 258.", "2 Baker,"]


def _para(text, page, size=BODY, **more):
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "char_count": len(text), "line_count": 1, **more}


def _rejoined(paras):
    ett.rejoin_html_fragments(paras, BODY, lambda message: None)
    return [p["text"] for p in paras if p.get("text")]


def test_a_sentence_takes_no_page_number_from_below_short_notes():
    """Every note of the page is short, so all were passed over as small print, and the page number under them went into
    the sentence."""
    paras = [_para("The change went on for years. Over the course", 7),
             _para("1 Miller, 24.", 7, NOTE, is_footnote=True, _called_note=True), _para("108", 7, BODY - 0.5),
             {"is_page_marker": True, "page_number": 8, "text": ""}, _para("of the century it came to an end.", 8)]
    assert _rejoined(paras) == ["The change went on for years. Over the course of the century it came to an end.",
                                "1 Miller, 24.", "108"]


def test_a_finished_sentence_with_a_mark_takes_no_page_number_either():
    paras = [_para("So he said.<sup>1</sup>", 7),
             _para("1 Miller, 24.", 7, NOTE, is_footnote=True, _called_note=True), _para("236", 7, BODY - 0.5),
             {"is_page_marker": True, "page_number": 8, "text": ""}, _para("Another page begins here.", 8)]
    assert _rejoined(paras) == ["So he said.<sup>1</sup>", "1 Miller, 24.", "236", "Another page begins here."]
