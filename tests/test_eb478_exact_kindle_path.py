"""EB-478: the harnesses learn the converted file's exact path.

PowerShell writes redirected output in the console's code page (437 here), so a curly apostrophe in a title reached the
harness as a straight one. The path in "done -> <path>.kfx" then named no file, and a book whose KFX was made counted as
failed. Each harness's command now prints the path once more as an ASCII-only JSON line, and the readers take it there.

A real pwsh is the judge: each harness's own command runs against a stand-in module that writes a file with an awkward
name and logs it as Convert-ToKindle does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import batch_qa  # noqa: E402
import kindle_output  # noqa: E402
import scan_bench  # noqa: E402
import test_pipeline  # noqa: E402

needs_pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs pwsh")
_REAL_RUN = subprocess.run

# A curly apostrophe (code page 437 turns it into a straight one), an accent, a dash and a letter 437 does not have.
TITLE = "Mexico\u2019s \u2013 caf\u00e9 \u0142 (vol. 1) [new] $x"

STUB_PSM1 = """
function Convert-ToKindle {
    [CmdletBinding()]
    param([string]$InputFile, [string]$OutputDir, [switch]$UsePdfminer, [switch]$NoCache, [switch]$NoAutoOcr,
          [switch]$UseHtmlExtraction, [switch]$NoTextCheck, [string]$OcrTarget)
    $out = [System.IO.File]::ReadAllText($env:EB478_OUT)
    if ($env:EB478_FAIL -eq 'throw') { throw 'broken' }
    if ($env:EB478_FAIL) { return [pscustomobject]@{ Success = $false; OutputPath = $null } }
    [System.IO.File]::WriteAllText($out, 'kfx')
    Write-Host "2026-12-23 10:01:00 [SUCCESS] Kindle: done -> $out (2.8 MB, 59.0s)"
    [pscustomobject]@{ Success = $true; OutputPath = $out; QualityScore = 0 }
}
Export-ModuleMember -Function Convert-ToKindle
"""
STUB_PSD1 = "@{ RootModule = 'EbookAutomation.psm1'; ModuleVersion = '0.0.1'; FunctionsToExport = @('Convert-ToKindle') }"


@pytest.fixture
def stand_in(tmp_path):
    module = tmp_path / "module"
    module.mkdir()
    (module / "EbookAutomation.psm1").write_text(STUB_PSM1, encoding="utf-8")
    (module / "EbookAutomation.psd1").write_text(STUB_PSD1, encoding="utf-8")
    book = tmp_path / "book.pdf"
    book.write_bytes(b"%PDF-1.4 stand-in")
    kfx = tmp_path / f"{TITLE}.kfx"
    wanted = tmp_path / "wanted.txt"
    wanted.write_text(str(kfx), encoding="utf-8")
    return SimpleNamespace(root=tmp_path, psd1=module / "EbookAutomation.psd1", book=book, kfx=kfx, wanted=wanted)


def _run(argv, stand_in, fail=""):
    """Run the harness's own command without the user's profile, reading it as the harness does."""
    return _REAL_RUN(["pwsh", "-NoProfile", "-Command", argv[-1]], capture_output=True, text=True, encoding="utf-8",
                     errors="replace", timeout=120,
                     env={**os.environ, "EB478_OUT": str(stand_in.wanted), "EB478_FAIL": fail})


@needs_pwsh
def test_test_pipeline_finds_the_kfx(stand_in, monkeypatch):
    monkeypatch.setattr(test_pipeline, "PROJECT_ROOT", stand_in.root)
    monkeypatch.setattr(test_pipeline, "run_captured", lambda cmd, timeout, env=None: _run(cmd, stand_in))
    stdout, stderr = test_pipeline.run_kfx_conversion(str(stand_in.book))
    assert test_pipeline.kfx_path_of(stdout + stderr) == str(stand_in.kfx)
    assert test_pipeline.check_kfx_produced(stdout + stderr) == (True, "kfx_produced (0.0 MB)")


@needs_pwsh
def test_batch_qa_finds_the_kfx(stand_in, monkeypatch):
    monkeypatch.setattr(batch_qa, "PROJECT_ROOT", stand_in.root)
    monkeypatch.setattr(batch_qa.subprocess, "run", lambda cmd, *a, **k: _run(cmd, stand_in))
    success, path, _ = batch_qa.run_kfx_conversion_for_book(stand_in.book)
    assert (success, path) == (True, str(stand_in.kfx))


@needs_pwsh
def test_scan_bench_finds_the_kfx(stand_in):
    cmd = scan_bench.build_convert_command(stand_in.psd1, stand_in.book, stand_in.root, ocr_target="r9700")
    result = _run(cmd, stand_in)
    assert result.returncode == 0
    assert scan_bench.parse_conversion_output(result.stdout, result.stderr) == (str(stand_in.kfx), "kfx")


@needs_pwsh
@pytest.mark.parametrize("fail, code", [("throw", 1), ("quiet", 0)])
def test_a_failed_conversion_keeps_its_exit_code_and_names_no_file(stand_in, fail, code):
    result = _run(scan_bench.build_convert_command(stand_in.psd1, stand_in.book, stand_in.root), stand_in, fail)
    assert result.returncode == code
    assert "kindle-output:" not in result.stdout
    assert scan_bench.parse_conversion_output(result.stdout, result.stderr) == (None, None)


def test_the_line_alone_does_not_say_that_a_file_was_made():
    """A book served from the conversion cache gives a path, but nothing was made: only "done ->" says so (EB-455)."""
    assert test_pipeline.kfx_path_of('kindle-output: "C:\\\\out\\\\Some Book.kfx"\n') is None


def test_a_log_without_the_line_is_read_as_before():
    log = "Kindle: done -> C:\\out\\Some Book.kfx (2.8 MB, 59.0s)\n"
    assert test_pipeline.kfx_path_of(log) == "C:\\out\\Some Book.kfx"
    assert scan_bench.parse_conversion_output(log, "") == ("C:\\out\\Some Book.kfx", "kfx")


@pytest.mark.parametrize("line", ['kindle-output: "C:\\broken', "kindle-output: 12", "kindle-output: ", "kindle-output: null"])
def test_a_damaged_line_falls_back_to_the_log(line):
    assert kindle_output.exact_path("C:\\logged.kfx", f"done -> C:\\logged.kfx\n{line}\n") == "C:\\logged.kfx"


def test_the_command_tail_is_plain_ascii_and_changes_no_encoding():
    assert kindle_output.PRINT_PATH.isascii()
    assert "Encoding" not in kindle_output.PRINT_PATH
