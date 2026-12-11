import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from book_filer.completion import (
    Snapshot,
    corrected_extension,
    gate,
    is_stable,
    is_torrent_partial,
    is_under_partial_dir,
    probe_format,
)


def _ok(head, mimetype=None):
    return probe_format(head, mimetype)


# --- partial markers -------------------------------------------------------

def test_qbittorrent_partial_suffix_is_caught_regardless_of_case():
    assert is_torrent_partial("The Oil Kings.pdf.!qB")
    assert is_torrent_partial("book.EPUB.!QB")
    assert is_torrent_partial("book.epub.!ut")


def test_finished_names_are_not_partials():
    assert not is_torrent_partial("The Oil Kings.pdf")
    assert not is_torrent_partial("book.epub")
    # A real book whose title contains the marker mid-name is still a book.
    assert not is_torrent_partial("part.2.epub")


def test_scratch_directories_are_recognized():
    assert is_under_partial_dir(("!qB_incomplete", "sub", "book.pdf"))
    assert not is_under_partial_dir(("books", "book.pdf"))


# --- format probing --------------------------------------------------------

def test_pdf_magic_is_pdf():
    v = _ok(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"\x00" * 100)
    assert v.recognized and v.fmt == "pdf"


def test_zip_with_epub_mimetype_is_epub():
    v = _ok(b"PK\x03\x04" + b"\x00" * 100, "application/epub+zip")
    assert v.recognized and v.fmt == "epub"


def test_zip_without_epub_mimetype_is_rejected_not_mistaken_for_epub():
    assert not _ok(b"PK\x03\x04" + b"\x00" * 100, "application/zip").recognized
    assert not _ok(b"PK\x03\x04" + b"\x00" * 100, None).recognized


def test_mobi_magic_sits_at_offset_16():
    head = b"\x00" * 16 + b"BOOKMOBI" + b"\x00" * 64
    v = _ok(head)
    assert v.recognized and v.fmt == "mobi"


def test_djvu_magic():
    assert _ok(b"AT&TFORM\x00\x00\x00\x10DJVU").fmt == "djvu"


def test_binary_without_any_known_magic_is_unrecognized():
    assert not _ok(b"\x7fELF" + b"\x00" * 100).recognized


# --- stability -------------------------------------------------------------

def test_first_sighting_is_never_stable():
    assert not is_stable(None, Snapshot(10, 1), required_sweeps=2)


def test_unchanged_across_sweeps_is_stable():
    snap = Snapshot(10, 1)
    assert is_stable(snap, Snapshot(10, 1), required_sweeps=2)


def test_growth_between_sweeps_is_not_stable():
    assert not is_stable(Snapshot(10, 1), Snapshot(11, 2), required_sweeps=2)


def test_single_sweep_mode_stages_immediately():
    assert is_stable(None, Snapshot(10, 1), required_sweeps=1)


# --- gate ------------------------------------------------------------------

def test_partial_wins_over_everything_else():
    d = gate("book.pdf.!qB", 10_000, _ok(b"%PDF-1.4"), stable=True)
    assert d.disposition == "skip_partial"


def test_undersized_file_is_quarantined():
    d = gate("stub.pdf", 80, _ok(b"%PDF-1.4"), stable=True, min_size_bytes=20480)
    assert d.disposition == "quarantine"


def test_unstable_file_waits_rather_than_staging():
    d = gate("book.epub", 5_000_000, _ok(b"PK\x03\x04", "application/epub+zip"), stable=False)
    assert d.disposition == "wait_unstable"


def test_unrecognized_content_is_quarantined():
    d = gate("book.epub", 5_000_000, _ok(b"\x7fELF" + b"\x00" * 50), stable=True)
    assert d.disposition == "quarantine"


def test_recognized_stable_file_stages():
    d = gate("book.epub", 5_000_000, _ok(b"PK\x03\x04", "application/epub+zip"), stable=True)
    assert d.disposition == "stage" and d.fmt == "epub"


# --- extension correction --------------------------------------------------

def test_extension_is_corrected_when_it_disagrees_with_the_magic():
    assert corrected_extension("Atomic Habits.epub", "pdf") == ".pdf"


def test_extension_is_left_alone_when_it_agrees():
    assert corrected_extension("book.pdf", "pdf") is None


def test_the_whole_mobi_family_is_accepted_as_is():
    for name in ("b.mobi", "b.azw", "b.azw3", "b.prc"):
        assert corrected_extension(name, "mobi") is None


def test_mislabelled_mobi_is_corrected_to_mobi_not_azw():
    assert corrected_extension("book.txt", "mobi") == ".mobi"
