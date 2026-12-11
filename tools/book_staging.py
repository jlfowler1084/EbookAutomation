#!/usr/bin/env python3
r"""
book_staging — hand completed downloads to the library inbox (EB-401).

Watches one or more download-completion directories, gates each candidate on
"finished, real ebook, not already staged", and copies it into the inbox the
auto-filer reads (`F:\Books\_Inbox\BookFinder`). It is a one-pass sweep, not a
daemon: run it on a schedule and it converges, which is how EB-380 drives the
inbox loop.

    python book_staging.py                          # dry run over configured dirs
    python book_staging.py sweep --apply            # actually stage
    python book_staging.py sweep --apply --move     # move instead of copy
    python book_staging.py sweep --watch-dir "F:\Downloads\books" --json
    python book_staging.py status
    python book_staging.py reset-seen

Three properties are deliberate:

* **Dry-run is the default.** Nothing is written without --apply, matching the
  dry-run-first convention used by the migration tooling.
* **Copy, not move, by default.** A downloader seeding a torrent loses its seed
  if the file is moved out from under it. Pass --move only when seeding does not
  matter for the source.
* **Idempotent, and deliberately not a deduplicator.** Re-running after a copy
  leaves the source in place must not stage it twice, so staged bytes are
  recorded by sha256 and skipped. Library-wide duplicate *policy* belongs to
  book_filer/dedup.py under the single-writer rule; this tool only refuses to
  repeat itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import sqlite3
import sys
import time
import zipfile
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer.completion import (  # noqa: E402
    Snapshot,
    corrected_extension,
    gate,
    is_stable,
    is_torrent_partial,
    is_under_partial_dir,
    probe_format,
)
from book_filer.config import load_library_config  # noqa: E402
from book_filer.pathsafe import sanitize_component, unique_path  # noqa: E402

# tools/book_staging.py -> parents[1] == repo root
_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_SETTINGS = _REPO_ROOT / "config" / "settings.json"

# Extensions worth probing. Anything else in a download directory (.nfo, .srt,
# cover .jpg, sample chapters) is ignored rather than quarantined — a torrent
# directory routinely carries those alongside the book.
CANDIDATE_EXTENSIONS = frozenset({".epub", ".pdf", ".mobi", ".azw", ".azw3", ".prc", ".djvu", ".djv", ".txt"})

_HEAD_BYTES = 8192
_CHUNK = 1 << 20

LOG = logging.getLogger("book_staging")


@dataclass
class StagingConfig:
    watch_dirs: tuple[Path, ...]
    dest_dir: Path
    quarantine_dir: Path
    state_db: Path
    inbox_root: Path
    min_size_bytes: int
    stability_sweeps: int
    mode: str

    @classmethod
    def load(cls, settings_path: Path | None = None) -> "StagingConfig":
        path = Path(settings_path) if settings_path else _DEFAULT_SETTINGS
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            library_root = load_library_config(path).library_root
        except (OSError, ValueError, KeyError) as exc:
            raise SystemExit(f"Cannot read settings {path}: {exc}")
        block = raw.get("BookStaging", {})
        inbox = library_root / "_Inbox"
        # The watch dir must live OUTSIDE _Inbox. The auto-filer walks _Inbox
        # recursively (book_filer/inbox.py::_iter_inbox_paths) and only skips
        # '.!qb'/'.part'/'.tmp'/zero-byte/unsettled files, so a download directory
        # in there would be proposed for shelving before this gate ever ran.
        # settings.json is authoritative and points at the qBittorrent 'books'
        # category save path; this fallback is only a safe shape for a bare config
        # ("_Downloads" is listed in library.operational_folders, which scan.py
        # prunes by name).
        watch = block.get("watch_dirs") or [str(library_root / "_Downloads" / "qbit")]
        return cls(
            watch_dirs=tuple(Path(w) for w in watch),
            dest_dir=Path(block.get("dest_dir") or (inbox / "BookFinder")),
            quarantine_dir=Path(block.get("quarantine_dir") or (library_root / "_Quarantine")),
            state_db=Path(block.get("state_db") or (_REPO_ROOT / "data" / "staging_state.db")),
            inbox_root=inbox,
            min_size_bytes=int(block.get("min_size_bytes", 20480)),
            stability_sweeps=max(1, int(block.get("stability_sweeps", 2))),
            mode=str(block.get("mode", "copy")).lower(),
        )


class StagingState:
    """Sweep-to-sweep state: stability baselines and the staged-bytes ledger."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen (
                    path TEXT PRIMARY KEY,
                    size INTEGER NOT NULL,
                    mtime_ns INTEGER NOT NULL,
                    sightings INTEGER NOT NULL DEFAULT 1,
                    first_seen TEXT NOT NULL,
                    last_seen TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS staged (
                    sha256 TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    dest_path TEXT NOT NULL,
                    format TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    source TEXT NOT NULL DEFAULT 'watch',
                    staged_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def previous(self, path: Path) -> Snapshot | None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT size, mtime_ns FROM seen WHERE path = ?", (str(path),)
            ).fetchone()
        return Snapshot(row[0], row[1]) if row else None

    def sightings(self, path: Path) -> int:
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT sightings FROM seen WHERE path = ?", (str(path),)
            ).fetchone()
        return int(row[0]) if row else 0

    def record_sighting(self, path: Path, snap: Snapshot) -> None:
        now = self._now()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO seen (path, size, mtime_ns, sightings, first_seen, last_seen)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    size = excluded.size,
                    mtime_ns = excluded.mtime_ns,
                    sightings = CASE
                        WHEN seen.size = excluded.size AND seen.mtime_ns = excluded.mtime_ns
                        THEN seen.sightings + 1 ELSE 1 END,
                    last_seen = excluded.last_seen
                """,
                (str(path), snap.size, snap.mtime_ns, now, now),
            )
            conn.commit()

    def forget(self, path: Path) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("DELETE FROM seen WHERE path = ?", (str(path),))
            conn.commit()

    def is_staged(self, sha256: str) -> str | None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            row = conn.execute(
                "SELECT dest_path FROM staged WHERE sha256 = ?", (sha256,)
            ).fetchone()
        return row[0] if row else None

    def record_staged(self, sha256: str, source: Path, dest: Path, fmt: str, size: int) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO staged
                    (sha256, source_path, dest_path, format, size, source, staged_at)
                VALUES (?, ?, ?, ?, ?, 'watch', ?)
                """,
                (sha256, str(source), str(dest), fmt, size, self._now()),
            )
            conn.commit()

    def counts(self) -> dict[str, int]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            seen = conn.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
            staged = conn.execute("SELECT COUNT(*) FROM staged").fetchone()[0]
        return {"seen": seen, "staged": staged}


