"""EB-394: a batch_qa sweep never reads a book whole.

Convert-ToKindle decides on its own when a PDF has no text layer and reads it
whole with the local vision model. A sweep must not: that takes hours a book and
would outrun the sweep's timeouts. So the sweep's extraction step always takes
the HTML path (never the legacy ``--ocr`` flag, which was Tesseract on the
plain-text path), and its KFX call passes ``-NoAutoOcr``. The classifier still
sizes the extraction timeout, because a scan's text-layer steps can be slow.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import batch_qa  # noqa: E402
import classify_source  # noqa: E402


def _completed(stdout: str = "", returncode: int = 0, stderr: str = ""):
    mock = MagicMock(spec=subprocess.CompletedProcess)
    mock.returncode = returncode
    mock.stdout = stdout
    mock.stderr = stderr
    return mock


@pytest.fixture
def recorded_runs(monkeypatch):
    """Record every subprocess.run call batch_qa makes (args and timeout)."""
    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append({"cmd": cmd, "timeout": kwargs.get("timeout")})
        return _completed()

    monkeypatch.setattr(batch_qa.subprocess, "run", fake_run)
    return calls


def _classification(needs_ocr: bool, cls: str) -> dict:
    return {
        "classification": cls,
        "confidence": 0.9,
        "flags": {"needs_ocr": needs_ocr},
        "signals": {"text_density_per_page": 3 if needs_ocr else 2400},
    }


def _book(tmp_path: Path, name: str = "book.pdf") -> Path:
    pdf = tmp_path / name
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    return pdf


@pytest.mark.parametrize("cls", ["scan_no_text", "scan_with_text"])
def test_scan_row_extracts_on_the_html_path_never_ocr(tmp_path, monkeypatch, recorded_runs, cls):
    monkeypatch.setattr(classify_source, "classify_pdf", lambda path: _classification(True, cls))
    pdf = _book(tmp_path)

    batch_qa.run_extraction_for_book(pdf, tmp_path)

    assert len(recorded_runs) == 1
    cmd = recorded_runs[0]["cmd"]
    assert "--html-extraction" in cmd
    assert "--ocr" not in cmd
    assert "--use-local-ocr" not in cmd and "--use-gemini" not in cmd
    # The verdict still sizes the timeout: a scan gets the longer one.
    assert recorded_runs[0]["timeout"] == 1200


def test_digital_row_extracts_on_the_html_path_with_the_short_timeout(tmp_path, monkeypatch, recorded_runs):
    monkeypatch.setattr(classify_source, "classify_pdf",
                        lambda path: _classification(False, "digital_native"))
    pdf = _book(tmp_path)

    batch_qa.run_extraction_for_book(pdf, tmp_path)

    cmd = recorded_runs[0]["cmd"]
    assert "--html-extraction" in cmd and "--ocr" not in cmd
    assert recorded_runs[0]["timeout"] == 600


def test_caller_forced_scan_still_takes_the_html_path(tmp_path, monkeypatch, recorded_runs):
    def must_not_classify(path):
        raise AssertionError("is_scan given: the classifier must not be asked")

    monkeypatch.setattr(classify_source, "classify_pdf", must_not_classify)
    pdf = _book(tmp_path)

    batch_qa.run_extraction_for_book(pdf, tmp_path, is_scan=True)

    cmd = recorded_runs[0]["cmd"]
    assert "--html-extraction" in cmd and "--ocr" not in cmd
    assert recorded_runs[0]["timeout"] == 1200


def test_classifier_failure_takes_the_html_path(tmp_path, monkeypatch, recorded_runs):
    def broken(path):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(classify_source, "classify_pdf", broken)
    pdf = _book(tmp_path)

    batch_qa.run_extraction_for_book(pdf, tmp_path)

    cmd = recorded_runs[0]["cmd"]
    assert "--html-extraction" in cmd and "--ocr" not in cmd
    assert recorded_runs[0]["timeout"] == 600


def test_epub_row_keeps_its_own_path(tmp_path, recorded_runs):
    epub = tmp_path / "book.epub"
    epub.write_bytes(b"PK stand-in")

    batch_qa.run_extraction_for_book(epub, tmp_path)

    cmd = recorded_runs[0]["cmd"]
    assert "--epub-html" in cmd
    assert "--html-extraction" not in cmd and "--ocr" not in cmd


def test_kfx_call_turns_whole_book_ocr_off(tmp_path, recorded_runs):
    pdf = _book(tmp_path)

    batch_qa.run_kfx_conversion_for_book(pdf)

    assert len(recorded_runs) == 1
    cmd = recorded_runs[0]["cmd"]
    ps_command = cmd[-1]
    assert "Convert-ToKindle" in ps_command
    assert "-NoAutoOcr" in ps_command.split()
    # It must not ask for the route the other way either.
    assert "-UseOCR" not in ps_command.split()
