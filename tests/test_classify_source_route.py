"""EB-394 Unit 1: the classifier decides how a PDF is read, from the text on every page.

A PDF routes to whole-book OCR ("ocr") only when at least 90% of its pages carry fewer than 50
characters of text; every other PDF routes to "text". A PDF the classifier cannot read routes to
"text" with reason "classifier_failed": a broken classifier must never stop a digital book.

The synthetic PDFs are built with PyMuPDF. An "image page" is a rendered page inserted as a picture,
so it has no text layer; an "invisible-text page" is the same picture with invisible text over it, the
way a scan with an OCR layer is made (Tier 2: it must not route).

The live test (EB394_LIVE=1) runs the real classifier over the scan bench, the archive and the
regression baselines and compares it with the counts-only record of 2026-12-19.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

REPO = Path(__file__).resolve().parent.parent
TOOLS = REPO / "tools"
sys.path.insert(0, str(TOOLS))

import classify_source  # noqa: E402

PROSE = ("It was the best of times, it was the worst of times, it was the age of wisdom, "
         "it was the age of foolishness, it was the epoch of belief. ")


def _text_page(doc, text=PROSE * 3):
    page = doc.new_page(width=420, height=600)
    page.insert_textbox(fitz.Rect(36, 36, 384, 564), text, fontsize=10)
    return page


def _picture_of_text():
    """PNG bytes of a page of prose: what a scanner produces."""
    src = fitz.open()
    _text_page(src)
    png = src[0].get_pixmap(dpi=60).tobytes("png")
    src.close()
    return png


def _image_page(doc, png, invisible_text=None):
    page = doc.new_page(width=420, height=600)
    page.insert_image(page.rect, stream=png)
    if invisible_text:
        page.insert_textbox(fitz.Rect(36, 36, 384, 564), invisible_text, fontsize=10, render_mode=3)
    return page


def _build(tmp_path, name, kinds, **save_kwargs):
    """kinds: a string of page kinds, 't' text, 'i' image, 'v' image with invisible text."""
    png = _picture_of_text()
    doc = fitz.open()
    for kind in kinds:
        if kind == "t":
            _text_page(doc)
        elif kind == "i":
            _image_page(doc, png)
        elif kind == "v":
            _image_page(doc, png, invisible_text=PROSE * 3)
        else:
            raise ValueError(kind)
    path = tmp_path / name
    doc.save(str(path), **save_kwargs)
    doc.close()
    return path


def _route(path):
    return classify_source.route_pdf(path, classify_source._load_config())


# ── The rule ──────────────────────────────────────────────────────────────────

def test_a_pdf_of_page_images_routes_to_ocr(tmp_path):
    r = _route(_build(tmp_path, "scan.pdf", "iiii"))
    assert r["route"] == "ocr"
    assert r["route_reason"] == "no_text_layer"
    assert r["page_yield"]["pages"] == 4
    assert r["page_yield"]["low_text_pages"] == 4
    assert r["page_yield"]["low_text_share"] == 1.0
    assert r["page_yield"]["mixed"] is False   # "mixed" warns about a text-routed book only


def test_a_pdf_with_text_on_every_page_routes_to_text(tmp_path):
    r = _route(_build(tmp_path, "digital.pdf", "tttt"))
    assert r["route"] == "text"
    assert r["route_reason"] == "text_layer"
    assert r["page_yield"]["low_text_pages"] == 0
    assert r["page_yield"]["low_text_share"] == 0.0
    assert r["page_yield"]["mixed"] is False


def test_nine_image_pages_and_one_text_page_is_exactly_the_threshold(tmp_path):
    r = _route(_build(tmp_path, "ninety.pdf", "t" + "i" * 9))
    assert r["page_yield"]["low_text_share"] == 0.9
    assert r["route"] == "ocr"


def test_eight_image_pages_and_two_text_pages_stays_text_and_is_flagged_mixed(tmp_path):
    r = _route(_build(tmp_path, "eighty.pdf", "tt" + "i" * 8))
    assert r["route"] == "text"
    assert r["page_yield"]["mixed"] is True


def test_a_text_cover_on_four_image_pages_stays_text(tmp_path):
    # Recorded so that a later change to the rule shows up here (EB-394 plan, Unit 1).
    r = _route(_build(tmp_path, "cover.pdf", "tiiii"))
    assert r["page_yield"]["low_text_share"] == 0.8
    assert r["route"] == "text"
    assert r["page_yield"]["mixed"] is True


def test_a_few_image_pages_in_a_text_book_are_not_mixed(tmp_path):
    r = _route(_build(tmp_path, "plates.pdf", "ttttttttti"))
    assert r["route"] == "text"
    assert r["page_yield"]["low_text_share"] == 0.1
    assert r["page_yield"]["mixed"] is False


def test_a_one_page_image_pdf_routes_to_ocr_and_a_one_page_text_pdf_does_not(tmp_path):
    assert _route(_build(tmp_path, "one-image.pdf", "i"))["route"] == "ocr"
    assert _route(_build(tmp_path, "one-text.pdf", "t"))["route"] == "text"


def test_a_scan_with_an_invisible_ocr_layer_routes_to_text(tmp_path):
    # Tier 2 (a scan that carries an OCR text layer) is measured separately, never routed here.
    r = _route(_build(tmp_path, "ocr-layer.pdf", "vvvv"))
    assert r["route"] == "text"
    assert r["page_yield"]["low_text_pages"] == 0


@pytest.mark.parametrize("chars, low", [(49, True), (50, False)])
def test_a_page_is_low_text_under_fifty_characters(tmp_path, chars, low):
    doc = fitz.open()
    page = doc.new_page(width=420, height=600)
    page.insert_text((36, 72), "a" * chars, fontsize=8)
    path = tmp_path / f"chars{chars}.pdf"
    doc.save(str(path))
    doc.close()
    r = _route(path)
    assert r["page_yield"]["low_text_pages"] == (1 if low else 0)


def test_the_thresholds_come_from_the_classify_config(tmp_path):
    path = _build(tmp_path, "cover.pdf", "tiiii")   # 0.8 of pages low-text
    cfg = dict(classify_source._load_config(), route_min_low_text_share=0.75)
    assert classify_source.route_pdf(path, cfg)["route"] == "ocr"
    cfg = dict(classify_source._load_config(), route_warn_low_text_share=0.85)
    assert classify_source.route_pdf(path, cfg)["page_yield"]["mixed"] is False


def test_the_shipped_config_carries_the_route_thresholds():
    cfg = json.loads((REPO / "config" / "settings.json").read_text(encoding="utf-8"))["classify"]
    assert cfg["route_low_text_chars"] == 50
    assert cfg["route_min_low_text_share"] == 0.90
    assert cfg["route_warn_low_text_share"] == 0.20


# ── EB-479: a text layer nobody sees (a scan's own OCR) ───────────────────────

def test_a_scan_with_an_invisible_ocr_layer_is_named_and_still_routes_to_text(tmp_path):
    r = _route(_build(tmp_path, "layer.pdf", "vvvv"))
    assert (r["route"], r["route_reason"]) == ("text", "text_layer")
    assert r["page_yield"]["hidden_text_share"] == 1.0
    assert r["page_yield"]["hidden_text_layer"] is True


def test_visible_text_is_no_hidden_layer(tmp_path):
    y = _route(_build(tmp_path, "digital.pdf", "tttt"))["page_yield"]
    assert (y["hidden_text_share"], y["hidden_text_layer"]) == (0.0, False)


def test_one_visible_page_among_scanned_pages_is_still_a_hidden_layer_but_half_is_not(tmp_path):
    y = _route(_build(tmp_path, "cover.pdf", "t" + "v" * 19))["page_yield"]
    assert y["hidden_text_share"] == pytest.approx(0.95)
    assert y["hidden_text_layer"] is True
    y = _route(_build(tmp_path, "half.pdf", "ttvv"))["page_yield"]
    assert y["hidden_text_share"] == pytest.approx(0.5)
    assert y["hidden_text_layer"] is False


def test_a_book_routed_to_ocr_is_not_asked(tmp_path):
    # One page of 20 has a hidden layer: the book is read whole anyway, so there is nothing to point out.
    r = _route(_build(tmp_path, "scan.pdf", "i" * 19 + "v"))
    assert r["route"] == "ocr"
    assert (r["page_yield"]["hidden_text_share"], r["page_yield"]["hidden_text_layer"]) == (None, False)


def test_a_failing_trace_changes_neither_the_route_nor_the_counts(tmp_path, monkeypatch, caplog):
    import hidden_text
    path = _build(tmp_path, "layer.pdf", "vvvv")

    def broken(*_a, **_k):
        raise RuntimeError("no trace")

    monkeypatch.setattr(hidden_text, "hidden_share", broken)
    r = _route(path)
    assert (r["route"], r["route_reason"]) == ("text", "text_layer")
    assert (r["page_yield"]["pages"], r["page_yield"]["low_text_pages"]) == (4, 0)
    assert (r["page_yield"]["hidden_text_share"], r["page_yield"]["hidden_text_layer"]) == (None, False)
    assert not [m for m in caplog.records if m.levelname in ("WARNING", "ERROR")]


def test_the_hidden_layer_threshold_comes_from_the_classify_config(tmp_path):
    path = _build(tmp_path, "half.pdf", "ttvv")
    cfg = dict(classify_source._load_config(), route_hidden_text_share=0.5)
    assert classify_source.route_pdf(path, cfg)["page_yield"]["hidden_text_layer"] is True
    shipped = json.loads((REPO / "config" / "settings.json").read_text(encoding="utf-8"))["classify"]
    assert shipped["route_hidden_text_share"] == 0.90


# ── A PDF the classifier cannot read ─────────────────────────────────────────

def _assert_failed(r):
    assert r["route"] == "text"
    assert r["route_reason"] == "classifier_failed"
    assert r["page_yield"]["pages"] == 0


def test_a_corrupt_file_routes_to_text_as_classifier_failed(tmp_path):
    path = tmp_path / "corrupt.pdf"
    path.write_bytes(b"this is not a pdf at all")
    _assert_failed(_route(path))


def test_an_empty_file_routes_to_text_as_classifier_failed(tmp_path):
    path = tmp_path / "empty.pdf"
    path.write_bytes(b"")
    _assert_failed(_route(path))


def test_a_missing_file_routes_to_text_as_classifier_failed(tmp_path):
    _assert_failed(_route(tmp_path / "missing.pdf"))


def test_a_pdf_that_needs_a_password_routes_to_text_as_classifier_failed(tmp_path):
    path = _build(tmp_path, "locked.pdf", "iiii",
                  encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")
    _assert_failed(_route(path))


def test_a_pdf_with_only_an_owner_password_is_classified_normally(tmp_path):
    path = _build(tmp_path, "owner-only.pdf", "iiii",
                  encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="")
    r = _route(path)
    assert r["route"] == "ocr"
    assert r["page_yield"]["pages"] == 4


def test_classify_pdf_carries_the_route_even_when_its_own_reader_fails(tmp_path, monkeypatch):
    path = _build(tmp_path, "scan.pdf", "iiii")

    class _Broken:
        def __init__(self, *a, **k):
            raise RuntimeError("pypdf cannot read it")

    import pypdf
    monkeypatch.setattr(pypdf, "PdfReader", _Broken)
    result = classify_source.classify_pdf(path)
    assert result["classification"] == "unknown"
    assert result["route"] == "ocr"


def test_classify_pdf_keeps_its_existing_keys(tmp_path):
    result = classify_source.classify_pdf(_build(tmp_path, "digital.pdf", "tttttttt"))
    for key in ("classification", "confidence", "signals", "recommended_strategies", "flags",
                "route", "route_reason", "page_yield"):
        assert key in result
    assert result["route"] == "text"


# ── The command line ─────────────────────────────────────────────────────────

def test_the_cli_prints_the_route_in_its_json(tmp_path):
    path = _build(tmp_path, "scan.pdf", "iiii")
    proc = subprocess.run([sys.executable, str(TOOLS / "classify_source.py"), "--input", str(path)],
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["route"] == "ocr"
    assert out["route_reason"] == "no_text_layer"
    assert out["page_yield"]["low_text_pages"] == 4
    assert out["page_yield"]["hidden_text_layer"] is False
    for key in ("classification", "confidence", "signals", "recommended_strategies", "flags"):
        assert key in out


# ── Live: the real books (counts only) ───────────────────────────────────────

LIVE = os.environ.get("EB394_LIVE") == "1"
RECORD = REPO / "data" / "batch_reports" / "eb394-routing" / "signals-20261219.json"
MAIN_TREE = Path(os.environ.get("EB394_MAIN_TREE", r"F:\Projects\EbookAutomation"))


def _sha12(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


@pytest.mark.skipif(not LIVE, reason="set EB394_LIVE=1 to classify the real bench, archive and baseline PDFs")
def test_live_exactly_the_five_no_text_scans_route_to_ocr():
    record = json.loads(RECORD.read_text(encoding="utf-8"))["books"]
    manifest = json.loads((MAIN_TREE / "data" / "scan_bench" / "manifest.json").read_text(encoding="utf-8"))
    bench = {b["id"]: Path(b["source_path"]) for b in manifest["books"]}
    archive = {_sha12(p): p for p in (MAIN_TREE / "archive").glob("*.pdf")}
    cfg = classify_source._load_config()

    routed, checked = set(), 0
    for row in record:
        path = bench.get(row["id"]) if row["track"] in ("A", "B") else archive.get(row.get("sha256_12"))
        assert path is not None and path.is_file(), f"{row['id']}: source not found"
        r = classify_source.route_pdf(path, cfg)
        checked += 1
        assert r["page_yield"]["low_text_share"] == pytest.approx(row["p_lt50"], abs=0.0015), row["id"]
        if r["route"] == "ocr":
            routed.add(row["id"])
    assert checked == len(record) == 63
    bench_routed = {i for i in routed if not i.startswith("ARC")}
    assert bench_routed == {"A3", "A5", "A7"}
    assert len(routed) == 5


@pytest.mark.skipif(not LIVE, reason="set EB394_LIVE=1 to look for hidden text layers in the real archive and bench PDFs")
def test_live_the_hidden_layers_are_the_ones_the_census_found():
    census = json.loads((REPO / "data" / "batch_reports" / "eb420-text-layer" /
                         "census-20261222-112216.json").read_text(encoding="utf-8"))
    s0 = {r["id"]: r["s0"] for r in census["bench_archive"]}
    record = json.loads(RECORD.read_text(encoding="utf-8"))["books"]
    manifest = json.loads((MAIN_TREE / "data" / "scan_bench" / "manifest.json").read_text(encoding="utf-8"))
    bench = {b["id"]: Path(b["source_path"]) for b in manifest["books"]}
    archive = {_sha12(p): p for p in (MAIN_TREE / "archive").glob("*.pdf")}
    cfg = classify_source._load_config()
    named = 0
    for row in record:
        path = bench.get(row["id"]) if row["track"] in ("A", "B") else archive.get(row.get("sha256_12"))
        r = classify_source.route_pdf(path, cfg)
        if r["route"] == "ocr":
            continue
        assert r["page_yield"]["hidden_text_share"] == s0[row["id"]], row["id"]
        assert r["page_yield"]["hidden_text_layer"] is (s0[row["id"]] >= 0.9), row["id"]
        named += r["page_yield"]["hidden_text_layer"]
    assert named == 26


@pytest.mark.skipif(not LIVE, reason="set EB394_LIVE=1 to classify the real baseline PDFs")
def test_live_every_baseline_pdf_routes_to_text(monkeypatch):
    monkeypatch.setenv("ARCHIVE_DIR", str(MAIN_TREE / "archive"))
    import importlib
    import test_pipeline as tp
    tp = importlib.reload(tp)
    baselines = json.loads((REPO / "tests" / "expected_baselines.json").read_text(encoding="utf-8"))
    cfg = classify_source._load_config()
    seen = 0
    for name, entry in baselines.items():
        if name == "__metadata__" or not isinstance(entry, dict) or "pdf_pattern" not in entry:
            continue
        path = tp.find_pdf(entry["pdf_pattern"], exclude=entry.get("pdf_exclude"))
        if not path or not str(path).lower().endswith(".pdf"):
            continue   # the EPUB anchor gets no route step
        r = classify_source.route_pdf(path, cfg)
        assert r["route"] == "text", f"{name}: {r}"
        seen += 1
    assert seen >= 9
