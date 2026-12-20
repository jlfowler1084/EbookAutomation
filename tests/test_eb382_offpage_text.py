"""EB-382 D3: text that lies wholly outside the visible page is not part of the book.

pdfminer measures a page by its media box, the whole sheet. What a reader sees is the crop box, clipped to
the media box. Printers put slugs ("Macintosh HD:Users:...", "....indd 4 11/17/18 1:48 PM"), download
stamps and the back half of a wraparound cover outside it, and the HTML path printed them on every page.

The rule is per line: a line is dropped only when all of it lies outside the visible box, so a tight crop
box never clips the last letters off a real line. The visible box is computed as a viewer does: the crop box
and the media box are normalised (a file may give either one upside down), intersected, and mapped by the
same transform pdfminer applies to the page's content.

Invented pages only, plus one check per kind of real book that runs when the source file is present.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

TESTS_DIR = Path(__file__).resolve().parent
CODE_ROOT = TESTS_DIR.parent
sys.path.insert(0, str(CODE_ROOT / "tools"))

from extract_tts_text import extract_with_pdfminer_html  # noqa: E402

# Data lives in the main tree; a worktree has no processing/ of its own.
DATA_ROOT = CODE_ROOT if (CODE_ROOT / "processing").is_dir() else CODE_ROOT.parent.parent
BATCH_DIR = DATA_ROOT / "processing" / "batch-2026-06-07"

BODY = [
    "The harbour lay quiet under a grey morning sky, and the boats",
    "rocked against the stone quay while the gulls argued overhead.",
    "Nobody on the quay had seen the ship come in during the night,",
    "yet there she was, riding at anchor beyond the breakwater.",
]
SLUG = "PRINTERSLUG chapter03.indd 41 11/17/18 1:48 PM"


def _quiet(_msg: str) -> None:
    pass


def _body_page(doc, width: float = 432, height: float = 648, top: float = 200):
    page = doc.new_page(width=width, height=height)
    for i, line in enumerate(BODY):
        page.insert_text((54, top + i * 16), line, fontsize=11)
    return page


def _extract(pdf: Path, log=_quiet) -> str:
    paras, _ = extract_with_pdfminer_html(str(pdf), log)
    return "\n".join(p["text"] for p in paras if not p.get("is_page_marker"))


def _has_body(text: str) -> bool:
    flat = " ".join(text.split())
    return all(word in flat for word in ("harbour", "gulls", "anchor", "breakwater"))


# ── text outside the media box ────────────────────────────────────────────────

def test_a_stamp_below_the_page_is_dropped(tmp_path: Path) -> None:
    doc = fitz.open()
    page = _body_page(doc)
    page.insert_text((54, 648 + 14), SLUG, fontsize=7)  # baseline 14 pt below the bottom edge
    pdf = tmp_path / "below.pdf"
    doc.save(pdf)

    text = _extract(pdf)
    assert _has_body(text)
    assert "PRINTERSLUG" not in text


def test_a_sideways_watermark_left_of_the_page_is_dropped(tmp_path: Path) -> None:
    # Sideways letters come out one to a box ("P 8 4", "L S R E T N"), so compare with the clean page.
    clean = fitz.open()
    _body_page(clean)
    clean_pdf = tmp_path / "clean.pdf"
    clean.save(clean_pdf)

    doc = fitz.open()
    page = _body_page(doc)
    page.insert_text((-4, 500), SLUG, fontsize=7, rotate=90)  # runs up the outside of the left edge
    pdf = tmp_path / "left.pdf"
    doc.save(pdf)

    assert _extract(pdf) == _extract(clean_pdf)


# ── text in the bleed: inside the media box, outside the crop box ─────────────

def test_a_slug_in_the_bleed_is_dropped(tmp_path: Path) -> None:
    doc = fitz.open()
    page = _body_page(doc, width=504, height=720)
    page.insert_text((54, 18), SLUG, fontsize=7)  # in the top 36 pt the crop box leaves out
    page.set_cropbox(fitz.Rect(36, 36, 468, 684))
    pdf = tmp_path / "bleed.pdf"
    doc.save(pdf)

    text = _extract(pdf)
    assert _has_body(text)
    assert "PRINTERSLUG" not in text


def test_the_back_of_a_wraparound_cover_is_dropped(tmp_path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=1000, height=648)
    page.insert_text((60, 300), "BACKCOVER praise for the author from a newspaper", fontsize=11)
    page.insert_text((560, 300), "FRONTCOVER The Harbour at Night", fontsize=18)
    page.set_cropbox(fitz.Rect(520, 0, 1000, 648))  # the front half only
    pdf = tmp_path / "cover.pdf"
    doc.save(pdf)

    text = _extract(pdf)
    assert "FRONTCOVER" in text
    assert "BACKCOVER" not in text


def test_a_line_partly_outside_the_crop_box_is_kept_whole(tmp_path: Path) -> None:
    doc = fitz.open()
    page = _body_page(doc, width=504, height=720)
    page.insert_text((24, 420), "Straddling words begin left of the crop edge here.", fontsize=11)
    page.set_cropbox(fitz.Rect(36, 36, 468, 684))
    pdf = tmp_path / "straddle.pdf"
    doc.save(pdf)

    flat = " ".join(_extract(pdf).split())
    assert "Straddling words begin" in flat


# ── page boxes given in unusual forms ─────────────────────────────────────────

def test_text_on_a_page_with_an_upside_down_media_box_is_kept(tmp_path: Path) -> None:
    # MediaBox [0 666 540 0]: the same sheet, its y corners swapped. pdfminer shifts the content by the
    # raw corner, so a filter against its own page rectangle would drop every line on this page.
    doc = fitz.open()
    _body_page(doc, width=540, height=666)
    doc.xref_set_key(doc[0].xref, "MediaBox", "[0 666 540 0]")
    pdf = tmp_path / "inverted.pdf"
    doc.save(pdf)

    assert _has_body(_extract(pdf))


def test_text_on_a_rotated_page_with_a_crop_box_is_kept(tmp_path: Path) -> None:
    # A landscape page stored portrait: the text is drawn turned, so it reads upright once the page's
    # /Rotate 90 is applied (Origen's first page has this shape, with a crop box 9 pt short).
    # The words sit at the far right of the landscape page, past 612 pt: only a box turned with the page
    # keeps them.
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    for i, line in enumerate(["the harbour", "the gulls", "at anchor", "the breakwater"]):
        page.insert_text((200 + i * 16, 175), line, fontsize=11, rotate=90)
    page.set_cropbox(fitz.Rect(0, 9, 612, 792))
    page.set_rotation(90)
    pdf = tmp_path / "rotated.pdf"
    doc.save(pdf)

    assert _has_body(_extract(pdf))


def test_a_crop_box_with_no_area_filters_nothing(tmp_path: Path) -> None:
    doc = fitz.open()
    _body_page(doc)
    doc.xref_set_key(doc[0].xref, "CropBox", "[100 100 100 100]")
    pdf = tmp_path / "zero-crop.pdf"
    doc.save(pdf)

    assert _has_body(_extract(pdf))


# ── the log says what was left out, in counts ─────────────────────────────────

def test_the_log_counts_what_was_left_out(tmp_path: Path) -> None:
    doc = fitz.open()
    for _ in range(3):
        page = _body_page(doc)
        page.insert_text((54, 648 + 14), SLUG, fontsize=7)
    pdf = tmp_path / "three.pdf"
    doc.save(pdf)

    lines: list[str] = []
    _extract(pdf, lines.append)
    hits = [ln for ln in lines if "outside the visible page" in ln]
    assert len(hits) == 1
    assert "3 lines" in hits[0] and "3 pages" in hits[0]
    assert "PRINTERSLUG" not in hits[0]


def test_nothing_is_logged_when_nothing_is_outside(tmp_path: Path) -> None:
    doc = fitz.open()
    _body_page(doc)
    pdf = tmp_path / "clean.pdf"
    doc.save(pdf)

    lines: list[str] = []
    _extract(pdf, lines.append)
    assert not [ln for ln in lines if "outside the visible page" in ln]


# ── real books (run only where the source file is present) ────────────────────

def _book(pattern: str) -> Path | None:
    hits = sorted(BATCH_DIR.glob(pattern)) if BATCH_DIR.is_dir() else []
    return hits[0] if hits else None


@pytest.mark.parametrize("pattern, marker", [
    ("someAuthor - someTitle.pdf", "Created from"),   # download stamp below the page (D3, EB-382)
    ("Thomas J. Knock - To End All Wars*", ".indd"),  # InDesign slug in the bleed
])
def test_real_book_first_pages_carry_no_off_page_text(pattern: str, marker: str) -> None:
    pdf = _book(pattern)
    if pdf is None:
        pytest.skip(f"source not present: {pattern}")
    paras, _ = extract_with_pdfminer_html(str(pdf), _quiet, page_range=(0, 10))
    text = "\n".join(p["text"] for p in paras if not p.get("is_page_marker"))
    assert text.strip()
    assert marker not in text
