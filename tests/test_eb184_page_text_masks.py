"""EB-184: a scan's 1-bit picture of its page's text is left out of the book; every other picture stays.

All pages here are invented. Kass holds each page's text as an image mask, and Schurer as a 1-bit grey scan
(CCITT), cropped to the text block (about 0.81 x 0.91 of the page) over a text layer of the same words. Each was
saved as a picture, so the Kindle file was 50 times the PDF and every page showed a dark box. The rule: a 1-bit
picture whose box holds at least 90% of its page's text-layer characters is left out. A page with no text layer
keeps its pictures. A book laid out from OCR is not changed here (EB-443).
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline

pymupdf = pytest.importorskip("pymupdf")

PAGE_W, PAGE_H = 400, 600
TEXT_BLOCK = (38.0, 27.0, 362.0, 573.0)          # 324 x 546: 0.81 x 0.91 of the page, as on Kass's pages
LINE = "the mill stood by the river for a hundred years"


def write_text(page, box, *, every=14):
    """Lines of a text layer inside ``box`` (x0, y0, x1, y1; top-left origin). Hidden, as a scan's OCR layer."""
    x0, y0, x1, y1 = box
    y = y0 + 11
    while y <= y1 - 3:
        page.insert_text((x0 + 2, y), LINE, fontsize=10, fontname="helv", render_mode=3)
        y += every


def append_content(page, ops: bytes):
    """Add a content stream to ``page``, after any it has."""
    doc = page.parent
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, ops)
    refs = " ".join(f"{x} 0 R" for x in [*page.get_contents(), xref])
    doc.xref_set_key(page.xref, "Contents", f"[{refs}]")


def register_xobject(page, name, xref):
    """Name the image object ``xref`` in the page's resources (made an object of their own first)."""
    doc = page.parent
    kind, value = doc.xref_get_key(page.xref, "Resources")
    if kind == "xref":
        resources = int(value.split()[0])
    else:
        resources = doc.get_new_xref()
        doc.update_object(resources, value if kind == "dict" else "<<>>")
        doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
    kind, value = doc.xref_get_key(resources, "XObject")
    if kind == "xref":
        doc.xref_set_key(int(value.split()[0]), name, f"{xref} 0 R")
    else:
        doc.xref_set_key(resources, f"XObject/{name}", f"{xref} 0 R")


