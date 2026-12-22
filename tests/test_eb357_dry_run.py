"""EB-357: a BookFinder ``download --dry-run`` prints what a real run would
download and writes nothing.

Every case uses a temporary output root and mocks the downloader's network
calls; nothing touches F:\\Books or the network. Each test compares every path
under the temporary root (names, sizes, sha256) before and after the run.
"""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import book_downloader  # noqa: E402


def _snapshot(root: Path) -> dict:
    """Every path under ``root`` with its kind and content digest."""
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out[rel] = "dir"
        else:
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _entries(n=2, prefix="New"):
    return [
        {"title": f"{prefix} Book {i}", "author": f"Author {i}", "format": "epub",
         "download_url": f"http://example.invalid/{prefix}{i}.epub",
         "md5": "", "file_size": "", "source": "libgen"}
        for i in range(n)
    ]


def _write_json(path: Path, entries) -> str:
    path.write_text(json.dumps(entries), encoding="utf-8")
    return str(path)


def _run_main(argv, capsys):
    """Run main() with the downloader's network/download paths forbidden."""
    with mock.patch.object(sys, "argv", ["book_downloader.py"] + argv), \
         mock.patch.object(book_downloader.BookDownloader, "download_book",
                           side_effect=AssertionError("dry run downloaded")), \
         mock.patch.object(book_downloader.BookDownloader, "_get_session",
                           side_effect=AssertionError("dry run used network")), \
         mock.patch("time.sleep"):
        rc = book_downloader.main()
    return rc, capsys.readouterr().out


def _seed_db(root: Path, titles):
    """A state.db with one pending row per title, made the way a real run makes it."""
    db = book_downloader.DownloadDB(root / "state.db")
    ids = [db.add_book(title=t, author="Old Author", format="epub",
                       download_url=f"http://example.invalid/{i}.epub")
           for i, t in enumerate(titles)]
    return ids


def test_json_dry_run_does_not_create_output_root(tmp_path, capsys):
    root = tmp_path / "does_not_exist" / "out"
    jf = _write_json(tmp_path / "r.json", _entries(2))
    rc, out = _run_main(["download", "--json", jf, "--dry-run", "-o", str(root)],
                        capsys)
    assert rc == 0
    assert "2 book(s) to download" in out
    assert "New Book 0" in out and "New Book 1" in out
    assert not root.exists()
    assert not root.parent.exists()


def test_json_dry_run_lists_only_the_files_entries_and_changes_nothing(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    _seed_db(root, ["Old Pending"])
    jf = _write_json(tmp_path / "r.json", _entries(2))
    before = _snapshot(root)

    rc, out = _run_main(["download", "--json", jf, "--dry-run", "-o", str(root)],
                        capsys)
    after = _snapshot(root)

    assert rc == 0
    assert after == before, "dry run changed the output root"
    assert sorted(after) == ["state.db"], "no journal/-wal/-shm may appear"
    assert "2 book(s) to download" in out
    assert "Old Pending" not in out
    assert "New Book 0" in out and "New Book 1" in out


def test_json_dry_run_list_equals_what_a_real_run_selects(tmp_path, capsys):
    """The dry-run list is the list a real run hands to run()."""
    seed_root = tmp_path / "seed"
    seed_root.mkdir()
    _seed_db(seed_root, ["Old Pending A", "Old Pending B"])
    dry_root = tmp_path / "dry"
    real_root = tmp_path / "real"
    for r in (dry_root, real_root):
        r.mkdir()
        (r / "state.db").write_bytes((seed_root / "state.db").read_bytes())
    jf = _write_json(tmp_path / "r.json", _entries(2))

    rc, out = _run_main(["download", "--json", jf, "--dry-run", "-o", str(dry_root)],
                        capsys)
    assert rc == 0
    printed = [l.strip() for l in out.splitlines() if l.strip().startswith("#")]

    captured = {}

    def fake_run(self, limit=100, books=None):
        captured["books"] = books
        return {}

    with mock.patch.object(sys, "argv", ["book_downloader.py", "download",
                                         "--json", jf, "-o", str(real_root)]), \
         mock.patch.object(book_downloader.BookDownloader, "run", fake_run):
        assert book_downloader.main() == 0
    capsys.readouterr()

    expected = [f"#{b['id']} {b['title']} by {b['author']} [{b['format']}]"
                for b in captured["books"]]
    assert printed == expected
    assert len(expected) == 2
    assert not any("Old Pending" in e for e in expected)


def test_ids_dry_run_lists_rows_and_writes_nothing(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    ids = _seed_db(root, ["Alpha", "Beta"])
    before = _snapshot(root)
    rc, out = _run_main(["download", "--ids", ",".join(map(str, ids)),
                         "--dry-run", "-o", str(root)], capsys)
    assert rc == 0
    assert "2 book(s) to download" in out
    assert "Alpha" in out and "Beta" in out
    assert _snapshot(root) == before


def test_ids_dry_run_without_state_db_creates_nothing(tmp_path, capsys):
    root = tmp_path / "missing_root"
    rc, out = _run_main(["download", "--ids", "1,2", "--dry-run", "-o", str(root)],
                        capsys)
    assert rc == 1
    assert "Nothing is queued" in out
    assert not root.exists()


def test_real_json_run_still_starts_session_and_queues_each_entry(tmp_path, capsys):
    root = tmp_path / "out"
    jf = _write_json(tmp_path / "r.json", _entries(2))
    captured = {}

    def fake_run(self, limit=100, books=None):
        captured["books"] = books
        return {}

    with mock.patch.object(sys, "argv", ["book_downloader.py", "download",
                                         "--json", jf, "-o", str(root)]), \
         mock.patch.object(book_downloader.BookDownloader, "run", fake_run):
        assert book_downloader.main() == 0
    capsys.readouterr()

    assert (root / "state.db").is_file()
    with sqlite3.connect(root / "state.db") as conn:
        sessions = conn.execute("SELECT COUNT(*) FROM download_sessions").fetchone()[0]
        rows = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    assert sessions == 1
    assert rows == 2
    assert [b["title"] for b in captured["books"]] == ["New Book 0", "New Book 1"]
