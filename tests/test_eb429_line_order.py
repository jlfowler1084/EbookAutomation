"""EB-429: the paragraphs do not depend on the order pdfminer gives its text boxes in.

pdfminer orders the text boxes of a page by grouping them in a heap whose ties fall to ``id()``, so the order follows
memory addresses: it changes with the hash seed and with any change in the code that runs before. The extractor sorted
a page's lines by height alone, so pieces of one printed line (a date, a note's URL, a run of digits set apart) kept
that order, and the same book came out differently from run to run. The tests hand the extractor the boxes in another
order, which is what changes between runs, and expect the same paragraphs, each line read from left to right.
"""

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

PIECES = ((72, "alpha"), (140, "beta"), (210, "gamma"))


def _write_pdf(path, pieces):
    """A page of plain prose, then one printed line made of pieces set far apart (each its own pdfminer box),
    drawn in the content stream from right to left."""
    doc = fitz.open()
    page = doc.new_page()
    for i in range(8):
        page.insert_text((72, 120 + i * 14), f"Body line number {i} of plain prose for the size count.",
                         fontname="helv", fontsize=11)
    for x, word in reversed(pieces):
        page.insert_text((x, 400), word, fontname="helv", fontsize=11)
    doc.save(path)


def _paragraphs(path, monkeypatch, reorder=None):
    """The extractor's paragraph texts, with pdfminer's elements handed over in the order ``reorder`` gives."""
    if reorder is not None:
        original = ett._extract_page_with_timeout

        def handed_over(page_layout, timeout_seconds=30):
            elements = original(page_layout, timeout_seconds)
            return None if elements is None else reorder(list(elements))

        monkeypatch.setattr(ett, "_extract_page_with_timeout", handed_over)
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda message: None)
    return [p["text"] for p in paras if p["text"]]


@pytest.mark.parametrize("reorder", [
    pytest.param(lambda els: els[::-1], id="reversed"),
    pytest.param(lambda els: els[1:] + els[:1], id="rotated"),
])
def test_the_order_of_pdfminers_boxes_does_not_change_the_paragraphs(tmp_path, monkeypatch, reorder):
    pdf = tmp_path / "pieces.pdf"
    _write_pdf(pdf, PIECES)
    as_given = _paragraphs(pdf, monkeypatch)
    assert _paragraphs(pdf, monkeypatch, reorder) == as_given


def test_pieces_of_one_printed_line_read_from_left_to_right(tmp_path, monkeypatch):
    pdf = tmp_path / "pieces.pdf"
    _write_pdf(pdf, PIECES)
    for reorder in (None, lambda els: els[::-1]):
        text = " ".join(t for t in _paragraphs(pdf, monkeypatch, reorder)
                        if any(word in t for _, word in PIECES))
        assert [w for w in text.split() if w in {"alpha", "beta", "gamma"}] == ["alpha", "beta", "gamma"]


def test_lines_at_different_heights_keep_their_order_from_the_top(tmp_path, monkeypatch):
    """The tie-break only orders pieces at one height: a line above still comes before a line below, whatever
    its left edge."""
    pdf = tmp_path / "heights.pdf"
    doc = fitz.open()
    page = doc.new_page()
    for i in range(8):
        page.insert_text((72, 120 + i * 14), f"Body line number {i} of plain prose for the size count.",
                         fontname="helv", fontsize=11)
    page.insert_text((300, 400), "upper", fontname="helv", fontsize=11)
    page.insert_text((72, 414), "lower", fontname="helv", fontsize=11)
    doc.save(pdf)
    for reorder in (None, lambda els: els[::-1]):
        words = [w for t in _paragraphs(pdf, monkeypatch, reorder) for w in t.split() if w in {"upper", "lower"}]
        assert words == ["upper", "lower"]
