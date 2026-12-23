"""EB-465: text that the OCR model made up on a page without print is left out of the book.

Paper lets the print of its other side through, and on a blank page the model reads that print as
text, or invents some. Every page here is invented and drawn; no book text or scan is used.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pymupdf = pytest.importorskip("pymupdf")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import local_vlm_ocr as ocr  # noqa: E402
from blank_pages import is_without_print, letters_in, pages_without_print  # noqa: E402
from llm_providers.base import VisionResponse  # noqa: E402

H, W = 1100, 800
PAPER, INK = 160, 30


def paper(level=PAPER):
    return np.full((H, W), level, np.uint8)


def type_set(page, lines, level, *, top=120, left=100, per_line=50, height=10, width=6):
    """Lines of letters, each a small separate mark of one grey level."""
    for line in range(lines):
        y = top + line * 2 * height
        for n in range(per_line):
            x = left + n * (width + 4)
            page[y:y + height, x:x + width] = level
    return page


def show_through(page=None, lines=20):
    """The other side's print, a tenth darker than the paper: what a blank page of a scan looks like."""
    page = paper() if page is None else page
    return type_set(page, lines, int(PAPER * 0.9))


def specks(page, count, level=INK, seed=3):
    rng = np.random.default_rng(seed)
    for _ in range(count):
        y, x = int(rng.integers(20, H - 20)), int(rng.integers(20, W - 20))
        page[y:y + 5, x:x + 4] = level
    return page


# ── The picture of one page ──────────────────────────────────────────────────


def test_a_blank_page_with_the_other_side_showing_through_has_no_print():
    assert is_without_print(show_through(), 800)


@pytest.mark.parametrize("level", [120, 160, 255])
def test_a_clean_blank_page_has_no_print(level):
    assert is_without_print(paper(level), 300)


def test_a_few_words_read_on_a_blank_page_are_enough():
    assert is_without_print(show_through(lines=1), 13)


def test_specks_and_the_dark_edge_of_the_scan_are_no_print():
    page = specks(specks(show_through(), 3), 20, int(PAPER * 0.8), seed=4)
    page[:, :12] = 10
    page[-9:, :] = 10
    assert is_without_print(page, 500)


@pytest.mark.parametrize("side", ["right", "bottom"])
def test_crumbs_inside_the_dark_edge_of_the_scan_are_the_edge(side):
    """The shadow in the gutter has a ragged border: bits of it stand apart from it."""
    page = paper()
    page[:, -20:] = 10
    page[500:530, -60:-20] = 10
    for y in (40, 160, 900):
        page[y:y + 5, -45:-41] = 10
    if side == "bottom":
        page = np.rot90(page, 3).copy()
    assert is_without_print(page, 15)


def test_a_line_beside_a_dark_edge_is_print():
    page = paper()
    page[:, -40:] = 10
    page[300:302, :] = 10                               # a rule across the page joins the edge: no strip
    assert not is_without_print(type_set(page, 1, INK, top=500, per_line=6), 6)


def test_a_line_inside_a_dark_frame_round_the_page_is_print():
    """The scanner's lid shows on all four sides: one mark as large as the page."""
    page = paper()
    page[:12, :] = page[-12:, :] = page[:, :12] = page[:, -12:] = 10
    assert not is_without_print(type_set(page, 1, INK, top=500, per_line=12), 700)


def test_dust_is_no_print():
    page = show_through()
    rng = np.random.default_rng(5)
    for y, x in zip(rng.integers(20, H - 20, 200), rng.integers(20, W - 20, 200)):
        page[y:y + 2, x:x + 2] = INK
    assert is_without_print(page, 800)


@pytest.mark.parametrize("ink", [0.2, 0.45, 0.6])
def test_a_short_line_is_print_when_the_model_read_far_more_than_it_says(ink):
    page = type_set(paper(), 1, int(PAPER * ink), top=500, per_line=9)
    assert not is_without_print(page, 800)


@pytest.mark.parametrize("letters", [5, 6, 12])
def test_one_short_line_is_print(letters):
    page = type_set(show_through(), 1, INK, top=500, per_line=letters)
    assert not is_without_print(page, letters)


def test_a_short_line_is_kept_when_the_model_read_the_other_side_as_well():
    page = type_set(show_through(), 1, INK, top=700, per_line=9)
    assert not is_without_print(page, 800)


def test_a_faint_short_line_is_print():
    page = type_set(paper(), 1, int(PAPER * 0.8), top=500, per_line=9)
    assert not is_without_print(page, 9)


def test_a_title_in_very_large_type_is_print():
    page = show_through()
    for n in range(4):
        page[300:480, 80 + 170 * n:200 + 170 * n] = INK
    assert not is_without_print(page, 40)


