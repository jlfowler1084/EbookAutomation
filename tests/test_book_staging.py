import sqlite3
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import book_staging as bs


def _cfg(tmp_path, **overrides):
    # Mirrors the production layout: the watcher sits OUTSIDE the inbox tree, the
    # destination is the per-source inbox subfolder the auto-filer reads.
    inbox = tmp_path / "_Inbox"
    watch = tmp_path / "_Downloads" / "qbit"
    dest = inbox / "BookFinder"
    quarantine = tmp_path / "_Quarantine"
    watch.mkdir(parents=True, exist_ok=True)
    kwargs = dict(
        watch_dirs=(watch,),
        dest_dir=dest,
        quarantine_dir=quarantine,
        state_db=tmp_path / "state.db",
        inbox_root=inbox,
        min_size_bytes=1024,
        stability_sweeps=2,
        mode="copy",
    )
    kwargs.update(overrides)
    return bs.StagingConfig(**kwargs)


def _pdf(path: Path, size: int = 4096) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"%PDF-1.4\n" + b"x" * (size - 9))
    return path


def _epub(path: Path, size: int = 4096) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("content.opf", "<package/>" + "x" * size)
    return path


def _plain_zip(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("readme.txt", "not a book" * 200)
    return path


def _mobi(path: Path, size: int = 4096) -> Path:
    """BOOKMOBI sits at byte offset 16, not at the head of the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = b"x" * (size - 24)
    path.write_bytes(b"\x00" * 16 + b"BOOKMOBI" + b"\x00" * 4 + body)
    return path


def _dispositions(actions):
    return {Path(a.path).name: a.disposition for a in actions}


# --- dry run is the default ------------------------------------------------

def test_sweep_without_apply_writes_no_files(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "Oil Kings.pdf")

    actions = bs.sweep(cfg, apply=False, move=False)

    assert _dispositions(actions)["Oil Kings.pdf"] == "stage"
    assert not cfg.dest_dir.exists()
    assert not cfg.quarantine_dir.exists()
    assert (cfg.watch_dirs[0] / "Oil Kings.pdf").exists()
    assert _staged_rows(cfg.state_db) == 0


def test_dry_run_records_a_baseline_so_the_next_apply_can_stage(tmp_path):
    # A dry run observes the file for real, so it counts as a sighting. Two dry
    # runs then one apply must stage; the apply does not need its own two sweeps.
    cfg = _cfg(tmp_path, stability_sweeps=2)
    _pdf(cfg.watch_dirs[0] / "Oil Kings.pdf")

    assert _dispositions(bs.sweep(cfg, apply=False, move=False))["Oil Kings.pdf"] == "wait_unstable"
    assert _dispositions(bs.sweep(cfg, apply=False, move=False))["Oil Kings.pdf"] == "stage"
    assert not cfg.dest_dir.exists()

    assert _dispositions(bs.sweep(cfg, apply=True, move=False))["Oil Kings.pdf"] == "stage"
    assert (cfg.dest_dir / "Oil Kings.pdf").exists()


def _staged_rows(db: Path) -> int:
    if not db.exists():
        return 0
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM staged").fetchone()[0]


# --- stability across sweeps ----------------------------------------------

def test_file_stages_only_on_the_second_sweep(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=2)
    _pdf(cfg.watch_dirs[0] / "growing.pdf")

    first = bs.sweep(cfg, apply=True, move=False)
    assert _dispositions(first)["growing.pdf"] == "wait_unstable"
    assert not (cfg.dest_dir / "growing.pdf").exists()

    second = bs.sweep(cfg, apply=True, move=False)
    assert _dispositions(second)["growing.pdf"] == "stage"
    assert (cfg.dest_dir / "growing.pdf").exists()


def test_a_file_still_growing_never_stages(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=2)
    target = cfg.watch_dirs[0] / "growing.pdf"
    _pdf(target, 4096)
    bs.sweep(cfg, apply=True, move=False)

    target.write_bytes(b"%PDF-1.4\n" + b"x" * 9000)   # writer resumed
    actions = bs.sweep(cfg, apply=True, move=False)
    assert _dispositions(actions)["growing.pdf"] == "wait_unstable"
    assert not (cfg.dest_dir / "growing.pdf").exists()


# --- partials and non-books ------------------------------------------------

def test_torrent_partial_is_ignored_entirely(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "Oil Kings.pdf.!qB")

    assert bs.sweep(cfg, apply=True, move=False) == []


def test_scratch_directory_contents_are_ignored(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "!qB_incomplete" / "Oil Kings.pdf")

    assert bs.sweep(cfg, apply=True, move=False) == []


def test_non_ebook_sidecars_are_ignored_not_quarantined(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    sidecar = cfg.watch_dirs[0] / "release.nfo"
    sidecar.write_text("nfo data " * 500, encoding="utf-8")

    assert bs.sweep(cfg, apply=True, move=False) == []


# --- format gating ---------------------------------------------------------

def test_epub_named_file_holding_a_pdf_is_staged_as_pdf(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "Atomic Habits.epub", size=4096)

    actions = bs.sweep(cfg, apply=True, move=False)

    [act] = actions
    assert act.disposition == "stage" and act.fmt == "pdf"
    assert Path(act.dest).name == "Atomic Habits.pdf"
    assert (cfg.dest_dir / "Atomic Habits.pdf").exists()


def test_zip_without_epub_mimetype_is_quarantined(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _plain_zip(cfg.watch_dirs[0] / "pack.epub")

    actions = bs.sweep(cfg, apply=True, move=False)

    assert _dispositions(actions)["pack.epub"] == "quarantine"
    assert (cfg.quarantine_dir / "pack.epub").exists()
    assert not (cfg.dest_dir / "pack.epub").exists()


def test_valid_epub_stages(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _epub(cfg.watch_dirs[0] / "Sapiens.epub")

    actions = bs.sweep(cfg, apply=True, move=False)

    assert _dispositions(actions)["Sapiens.epub"] == "stage"
    assert (cfg.dest_dir / "Sapiens.epub").read_bytes()[:2] == b"PK"


def test_mobi_is_staged_not_quarantined(tmp_path):
    # Regression: the BOOKMOBI magic lives at offset 16, so a head-only prefix
    # compare silently quarantined every azw3 as "unrecognized".
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _mobi(cfg.watch_dirs[0] / "Extreme Ownership.azw3")

    actions = bs.sweep(cfg, apply=True, move=False)

    assert _dispositions(actions)["Extreme Ownership.azw3"] == "stage"
    assert (cfg.dest_dir / "Extreme Ownership.azw3").exists()


def test_txt_named_file_holding_a_mobi_is_relabelled_to_mobi(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _mobi(cfg.watch_dirs[0] / "Lincoln Highway.txt")

    actions = bs.sweep(cfg, apply=True, move=False)

    [act] = actions
    assert act.disposition == "stage" and act.fmt == "mobi"
    assert Path(act.dest).name == "Lincoln Highway.mobi"


def test_undersized_stub_is_quarantined(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    stub = cfg.watch_dirs[0] / "failed download.pdf"
    stub.write_bytes(b"%PDF-")            # 5 bytes: the 80-byte-stub failure mode

    actions = bs.sweep(cfg, apply=True, move=False)

    assert _dispositions(actions)["failed download.pdf"] == "quarantine"


def test_illegal_characters_in_a_download_name_are_sanitized(tmp_path):
    # Exercised against a synthetic Path: NTFS refuses to create these names, so
    # the sweep can never produce one — sanitizing is a name-level operation.
    cfg = _cfg(tmp_path, stability_sweeps=1)
    nasty = Path("C:/fake/Titl:e <bad|name>?.pdf")

    dest = bs.destination_for(nasty, cfg.dest_dir, "pdf")

    assert dest.parent == cfg.dest_dir
    assert not set(dest.name) & set(':<>|?*"' + chr(92))
    assert dest.name.endswith(".pdf")
    assert "bad" in dest.name


def test_a_staged_name_is_always_legal_on_ntfs(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    source = _pdf(cfg.watch_dirs[0] / "Oil Kings - the real book.pdf")

    actions = bs.sweep(cfg, apply=True, move=False)

    assert [a.disposition for a in actions] == ["stage"]
    assert (cfg.dest_dir / source.name).exists()


# --- idempotency -----------------------------------------------------------

def test_copy_mode_does_not_restage_the_same_bytes(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "Oil Kings.pdf")

    bs.sweep(cfg, apply=True, move=False)
    second = bs.sweep(cfg, apply=True, move=False)

    assert _dispositions(second)["Oil Kings.pdf"] == "skip_duplicate"
    assert _staged_rows(cfg.state_db) == 1


def test_move_mode_removes_the_source(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    source = _pdf(cfg.watch_dirs[0] / "Oil Kings.pdf")

    bs.sweep(cfg, apply=True, move=True)

    assert not source.exists()
    assert (cfg.dest_dir / "Oil Kings.pdf").exists()


def test_same_title_different_bytes_are_both_staged(tmp_path):
    cfg = _cfg(tmp_path, stability_sweeps=1)
    _pdf(cfg.watch_dirs[0] / "Edition A.pdf", size=4096)
    other = cfg.watch_dirs[0] / "sub"
    _pdf(other / "Edition A.pdf", size=6000)

    actions = bs.sweep(cfg, apply=True, move=False)

    assert [a.disposition for a in actions] == ["stage", "stage"]
    assert len(list(cfg.dest_dir.glob("*.pdf"))) == 2


# --- safety --------------------------------------------------------------

def test_watch_dir_inside_the_destination_is_refused(tmp_path):
    dest = tmp_path / "inbox"
    dest.mkdir()
    cfg = _cfg(tmp_path, stability_sweeps=1, dest_dir=dest, watch_dirs=(dest / "qbit",))
    (dest / "qbit").mkdir(parents=True, exist_ok=True)

    with pytest.raises(SystemExit):
        bs.sweep(cfg, apply=True, move=False)


def test_watch_dir_inside_the_inbox_is_refused(tmp_path):
    # book_filer/inbox.py walks _Inbox recursively, so a watch folder in there
    # would let the auto-filer shelve downloads that never passed this gate.
    inside = tmp_path / "_Inbox" / "qbit"
    inside.mkdir(parents=True)
    cfg = _cfg(tmp_path, stability_sweeps=1, watch_dirs=(inside,))

    with pytest.raises(SystemExit, match="inbox"):
        bs.sweep(cfg, apply=True, move=False)


def test_watch_dir_inside_quarantine_is_refused(tmp_path):
    inside = tmp_path / "_Quarantine" / "drop"
    inside.mkdir(parents=True)
    cfg = _cfg(tmp_path, stability_sweeps=1, watch_dirs=(inside,))

    with pytest.raises(SystemExit, match="quarantine"):
        bs.sweep(cfg, apply=True, move=False)


def test_missing_watch_dir_is_skipped_not_fatal(tmp_path):
    cfg = _cfg(tmp_path, watch_dirs=(tmp_path / "does-not-exist",))

    assert bs.sweep(cfg, apply=True, move=False) == []
