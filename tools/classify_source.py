#!/usr/bin/env python3
"""Pre-flight PDF source classification.

Analyzes a PDF in 3-5 seconds to determine its source type (digital-native,
scan with text, scan without text) so the converge loop can route it to the
right extraction strategy sequence before iteration 1.

CLI:
    python tools/classify_source.py --input "book.pdf"

Output (JSON to stdout):
    {
        "classification": "digital_native",
        "confidence": 0.92,
        "signals": { ... },
        "recommended_strategies": ["html_extraction", "legacy", "column_aware"],
        "flags": { ... },
        "route": "text",
        "route_reason": "text_layer",
        "page_yield": {"pages": 312, "low_text_pages": 4, "low_text_share": 0.0128,
                       "low_text_chars": 50, "mixed": false,
                       "hidden_text_share": 0.0, "hidden_text_layer": false}
    }

``route`` (EB-394) is how Convert-ToKindle reads the book: "ocr" (whole-book local OCR) when at
least ``route_min_low_text_share`` of its pages carry fewer than ``route_low_text_chars`` characters
of text, otherwise "text". It is counted over every page, unlike the sampled ``classification``,
which keeps its own meaning for its other readers. A PDF that cannot be read gives "text" with
reason "classifier_failed": a broken classifier never stops a digital book.

``hidden_text_layer`` (EB-479) says that the text of a text-routed book is a scan's own OCR, drawn so
that nobody sees it (``hidden_text_share`` of the characters on 25 sampled pages). It changes no
route: Convert-ToKindle only names -UseOCR as the way to read such a book again.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

from pathlib import Path
from typing import Any

logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s: %(message)s',
    stream=sys.stderr,  # keep stdout clean for JSON output
)
log = logging.getLogger(__name__)

# --- Known PDF producer strings ---
SCAN_PRODUCERS = [
    "google", "abbyy", "xerox", "kofax", "scansn", "fujitsu",
    "canon", "epson", "hp scan", "naps2", "vuescan",
]
DIGITAL_PRODUCERS = [
    "indesign", "acrobat", "latex", "word", "libreoffice", "prince",
    "weasyprint", "wkhtmltopdf", "quark", "scribus", "pages",
    "openoffice", "microsoft",
]

# EB-394: the route thresholds (overridden by the "classify" block of config/settings.json).
# Measured 2026-12-19 on 63 bench/archive PDFs and 435 library PDFs: the books with no text layer sit
# at 0.96-1.00, every other book at or below 0.70 (data/batch_reports/eb394-routing/).
ROUTE_DEFAULTS = {
    "route_low_text_chars": 50,         # a page with fewer characters than this is a low-text page
    "route_min_low_text_share": 0.90,   # this share of low-text pages or more: the book routes to OCR
    "route_warn_low_text_share": 0.20,  # a text-routed book at this share or more is flagged "mixed"
    # EB-479: this share of invisible characters or more: the text is a scan's own OCR. Of 498 PDFs measured
    # 2026-12-22, one lies between 0.50 and 0.90 (data/batch_reports/eb420-text-layer/, the census).
    "route_hidden_text_share": 0.90,
}


def _load_config():
    """Load classify settings from config/settings.json if available."""
    config_path = Path(__file__).resolve().parent.parent / "config" / "settings.json"
    defaults = {
        "sample_pages": 3,
        "min_text_density_digital": 500,
        "min_text_density_scan_with_text": 50,
        "scan_producers": SCAN_PRODUCERS,
        **ROUTE_DEFAULTS,
    }
    if config_path.exists():
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            classify_cfg = cfg.get("classify", {})
            for k, v in classify_cfg.items():
                defaults[k] = v
        except Exception:
            pass
    return defaults


def _pick_sample_pages(total_pages, n_samples=3):
    """Pick n body pages to sample, skipping front matter (first 5 pages)."""
    if total_pages <= 5:
        # Very short PDF — sample what we can
        return [max(0, total_pages - 1)]

    body_start = min(5, total_pages - 1)
    body_end = total_pages - 1

    if n_samples == 1:
        return [body_start]

    # Pick: page ~10 (or body_start), page at 33%, page at 66%
    candidates = [
        min(10, body_end),
        body_start + (body_end - body_start) // 3,
        body_start + 2 * (body_end - body_start) // 3,
    ]
    # De-duplicate and clamp
    pages = sorted(set(max(body_start, min(p, body_end)) for p in candidates))
    return pages[:n_samples]


def _signal_file_size_ratio(pdf_path, page_count):
    """Signal 1: File size per page ratio (instant)."""
    file_size = os.path.getsize(pdf_path)
    if page_count <= 0:
        return file_size, 0.0
    bytes_per_page = file_size / page_count
    kb_per_page = bytes_per_page / 1024.0
    log.info("Signal 1 (file size): %.1f KB/page (%d bytes, %d pages)",
             kb_per_page, file_size, page_count)
    return file_size, kb_per_page


def _signal_text_density(pdf_path, sample_pages):
    """Signal 2: Text density sampling via pypdf (< 2 seconds)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        log.warning("pypdf not available — skipping text density signal")
        return None, [], []

    try:
        reader = PdfReader(pdf_path)
    except Exception as e:
        log.warning("pypdf failed to open PDF: %s", e)
        return None, [], []

    char_counts = []
    texts = []
    for page_idx in sample_pages:
        if page_idx >= len(reader.pages):
            continue
        try:
            text = reader.pages[page_idx].extract_text() or ""
            char_counts.append(len(text.strip()))
            texts.append(text)
        except Exception:
            char_counts.append(0)

    if not char_counts:
        return 0.0, char_counts, []

    avg_density = sum(char_counts) / len(char_counts)
    log.info("Signal 2 (text density): %.1f chars/page avg (samples: %s)",
             avg_density, char_counts)
    return avg_density, char_counts, texts


