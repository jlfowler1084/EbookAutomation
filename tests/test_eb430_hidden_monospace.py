"""EB-430: the font of a hidden OCR text layer is not taken for code.

Some scanners (LuraDocument) set the invisible text layer of a scan (PDF render mode 3) in Courier. EB-348 takes a
paragraph in a monospace font for code and sets it in <pre>, so such a scan came out as one long code listing, with
every line break and line-end hyphen kept. A page whose monospace text is all hidden says nothing about how the page
is printed: its paragraphs are not code. Visible monospace text on a page leaves that page as it was.

The pages are invented and built with PyMuPDF; the extractor reads them with pdfminer, as it reads a real book.
"""

import sys
from pathlib import Path

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import extract_tts_text as ett  # noqa: E402

PROSE = [
    "The mill stood by the river for a hundred years and nobody in",
    "the valley could say who had built it. Some held that it was",
    "older than the bridge, and some that the bridge was built for it.",
    "The miller kept no books, and the parish kept them badly.",
]
CODE = ["def grind(corn):", "    return [sack * 2 for sack in corn]", "print(grind([1, 2, 3]))"]


def _page(doc, prose=(), prose_font="helv", prose_mode=0, code=(), code_mode=0, prose_opacity=1):
    page = doc.new_page()
    y = 72
    for line in prose:
        page.insert_text((72, y), line, fontsize=11, fontname=prose_font, render_mode=prose_mode,
                         fill_opacity=prose_opacity)
        y += 15
    y += 30
    for line in code:
        page.insert_text((72, y), line, fontsize=10, fontname="cour", render_mode=code_mode)
        y += 13


def _paras(tmp_path, build):
    doc = fitz.open()
    build(doc)
    path = tmp_path / "book.pdf"
    doc.save(path)
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda *a, **k: None)
    return [p for p in paras if not p.get("is_page_marker") and p.get("text", "").strip()]


def _monospace_by_page(paras):
    out = {}
    for p in paras:
        out.setdefault(p["page_number"], set()).add(bool(p.get("is_monospace")))
    return out


@pytest.mark.parametrize("mode, opacity", [(3, 1), (0, 0)])          # render mode 3, or drawn at no opacity
def test_prose_in_a_hidden_courier_layer_is_not_code(tmp_path, mode, opacity):
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, prose_font="cour", prose_mode=mode, prose_opacity=opacity))
    assert paras, "the hidden layer is read as text"
    assert not any(p.get("is_monospace") for p in paras)
    assert all(p.get("font_name") for p in paras)          # the font is still recorded


def test_a_code_listing_in_visible_courier_stays_code(tmp_path):
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, code=CODE))
    assert any(p.get("is_monospace") for p in paras)
    assert not any(p.get("is_monospace") for p in paras if "mill" in p["text"])


def test_hidden_courier_lines_on_a_page_of_visible_prose_are_not_code(tmp_path):
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, code=CODE, code_mode=3))
    assert any("grind" in p["text"] for p in paras)
    assert not any(p.get("is_monospace") for p in paras)


def test_visible_courier_on_a_page_with_a_hidden_courier_layer_leaves_the_page_as_it_was(tmp_path):
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, prose_font="cour", prose_mode=3, code=CODE))
    assert all(p.get("is_monospace") for p in paras)


def test_each_page_is_decided_by_its_own_text(tmp_path):
    def build(doc):
        _page(doc, PROSE, code=CODE)
        _page(doc, PROSE, prose_font="cour", prose_mode=3)
    by_page = _monospace_by_page(_paras(tmp_path, build))
    assert True in by_page[1]
    assert by_page[2] == {False}


def test_a_page_that_cannot_be_read_by_pymupdf_keeps_its_marks(tmp_path, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("no trace")
    monkeypatch.setattr(fitz.Page, "get_texttrace", broken)
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, prose_font="cour", prose_mode=3))
    assert all(p.get("is_monospace") for p in paras)


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_courier_drawn_on_the_page_in_any_visible_mode_is_code(tmp_path, mode):
    paras = _paras(tmp_path, lambda doc: _page(doc, PROSE, prose_font="cour", prose_mode=mode))
    assert all(p.get("is_monospace") for p in paras)
