"""EB-496 stage 1: a contact sheet of the converted books' covers.

``build`` reads the Kindle folder and writes a sheet folder: the rows (``rows.json``), the cover each
Kindle file itself holds, and proof pages of those covers. The Kindle folder is only read. Nothing is
sent anywhere, and no book is changed.

The sheets hold titles, file names and covers, so they stay outside the repository:
``%LOCALAPPDATA%\\EbookAutomation\\cover-sheet\\`` (``EBOOK_COVER_SHEET_DIR`` or ``--work-dir`` moves them).
A work folder inside a git work tree or inside the Kindle folder is refused.

Stdout is one JSON line (``cover_sheet_built`` or ``cover_sheet_refused``) of counts and fixed codes.
Progress is logged by row id. Neither holds a file name, a title, an author or the text of an exception.

Exit codes:
  0  done
  1  done, and something needs a look: a file that could not be read, or one left out
  2  refused, nothing written (``nothing_readable``)
  3  usage, config or infrastructure error (``usage``, ``no_kindle_folder``, ``work_dir_refused``,
     ``no_calibre``, ``error``)
"""
from __future__ import annotations

import datetime
import fnmatch
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import cover_sheet_page  # noqa: E402
import llm_calllog  # noqa: E402
from book_filer.cli_common import ExitCodeParser  # noqa: E402
from book_own_cover import PROJECT_ROOT, OwnDetails, find_ebook_meta, read_own  # noqa: E402

logger = logging.getLogger("cover_sheet")

SCHEMA = "cover-sheet-rows/1"
ENV_DIR = "EBOOK_COVER_SHEET_DIR"
EXIT_OK, EXIT_LOOK, EXIT_REFUSED, EXIT_ERROR = 0, 1, 2, 3
BOOK_SUFFIXES = (".kfx", ".azw3")
OWN_PREFIX = "sb_"                  # the books Joe compiled himself
_SHEET_ID = re.compile(r"(\d{8})-(\d+)")
_DIGEST_KEYS = ("id", "file", "sha256", "cover_sha256", "state")
_ATTEMPTS = 5


class Refused(Exception):
    """The command does nothing. ``reason`` is a fixed code."""

    def __init__(self, reason: str, code: int = EXIT_ERROR) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


