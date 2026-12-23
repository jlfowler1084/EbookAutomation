"""EB-455: test_pipeline's kfx_produced asks for the KFX itself.

It used to ask for "SUCCESS" and ".kfx" anywhere in the log, and both come from lines written before Calibre runs. Only
the line "done -> <path>.kfx" means that a KFX was made, and only when the file is there.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import test_pipeline as harness  # noqa: E402

BEFORE_CALIBRE = (
    "2026-12-22 10:00:00 [SUCCESS] Kindle: extracted 512 KB of HTML\n"
    "2026-12-22 10:00:01 [INFO] Kindle: converting 'Some Book.pdf' -> .kfx via Calibre\n"
)


def done(path) -> str:
    return f"2026-12-22 10:01:00 [SUCCESS] Kindle: done -> {path} (2.8 MB, 59.0s)\n"


def test_a_kfx_that_is_there_passes(tmp_path):
    kfx = tmp_path / "Some Book (vol. 1) [new].kfx"
    kfx.write_bytes(b"x" * 1024 * 1024)
    assert harness.check_kfx_produced(BEFORE_CALIBRE + done(kfx)) == (True, "kfx_produced (1.0 MB)")


def test_lines_from_before_calibre_are_not_enough():
    ok, message = harness.check_kfx_produced(BEFORE_CALIBRE + "[ERROR] Kindle: AZW3 fallback also failed\n")
    assert not ok
    assert message == "kfx_produced -- no KFX was made (no 'done -> ....kfx' line in the pipeline output)"


def test_an_azw3_is_no_kfx(tmp_path):
    azw3 = tmp_path / "Some Book.azw3"
    azw3.write_bytes(b"x")
    ok, message = harness.check_kfx_produced(BEFORE_CALIBRE + done(azw3))
    assert not ok
    assert "no KFX was made" in message


def test_a_kfx_that_is_not_there_fails_and_is_named(tmp_path):
    kfx = tmp_path / "Gone.kfx"
    ok, message = harness.check_kfx_produced(BEFORE_CALIBRE + done(kfx))
    assert not ok
    assert message == f"kfx_produced -- the pipeline logged a KFX that is not there: {kfx}"


def test_no_output_at_all():
    assert not harness.check_kfx_produced("")[0]
