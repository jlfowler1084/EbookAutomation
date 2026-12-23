"""EB-412: a whole book read by vision OCR goes through the page-layout step, and only such a book does."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline
import local_vlm_ocr as ocr

BODY = ("The mill stood by the river for a hundred years and nobody in the valley could say who had built it. "
        "Some held that it was older than the bridge.")
PAGES = [
    f"## CHAPTER I.\n\n## THE MILL.\n\n{BODY}",
    f"2 *The Mill.*\n\n{BODY}[^1] It was let to the miller under the autho-\n\n[^1]: See the parish book.",
    f"*The Mill.* 3\n\nrity of the parish.\n\n## § I.—*The Wheel.*\n\n{BODY}",
    f"4 *The Mill.*\n\n{BODY}",
]
PAGES_READ = dict(enumerate(PAGES, 1))


@pytest.fixture
def scan(tmp_path):
    """Four pages, each one picture that covers 87% of the width, as the real scans do."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for shade in range(4):
        page = document.new_page(width=400, height=600)
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 348, 600), False)
        pixmap.set_rect(pixmap.irect, (200 + shade, 190, 180))
        for x in range(0, 348, 3):
            for y in range(0, 600, 7):
                pixmap.set_pixel(x, y, ((x * 7 + y) % 255, (x * y) % 255, shade * 40))
        page.insert_image(fitz.Rect(0, 0, 348, 600), pixmap=pixmap)
    path = tmp_path / "scan.pdf"
    document.save(path)
    return str(path)


@pytest.fixture
def read_by_ocr(monkeypatch):
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: {
        "text": "\n\n".join(f"<<PAGE:{n}>>\n{page}" for n, page in PAGES_READ.items()), "pages_processed": 4, "pages_reused": 0, "provider": "local",
        "extraction_method": "local_vision", "cost_usd": 0.0})


def convert(pdf, tmp_path, log=lambda m: None, **kwargs):
    result = pipeline.process_kindle_html(pdf, str(tmp_path / "out.txt"), log, no_cache=True, **kwargs)
    return result, Path(result["html_path"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("route", [{"use_gemini": True}, {"use_vision": True}])
def test_the_book_has_its_headings_and_no_page_furniture(scan, tmp_path, read_by_ocr, route):
    _, html = convert(scan, tmp_path, **route)
    heads = [(m[0], re.sub(r"<[^>]+>", "", m[1])) for m in re.findall(r"<(h[1-6])[^>]*>(.*?)</\1>", html)]
    assert heads == [("h1", "Chapter I. The Mill"), ("h2", "§ I.—The Wheel")]
    assert "authority of the parish" in re.sub(r"<[^>]+>", "", html)
    assert re.findall(r'id="page_(\d)"', html) == ["1", "2", "3", "4"]
    assert html.count('href="#footnote_fn_1"') == 1


def test_the_page_scans_are_not_pasted_into_the_book(scan, tmp_path, read_by_ocr):
    _, html = convert(scan, tmp_path, use_gemini=True)
    assert "<figure>" not in html


def test_a_stamp_on_every_page_is_no_illustration_but_a_picture_is(scan, tmp_path, read_by_ocr):
    fitz = pytest.importorskip("fitz")
    document = fitz.open(scan)

    def picture(width, height, seed):
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, width, height), False)
        for x in range(width):
            for y in range(height):
                pixmap.set_pixel(x, y, ((x * 7 + y * seed) % 255, (x * y + seed) % 255, (seed * 40) % 255))
        return pixmap
    for n, page in enumerate(document):                 # "Digitized by ...", each with its own specks
        page.insert_image(fitz.Rect(190 + n % 2, 570, 270 + n % 2, 590), pixmap=picture(240, 110, n + 1))
    document[2].insert_image(fitz.Rect(100, 200, 250, 350), pixmap=picture(150, 150, 9))
    stamped = tmp_path / "stamped.pdf"
    document.save(stamped)
    _, html = convert(str(stamped), tmp_path, use_gemini=True)
    assert html.count("<figure>") == 1
    assert html.index('id="page_3"') < html.index("<figure>") < html.index('id="page_4"')