def _signal_image_vs_text(pdf_path, sample_pages):
    """Signal 3: Image vs text object ratio via PyMuPDF + column detection."""
    try:
        import fitz  # pymupdf
    except ImportError:
        log.warning("pymupdf not available — skipping image/text signal")
        return None, 0, False

    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        log.warning("pymupdf failed to open PDF: %s", e)
        return None, 0, False

    image_dominant_count = 0
    two_column_count = 0

    for page_idx in sample_pages:
        if page_idx >= len(doc):
            continue
        page = doc[page_idx]

        # Check text blocks vs images
        text_blocks = page.get_text("blocks")
        images = page.get_images(full=True)
        text_block_count = len([b for b in text_blocks if b[6] == 0])  # type 0 = text

        # Image dominance: no text blocks but has images
        if text_block_count == 0 and len(images) > 0:
            image_dominant_count += 1
        elif len(images) > 0:
            # Check if images cover > 80% of page area
            page_area = page.rect.width * page.rect.height
            img_area = 0
            for img in images:
                # Get image bounding boxes from the page
                # img tuple: (xref, smask, width, height, bpc, colorspace, alt.colorspace, name, filter, referencer)
                pass  # We can't easily get bbox from get_images; use block-level check instead
            # Fallback: if only 1 text block and multiple images, likely scan
            if text_block_count <= 1 and len(images) >= 1:
                image_dominant_count += 1

        # Column detection: check if text block x-coordinates cluster into two groups
        if text_block_count >= 4:
            x_coords = sorted([b[0] for b in text_blocks if b[6] == 0])
            page_width = page.rect.width
            mid = page_width / 2.0

            left_blocks = [x for x in x_coords if x < mid * 0.8]
            right_blocks = [x for x in x_coords if x > mid * 0.6]

            if left_blocks and right_blocks and len(left_blocks) >= 2 and len(right_blocks) >= 2:
                # Check that left and right clusters are distinct
                left_max = max(left_blocks)
                right_min = min(right_blocks)
                if right_min - left_max > page_width * 0.05:
                    two_column_count += 1

    doc.close()

    image_dominant = image_dominant_count >= 2 or (
        len(sample_pages) == 1 and image_dominant_count == 1
    )
    likely_two_column = two_column_count >= 2 or (
        len(sample_pages) == 1 and two_column_count == 1
    )

    log.info("Signal 3 (image/text): %d/%d image-dominant pages, two_column=%s",
             image_dominant_count, len(sample_pages), likely_two_column)
    return image_dominant, image_dominant_count, likely_two_column