def read_head_and_mimetype(path: Path) -> tuple[bytes, str | None]:
    """Leading bytes, plus the EPUB mimetype text when this is a readable zip."""
    with open(path, "rb") as fh:
        head = fh.read(_HEAD_BYTES)
    mimetype: str | None = None
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        try:
            with zipfile.ZipFile(path) as zf:
                if "mimetype" in zf.namelist():
                    # ZipFile.read() takes no limit kwarg; open() bounds the read so a
                    # corrupt or hostile archive cannot make this slurp an arbitrary size.
                    with zf.open("mimetype") as entry:
                        mimetype = entry.read(128).decode("ascii", "replace")
        except (OSError, zipfile.BadZipFile):
            mimetype = None
    return head, mimetype


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def destination_for(source: Path, dest_dir: Path, fmt: str) -> Path:
    """Sanitized, collision-free destination path inside ``dest_dir``.

    Download names arrive verbatim from a torrent and may carry characters that
    are illegal on NTFS, so the name goes through the filer's sanitizer.
    """
    ext = corrected_extension(source.name, fmt) or source.suffix.lower()
    stem = sanitize_component(source.stem)
    return unique_path(dest_dir / f"{stem}{ext}")


def _within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


@dataclass
class Action:
    path: str
    disposition: str
    reason: str
    fmt: str | None = None
    dest: str | None = None
    sha256: str | None = None