def test_pencil_notes_are_print():
    assert not is_without_print(type_set(paper(), 4, int(PAPER * 0.8), per_line=30), 1300)


def test_a_plate_is_print():
    page = paper()
    page[200:800, 150:152] = page[200:800, 648:650] = INK
    page[200:202, 150:650] = page[798:800, 150:650] = INK
    assert not is_without_print(page, 60)


def test_light_lettering_on_a_dark_cover_is_print():
    page = paper(50)
    assert not is_without_print(type_set(page, 1, 75, top=400, per_line=30), 40)


def test_a_light_label_on_a_dark_cover_is_print():
    page = paper(50)
    page[350:500, 200:550] = 190
    assert not is_without_print(type_set(page, 1, 20, top=420, left=250, per_line=20), 200)


def test_a_title_in_large_light_type_on_a_dark_cover_is_print():
    page = paper(50)
    for n in range(4):
        page[300:480, 80 + 170 * n:200 + 170 * n] = 120
    assert not is_without_print(page, 40)


# ── The pages of a PDF ───────────────────────────────────────────────────────


def pdf_of(path, *pages, size=(400, 550)):
    doc = pymupdf.open()
    for page in pages:
        pix = pymupdf.Pixmap(pymupdf.csGRAY, page.shape[1], page.shape[0], page.tobytes(), False)
        doc.new_page(width=size[0], height=size[1]).insert_image(pymupdf.Rect(0, 0, *size), pixmap=pix)
    doc.save(str(path))
    return str(path)


def test_letters_are_counted_without_marks_tags_and_notes_on_pictures():
    assert letters_in("## II\n\n*Two mills*, <b>1901</b>\n\n[Image: a mill by a river]") == 2 + 8 + 4
    assert letters_in("* * *") == 0


def test_only_pages_whose_text_the_picture_cannot_hold_are_named(tmp_path):
    book = pdf_of(tmp_path / "b.pdf", type_set(paper(), 20, INK), show_through(), show_through(), paper())
    assert pages_without_print(book, {1: "x" * 900, 2: "x" * 700, 3: "", 4: "* * *"}) == [2]


@pytest.mark.parametrize("size", [(80, 110), (400, 550), (1600, 2200)])
def test_the_paper_size_the_pdf_declares_makes_no_difference(tmp_path, size):
    book = pdf_of(tmp_path / "b.pdf", type_set(paper(), 1, INK, per_line=12), show_through(), size=size)
    assert pages_without_print(book, {1: "x" * 12, 2: "x" * 700}) == [2]


def test_a_small_picture_that_holds_the_text_of_its_page_is_print(tmp_path):
    """Some scanners store the words of a page as small pictures over a plain background."""
    doc = pymupdf.open(pdf_of(tmp_path / "plain.pdf", paper()))
    words = type_set(paper()[:20, :300], 1, INK, top=5, left=10, per_line=20)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, 300, 20, words.tobytes(), False)
    doc[0].insert_image(pymupdf.Rect(50, 100, 200, 110), pixmap=pix)
    doc.save(str(tmp_path / "b.pdf"))
    assert pages_without_print(str(tmp_path / "b.pdf"), {1: "x" * 20}) == []


# ── Whole-book OCR ───────────────────────────────────────────────────────────

INVENTED = "## The Old Mill\n\n" + "The mill was sold to nobody at all. " * 12


class Server:
    """Reads page 1 rightly and invents a text on page 2."""

    def __init__(self):
        self.asked = []

    def describe(self, refresh=False):
        return {"base_url": "http://vision:8080/v1", "model_served": "sb-vision", "n_ctx": 32768,
                "total_slots": 1, "probe_ok": True, "model_path": "/m/vision.gguf", "build_info": "b1"}

    def output_budget_for(self, count):
        return 8192

    def call(self, payload):
        page = int(payload["messages"][1]["content"][0]["text"].split()[2])
        self.asked.append(page)
        return VisionResponse(f"<<PAGE:{page}>>\n" + {1: "x" * 900, 2: INVENTED, 3: "For Ann"}[page], 100, 20)


def png(page):
    pix = pymupdf.Pixmap(pymupdf.csGRAY, page.shape[1], page.shape[0], page.tobytes(), False)
    return pix.tobytes("png")