def test_the_result_and_the_log_report_the_layout(scan, tmp_path, read_by_ocr):
    lines: list[str] = []
    result, _ = convert(scan, tmp_path, log=lines.append, use_gemini=True)
    assert result["ocr_layout"]["h1"] == 1 and result["ocr_layout"]["joined_words"] == 1
    assert any("OCR layout" in line for line in lines)


def test_a_line_that_was_read_but_not_printed_is_a_warning(monkeypatch):
    import ocr_page_layout
    real = ocr_page_layout.layout_book

    def loses_a_line(text):
        layout = real(text)
        layout.report["unaccounted_lines"] = 2
        layout.dropped += [(3, "unaccounted", "the wheel was mended"), (4, "unaccounted", "and sold")]
        return layout
    monkeypatch.setattr(ocr_page_layout, "layout_book", loses_a_line)
    lines: list[str] = []
    pipeline._layout_ocr_book(f"<<PAGE:1>>\n{BODY}", lines.append)
    assert [line.strip() for line in lines if "[WARN]" in line] == [
        "[WARN] OCR layout: 2 lines that were read are not in the book (pages 3, 4)"]


def test_the_result_names_the_pages_of_lines_that_are_not_in_the_book(scan, tmp_path, read_by_ocr, monkeypatch):
    import ocr_page_layout
    real = ocr_page_layout.layout_book

    def loses_a_line(text):
        layout = real(text)
        layout.report["unaccounted_lines"] = 1
        layout.dropped.append((3, "unaccounted", "the wheel was mended"))
        return layout
    monkeypatch.setattr(ocr_page_layout, "layout_book", loses_a_line)
    result, _ = convert(scan, tmp_path, use_gemini=True)
    assert result["ocr_layout"]["unaccounted_lines"] == 1 and result["ocr_layout"]["unaccounted_pages"] == [3]
    assert "wheel was mended" not in str(result["ocr_layout"])


@pytest.mark.parametrize("route", [{"use_gemini": True}, {"use_vision": True}])
@pytest.mark.parametrize("found, named", [({"blank_pages": [2]}, [2]), ({}, [])])
def test_the_result_names_the_pages_without_print(scan, tmp_path, monkeypatch, route, found, named):
    """EB-465. A paid provider's answer has no such list."""
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: {
        "text": f"<<PAGE:1>>\n{PAGES[0]}\n\n<<PAGE:2>>\n\n\n<<PAGE:3>>\n{BODY}\n\n<<PAGE:4>>\n{BODY}",
        "pages_processed": 4, "pages_reused": 0, "provider": "local", "extraction_method": "local_vision",
        "cost_usd": 0.0, **found})
    result, _ = convert(scan, tmp_path, **route)
    assert result["ocr_layout"]["blank_pages"] == named


@pytest.mark.parametrize("rules", ["blank_pages.py", "scan_pictures.py", "ocr_double_pages.py"])
def test_a_change_to_a_rule_file_makes_cached_books_stale(monkeypatch, rules):
    """EB-465, EB-470, EB-487: these rules decide what text and pictures a book has, so the cache key covers them."""
    read = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: read(self) + (b"#" if self.name == rules else b""))
    assert pipeline._compute_pipeline_hash() != pipeline._PIPELINE_HASH


def test_the_result_names_pages_that_need_a_look(scan, tmp_path, read_by_ocr, monkeypatch):
    """Lists of pages reach the caller, not only counts; text of the book does not."""
    monkeypatch.setitem(PAGES_READ, 3, f"*The Mill.* 3\n\n{BODY} It was sold to a man from the\n\n"
                                       f"The Parish of York bought the wheel.\n\nFIG. 1.—The Wheel.")
    result, _ = convert(scan, tmp_path, use_gemini=True)
    assert result["ocr_layout"]["broken_off_pages"] == [3]
    assert result["ocr_layout"]["picture_pages"] == [3]
    assert not [value for value in result["ocr_layout"].values() if "Wheel" in str(value)]


