"""EB-413: transcribed pages are kept on disk, and only reused for the same file, settings and build."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ocr_page_store as store_mod

SERVER = {"model_served": "sb-vision", "model_path": "/models/vision-q8.gguf", "build_info": "b1234"}
SETTINGS = {"dpi": 200, "prompt": "Transcribe.", "model": "sb-vision", "resolved": SERVER}


@pytest.fixture
def pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_PAGE_DIR", str(tmp_path / "pages"))
    monkeypatch.delenv("EBOOK_OCR_TARGET_IDENTITY", raising=False)
    path = tmp_path / "A Private Title.pdf"
    path.write_bytes(b"%PDF-1.4 one")
    return path


def test_a_later_run_reads_the_saved_pages(pdf):
    first = store_mod.open_store(pdf, **SETTINGS)
    first.save(3, "Third page, with Πάπαν.")
    first.save(4, "")
    assert store_mod.open_store(pdf, **SETTINGS).load() == {3: "Third page, with Πάπαν.", 4: ""}


@pytest.mark.parametrize("change", [
    {"dpi": 150},
    {"prompt": "Transcribe it all."},
    {"model": "another"},
    {"resolved": {**SERVER, "model_path": "/models/vision-q4.gguf"}},
    {"resolved": {**SERVER, "build_info": "b9999"}},
])
def test_pages_read_under_other_settings_or_by_another_build_are_not_reused(pdf, change):
    store_mod.open_store(pdf, **SETTINGS).save(1, "One.")
    assert store_mod.open_store(pdf, **{**SETTINGS, **change}).load() == {}


def test_pages_of_a_changed_file_are_not_reused(pdf):
    store_mod.open_store(pdf, **SETTINGS).save(1, "One.")
    pdf.write_bytes(b"%PDF-1.4 two")
    assert store_mod.open_store(pdf, **SETTINGS).load() == {}


def test_a_renamed_file_still_finds_its_pages(pdf):
    store_mod.open_store(pdf, **SETTINGS).save(1, "One.")
    assert store_mod.open_store(pdf.rename(pdf.with_name("b.pdf")), **SETTINGS).load() == {1: "One."}


def test_a_directed_job_is_keyed_by_the_pinned_identity(pdf, monkeypatch):
    unnamed = {**SETTINGS, "resolved": {"model_served": "sb-flash-unc", "model_path": None, "build_info": None}}
    monkeypatch.setenv("EBOOK_OCR_TARGET_IDENTITY", "ab" * 32)
    store_mod.open_store(pdf, **unnamed).save(1, "One.")
    assert store_mod.open_store(pdf, **unnamed).load() == {1: "One."}
    monkeypatch.setenv("EBOOK_OCR_TARGET_IDENTITY", "cd" * 32)
    assert store_mod.open_store(pdf, **unnamed).load() == {}


def test_nothing_is_kept_when_the_build_is_unknown(pdf):
    unnamed = {**SETTINGS, "resolved": {"model_served": "sb-flash-unc", "model_path": None, "build_info": None}}
    assert store_mod.open_store(pdf, **unnamed) is None


def test_a_measurement_run_never_uses_saved_pages(pdf, monkeypatch):
    monkeypatch.setenv("EBOOK_LLM_JOB_KIND", "measurement")
    assert store_mod.open_store(pdf, **SETTINGS) is None


def test_a_bench_run_uses_and_keeps_saved_pages(pdf, monkeypatch):
    """EB-420: a bench run measures the route as production runs it, so it reads and saves pages."""
    store_mod.open_store(pdf, **SETTINGS).save(1, "One.")
    monkeypatch.setenv("EBOOK_LLM_JOB_KIND", "bench")
    store = store_mod.open_store(pdf, **SETTINGS)
    assert store is not None and store.load() == {1: "One."}
    store.save(2, "Two.")
    monkeypatch.delenv("EBOOK_LLM_JOB_KIND")
    assert store_mod.open_store(pdf, **SETTINGS).load() == {1: "One.", 2: "Two."}


def test_an_unreadable_input_means_no_store(pdf):
    assert store_mod.open_store(pdf.with_name("missing.pdf"), **SETTINGS) is None


def test_a_half_written_last_line_loses_only_that_page(pdf):
    store = store_mod.open_store(pdf, **SETTINGS)
    store.save(1, "One.")
    with open(store.path, "a", encoding="utf-8") as handle:
        handle.write('{"page": 2, "te')
    assert store_mod.open_store(pdf, **SETTINGS).load() == {1: "One."}


def test_a_page_saved_after_a_half_written_line_is_kept(pdf):
    store = store_mod.open_store(pdf, **SETTINGS)
    store.path.parent.mkdir(parents=True)
    store.path.write_text('{"page": 2, "te', encoding="utf-8")
    store_mod.open_store(pdf, **SETTINGS).save(3, "Three.")
    assert store_mod.open_store(pdf, **SETTINGS).load() == {3: "Three."}


def test_the_newest_copy_of_a_page_wins(pdf):
    store = store_mod.open_store(pdf, **SETTINGS)
    store.save(1, "Old.")
    store.save(1, "New.")
    assert store_mod.open_store(pdf, **SETTINGS).load() == {1: "New."}


def test_a_full_or_locked_disk_does_not_stop_the_ocr(pdf):
    store = store_mod.open_store(pdf, **SETTINGS)
    store.path.mkdir(parents=True)   # opening a directory for append fails like a locked file
    assert store.save(1, "One.") is False


def test_file_names_do_not_reveal_the_book(pdf):
    store = store_mod.open_store(pdf, **SETTINGS)
    store.save(1, "One.")
    assert "private" not in str(store.path.name).lower()
    assert "A Private Title" not in store.path.read_text(encoding="utf-8")