def add_picture(page, box, kind, *, width=320, height=360, seed=1, name="Im1"):
    """Draw a stored picture filling ``box``: 'mask' (an image mask, as Kass), 'bit1' (1 bit per component,
    grey, as Schurer's CCITT scan) or 'grey8' (an 8-bit grey photo). Noise, so the saved file is over 3 KB."""
    doc = page.parent
    rng = random.Random(seed)
    if kind == "grey8":
        data = bytes(rng.getrandbits(8) for _ in range(width * height))
        keys = "/ColorSpace /DeviceGray /BitsPerComponent 8"
    else:
        data = bytes(rng.getrandbits(8) for _ in range(((width + 7) // 8) * height))
        keys = ("/ImageMask true /BitsPerComponent 1 /Decode [1 0]" if kind == "mask"
                else "/ColorSpace /DeviceGray /BitsPerComponent 1")
    xref = doc.get_new_xref()
    doc.update_object(xref, f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} {keys} >>")
    doc.update_stream(xref, data)
    register_xobject(page, name, xref)
    x0, y0, x1, y1 = box
    append_content(page, f"q {x1 - x0:.2f} 0 0 {y1 - y0:.2f} {x0:.2f} {PAGE_H - y1:.2f} cm /{name} Do Q\n".encode())


def build(tmp_path, pages, name="book.pdf"):
    """``pages``: one list per page of ('text', box) and ('mask' | 'bit1' | 'grey8', box) items."""
    doc = pymupdf.open()
    for n, items in enumerate(pages):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        for k, (kind, box) in enumerate(items):
            if kind == "text":
                write_text(page, box)
            else:
                add_picture(page, box, kind, seed=n * 10 + k + 1, name=f"Im{k}")
    path = tmp_path / name
    doc.save(path)
    doc.close()
    return str(path)


def extract(path, tmp_path, **kwargs):
    lines: list[str] = []
    result = pipeline.extract_pdf_images(path, str(tmp_path / "out"), lines.append, **kwargs)
    return [image["path"] for page in result.values() for image in page], lines


def test_the_pictures_are_what_the_rule_reads(tmp_path):
    """The invented pictures carry what real scans carry: 1 bit for a mask and a 1-bit scan, 8 for a photo."""
    path = build(tmp_path, [[("text", TEXT_BLOCK), ("mask", TEXT_BLOCK)], [("bit1", TEXT_BLOCK)],
                            [("grey8", TEXT_BLOCK)]])
    doc = pymupdf.open(path)
    bits = [[(info[4], doc.xref_get_key(info[0], "ImageMask")[1]) for info in page.get_images(full=True)]
            for page in doc]
    assert bits == [[(1, "true")], [(1, "null")], [(8, "null")]]
    words = doc[0].get_text("words")
    assert len(words) > 100 and doc[0].get_image_rects(doc[0].get_images(full=True)[0])[0].contains(
        pymupdf.Rect(words[0][:4]))


@pytest.mark.parametrize("kind", ["mask", "bit1"])
def test_a_1bit_picture_of_the_pages_text_is_left_out(tmp_path, kind):
    path = build(tmp_path, [[("text", TEXT_BLOCK), (kind, TEXT_BLOCK)]])
    saved, lines = extract(path, tmp_path)
    assert saved == []
    assert not list((tmp_path / "out" / "images").glob("*"))
    assert [line.strip() for line in lines if "page's text" in line] == [
        "Images: 1 left out as pictures of their page's text "
        "(1-bit, holding 90% or more of the page's text-layer characters)"]


def test_an_8bit_photo_over_the_same_text_is_kept(tmp_path):
    path = build(tmp_path, [[("text", TEXT_BLOCK), ("grey8", TEXT_BLOCK)]])
    saved, lines = extract(path, tmp_path)
    assert saved == ["images/img_001_00.png"]
    assert not any("page's text" in line for line in lines)


def test_a_1bit_drawing_away_from_the_text_is_kept(tmp_path):
    """The text is in the top half; the drawing below holds one line of it, well under 90%."""
    path = build(tmp_path, [[("text", (38, 27, 362, 300)), ("text", (60, 380, 340, 395)),
                             ("mask", (60, 330, 340, 560))]])
    saved, lines = extract(path, tmp_path)
    assert len(saved) == 1
    assert not any("page's text" in line for line in lines)


@pytest.mark.parametrize("bottom, lines_inside, kept", [(395, 26, True), (409, 27, False)])
def test_90pc_of_the_characters_is_the_line(tmp_path, bottom, lines_inside, kept):
    """Every line has the same letters: 26 of 29 lines in the box (89.7%) keep it, 27 of 30 (90%) do not."""
    path = build(tmp_path, [[("text", (38, 27, 362, bottom)), ("text", (38, 520, 362, 573)),
                             ("mask", (30, 20, 370, bottom + 5))]])
    lines = {round(w[3]) for w in pymupdf.open(path)[0].get_text("words")}
    assert (sum(1 for y in lines if y < bottom + 5), len(lines)) == (lines_inside, lines_inside + 3)
    saved, _ = extract(path, tmp_path)
    assert len(saved) == (1 if kept else 0)


def test_a_1bit_picture_on_a_page_with_no_text_layer_is_kept(tmp_path):
    path = build(tmp_path, [[("mask", TEXT_BLOCK)]])
    saved, lines = extract(path, tmp_path)
    assert saved == ["images/img_001_00.png"]
    assert not any("page's text" in line for line in lines)


@pytest.mark.parametrize("kind", ["grey8", "mask"])
def test_a_picture_over_90pc_of_the_page_is_left_out_as_before(tmp_path, kind):
    path = build(tmp_path, [[("text", TEXT_BLOCK), (kind, (5, 5, 395, 595))]])
    saved, lines = extract(path, tmp_path)
    assert saved == []
    assert re.search(r"none suitable \(1 skipped: small/full-page/duplicate\)", " ".join(lines)), lines
    assert not any("page's text" in line for line in lines)


def test_only_the_page_text_picture_goes_when_a_page_has_a_photo_too(tmp_path):
    path = build(tmp_path, [[("text", (38, 27, 362, 300)), ("mask", (38, 27, 362, 300)),
                             ("grey8", (60, 330, 340, 560))]])
    saved, lines = extract(path, tmp_path)
    assert saved == ["images/img_001_01.png"]
    assert any("Images: 1 left out as pictures of their page's text" in line for line in lines)


def test_the_rule_can_be_turned_off(tmp_path):
    path = build(tmp_path, [[("text", TEXT_BLOCK), ("mask", TEXT_BLOCK)]])
    saved, _ = extract(path, tmp_path, skip_page_text=False)
    assert saved == ["images/img_001_00.png"]


# ── Whole conversions: the text route leaves the picture out, a book laid out from OCR keeps it ──────────

BODY = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")
PAGES_READ = {1: f"## CHAPTER I.\n\n## THE MILL.\n\n{BODY}", 2: f"2 *The Mill.*\n\n{BODY}",
              3: f"*The Mill.* 3\n\n{BODY}", 4: f"4 *The Mill.*\n\n{BODY}"}
# Under 60% of the page, so the OCR book's own page-scan rule (max_page_share, EB-412) does not take it.
SMALL_BLOCK = (60.0, 60.0, 340.0, 540.0)          # 0.70 x 0.80 = 0.56 of the page


def convert(pdf, tmp_path, **kwargs):
    lines: list[str] = []
    result = pipeline.process_kindle_html(pdf, str(tmp_path / "out.txt"), lines.append, no_cache=True, **kwargs)
    return Path(result["html_path"]).read_text(encoding="utf-8"), lines


def pictures(html):
    return re.findall(r'<img src="(images/[^"]+)"', html)


def test_a_text_route_book_has_no_picture_of_its_page_text(tmp_path):
    pdf = build(tmp_path, [[("text", SMALL_BLOCK), ("mask", SMALL_BLOCK)] for _ in range(4)])
    html, lines = convert(pdf, tmp_path)
    assert pictures(html) == []
    assert "the mill stood by the river" in html                    # the text layer is the book's text
    assert any("Images: 4 left out as pictures of their page's text" in line for line in lines)


def test_a_book_laid_out_from_ocr_is_unchanged(tmp_path, monkeypatch):
    import local_vlm_ocr as ocr
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: {
        "text": "\n\n".join(f"<<PAGE:{n}>>\n{page}" for n, page in PAGES_READ.items()), "pages_processed": 4,
        "pages_reused": 0, "provider": "local", "extraction_method": "local_vision", "cost_usd": 0.0})
    pdf = build(tmp_path, [[("text", SMALL_BLOCK)]] + [[("text", SMALL_BLOCK), ("mask", SMALL_BLOCK)]
                                                       for _ in range(3)])
    html, lines = convert(pdf, tmp_path, use_gemini=True)
    assert pictures(html) == ["images/img_002_00.png", "images/img_003_00.png", "images/img_004_00.png"]
    assert not any("page's text" in line for line in lines)