def _signal_producer(pdf_path):
    """Signal 4: PDF Producer and Creator metadata (instant)."""
    producer = None
    creator = None
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        meta = reader.metadata
        if meta:
            producer = meta.get('/Producer', '') or ''
            if not producer:
                producer = getattr(meta, 'producer', '') or ''
            creator = meta.get('/Creator', '') or ''
            if not creator:
                creator = getattr(meta, 'creator', '') or ''
    except Exception:
        pass

    if not producer:
        # Try pymupdf as fallback
        try:
            import fitz
            doc = fitz.open(pdf_path)
            meta = doc.metadata
            producer = meta.get('producer', '') or ''
            creator = creator or meta.get('creator', '') or ''
            doc.close()
        except Exception:
            pass

    log.info("Signal 4 (producer): '%s'", producer or '(none)')
    return producer or '', creator or ''


def _hidden_text_share(doc: Any) -> float | None:
    """EB-479: the share of a book's characters drawn invisible, or None when it cannot be told. Never raises:
    it only decides a hint, so a failure must not touch the route."""
    try:
        import hidden_text
        return hidden_text.hidden_share(doc)["s0"]
    except Exception as exc:  # noqa: BLE001 - no hint, and nothing else changes
        log.debug("Route: could not look for a hidden text layer (%s)", type(exc).__name__)
        return None