@pytest.fixture
def scan(tmp_path, monkeypatch):
    """A page of text, a blank page and a dedication, and a way to read them with a stand-in model."""
    pages = {1: type_set(paper(), 20, INK), 2: show_through(), 3: type_set(paper(), 1, INK, per_line=6)}
    pdf = pdf_of(tmp_path / "book.pdf", *pages.values())
    monkeypatch.setenv("EBOOK_OCR_PAGE_DIR", str(tmp_path / "pages"))
    for name in ("EBOOK_OCR_TARGET", "EBOOK_OCR_TARGET_IDENTITY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("LOCAL_LLM_N_CTX", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_VISION_MODEL"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("EBOOK_OCR_PROVIDER", "local")
    monkeypatch.setattr(ocr, "load_settings_json", lambda: {
        "visual_qa": {"local_base_url": "http://vision:8080/v1", "local_model": "sb-vision"}})
    monkeypatch.setattr(ocr, "_get_page_count", lambda path: 3)
    seen = dict(pages)
    monkeypatch.setattr(ocr, "_render_pages", lambda path, numbers, **kw: [(n, png(seen[n])) for n in numbers])
    server = Server()
    monkeypatch.setattr(ocr, "LocalVisionProvider", lambda **kw: server)
    logs = []

    def read(path=pdf, **kwargs):
        return ocr.extract_text_ocr(str(path), logs.append, **kwargs)

    read.logs, read.server, read.seen, read.pdf, read.store = logs, server, seen, pdf, tmp_path / "pages"
    return read


def test_invented_text_is_left_out_and_the_page_is_named(scan):
    result = scan()
    assert result["blank_pages"] == [2]
    assert result["pages"] == {1: "x" * 900, 2: "", 3: "For Ann"}
    assert "mill" not in result["text"] and "<<PAGE:2>>" in result["text"]
    assert result["pages_processed"] == 3
    said = [m for m in scan.logs if "no print on" in m]
    assert len(said) == 1 and "page 2" in said[0] and "WARN" not in said[0]


def test_what_the_model_said_stays_in_the_saved_pages_and_is_judged_again(scan):
    first = scan()
    saved = "".join(p.read_text(encoding="utf-8") for p in scan.store.glob("*.jsonl"))
    assert json.dumps(INVENTED.strip())[1:-1] in saved
    again = scan()
    assert scan.server.asked == [1, 2, 3] and again["pages_reused"] == 3
    assert again["text"] == first["text"] and again["blank_pages"] == [2]


def test_text_stays_when_the_picture_the_model_was_given_shows_print(scan):
    """The two PDF readers can disagree: one that cannot decode a scan draws an empty page."""
    scan.seen[2] = type_set(paper(), 20, INK)
    result = scan()
    assert result["blank_pages"] == [] and "mill" in result["pages"][2]


@pytest.mark.parametrize("answer", ["raise", "nothing", "no picture"])
def test_text_stays_when_the_second_look_fails(scan, monkeypatch, answer):
    scan()

    def broken(path, numbers, **kw):
        if answer == "raise":
            raise OSError("no renderer")
        return [] if answer == "nothing" else [(n, b"no picture") for n in numbers]

    monkeypatch.setattr(ocr, "_render_pages", broken)
    result = scan()
    assert result["blank_pages"] == [] and "mill" in result["pages"][2]
    assert any("[WARN]" in m and "print" in m for m in scan.logs)


def test_a_file_that_cannot_be_opened_a_second_time_changes_nothing(scan, monkeypatch):
    import blank_pages

    def fails(*args):
        raise RuntimeError("cannot open broken document")

    monkeypatch.setattr(blank_pages, "pages_without_print", fails)
    result = scan()
    assert "mill" in result["pages"][2] and result["blank_pages"] == []
    assert any("[WARN]" in m and "print" in m for m in scan.logs)


def test_without_numpy_and_scipy_nothing_is_left_out_and_the_log_says_so(scan, monkeypatch):
    monkeypatch.setitem(sys.modules, "scipy", None)
    result = scan()
    assert "mill" in result["pages"][2] and result["blank_pages"] == []
    assert any("numpy or scipy not installed" in m for m in scan.logs)


def test_the_second_look_is_at_the_resolution_the_model_was_given(scan, monkeypatch):
    asked = []

    def spy(path, numbers, **kw):
        asked.append((list(numbers), kw.get("dpi")))
        return [(n, png(scan.seen[n])) for n in numbers]

    monkeypatch.setattr(ocr, "_render_pages", spy)
    scan(dpi=170)
    assert asked == [([1], 170), ([2], 170), ([3], 170), ([2], 170)]


def test_a_book_without_blank_pages_is_drawn_once_only(scan, monkeypatch):
    scan()
    monkeypatch.setattr(ocr, "_render_pages", lambda *a, **k: pytest.fail("no second look is needed"))
    monkeypatch.setattr("blank_pages.is_without_print", lambda gray, letters: False)
    assert scan()["blank_pages"] == []
