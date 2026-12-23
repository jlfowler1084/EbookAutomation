"""EB-434: a scan whose hidden OCR layer was fitted to the letter boxes keeps its sentences whole.

Such a layer is set in one font, each line stretched to its letters, so the size changes from line to line and is
small against the line distance. The extractor started a paragraph at each change and took the pieces for headings.
The pages are invented and built with PyMuPDF; the extractor reads them with pdfminer, as it reads a real book.
"""

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

LEFT, RIGHT, PITCH = 72, 540, 22
NOISE = [9, 12.5, 10, 11, 8.5, 11.5, 13, 9.5, 10.5, 12]
SENTENCE = ("the mill stood by the river for a hundred years and nobody in the valley could say who had built it or "
            "why the bridge beside it was so much older than the road that led there ")


def _lines(n, first="The miller", last_short=True):
    """n printed lines of one paragraph, each about 62 letters."""
    words = (first + " " + SENTENCE * 12).split()
    out = []
    for _ in range(n):
        text = ""
        while len(text) < 58:
            text += words.pop(0) + " "
        out.append(text.strip())
    if last_short:
        out[-1] = "and so it was."
    return out


def _put(page, y, text, size, x0=LEFT, x1=RIGHT, font="helv", mode=3):
    """The text stretched to reach from x0 to x1, as such a layer has it."""
    stretch = (x1 - x0) / fitz.get_text_length(text, fontname=font, fontsize=size)
    page.insert_text((x0, y), text, fontsize=size, fontname=font, render_mode=mode,
                     morph=(fitz.Point(x0, y), fitz.Matrix(stretch, 1)))


def _paragraph(page, y, lines, sizes=NOISE, **kw):
    for i, text in enumerate(lines):
        short = len(text) < 40
        _put(page, y, text, sizes[i % len(sizes)], x1=LEFT + 110 if short else RIGHT, **kw)
        y += PITCH
    return y


def _book(path, build=None, pages=4, **kw):
    doc = fitz.open()
    for n in range(pages):
        page = doc.new_page()
        y = _paragraph(page, 120, _lines(12, first=f"Paragraph {n}"), **kw)
        _paragraph(page, y, _lines(12, first=f"Another {n}"), **kw)
    if build:
        build(doc)
    doc.save(path)
    return str(path)


def _paras(path, log=lambda *a, **k: None):
    paras, _ = ett.extract_with_pdfminer_html(path, log)
    return [p for p in paras if not p.get("is_page_marker") and p.get("text", "").strip()]


def test_each_printed_paragraph_is_one_paragraph(tmp_path):
    log = []
    paras = _paras(_book(tmp_path / "book.pdf"), log.append)
    assert [p["text"].split()[0] for p in paras] == ["Paragraph", "Another"] * 4
    assert all(p["text"].endswith("so it was.") for p in paras)
    assert len({p["font_size"] for p in paras}) == 1
    assert any("EB-434" in entry for entry in log)
    assert all(p.get("_running_text") and p.get("_inside_page") for p in paras)


def test_a_paragraph_goes_on_into_the_foot_of_the_page(tmp_path):
    def long_page(doc):
        _paragraph(doc.new_page(), 80, _lines(33, first="Whole"))        # to 784 of 842 pt; the notes' zone is the last 15%
    whole = [p for p in _paras(_book(tmp_path / "book.pdf", long_page)) if p["page_number"] == 5]
    assert len(whole) == 1 and whole[0]["text"].endswith("so it was.")


def test_the_pieces_of_a_printed_line_come_in_order(tmp_path):
    def two_pieces(doc):
        page = doc.new_page()
        lines = _lines(12, first="Pieces")
        for i, text in enumerate(lines[:-1]):
            if i != 5:
                _put(page, 120 + i * PITCH, text, NOISE[i % 10])
        _put(page, 120 + 5 * PITCH, "the left piece", 11, x1=200)
        _put(page, 117 + 5 * PITCH, "and the right piece", 11, x0=320)    # a little higher on the page
    text = " ".join(p["text"] for p in _paras(_book(tmp_path / "book.pdf", two_pieces)))
    assert "the left piece and the right piece" in text


def test_a_title_stays_a_paragraph_of_its_own_and_larger(tmp_path):
    def chapter(doc):
        page = doc.new_page()
        _put(page, 100, "The Bridge", 20, x0=230, x1=380)
        _paragraph(page, 170, _lines(12))
    paras = _paras(_book(tmp_path / "book.pdf", chapter))
    title = next(p for p in paras if "The Bridge" in p["text"])
    assert title["text"] == "The Bridge" and title.get("_set_apart")
    assert title["font_size"] > max(p["font_size"] for p in paras if p is not title) + 5