def test_a_picture_that_is_in_the_book_is_not_missing(scan, tmp_path, read_by_ocr, monkeypatch):
    monkeypatch.setitem(PAGES_READ, 3, f"*The Mill.* 3\n\n{BODY}\n\nFIG. 1.—The Wheel.")
    monkeypatch.setattr(pipeline, "extract_pdf_images",
                        lambda *a, **k: {3: [{"path": "images/wheel.png", "caption": ""}]})
    result, html = convert(scan, tmp_path, use_gemini=True)
    assert html.count("<figure>") == 1 and result["ocr_layout"]["picture_pages"] == []


def engraved_scan(tmp_path, *on_pages, box=(80, 200, 240, 340)):
    """Four page scans of paper only, but these hold a framed engraving filled with hatching (EB-414)."""
    fitz = pytest.importorskip("fitz")
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    x0, y0, x1, y1 = box
    document = fitz.open()
    for n in range(1, 5):
        gray = np.full((600, 348), 235, np.uint8)
        if n in on_pages:
            gray[y0:y0 + 2, x0:x1] = gray[y1 - 2:y1, x0:x1] = gray[y0:y1, x0:x0 + 2] = gray[y0:y1, x1 - 2:x1] = 20
            for y in range(y0, y1):
                gray[y, x0 + (y % 5):x1:5] = 20
        pixmap = fitz.Pixmap(fitz.csGRAY, 348, 600, gray.tobytes(), False)
        document.new_page(width=400, height=600).insert_image(fitz.Rect(0, 0, 348, 600), pixmap=pixmap)
    document.save(tmp_path / "engraved.pdf")
    return str(tmp_path / "engraved.pdf")


def figures(html):
    return re.findall(r'<figure><img src="([^"]+)"', html)


def test_a_picture_in_the_page_scan_is_cut_out_and_set_before_its_caption(tmp_path, read_by_ocr, monkeypatch):
    monkeypatch.setitem(PAGES_READ, 3, f"*The Mill.* 3\n\n{BODY}\n\nFIG. 1.—The Wheel.")
    result, html = convert(engraved_scan(tmp_path, 3), tmp_path, use_gemini=True)
    assert figures(html) == ["images/scan_003_01.jpg"]
    assert (tmp_path / "images" / "scan_003_01.jpg").is_file()
    assert html.index('id="page_3"') < html.index("<figure>") < html.index("FIG. 1")
    assert result["ocr_layout"]["pictures_cut"] == 1 and result["ocr_layout"]["picture_pages"] == []
    assert result["ocr_layout"]["whole_page_pictures"] == []


def test_pictures_that_cover_most_of_their_page_on_most_pages_are_named(tmp_path, read_by_ocr):
    result, _ = convert(engraved_scan(tmp_path, 2, 3, 4, box=(20, 30, 328, 570)), tmp_path, use_gemini=True)
    assert result["ocr_layout"]["pictures_cut"] == 3
    assert result["ocr_layout"]["whole_page_pictures"] == [2, 3, 4]   # EB-424: worth a look at those pages


def test_a_page_with_a_picture_of_its_own_is_not_cut_as_well(tmp_path, read_by_ocr, monkeypatch):
    monkeypatch.setattr(pipeline, "extract_pdf_images",
                        lambda *a, **k: {3: [{"path": "images/wheel.png", "caption": ""}]})
    _, html = convert(engraved_scan(tmp_path, 3), tmp_path, use_gemini=True)
    assert figures(html) == ["images/wheel.png"]


def test_a_small_picture_before_the_text_begins_is_not_cut(tmp_path, read_by_ocr, monkeypatch):
    monkeypatch.setitem(PAGES_READ, 1, "THE MILL\n\nA HISTORY")
    monkeypatch.setitem(PAGES_READ, 2, "CONTENTS\n\nChapter I. The Mill . . . 3")
    result, html = convert(engraved_scan(tmp_path, 2), tmp_path, use_gemini=True)
    assert figures(html) == [] and result["ocr_layout"]["pictures_cut"] == 0


