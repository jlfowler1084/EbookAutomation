"""EB-473: test_pipeline's chapter_alignment line counts only the chapters that were compared, and names the rest."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import test_pipeline as harness  # noqa: E402


def line(monkeypatch, score, bookmarks, **summary):
    report = {"alignment_score": score, "total_bookmarks": bookmarks, "summary": summary}
    monkeypatch.setattr(harness, "HAS_CHAPTER_ALIGNMENT", True)
    monkeypatch.setattr(harness, "verify_chapter_alignment", lambda *_, **__: report, raising=False)
    passes, failures = [], []
    harness.run_alignment_check("book.pdf", "book.html", passes, failures)
    assert not failures and len(passes) == 1
    return passes[0]


def test_chapters_not_compared_are_named_and_not_counted(monkeypatch):
    got = line(monkeypatch, 75, 10, aligned=6, title_only=1, misaligned=0, unmatched=1, not_compared=2)
    assert got == "chapter_alignment: 75% (6/8 aligned; 2 not compared)"


def test_a_low_score_names_every_kind_of_failure(monkeypatch):
    got = line(monkeypatch, 25, 5, aligned=1, title_only=1, misaligned=1, unmatched=1, not_compared=1)
    assert "25% (1/4; 1 not compared)" in got
    assert got.endswith("warn: 1 title_only, 1 misaligned, 1 unmatched")


def test_nothing_left_out_adds_nothing(monkeypatch):
    assert line(monkeypatch, 100, 3, aligned=3, title_only=0, misaligned=0, unmatched=0, not_compared=0) == \
        "chapter_alignment: 100% (3/3 aligned)"


@pytest.mark.parametrize("bookmarks", [0, 2])
def test_no_score_is_a_skip(monkeypatch, bookmarks):
    assert "skipped" in line(monkeypatch, None, bookmarks, aligned=0, not_compared=bookmarks)
