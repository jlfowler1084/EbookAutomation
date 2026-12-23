"""EB-471: ``pytest tests/`` runs the test files that lie in tools/ too.

The usual suite command names tests/ only, so a failing test in tools/ went unseen for nine months. Each file runs in a
process of its own, because those files change ``sys.path`` and replace modules for themselves. The model servers and
the paid providers are pinned off there, and the call log and the saved OCR pages of tests/conftest.py apply. A new
tools/test_*.py is covered without any change here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from llm_targets.pins import pinned_env  # noqa: E402

NOT_PYTEST = {"test_pipeline.py"}       # the regression harness, a program of its own that converts books
FILES = sorted(p.name for p in (ROOT / "tools").glob("test_*.py") if p.name not in NOT_PYTEST)


def run_pytest(path: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        # --rootdir: without it, pytest looks through the folders above a file outside the repo (all of %TEMP%)
        [sys.executable, "-B", "-m", "pytest", str(path), "-q", "-p", "no:cacheprovider", "--rootdir", str(path.parent)],
        cwd=ROOT, env={**pinned_env(), "PYTHONIOENCODING": "utf-8"}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
    )


def test_the_files_are_found():
    assert {"test_filter_content.py", "test_voice_tags.py", "test_metadata.py"} <= set(FILES)


@pytest.mark.parametrize("name", FILES)
def test_tools_test_file_passes(name):
    done = run_pytest(ROOT / "tools" / name)
    assert done.returncode == 0, f"tools/{name}: pytest exit {done.returncode}\n{(done.stdout + done.stderr)[-4000:]}"


@pytest.mark.parametrize("body, exit_code", [
    ("def test_x():\n    assert False\n", 1),
    ("X = 1\n", 5),             # a file whose tests are no longer collected counts as a failure too
])
def test_a_failing_or_empty_file_is_seen(tmp_path, body, exit_code):
    path = tmp_path / "test_stand_in.py"
    path.write_text(body, encoding="utf-8")
    assert run_pytest(path).returncode == exit_code