def test_a_small_picture_in_a_paper_followed_by_the_next_papers_part_heading_is_cut(tmp_path, read_by_ocr, monkeypatch):
    monkeypatch.setitem(PAGES_READ, 1, f"THE MILL\n\n{BODY}")
    monkeypatch.setitem(PAGES_READ, 2, f"2 *The Mill.*\n\n{BODY}\n\nFIG. 1.—The Wheel.\n\n{BODY}")
    monkeypatch.setitem(PAGES_READ, 4, f"4 *The Mill.*\n\n{BODY}\n\nTHE RIVER SURVEY\n\nPart IV.—The Upper Reaches\n\n{BODY}")
    result, html = convert(engraved_scan(tmp_path, 2), tmp_path, use_gemini=True)
    assert figures(html) == ["images/scan_002_01.jpg"]  # EB-431: taken for front matter, as the Part IV began the text
    assert result["ocr_layout"]["picture_pages"] == []


def test_marks_the_layout_left_without_a_note_are_not_linked_by_guess(scan, tmp_path, monkeypatch):
    """EB-468: with no note linked at all, the book went on to the linker for books with a text layer."""
    pages = [f"## CHAPTER I.\n\n## THE MILL.\n\n{BODY}[^1] {BODY}[^2]", f"{BODY}\n\n## THE RULES.\n\n1. The gate is shut at dusk.\n\n"
             f"2. The wheel is stopped on Sundays.\n\n{BODY}"]
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: {
        "text": "\n\n".join(f"<<PAGE:{n}>>\n{page}" for n, page in enumerate(pages, 1)), "pages_processed": 2, "pages_reused": 0,
        "provider": "local", "extraction_method": "local_vision", "cost_usd": 0.0})
    monkeypatch.setattr(pipeline, "_link_endnotes", lambda html, log: pytest.fail("linked by guess"))
    lines = []
    result, html = convert(scan, tmp_path, lines.append, use_gemini=True)
    assert result["ocr_layout"]["references_without_note"] == 2 and "footnote_" not in html
    assert any("0 of 0 notes linked; 2 marks have no note" in line for line in lines)


def test_the_log_says_how_many_misread_marks_were_put_right(monkeypatch):
    import ocr_page_layout
    real = ocr_page_layout.layout_book

    def puts_two_right(text):
        layout = real(text)
        layout.report.update(notes=9, notes_linked=9, repaired_note_marks=2)
        return layout
    monkeypatch.setattr(ocr_page_layout, "layout_book", puts_two_right)
    lines: list[str] = []
    pipeline._layout_ocr_book(f"<<PAGE:1>>\n{BODY}", lines.append)
    assert any(line.endswith("9 of 9 notes linked; 2 misread marks put right") for line in lines)


@pytest.mark.parametrize("found, said", [
    (209, ["  OCR layout: two book pages on a scan; 209 of 290 scans taken apart, the others show no sign of the right page"]),
    (0, [])])
def test_the_log_says_that_a_scan_holds_two_book_pages(monkeypatch, found, said):
    import ocr_page_layout
    real = ocr_page_layout.layout_book

    def finds(text):
        layout = real(text)
        layout.report.update(double_pages=found, pages=290)
        return layout
    monkeypatch.setattr(ocr_page_layout, "layout_book", finds)
    lines: list[str] = []
    pipeline._layout_ocr_book(f"<<PAGE:1>>\n{BODY}", lines.append)
    assert [line for line in lines if "two book pages" in line] == said


def test_skipping_footnotes_leaves_them_out(scan, tmp_path, read_by_ocr):
    _, html = convert(scan, tmp_path, use_gemini=True, skip_footnotes=True)
    assert "See the parish book" not in html and "noteref" not in html


def test_a_pdf_with_its_own_text_does_not_use_the_step(tmp_path, monkeypatch):
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for _ in range(3):
        document.new_page().insert_textbox(fitz.Rect(60, 60, 540, 780), f"{BODY} " * 8, fontsize=11)
    document.save(tmp_path / "text.pdf")
    import ocr_page_layout
    monkeypatch.setattr(ocr_page_layout, "layout_book", lambda text: pytest.fail("layout step used"))
    result, _ = convert(str(tmp_path / "text.pdf"), tmp_path, extract_images=False)
    assert "ocr_layout" not in result