def sweep(cfg: StagingConfig, apply: bool, move: bool) -> list[Action]:
    state = StagingState(cfg.state_db)
    actions: list[Action] = []

    for watch in cfg.watch_dirs:
        watch = Path(watch)
        if not watch.exists():
            LOG.warning("watch dir missing, skipping: %s", watch)
            continue
        if _within(cfg.dest_dir, watch) or _within(watch, cfg.dest_dir):
            raise SystemExit(
                f"watch dir {watch} overlaps destination {cfg.dest_dir}; "
                "staging would feed itself"
            )
        if _within(watch, cfg.inbox_root):
            raise SystemExit(
                f"watch dir {watch} sits inside the inbox {cfg.inbox_root}. The "
                "auto-filer walks _Inbox recursively and would propose downloads "
                "for shelving before this gate ever ran; point the watcher at a "
                "directory outside the inbox tree."
            )
        if _within(watch, cfg.quarantine_dir) or _within(cfg.quarantine_dir, watch):
            raise SystemExit(
                f"watch dir {watch} overlaps quarantine {cfg.quarantine_dir}; "
                "quarantined files would be re-swept forever"
            )
        watch_resolved = watch.resolve()

        for path in sorted(watch.rglob("*")):
            if not path.is_file():
                continue
            if is_torrent_partial(path.name):
                continue
            rel = path.resolve().relative_to(watch_resolved).parts
            if is_under_partial_dir(rel):
                continue
            if path.suffix.lower() not in CANDIDATE_EXTENSIONS:
                continue

            try:
                stat = path.stat()
            except OSError as exc:
                LOG.warning("cannot stat %s: %s", path, exc)
                continue
            snap = Snapshot(size=stat.st_size, mtime_ns=stat.st_mtime_ns)

            prior = state.previous(path)
            # Stability is counted across sweeps, so record before deciding.
            state.record_sighting(path, snap)
            confirmed = is_stable(prior, snap, cfg.stability_sweeps) or state.sightings(path) >= cfg.stability_sweeps

            head, mimetype = read_head_and_mimetype(path)
            verdict = probe_format(head, mimetype)
            decision = gate(path.name, snap.size, verdict, confirmed, cfg.min_size_bytes)

            if decision.disposition in ("skip_partial", "wait_unstable"):
                actions.append(Action(str(path), decision.disposition, decision.reason))
                continue

            if decision.disposition == "quarantine":
                dest = unique_path(cfg.quarantine_dir / sanitize_component(path.name))
                if apply:
                    cfg.quarantine_dir.mkdir(parents=True, exist_ok=True)
                    _transfer(path, dest, move)
                actions.append(Action(str(path), "quarantine", decision.reason, dest=str(dest)))
                LOG.warning("QUARANTINE %s (%s)", path.name, decision.reason)
                continue

            digest = sha256_file(path)
            already = state.is_staged(digest)
            if already:
                state.forget(path)
                actions.append(
                    Action(str(path), "skip_duplicate", f"bytes already staged at {already}",
                           fmt=decision.fmt, sha256=digest)
                )
                LOG.info("DUPLICATE %s already staged at %s", path.name, already)
                continue

            dest = destination_for(path, cfg.dest_dir, decision.fmt or "bin")
            if apply:
                cfg.dest_dir.mkdir(parents=True, exist_ok=True)
                _transfer(path, dest, move)
                state.record_staged(digest, path, dest, decision.fmt or "bin", snap.size)
                state.forget(path)
            renamed = dest.name != path.name
            actions.append(
                Action(str(path), "stage", decision.reason + ("; renamed" if renamed else ""),
                       fmt=decision.fmt, dest=str(dest), sha256=digest)
            )
            LOG.info("%s %s -> %s (%s)", "STAGED" if apply else "WOULD STAGE",
                     path.name, dest, decision.fmt)

    return actions


