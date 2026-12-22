"""EB-442: ``download --resume --dry-run`` lists what a real resume would retry
and writes nothing; ``--dry-run`` with --list/--stats/--history is a usage error.

Every case uses a temporary output root with invented rows, and the downloader
is forbidden from being built or from touching the network.
"""
import hashlib
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import book_downloader  # noqa: E402


def _snapshot(root: Path) -> dict:
    out = {}
    if not root.exists():
        return out
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out[rel] = "dir"
        else:
            out[rel] = (hashlib.sha256(p.read_bytes()).hexdigest(),
                        p.stat().st_mtime_ns)
    return out


def _seed(root: Path) -> dict:
    """Failed rows in two sessions, plus a pending and a downloaded row."""
    db = book_downloader.DownloadDB(root / "state.db")
    ids = {}
    s1 = db.start_session(str(root))
    s2 = db.start_session(str(root))
    specs = [("Alpha Failed", "failed", s1), ("Beta Failed", "failed", s2),
             ("Gamma Pending", "pending", s2), ("Delta Done", "downloaded", s1)]
    for i, (title, status, sid) in enumerate(specs):
        bid = db.add_book(title=title, author="Invented Author", format="epub",
                          download_url=f"http://example.invalid/{i}.epub",
                          session_id=sid)
        if status != "pending":
            db.update_status(bid, status)
        ids[title] = bid
    return ids


def _run_main(argv, capsys, **patches):
    forbidden = AssertionError("dry run built or used the downloader")
    with mock.patch.object(sys, "argv", ["book_downloader.py"] + argv), \
         mock.patch.object(book_downloader, "BookDownloader",
                           side_effect=forbidden), \
         mock.patch("time.sleep"):
        rc = book_downloader.main()
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def test_resume_dry_run_lists_failed_rows_of_every_session(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    _seed(root)
    before = _snapshot(root)
    rc, out, _ = _run_main(["download", "--resume", "--dry-run", "-o", str(root)],
                           capsys)
    assert rc == 0
    assert "Alpha Failed" in out and "Beta Failed" in out
    assert "Gamma Pending" not in out and "Delta Done" not in out
    assert "2 book(s)" in out
    assert _snapshot(root) == before


def test_resume_dry_run_missing_root_creates_nothing(tmp_path, capsys):
    root = tmp_path / "missing" / "out"
    rc, out, _ = _run_main(["download", "--resume", "--dry-run", "-o", str(root)],
                           capsys)
    assert rc == 0
    assert "nothing would be retried" in out.lower()
    assert not (tmp_path / "missing").exists()


@pytest.mark.parametrize("flag", ["--list", "--stats", "--history"])
def test_dry_run_with_read_only_flag_is_a_usage_error(tmp_path, capsys, flag):
    root = tmp_path / "missing" / "out"
    rc, out, err = _run_main(["download", flag, "--dry-run", "-o", str(root)],
                             capsys)
    assert rc == 2
    assert flag in err and "--dry-run" in err
    assert not (tmp_path / "missing").exists()


def test_real_resume_still_selects_failed_rows_of_every_session(tmp_path, capsys):
    root = tmp_path / "out"
    root.mkdir()
    _seed(root)
    seen = []

    def fake_download(self, book):
        seen.append(book["title"])
        return True

    with mock.patch.object(sys, "argv",
                           ["book_downloader.py", "download", "--resume",
                            "-o", str(root)]), \
         mock.patch.object(book_downloader.BookDownloader, "download_book",
                           fake_download), \
         mock.patch.object(book_downloader.BookDownloader, "_get_session",
                           side_effect=AssertionError("network")), \
         mock.patch("time.sleep"):
        rc = book_downloader.main()
    assert rc == 0
    assert sorted(seen) == ["Alpha Failed", "Beta Failed"]
