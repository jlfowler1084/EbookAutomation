"""EB-394 Unit 3: the extractor child never starts a whole-book vision OCR by itself.

Convert-ToKindle decides the route and names the machine. Inside `process_kindle_html`, whole-book OCR runs only
when `use_gemini` or `use_vision` asks for it. A book with no text layer and no OCR switch still reaches the
SCRUM-148 Tesseract fallback, and OCR debris on a book with a text layer is a warning (EB-420 measures the rest).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import extract_tts_text as pipeline
import local_vlm_ocr as ocr

GOOD_TEXT = "This is an ordinary sentence of readable prose about the history of the council. " * 12


class Unwanted:
    """A stand-in that records every call before it raises: the old escalations swallowed any exception."""

    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args[0] if args else None)
        raise AssertionError("an OCR read was started without being asked for")


@pytest.fixture
def fitz():
    return pytest.importorskip("fitz")


@pytest.fixture
def scan_pdf(tmp_path, fitz):
    """Two pages with a drawn block each and no text layer."""
    document = fitz.open()
    for _ in range(2):
        page = document.new_page()
        page.draw_rect(fitz.Rect(60, 60, 540, 780), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
    path = tmp_path / "scan.pdf"
    document.save(path)
    return str(path)


@pytest.fixture
def text_pdf(tmp_path, fitz):
    document = fitz.open()
    for _ in range(3):
        page = document.new_page()
        page.insert_textbox(fitz.Rect(60, 60, 540, 780), GOOD_TEXT, fontsize=11)
    path = tmp_path / "book.pdf"
    document.save(path)
    return str(path)


@pytest.fixture
def no_vision(monkeypatch):
    unwanted = Unwanted()
    monkeypatch.delenv("EBOOK_OCR_TARGET", raising=False)
    monkeypatch.setattr(ocr, "extract_text_ocr", unwanted)
    monkeypatch.setattr(ocr, "remediate_pages_ocr", unwanted)
    monkeypatch.setattr(pipeline, "extract_text_vision", unwanted)
    monkeypatch.setattr(pipeline, "text_llm_enabled", lambda: False)
    return unwanted


def convert(pdf, tmp_path, messages, **kwargs):
    return pipeline.process_kindle_html(pdf, str(tmp_path / "out.txt"), messages.append, no_cache=True,
                                        extract_images=False, **kwargs)


def test_a_scan_with_no_switch_reaches_tesseract_not_the_vision_model(scan_pdf, tmp_path, no_vision, monkeypatch):
    tesseract_calls = []

    def tesseract(*args, **kwargs):
        tesseract_calls.append(args[0])
        return f"{GOOD_TEXT}\n\n{GOOD_TEXT}"

    monkeypatch.setattr(pipeline, "extract_text_ocr", tesseract)
    messages = []
    result = convert(scan_pdf, tmp_path, messages)
    assert tesseract_calls == [scan_pdf]
    assert no_vision.calls == []
    assert result["escalation_details"]["trigger"] == "zero_text"
    assert "ocr_book" not in result
    assert "history of the council" in Path(result["html_path"]).read_text(encoding="utf-8")
    assert not any("[EB-349]" in message for message in messages)


@pytest.mark.parametrize("tesseract_fails", [
    pytest.param(lambda *a, **k: None, id="reads-nothing"),
    pytest.param(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("tesseract is not installed")), id="missing"),
])
def test_a_scan_tesseract_cannot_read_is_still_not_sent_to_the_vision_model(scan_pdf, tmp_path, no_vision,
                                                                            monkeypatch, tesseract_fails):
    """The old EB-349 fallback lived exactly here: under 200 words after Tesseract."""
    monkeypatch.setattr(pipeline, "extract_text_ocr", tesseract_fails)
    messages = []
    result = convert(scan_pdf, tmp_path, messages)
    assert no_vision.calls == []
    assert "ocr_book" not in result
    assert any("STEP 1d: Zero-text OCR escalation" in message for message in messages)


@pytest.mark.parametrize("switch", ["use_gemini", "use_vision"])
def test_an_asked_for_read_is_laid_out_as_an_ocr_book(scan_pdf, tmp_path, monkeypatch, switch):
    monkeypatch.delenv("EBOOK_OCR_TARGET", raising=False)
    monkeypatch.setattr(pipeline, "text_llm_enabled", lambda: False)
    tesseract = Unwanted()
    monkeypatch.setattr(pipeline, "extract_text_ocr", tesseract)   # Tesseract is not wanted either
    reply = {"text": f"<<PAGE:1>>\n{GOOD_TEXT}\n<<PAGE:2>>\n{GOOD_TEXT}", "pages_processed": 2,
             "pages_reused": 0, "provider": "local", "extraction_method": "local_vision", "cost_usd": 0.0}
    calls = []

    def stand_in(*args, **kwargs):
        calls.append(args[0])
        return reply

    monkeypatch.setattr(ocr, "extract_text_ocr", stand_in)
    if switch == "use_vision":
        monkeypatch.setattr(pipeline, "extract_text_vision", stand_in)
    result = convert(scan_pdf, tmp_path, [], **{switch: True})
    assert calls == [scan_pdf]
    assert tesseract.calls == []
    assert result["ocr_book"] == {"provider": "local", "pages": 2, "reused": 0}
    assert isinstance(result["ocr_layout"], dict)
    assert result["ocr_layout"]["unaccounted_pages"] == []
    assert "history of the council" in Path(result["html_path"]).read_text(encoding="utf-8")


def test_heavy_debris_on_a_text_book_warns_and_keeps_the_text(text_pdf, tmp_path, no_vision, monkeypatch):
    monkeypatch.setattr(pipeline, "compute_ocr_debris_density", lambda text: 0.9)
    monkeypatch.setattr(pipeline, "extract_text_ocr", no_vision)
    messages = []
    result = convert(text_pdf, tmp_path, messages)
    assert no_vision.calls == []
    warnings = [message for message in messages if "[WARN] OCR debris density" in message]
    assert len(warnings) == 1
    assert "EB-420" in warnings[0] and "text layer is kept" in warnings[0]
    assert "ocr_book" not in result
    assert "history of the council" in Path(result["html_path"]).read_text(encoding="utf-8")


def test_light_debris_gives_no_warning(text_pdf, tmp_path, no_vision, monkeypatch):
    monkeypatch.setattr(pipeline, "compute_ocr_debris_density", lambda text: 0.01)
    messages = []
    convert(text_pdf, tmp_path, messages)
    assert not any("[WARN] OCR debris density" in message for message in messages)


@pytest.mark.parametrize("flags, says_legacy", [(["--ocr"], True), ([], False)])
def test_kindle_mode_ocr_says_it_runs_the_legacy_extractor(text_pdf, tmp_path, monkeypatch, capsys, flags,
                                                          says_legacy):
    ran = []
    monkeypatch.setattr(pipeline, "process_kindle", lambda *args, **kwargs: ran.append(args[0]))
    monkeypatch.setattr(sys, "argv", ["extract_tts_text.py", "--input", text_pdf, "--mode", "kindle",
                                      "--output-dir", str(tmp_path / "out"), *flags])
    try:
        pipeline.run_cli()
    except SystemExit as stop:
        assert stop.code in (0, None)
    assert ran == [text_pdf]
    said = "runs the legacy pypdf extractor; this is not OCR" in capsys.readouterr().out
    assert said is says_legacy


def test_classifier_verdict_is_gone_from_the_extractor_and_its_callers():
    import inspect

    assert "classifier_verdict" not in inspect.signature(pipeline.process_kindle_html).parameters
    this_file = Path(__file__).resolve()
    sources = [*(ROOT / "tools").rglob("*.py"), *(ROOT / "tests").rglob("*.py"),
               *(ROOT / "module").glob("*.ps*1"), *(ROOT / "tests").glob("*.ps1")]
    found = [str(path.relative_to(ROOT)) for path in sources
             if path.resolve() != this_file and "classifier_verdict" in path.read_text(encoding="utf-8",
                                                                                      errors="replace")]
    assert found == []
    extractor = (TOOLS / "extract_tts_text.py").read_text(encoding="utf-8", errors="replace")
    assert not re.search(r"\[EB-349\]|auto_gemini_on_scan|classifier_escalation", extractor)