def rows_digest(rows: Sequence[dict]) -> str:
    """The digest that binds answers to the rows they were given on: what was shown, in row order."""
    bound = [{key: row[key] for key in _DIGEST_KEYS} for row in rows]
    text = json.dumps(bound, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


# =========================================================================== folders
def work_folder(cli: str | None) -> Path:
    override = cli or (os.environ.get(ENV_DIR) or "").strip()
    return Path(override) if override else llm_calllog.default_path().parent / "cover-sheet"


def kindle_folder(cli: str | None, config_path: Path | None) -> Path:
    if cli:
        folder = Path(cli)
    else:
        try:
            settings = json.loads(Path(config_path or PROJECT_ROOT / "config" / "settings.json")
                                  .read_text(encoding="utf-8-sig"))
            folder = PROJECT_ROOT / settings["paths"]["kindle"]
        except (OSError, ValueError, KeyError, TypeError):
            raise Refused("no_kindle_folder") from None
    if not folder.is_dir():
        raise Refused("no_kindle_folder")
    return folder.resolve()


def _check_work_folder(work: Path, kindle: Path) -> None:
    """Refuse a place where a sheet could be committed, or would be written among the books."""
    if work == kindle or work.is_relative_to(kindle):
        raise Refused("work_dir_refused")
    if any((folder / ".git").exists() for folder in (work, *work.parents)):
        raise Refused("work_dir_refused")


def _sheets(work: Path) -> list[tuple[str, int, Path]]:
    """(day, number, folder) of every sheet in the work folder. A half-built folder does not match."""
    if not work.is_dir():
        return []
    found = ((_SHEET_ID.fullmatch(path.name), path) for path in work.iterdir() if path.is_dir())
    return [(match[1], int(match[2]), path) for match, path in found if match]


def _newest_built_ns(work: Path) -> int | None:
    times = []
    for _, _, folder in _sheets(work):
        try:
            times.append(int(json.loads((folder / "rows.json").read_text(encoding="utf-8"))["built_ns"]))
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("a sheet without readable rows was passed over")
    return max(times, default=None)


# =========================================================================== reading the files
def _book_files(kindle: Path, newer_than_ns: int | None) -> list[Path]:
    books = [path for path in kindle.iterdir() if path.suffix.lower() in BOOK_SUFFIXES and path.is_file()]
    if newer_than_ns is not None:
        books = [path for path in books if path.stat().st_mtime_ns > newer_than_ns]
    return sorted(books, key=lambda path: (path.name.casefold(), path.name))


def _size_and_time(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _is_own(name: str, patterns: Sequence[str]) -> bool:
    folded = name.casefold()
    if folded.startswith(OWN_PREFIX):
        return True
    # A whole file name also counts as it stands: "[...]" in a name would otherwise be read as a pattern.
    return any(folded == p.casefold() or fnmatch.fnmatchcase(folded, p.casefold()) for p in patterns)


def _read_book(path: Path, ebook_meta: Path, reader: Callable) -> tuple[tuple[int, int], str, OwnDetails] | None:
    """Size and time, digest and details of one file; None when it changed (or went) while it was read."""
    try:
        before = _size_and_time(path)
        digest = _sha256(path)
    except OSError:
        return None
    own = reader(path, ebook_meta=ebook_meta)
    try:
        after = _size_and_time(path)
    except OSError:
        return None
    return (before, digest, own) if before == after else None


def _row(row_id: str, name: str, stamp: tuple[int, int], digest: str, own: OwnDetails, is_own: bool) -> dict:
    return {
        "id": row_id, "file": name, "bytes": stamp[0], "mtime_ns": stamp[1], "sha256": digest,
        "state": own.state, "title": own.title, "author": own.author, "year": own.year,
        "title_missing": own.title_missing, "author_missing": own.author_missing,
        "title_cleaned": own.title_cleaned, "author_cleaned": own.author_cleaned,
        "cover_sha256": own.cover_sha256,
        "cover": f"covers/{row_id}.jpg" if own.cover_jpeg is not None else None,
        "own": is_own,
    }


# =========================================================================== writing the sheet
def _next_sheet_id(work: Path, built_ns: int) -> str:
    day = datetime.datetime.fromtimestamp(built_ns / 1e9).strftime("%Y%m%d")
    # The highest number and not the count: a removed sheet must not give a name that is taken.
    return f"{day}-{max((n for d, n, _ in _sheets(work) if d == day), default=0) + 1}"


def _write_sheet(work: Path, sheet: str, record: dict, pictures: dict[str, bytes]) -> list[dict]:
    """Build the sheet beside its place and rename it there. Returns the proof pages."""
    work.mkdir(parents=True, exist_ok=True)
    # Not tempfile.mkdtemp: on Windows it can limit the folder's access rights, and the rename keeps them.
    building = work / f"{sheet}.building-{secrets.token_hex(4)}"
    building.mkdir()
    try:
        (building / "covers").mkdir()
        for name, data in pictures.items():
            (building / name).write_bytes(data)
        record["proofs"] = cover_sheet_page.render_proofs(record["rows"], building)
        (building / "rows.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
        _rename(building, work / sheet)
    finally:
        _remove(building)
    return record["proofs"]


def _rename(source: Path, target: Path) -> None:
    """Windows can hold a new file for a moment (a virus scanner), and then refuses the rename."""
    for attempt in range(_ATTEMPTS):
        try:
            os.rename(source, target)
            return
        except PermissionError:
            if attempt == _ATTEMPTS - 1:
                raise
            time.sleep(0.2 * (attempt + 1))


def _remove(folder: Path) -> None:
    for attempt in range(_ATTEMPTS):
        if not folder.exists():
            return
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            time.sleep(0.2 * (attempt + 1))
    if folder.exists():
        logger.warning("a half-built sheet folder could not be removed")


# =========================================================================== build
def exit_code(*, unreadable: int, left_out: int) -> int:
    return EXIT_LOOK if unreadable or left_out else EXIT_OK


def _built_line(sheet: str | None, rows: list[dict], left_out: int, proof_pages: int) -> dict[str, Any]:
    states = Counter(row["state"].partition(":")[0] for row in rows)
    codes = Counter(row["state"].partition(":")[2] for row in rows if row["state"].startswith("unreadable:"))
    return {
        "event": "cover_sheet_built", "sheet": sheet, "rows": len(rows),
        "states": {name: states[name] for name in ("cover", "no_cover", "unreadable")},
        "unreadable_codes": dict(codes),
        "missing_title": sum(row["title_missing"] for row in rows),
        "missing_author": sum(row["author_missing"] for row in rows),
        "own": sum(row["own"] for row in rows),
        "left_out": left_out, "proof_pages": proof_pages,
        "exit_code": exit_code(unreadable=states["unreadable"], left_out=left_out),
    }


def build_sheet(*, kindle_dir: Path, work_dir: Path, ebook_meta: Path, new: bool = False,
                own: Sequence[str] = (), reader: Callable[..., OwnDetails] | None = None,
                now: Callable[[], int] | None = None) -> dict[str, Any]:
    """Write one sheet and return the ``cover_sheet_built`` line. Raises :class:`Refused`.

    ``reader(path, ebook_meta=...)`` reads one file, and ``now()`` is the time in nanoseconds. The folders
    are expected to have passed :func:`kindle_folder` and :func:`_check_work_folder`.
    """
    reader = reader or read_own
    built_ns = (now or time.time_ns)()     # before any file is looked at: a later write is "new" next time
    newest = _newest_built_ns(work_dir) if new else None

    rows: list[dict] = []
    pictures: dict[str, bytes] = {}
    left_out: list[dict] = []
    for path in _book_files(kindle_dir, newest):
        read = _read_book(path, ebook_meta, reader)
        if read is None:
            left_out.append({"file": path.name, "reason": "changed"})
            logger.info("a file was left out: changed")
            continue
        stamp, digest, details = read
        row = _row(f"c{len(rows) + 1:03d}", path.name, stamp, digest, details, _is_own(path.name, own))
        rows.append(row)
        if row["cover"]:
            pictures[row["cover"]] = details.cover_jpeg
        logger.info("row %s state=%s", row["id"], row["state"])

    if not rows and newest is not None:     # build --new, and nothing to put on a sheet
        return _built_line(None, rows, len(left_out), 0)
    if all(row["state"].startswith("unreadable:") for row in rows):     # true with no rows as well
        raise Refused("nothing_readable", EXIT_REFUSED)

    sheet = _next_sheet_id(work_dir, built_ns)
    record = {"schema": SCHEMA, "sheet": sheet, "built_ns": built_ns, "kindle_dir": str(kindle_dir),
              "rows_digest": rows_digest(rows), "rows": rows, "left_out": left_out}
    proofs = _write_sheet(work_dir, sheet, record, pictures)
    return _built_line(sheet, rows, len(left_out), len(proofs))


# =========================================================================== the command line
class _Parser(ExitCodeParser):
    def error(self, message: str) -> None:
        # argparse's message repeats the argument, which can be a file name.
        raise Refused("usage")


def build_parser() -> _Parser:
    parser = _Parser(prog="cover_sheet.py", allow_abbrev=False,
                     description="EB-496: a contact sheet of the converted books' covers. The books are only read.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", allow_abbrev=False, help="read the Kindle folder and write a sheet")
    build.add_argument("--new", action="store_true", help="only files written since the newest sheet")
    build.add_argument("--own", action="append", default=[], metavar="PATTERN",
                       help="a file name pattern of a book of your own: on no proof page (may repeat; "
                            "SB_* always counts)")
    build.add_argument("--kindle-dir", help="the folder of Kindle files (default: paths.kindle)")
    build.add_argument("--work-dir", help=f"where the sheets go (default: {ENV_DIR}, else "
                                          "%%LOCALAPPDATA%%\\EbookAutomation\\cover-sheet)")
    build.add_argument("--config", type=Path, help="settings.json to read the paths from")
    return parser


def _emit(line: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()
    return line["exit_code"]


def _refuse(reason: str, code: int) -> int:
    return _emit({"event": "cover_sheet_refused", "reason": reason, "exit_code": code})


def main(argv: list[str] | None = None, *, reader: Callable | None = None, now: Callable | None = None,
         find_meta: Callable | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        kindle = kindle_folder(args.kindle_dir, args.config)
        work = work_folder(args.work_dir).resolve()
        _check_work_folder(work, kindle)
        ebook_meta = (find_meta or find_ebook_meta)(args.config)
        if ebook_meta is None:
            raise Refused("no_calibre")
        return _emit(build_sheet(kindle_dir=kindle, work_dir=work, ebook_meta=ebook_meta, new=args.new,
                                 own=args.own, reader=reader, now=now))
    except Refused as exc:
        return _refuse(exc.reason, exc.code)
    except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a file name
        logger.error("cover sheet stopped: %s", type(exc).__name__)
        return _refuse("error", EXIT_ERROR)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