def _transfer(src: Path, dest: Path, move: bool) -> None:
    """Copy (default) or move, never delete the source implicitly."""
    if move:
        src.rename(dest)
        return
    shutil.copy2(src, dest)


def cmd_status(cfg: StagingConfig) -> int:
    state = StagingState(cfg.state_db)
    counts = state.counts()
    LOG.info("state db: %s", cfg.state_db)
    LOG.info("tracked sightings: %d, staged bytes recorded: %d", counts["seen"], counts["staged"])
    for watch in cfg.watch_dirs:
        watch = Path(watch)
        if not watch.exists():
            LOG.info("watch dir (missing): %s", watch)
            continue
        files = [p for p in watch.rglob("*") if p.is_file()]
        partials = [p for p in files if is_torrent_partial(p.name)]
        LOG.info("watch dir %s: %d files (%d in-progress markers)", watch, len(files), len(partials))
    LOG.info("destination: %s", cfg.dest_dir)
    LOG.info("quarantine:  %s", cfg.quarantine_dir)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="book_staging",
        description="Gate completed downloads and stage them into the library inbox.",
    )
    parser.add_argument("command", nargs="?", default="sweep",
                        choices=["sweep", "status", "reset-seen"],
                        help="sweep (default) gates and stages; status reports; reset-seen clears stability baselines")
    parser.add_argument("--watch-dir", action="append", dest="watch_dirs",
                        help="override configured watch directories (repeatable)")
    parser.add_argument("--dest", help="override the staging destination")
    parser.add_argument("--settings", help="path to settings.json")
    parser.add_argument("--min-size", type=int, help="minimum bytes to accept")
    parser.add_argument("--sweeps", type=int, help="sweeps a file must be unchanged before staging")
    parser.add_argument("--apply", action="store_true",
                        help="actually stage/quarantine; without this nothing is written")
    parser.add_argument("--move", action="store_true",
                        help="move instead of copy (breaks torrent seeding of the source)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit an action list as JSON")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    cfg = StagingConfig.load(Path(args.settings) if args.settings else None)
    if args.watch_dirs:
        cfg.watch_dirs = tuple(Path(w) for w in args.watch_dirs)
    if args.dest:
        cfg.dest_dir = Path(args.dest)
    if args.min_size is not None:
        cfg.min_size_bytes = args.min_size
    if args.sweeps is not None:
        cfg.stability_sweeps = max(1, args.sweeps)
    if cfg.mode not in ("copy", "move"):
        raise SystemExit(f"BookStaging.mode must be 'copy' or 'move', got {cfg.mode!r}")
    move = args.move or cfg.mode == "move"

    if args.command == "status":
        return cmd_status(cfg)
    if args.command == "reset-seen":
        StagingState(cfg.state_db)
        with closing(sqlite3.connect(cfg.state_db)) as conn:
            conn.execute("DELETE FROM seen")
            conn.commit()
        LOG.info("cleared stability baselines")
        return 0

    started = time.monotonic()
    actions = sweep(cfg, apply=args.apply, move=move)
    counts: dict[str, int] = {}
    for act in actions:
        counts[act.disposition] = counts.get(act.disposition, 0) + 1

    if args.as_json:
        print(json.dumps({
            "apply": args.apply,
            "watch_dirs": [str(p) for p in cfg.watch_dirs],
            "dest_dir": str(cfg.dest_dir),
            "counts": counts,
            "elapsed_seconds": round(time.monotonic() - started, 2),
            "actions": [asdict(a) for a in actions],
        }, indent=2))
    else:
        LOG.info("sweep %s: %s", "APPLIED" if args.apply else "DRY RUN",
                 counts or "nothing to report")
        for act in actions:
            if act.disposition in ("stage", "quarantine"):
                LOG.info("  %-12s %s", act.disposition, act.path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
