"""EB-421: the regression harnesses hand Convert-ToKindle the book's path exactly as it is.

test_pipeline.run_kfx_conversion and batch_qa.run_kfx_conversion_for_book build a ``pwsh -Command`` string. Inside a
double-quoted PowerShell string ``$`` starts a variable, a backtick escapes the next character, and the curly double
quotes U+201C, U+201D and U+201E end the string, so a path holding any of them reached Convert-ToKindle changed, cut,
or not at all. EB-392 fixed the same fault in scan_bench (``_ps_quote``); these two callers kept the double quotes.

PowerShell is the judge here: each harness's own ``-Command`` runs in a real pwsh against a stand-in module whose
Convert-ToKindle writes the ``-InputFile`` it was given to a file. The project folder carries the same characters, so
the module path is checked too. The command runs with ``-NoProfile`` so the user's profile stays out of the test.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import batch_qa  # noqa: E402
import test_pipeline  # noqa: E402
from ps_quote import PS_SINGLE_QUOTES, ps_quote  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs pwsh")

# batch_qa.subprocess is this same module: a test that patches its run must still reach the real one.
_REAL_RUN = subprocess.run

# Every character the ticket names, plus the single quotes ps_quote must double. A straight double quote cannot be
# in a Windows file name, so it is not here (ps_quote's own tests cover it).
AWKWARD = "$100 `n $(exit 7) \u2018Anna\u2019s\u2019 \u201cArchive\u201d \u201elow\u201d \u201a\u201b it's; x\u2019; exit 8; \u2019"

STUB_PSM1 = """
function Convert-ToKindle {
    [CmdletBinding()]
    param([string]$InputFile, [switch]$UsePdfminer, [switch]$NoCache, [switch]$NoAutoOcr)
    [System.IO.File]::WriteAllText($env:EB421_OUT, $InputFile, [System.Text.UTF8Encoding]::new($false))
}
Export-ModuleMember -Function Convert-ToKindle
"""
STUB_PSD1 = "@{ RootModule = 'EbookAutomation.psm1'; ModuleVersion = '0.0.1'; FunctionsToExport = @('Convert-ToKindle') }"


@pytest.fixture
def stand_in(tmp_path):
    """A project folder with an awkward name, holding a stand-in module, and a book with an awkward name."""
    root = tmp_path / f"proj {AWKWARD}"
    (root / "module").mkdir(parents=True)
    (root / "module" / "EbookAutomation.psm1").write_text(STUB_PSM1, encoding="utf-8")
    (root / "module" / "EbookAutomation.psd1").write_text(STUB_PSD1, encoding="utf-8")
    book = tmp_path / f"Book {AWKWARD}.pdf"
    book.write_bytes(b"%PDF-1.4 stand-in")
    return SimpleNamespace(root=root, book=book, out=tmp_path / "received.txt")


def _received_by_convert_to_kindle(argv, out: Path) -> str:
    """Run the harness's own -Command in a real pwsh (without the user's profile); return the -InputFile it got."""
    assert argv[0] == "pwsh" and argv[-2] == "-Command", argv
    result = _REAL_RUN(["pwsh", "-NoProfile", "-Command", argv[-1]], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120,
                       env={**os.environ, "EB421_OUT": str(out)})
    assert result.returncode == 0, f"pwsh exit {result.returncode}: {result.stderr[-400:]}"
    assert out.exists(), "Convert-ToKindle was never called"
    return out.read_text(encoding="utf-8")


def test_test_pipeline_kfx_call_hands_the_path_over_unchanged(stand_in, monkeypatch):
    captured = []
    monkeypatch.setattr(test_pipeline, "PROJECT_ROOT", stand_in.root)
    monkeypatch.setattr(test_pipeline, "run_captured",
                        lambda cmd, timeout, env=None: captured.append(cmd) or SimpleNamespace(stdout="", stderr=""))

    test_pipeline.run_kfx_conversion(str(stand_in.book))

    assert len(captured) == 1
    assert _received_by_convert_to_kindle(captured[0], stand_in.out) == str(stand_in.book)


def test_batch_qa_kfx_call_hands_the_path_over_unchanged(stand_in, monkeypatch):
    captured = []

    def fake_run(cmd, *args, **kwargs):
        captured.append(cmd)
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(batch_qa, "PROJECT_ROOT", stand_in.root)
    monkeypatch.setattr(batch_qa.subprocess, "run", fake_run)

    batch_qa.run_kfx_conversion_for_book(stand_in.book)

    assert len(captured) == 1
    assert _received_by_convert_to_kindle(captured[0], stand_in.out) == str(stand_in.book)


def test_ps_quote_is_the_one_scan_bench_uses():
    import scan_bench

    assert scan_bench._ps_quote is ps_quote
    assert set(PS_SINGLE_QUOTES) == {"'", "\u2018", "\u2019", "\u201a", "\u201b"}
