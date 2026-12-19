"""EB-413: in a job that named its OCR machine, no route may quietly build the book from other text."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

import extract_tts_text as pipeline
import local_vlm_ocr as ocr

GOOD_TEXT = "This is an ordinary sentence of readable prose about the history of the council. " * 12


@pytest.fixture
def pdf(tmp_path):
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for _ in range(3):
        page = document.new_page()
        page.insert_textbox(fitz.Rect(60, 60, 540, 780), GOOD_TEXT, fontsize=11)
    path = tmp_path / "book.pdf"
    document.save(path)
    return str(path)


@pytest.fixture
def directed(monkeypatch):
    """A job that named the Spark, whose OCR fails."""
    def fail(*args, **kwargs):
        raise ocr.DirectedOcrFailed("OCR on spark failed at page 2 (timeout)")

    monkeypatch.setenv("EBOOK_OCR_TARGET", "spark")
    monkeypatch.setattr(ocr, "extract_text_ocr", fail)
    monkeypatch.setattr(ocr, "remediate_pages_ocr", fail)


def convert(pdf, tmp_path, **kwargs):
    return pipeline.process_kindle_html(pdf, str(tmp_path / "out.txt"), lambda m: None, no_cache=True,
                                        extract_images=False, **kwargs)


@pytest.mark.parametrize("route", [{"use_gemini": True}, {"use_vision": True}])
def test_a_failed_directed_ocr_stops_the_conversion(pdf, tmp_path, directed, route):
    with pytest.raises(ocr.DirectedOcrFailed):
        convert(pdf, tmp_path, **route)
    assert not list(tmp_path.glob("*.html"))


def test_heavy_debris_in_a_directed_job_starts_no_ocr(pdf, tmp_path, directed, monkeypatch):
    """EB-394: debris only warns now, so a job that named its machine is read whole only when it asks."""
    monkeypatch.setattr(pipeline, "compute_ocr_debris_density", lambda text: 1.0)
    messages = []
    result = pipeline.process_kindle_html(pdf, str(tmp_path / "out.txt"), messages.append, no_cache=True,
                                          extract_images=False)
    assert Path(result["html_path"]).exists()
    assert "ocr_book" not in result
    assert any("EB-420" in message for message in messages)


def test_a_failed_directed_page_repair_stops_the_conversion(pdf, tmp_path, directed):
    with pytest.raises(ocr.DirectedOcrFailed):
        convert(pdf, tmp_path, ocr_pages=[2])


def test_an_ordinary_job_still_falls_back(pdf, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: None)
    result = convert(pdf, tmp_path, use_gemini=True)
    assert Path(result["html_path"]).exists()
    assert "ocr_book" not in result


def test_the_result_says_who_read_the_book(pdf, tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "extract_text_ocr", lambda *a, **k: {
        "text": f"<<PAGE:1>>\n{GOOD_TEXT}", "pages_processed": 3, "pages_reused": 2, "provider": "local",
        "extraction_method": "local_vision", "cost_usd": 0.0})
    result = convert(pdf, tmp_path, use_gemini=True)
    assert result["ocr_book"] == {"provider": "local", "pages": 3, "reused": 2}


@pytest.mark.parametrize("flags, reuse", [
    (["--use-gemini"], True),
    (["--use-gemini", "--no-cache"], False),
    (["--use-gemini", "--no-cache", "--reuse-ocr-pages"], True),
])
def test_only_an_explicit_no_cache_reads_every_page_again(pdf, tmp_path, monkeypatch, flags, reuse):
    seen = {}

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return None

    monkeypatch.setattr(ocr, "extract_text_ocr", spy)
    monkeypatch.setattr(sys, "argv", ["extract_tts_text.py", "--input", pdf, "--mode", "kindle", "--html-extraction",
                                      "--no-images", "--output-dir", str(tmp_path / "out"), *flags])
    with pytest.raises(SystemExit) as stop:
        pipeline.run_cli()
    assert stop.value.code == 0
    assert seen["reuse_pages"] is reuse


def test_the_command_line_exits_with_an_error_and_writes_no_book(pdf, tmp_path, directed, monkeypatch, capsys):
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["extract_tts_text.py", "--input", pdf, "--mode", "kindle", "--html-extraction",
                                      "--use-gemini", "--no-images", "--output-dir", str(out)])
    with pytest.raises(SystemExit) as stop:
        pipeline.run_cli()
    assert stop.value.code == 1
    assert "OCR on spark failed at page 2" in capsys.readouterr().err
    assert not list(out.rglob("*.html"))