@pytest.mark.parametrize("kw", [{"mode": 0}, {"font": "cour"}], ids=["drawn text", "another font on some pages"])
def test_other_books_are_not_touched(tmp_path, kw):
    def more(doc):
        page = doc.new_page()
        _paragraph(page, 120, _lines(12), **kw)
    path = _book(tmp_path / "book.pdf", more, pages=1 if "mode" in kw else 4)
    log = []
    paras = _paras(path, log.append)
    assert not any("EB-434" in entry for entry in log)
    assert not any(p.get("_running_text") or p.get("_set_apart") for p in paras)
    assert len(paras) > 20                                  # still broken at every change of size


def test_a_look_at_the_layer_that_fails_leaves_the_sizes_alone(tmp_path, monkeypatch):
    path = _book(tmp_path / "book.pdf")

    def fail(*args, **kwargs):
        raise ValueError("no layer")
    monkeypatch.setattr(ett, "_fitted_layer_type", fail)
    log = []
    assert len(_paras(path, log.append)) > 20
    assert any("[WARN]" in entry and "fitted OCR layer (ValueError)" in entry for entry in log)


# ---------------------------------------------------------------- the rejoin at a page turn

def _para(text, page, **kw):
    return {"text": text, "page_number": page, "font_size": 11.0, "is_bold": False, "is_italic": False,
            "is_centered": False, "is_all_caps": False, "char_count": len(text), "font_name": "Helvetica", **kw}


def _rejoined(*paras):
    out = list(paras)
    ett.rejoin_html_fragments(out, 11.0, lambda *a: None)
    return [p["text"] for p in out if p["text"]]


HEAD = _para("The Miller and His Daughter", 2, _set_apart=True, is_centered=True)


def test_a_sentence_goes_on_over_the_running_head_of_the_next_page():
    assert _rejoined(_para("The river rose and the mill was", 1, _running_text=True), dict(HEAD),
                     _para("cut off from the valley for a week.", 2, _running_text=True)) == [
        "The river rose and the mill was cut off from the valley for a week.", "The Miller and His Daughter"]


def test_a_new_sentence_after_the_running_head_is_not_joined():
    first, last = "The river rose and the mill was", "Cut off from the valley, he waited for a week."
    assert _rejoined(_para(first, 1, _running_text=True), dict(HEAD), _para(last, 2, _running_text=True)) == [
        first, HEAD["text"], last]


def test_nothing_is_joined_over_a_title_on_the_same_page():
    first, last = "The river rose and the mill was", "cut off from the valley for a week."
    assert _rejoined(_para(first, 2, _running_text=True), dict(HEAD), _para(last, 2, _running_text=True)) == [
        first, HEAD["text"], last]


def test_a_chapter_number_does_not_begin_the_opening_sentence():
    assert _rejoined(_para("Fifteen", 3, _set_apart=True), _para("the river rose in the night.", 3, _running_text=True)
                     ) == ["Fifteen", "the river rose in the night."]


# ---------------------------------------------------------------- a sentence that comes back

def _html(repeated, amid=8, **kw):
    """Eight pages of a book of 160 carry the line: 5% of them, where running heads stand on 10% or more. On the
    first ``amid`` pages it has the marks in ``kw``."""
    paras = []
    for page in range(20, 180, 20):
        paras.append(_para(f"Page {page} tells of the river, the valley, and the people who lived beside the mill.", page))
        paras.append(_para(repeated, page, **(kw if page <= amid * 20 else {})))
        paras.append(_para(f"It was the custom of year {page} to pay the miller in corn and never in coin.", page))
    return ett.format_paragraphs_as_html(paras, 11.0, bookmarks=[], log=lambda *a: None)[0]


def test_a_repeated_sentence_amid_the_text_is_kept():
    assert _html("We proceed thus to the First Article:", _inside_page=True).count("We proceed thus") == 8


def test_a_sentence_amid_the_text_does_not_count_towards_a_running_head():
    """Amid the text on four pages, at the edge of four more: four copies at the edge are no running head."""
    assert _html("We proceed thus to the First Article:", amid=4, _inside_page=True).count("We proceed thus") == 8


def test_a_sentence_amid_the_text_is_kept_though_a_running_head_has_its_words():
    """Amid the text on two pages, at the edge of six more: those are a running head, of which the first is kept."""
    assert _html("We proceed thus to the First Article:", amid=2, _inside_page=True).count("We proceed thus") == 3


@pytest.mark.parametrize("text, kw", [("We proceed thus to the First Article:", {}), ("First Article", {"_inside_page": True})],
                         ids=["not known to be amid the text", "too short for a sentence"])
def test_other_repeated_lines_are_still_taken_for_running_heads(text, kw):
    assert _html(text, **kw).count(text) == 1
