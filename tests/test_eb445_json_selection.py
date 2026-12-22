"""EB-445: a ``download --json FILE`` run downloads only the file's entries.

Older pending rows stay queued (``--list`` shows them, ``--ids`` downloads them).
A file entry that an earlier session left pending is that row: selected once,
not skipped and not queued twice. The dry run makes the same selection and
writes nothing. Invented data, temp directories, no network.
"""
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import book_downloader  # noqa: E402


def _snapshot(root: Path) -> dict:
    return {p.relative_to(root).as_posix():
            "dir" if p.is_dir() else hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*"))}


def _entry(n, md5=""):
    return {"title": f"File Book {n}", "author": f"Author {n}", "format": "epub",
            "download_url": f"http://example.invalid/file{n}.epub",
            "md5": md5, "file_size": "", "source": "libgen"}


def _seed(root: Path, rows):
    """Pending rows from 'an earlier session': list of (title, url, md5)."""
    db = book_downloader.DownloadDB(root / "state.db")
    return [db.add_book(title=t, author="Old Author", format="epub",
                        download_url=u, md5=m) for t, u, m in rows]


def _json(tmp_path, entries):
    p = tmp_path / "r.json"
    p.write_text(json.dumps(entries), encoding="utf-8")
    return str(p)


def _real_run(argv, capture):
    def fake_run(self, limit=100, books=None):
        capture["books"] = books
        return {}
    with mock.patch.object(sys, "argv", ["book_downloader.py"] + argv), \
         mock.patch.object(book_downloader.BookDownloader, "run", fake_run):
        return book_downloader.main()


def _rows(root):
    with sqlite3.connect(root / "state.db") as conn:
        return conn.execute("SELECT id, title, status FROM books ORDER BY id").fetchall()


def test_real_run_hands_run_only_the_files_books(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    _seed(root, [("Old Pending", "http://example.invalid/old.epub", "")])
    cap = {}
    rc = _real_run(["download", "--json", _json(tmp_path, [_entry(0), _entry(1)]),
                    "-o", str(root)], cap)
    capsys.readouterr()
    assert rc == 0
    assert [b["title"] for b in cap["books"]] == ["File Book 0", "File Book 1"]
    # the older row is still queued, untouched
    assert ("Old Pending", "pending") in [(t, s) for _, t, s in _rows(root)]


def test_real_run_fetches_only_the_files_books(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    _seed(root, [("Old Pending", "http://example.invalid/old.epub", "")])
    fetched = []
    with mock.patch.object(sys, "argv", ["book_downloader.py", "download", "--json",
                                         _json(tmp_path, [_entry(0), _entry(1)]),
                                         "-o", str(root)]), \
         mock.patch.object(book_downloader.BookDownloader, "download_book",
                           lambda self, book: fetched.append(book["title"]) or True), \
         mock.patch("time.sleep"):
        assert book_downloader.main() == 0
    capsys.readouterr()
    assert fetched == ["File Book 0", "File Book 1"]


def test_entry_already_pending_is_selected_once_not_skipped(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    old_ids = _seed(root, [("Old Pending", "http://example.invalid/old.epub", ""),
                           ("File Book 0", "http://example.invalid/file0.epub", "")])
    cap = {}
    rc = _real_run(["download", "--json", _json(tmp_path, [_entry(0), _entry(1)]),
                    "-o", str(root)], cap)
    capsys.readouterr()
    assert rc == 0
    assert [b["title"] for b in cap["books"]] == ["File Book 0", "File Book 1"]
    assert cap["books"][0]["id"] == old_ids[1]  # the earlier row, not a new copy
    titles = [t for _, t, _ in _rows(root)]
    assert titles.count("File Book 0") == 1


def test_identity_is_md5_then_url_then_title_author_format(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    ids = _seed(root, [("Renamed", "http://example.invalid/other.epub", "ABC123")])
    entry = _entry(0, md5="abc123")  # same md5 (case-insensitive), other title/url
    cap = {}
    _real_run(["download", "--json", _json(tmp_path, [entry, entry]),
               "-o", str(root)], cap)
    capsys.readouterr()
    assert [b["id"] for b in cap["books"]] == ids  # once, even listed twice


def test_dry_run_lists_the_same_two_and_changes_nothing(tmp_path, capsys):
    seed_root = tmp_path / "seed"
    seed_root.mkdir()
    _seed(seed_root, [("Old Pending", "http://example.invalid/old.epub", ""),
                      ("File Book 0", "http://example.invalid/file0.epub", "")])
    dry, real = tmp_path / "dry", tmp_path / "real"
    for r in (dry, real):
        r.mkdir()
        (r / "state.db").write_bytes((seed_root / "state.db").read_bytes())
    jf = _json(tmp_path, [_entry(0), _entry(1)])
    before = _snapshot(dry)

    with mock.patch.object(sys, "argv", ["book_downloader.py", "download", "--json",
                                         jf, "--dry-run", "-o", str(dry)]), \
         mock.patch.object(book_downloader.BookDownloader, "download_book",
                           side_effect=AssertionError("dry run downloaded")):
        assert book_downloader.main() == 0
    out = capsys.readouterr().out
    assert _snapshot(dry) == before
    assert "2 book(s) to download" in out and "Old Pending" not in out

    cap = {}
    _real_run(["download", "--json", jf, "-o", str(real)], cap)
    capsys.readouterr()
    printed = [l.strip() for l in out.splitlines() if l.strip().startswith("#")]
    assert printed == [f"#{b['id']} {b['title']} by {b['author']} [{b['format']}]"
                       for b in cap["books"]]


def test_ids_run_is_unchanged(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    ids = _seed(root, [("Alpha", "http://example.invalid/a.epub", ""),
                       ("Beta", "http://example.invalid/b.epub", ""),
                       ("Gamma", "http://example.invalid/c.epub", "")])
    cap = {}
    rc = _real_run(["download", "--ids", f"{ids[0]},{ids[2]}", "-o", str(root)], cap)
    capsys.readouterr()
    assert rc == 0
    assert [b["title"] for b in cap["books"]] == ["Alpha", "Gamma"]