def route_pdf(pdf_path: str | Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide how Convert-ToKindle reads a PDF (EB-394), from the text on every page.

    Returns ``{"route": "ocr"|"text", "route_reason": ..., "page_yield": {...}}``. Never raises:
    a PDF that cannot be opened, needs a password or has no pages gives ``route="text"`` with
    ``route_reason="classifier_failed"``.
    """
    cfg = dict(ROUTE_DEFAULTS)
    cfg.update(config if config is not None else _load_config())
    low_chars = int(cfg["route_low_text_chars"])
    min_share = float(cfg["route_min_low_text_share"])
    warn_share = float(cfg["route_warn_low_text_share"])
    hidden_min = float(cfg["route_hidden_text_share"])

    out: dict[str, Any] = {
        "route": "text",
        "route_reason": "classifier_failed",
        "page_yield": {"pages": 0, "low_text_pages": 0, "low_text_share": 0.0,
                       "low_text_chars": low_chars, "mixed": False,
                       "hidden_text_share": None, "hidden_text_layer": False},
    }
    try:
        import fitz  # pymupdf
    except ImportError:
        log.warning("Route: pymupdf not available, routing to text (classifier_failed)")
        return out
    try:
        with fitz.open(str(pdf_path)) as doc:
            if doc.needs_pass:
                log.warning("Route: the PDF needs a password, routing to text (classifier_failed)")
                return out
            pages = doc.page_count
            if pages <= 0:
                log.warning("Route: the PDF has no pages, routing to text (classifier_failed)")
                return out
            low = sum(1 for page in doc if len(page.get_text().strip()) < low_chars)
            share = low / pages
            # A tiny tolerance so that a share exactly on the threshold (9 of 10 pages) is never lost to rounding.
            route = "ocr" if share >= min_share - 1e-9 else "text"
            hidden = _hidden_text_share(doc) if route == "text" else None
    except Exception as exc:   # any unreadable file: the book still converts, as text
        log.warning("Route: could not read the PDF (%s), routing to text (classifier_failed)",
                    type(exc).__name__)
        return out

    out["route"] = route
    out["route_reason"] = "no_text_layer" if route == "ocr" else "text_layer"
    out["page_yield"].update(
        pages=pages, low_text_pages=low, low_text_share=round(share, 4),
        mixed=route == "text" and share >= warn_share - 1e-9,
        hidden_text_share=hidden, hidden_text_layer=hidden is not None and hidden >= hidden_min - 1e-9,
    )
    log.info("Route: %s (%s): %d of %d pages under %d characters",
             route, out["route_reason"], low, pages, low_chars)
    return out


def classify_pdf(pdf_path: str | Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Classify a PDF source file. Returns a dict with classification results.

    The result also carries the EB-394 route (see ``route_pdf``), decided before anything else so
    that a PDF this function cannot classify still has one.
    """
    if config is None:
        config = _load_config()

    pdf_path = str(pdf_path)
    routing = route_pdf(pdf_path, config)
    result = {
        "classification": "unknown",
        "confidence": 0.0,
        "signals": {
            "text_density_per_page": 0.0,
            "file_size_per_page_kb": 0.0,
            "text_pages_sampled": 0,
            "text_pages_with_content": 0,
            "image_dominant_pages": 0,
            "pdf_producer": "",
            "pdf_creator": "",
            "has_text_layer": False,
            "total_pages": 0,
        },
        "recommended_strategies": [],
        "flags": {
            "skip_html_extraction": False,
            "needs_ocr": False,
            "likely_two_column": False,
            "needs_paid_tier": False,
            "recommended_paid_tier": None,
        },
        **routing,
    }

    # Get page count via pypdf
    total_pages = 0
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        total_pages = len(reader.pages)
    except ImportError:
        log.error("pypdf not available — cannot classify")
        return result
    except Exception as e:
        log.error("Failed to read PDF: %s", e)
        return result

    if total_pages == 0:
        log.warning("PDF has 0 pages")
        return result

    result["signals"]["total_pages"] = total_pages

    n_samples = config.get("sample_pages", 3)
    sample_pages = _pick_sample_pages(total_pages, n_samples)
    result["signals"]["text_pages_sampled"] = len(sample_pages)

    # Signal 1: File size ratio
    file_size, kb_per_page = _signal_file_size_ratio(pdf_path, total_pages)
    result["signals"]["file_size_per_page_kb"] = round(kb_per_page, 1)

    # Signal 2: Text density
    text_density, char_counts, _sampled_texts = _signal_text_density(pdf_path, sample_pages)
    if text_density is not None:
        result["signals"]["text_density_per_page"] = round(text_density, 1)
        result["signals"]["text_pages_with_content"] = sum(1 for c in char_counts if c > 50)
        result["signals"]["has_text_layer"] = text_density > 50
    else:
        text_density = 0.0

    # Signal 3: Image vs text (pymupdf) + column detection
    image_dominant = False
    image_dominant_count = 0
    likely_two_column = False
    img_result = _signal_image_vs_text(pdf_path, sample_pages)
    if img_result[0] is not None:
        image_dominant, image_dominant_count, likely_two_column = img_result
        result["signals"]["image_dominant_pages"] = image_dominant_count
        result["flags"]["likely_two_column"] = likely_two_column

    # Signal 4: Producer metadata
    producer, creator = _signal_producer(pdf_path)
    result["signals"]["pdf_producer"] = producer
    result["signals"]["pdf_creator"] = creator

    # --- Classification decision tree ---
    min_digital = config.get("min_text_density_digital", 500)
    min_scan_text = config.get("min_text_density_scan_with_text", 50)
    scan_producers_list = config.get("scan_producers", SCAN_PRODUCERS)

    producer_lower = producer.lower()
    is_scan_producer = any(sp in producer_lower for sp in scan_producers_list)
    is_digital_producer = any(dp in producer_lower for dp in DIGITAL_PRODUCERS)

    if text_density < min_scan_text and image_dominant:
        # Scan with no usable text layer, pages are images
        result["classification"] = "scan_no_text"
        result["confidence"] = 0.95
        result["recommended_strategies"] = ["ocr"]
        result["flags"]["needs_ocr"] = True
        result["flags"]["skip_html_extraction"] = True

    elif text_density < min_scan_text and not image_dominant:
        # Very low text but not obviously image-dominant — might be metadata-only
        result["classification"] = "scan_no_text"
        result["confidence"] = 0.70
        result["recommended_strategies"] = ["ocr"]
        result["flags"]["needs_ocr"] = True
        result["flags"]["skip_html_extraction"] = True

    elif text_density < min_digital and (image_dominant or kb_per_page > 100):
        # Has some text (likely OCR layer) but source is a scan
        result["classification"] = "scan_with_text"
        result["confidence"] = 0.85
        result["recommended_strategies"] = ["legacy", "column_aware", "ocr"]
        result["flags"]["skip_html_extraction"] = True

    elif text_density >= min_digital and not image_dominant:
        # Good text density, not image-dominant — digital native
        result["classification"] = "digital_native"
        result["confidence"] = 0.90
        result["recommended_strategies"] = ["html_extraction", "legacy", "column_aware"]
        result["flags"]["skip_html_extraction"] = False

    else:
        # Edge case: high text density but image-dominant (unusual)
        result["classification"] = "digital_native"
        result["confidence"] = 0.60
        result["recommended_strategies"] = ["html_extraction", "legacy", "column_aware"]
        result["flags"]["skip_html_extraction"] = False

    # ── Garbled encoding detection (EB-86) ────────────────────────────
    # Some digital-native PDFs have custom font CMaps that produce high
    # char density but completely unreadable text.  Detect by checking
    # extracted samples for common English words.
    if (result["classification"] == "digital_native"
            and text_density >= min_digital
            and _sampled_texts):
        _combined = ' '.join(_sampled_texts).lower()
        _words = [w for w in _combined.split() if 3 <= len(w) <= 15]
        if len(_words) >= 50:
            _COMMON = frozenset([
                'the', 'and', 'for', 'that', 'this', 'with', 'from', 'have',
                'was', 'are', 'but', 'not', 'you', 'all', 'can', 'had', 'her',
                'one', 'our', 'out', 'his', 'has', 'been', 'were', 'they',
                'will', 'when', 'who', 'said', 'each', 'which', 'their',
                'time', 'very', 'than', 'other', 'about', 'into', 'some',
                'could', 'them', 'would', 'make', 'like', 'just', 'over',
            ])
            _sample = _words[:200]
            _hits = sum(1 for w in _sample if w in _COMMON)
            _hit_rate = _hits / len(_sample)
            log.info("Readability check: %.1f%% common words (%d/%d)",
                     _hit_rate * 100, _hits, len(_sample))
            if _hit_rate < 0.05:
                result["flags"]["needs_ocr"] = True
                result["flags"]["garbled_encoding"] = True
                result["recommended_strategies"] = ["ocr", "gemini", "vision"]
                log.info("Garbled encoding override: digital_native with <5%% "
                         "common words — routing to OCR")

    # Boost confidence if producer metadata agrees
    if is_scan_producer and result["classification"].startswith("scan"):
        result["confidence"] = min(1.0, result["confidence"] + 0.05)
    elif is_digital_producer and result["classification"] == "digital_native":
        result["confidence"] = min(1.0, result["confidence"] + 0.05)
    elif is_scan_producer and result["classification"] == "digital_native":
        # Producer says scan but text density says digital — reduce confidence
        result["confidence"] = max(0.3, result["confidence"] - 0.15)
    elif is_digital_producer and result["classification"].startswith("scan"):
        # Producer says digital but density says scan — reduce confidence
        result["confidence"] = max(0.3, result["confidence"] - 0.15)

    # ── Producer-based routing overrides (SCRUM-148 + SCRUM-167) ────
    # Internet Archive scans — Tesseract can't read LuraDocument-recoded images
    if 'internet archive' in producer_lower:
        if text_density < 200:
            result["classification"] = "scan_no_text"
            result["confidence"] = max(result["confidence"], 0.85)
            result["flags"]["needs_ocr"] = True
            result["flags"]["needs_paid_tier"] = True
            result["flags"]["recommended_paid_tier"] = "gemini"
            result["recommended_strategies"] = ["gemini", "vision", "ocr", "html_extraction"]
            log.info("Producer override: Internet Archive with low text density "
                     "-> scan_no_text (paid tier recommended)")
        else:
            # Has some text — try OCR first, Gemini as backup
            result["classification"] = "scan_with_text"
            result["confidence"] = max(result["confidence"], 0.70)
            result["recommended_strategies"] = ["ocr", "html_extraction", "gemini"]
            log.info("Producer override: Internet Archive with text "
                     "-> scan_with_text (OCR preferred, Gemini backup)")

    # LuraDocument recoded PDFs — image content in incompatible format
    if 'luradocument' in producer_lower or 'lura' in producer_lower:
        if text_density < 200:
            result["classification"] = "scan_no_text"
            result["confidence"] = max(result["confidence"], 0.80)
            result["flags"]["needs_ocr"] = True
            result["flags"]["needs_paid_tier"] = True
            result["flags"]["recommended_paid_tier"] = "gemini"
            result["recommended_strategies"] = ["gemini", "vision", "ocr", "html_extraction"]
            log.info("Producer override: LuraDocument with low text density "
                     "-> scan_no_text (paid tier recommended)")

    # Override: high text density + high file size per page = scan with OCR text layer
    # Digital-native PDFs are typically < 15 KB/page (text + vector graphics only)
    # Scanned PDFs with OCR are typically > 25 KB/page (full-page raster image + text layer)
    if result["classification"] == "digital_native" and kb_per_page > 25:
        result["classification"] = "scan_with_text"
        result["confidence"] = max(result["confidence"] - 0.1, 0.6)
        result["recommended_strategies"] = ["html_extraction", "legacy", "column_aware"]
        result["flags"]["skip_html_extraction"] = False
        log.info("Reclassified: digital_native -> scan_with_text "
                 "(file size %.1f KB/page indicates scanned pages with OCR text layer)",
                 kb_per_page)
        # If producer also matches known scan tools, boost confidence
        if is_scan_producer:
            result["confidence"] = min(result["confidence"] + 0.1, 0.95)

    # ── Compound failure prediction (SCRUM-167) ─────────────────────
    # Any producer with high image density + no text + no bookmarks
    # is almost certainly a scan that needs paid-tier extraction.
    # Conservative: requires BOTH low text density (<50 chars/page)
    # AND high file size (>50 KB/page = large raster images).
    if (not result["flags"].get("needs_paid_tier")
            and text_density < 50
            and kb_per_page > 50):
        result["flags"]["needs_paid_tier"] = True
        result["flags"]["recommended_paid_tier"] = "gemini"
        if "gemini" not in result["recommended_strategies"]:
            result["recommended_strategies"] = (
                ["gemini"] + result["recommended_strategies"]
            )
        log.info("Compound failure prediction: low text (%.0f chars/page) + "
                 "large file (%.0f KB/page) -> paid tier recommended",
                 text_density, kb_per_page)

    # Column detection: prepend column_aware if detected
    if likely_two_column:
        strats = result["recommended_strategies"]
        if "column_aware" in strats:
            strats.remove("column_aware")
        strats.insert(0, "column_aware")
        result["recommended_strategies"] = strats

    result["confidence"] = round(result["confidence"], 2)

    log.info("Classification: %s (confidence: %.2f)",
             result["classification"], result["confidence"])
    log.info("Recommended strategies: %s",
             " -> ".join(result["recommended_strategies"]))

    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pre-flight PDF source classification"
    )
    parser.add_argument(
        '--input', required=True,
        help='Path to PDF file to classify'
    )
    args = parser.parse_args()

    pdf_path = args.input
    if not os.path.isfile(pdf_path):
        log.error("File not found: %s", pdf_path)
        sys.exit(1)

    result = classify_pdf(pdf_path)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
