"""EB-496 stage 1: a contact sheet of the converted books' covers.

``build`` reads the Kindle folder and writes a sheet folder: the rows (``rows.json``), the cover each
Kindle file itself holds, proof pages of those covers, and ``sheet.html``, the page Joe opens. The Kindle
folder is only read. Nothing is sent anywhere, and no book is changed.

``guess`` records what the session saw on the proof pages (``guess.json``) and writes the page again.

``take`` reads an answers file saved from the page (``--file``, else the newest one in Downloads), checks
it (:func:`check_answers`), records it (``answers.json``), writes the page again from it and draws proof
pages of the ticked rows alone (``ticked/``, without Joe's own books). A save replaces earlier answers
only when it goes back to them; ``--replace`` with ``--file`` overrides that. The saves it recorded are
listed in ``saves.json`` (ids and times alone), so the way back still leads through answers that were
written over since.

``take --by-rule`` records a sheet without its page (Joe's decision of 2026-12-24: a sheet goes by his
rule unless he asks to look). The answers are what the page would save untouched: the guess, or the
answers taken before, with the rows of ``--tick`` and ``--untick`` set as Joe said. It never says that he
looked at every cover.

The sheets hold titles, file names and covers, so they stay outside the repository:
``%LOCALAPPDATA%\\EbookAutomation\\cover-sheet\\`` (``EBOOK_COVER_SHEET_DIR`` or ``--work-dir`` moves them).
A work folder inside a git work tree or inside the Kindle folder is refused.

Stdout is one JSON line (``cover_sheet_built``, ``cover_sheet_guessed``, ``cover_sheet_taken`` or
``cover_sheet_refused``) of counts, sheet ids and fixed codes.
Progress is logged by row id or in counts. Neither holds a file name, a title, an author or the text of an
exception.

Exit codes:
  0  done
  1  done, and something needs a look: of ``build`` a file that could not be read, or one left out; of
     ``take`` a save from the page that does not say every cover was looked at (it is recorded). Answers
     by rule are done as asked (0), and their line says ``looked_at_all`` as it is
  2  refused, nothing written (``nothing_readable``; of ``guess``: ``no_sheet``, ``unknown_sheet``,
     ``unknown_id``, ``not_on_proofs``, ``no_picture``, ``bad_word``, ``duplicate_id``, ``answers_taken``;
     of ``take``: ``no_file``, ``bad_file``, ``unknown_sheet``, ``changed:rows``, ``incomplete``,
     ``bad_value:<field>``, ``not_based_on_last``; of ``take --by-rule`` also ``no_sheet``, ``no_guess``,
     ``unknown_id``, ``duplicate_id``)
  3  usage, config or infrastructure error (``usage``, ``no_kindle_folder``, ``work_dir_refused``,
     ``no_calibre``, ``interrupted``, ``error``; of ``take`` also ``ticked_pages_failed``: the answers are
     recorded, the pages of the ticked rows are not written, and taking the same file again writes them)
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
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import cover_sheet_page  # noqa: E402
import llm_calllog  # noqa: E402
from book_filer.cli_common import ExitCodeParser  # noqa: E402
from book_own_cover import (PROJECT_ROOT, OwnDetails, clean_detail, find_ebook_meta,  # noqa: E402
                            is_missing_author, is_missing_title, read_own)

logger = logging.getLogger("cover_sheet")

SCHEMA = "cover-sheet-rows/1"
GUESS_SCHEMA = "cover-sheet-guess/1"
PAGE_FILE, GUESS_FILE, ANSWERS_FILE = "sheet.html", "guess.json", "answers.json"
SAVES_FILE, SAVES_SCHEMA = "saves.json", "cover-sheet-saves/1"     # the saves that take recorded
_HEX_ID = re.compile(r"[0-9a-fA-F]{16,64}")
_ISO_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?(Z|[+-]\d\d:\d\d)?")
ENV_DIR = "EBOOK_COVER_SHEET_DIR"
EXIT_OK, EXIT_LOOK, EXIT_REFUSED, EXIT_ERROR = 0, 1, 2, 3
BOOK_SUFFIXES = (".kfx", ".azw3")
OWN_PREFIX = "sb_"                  # the books Joe compiled himself
_SHEET_ID = re.compile(r"(\d{8})-(\d+)")
_DIGEST_KEYS = ("id", "file", "sha256", "cover_sha256", "state")
_ATTEMPTS = 5
TICKED_DIR = "ticked"               # proof pages of the ticked rows
MAX_ANSWERS_BYTES = 4 * 1024 * 1024
# The name the page saves under, and the two ways a browser numbers a second download.
_ANSWERS_NAME = re.compile(r"cover-sheet-(\d{8}-\d+)-answers(?: \(\d+\)|\(\d+\))?\.json",
                           re.IGNORECASE | re.ASCII)


class Refused(Exception):
    """The command stops. ``reason`` is a fixed code."""

    def __init__(self, reason: str, code: int = EXIT_ERROR) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


class _LeftOut(Exception):
    """A file that is not put on the sheet. The message is the fixed reason."""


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


def _check_work_folder(work: Path, kindle: Path | None) -> None:
    """Refuse a place where a sheet could be committed, or would be written among the books."""
    if kindle is not None and (work == kindle or work.is_relative_to(kindle)):
        raise Refused("work_dir_refused")
    if any((folder / ".git").exists() for folder in (work, *work.parents)):
        raise Refused("work_dir_refused")


def _sheets(work: Path) -> list[tuple[str, int, Path]]:
    """(day, number, folder) of every sheet in the work folder. A half-built folder does not match."""
    if not work.is_dir():
        return []
    found = ((_SHEET_ID.fullmatch(path.name), path) for path in work.iterdir() if path.is_dir())
    return [(match[1], int(match[2]), path) for match, path in found if match]


def _newest_sheet(work: Path) -> tuple[int, frozenset[str]] | None:
    """When the newest sheet was built, and the names of the files it left out."""
    found = []
    for _, _, folder in _sheets(work):
        try:
            record = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
            found.append((int(record["built_ns"]), frozenset(item["file"] for item in record["left_out"])))
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("a sheet without readable rows was passed over")
    return max(found, key=lambda sheet: sheet[0], default=None)


# =========================================================================== reading the files
def _book_files(kindle: Path, newest: tuple[int, frozenset[str]] | None) -> list[Path]:
    """The Kindle files; with ``newest``, those written since that sheet and those it left out.

    A file that was left out is on no sheet, and its time can be older than the sheet's.
    """
    books = [path for path in kindle.iterdir() if path.suffix.lower() in BOOK_SUFFIXES and path.is_file()]
    if newest is not None:
        built_ns, left_out = newest
        books = [path for path in books if path.name in left_out or path.stat().st_mtime_ns > built_ns]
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


def _read_book(path: Path, ebook_meta: Path, reader: Callable) -> tuple[tuple[int, int], str, OwnDetails]:
    """Size and time, digest and details of one file. Raises :class:`_LeftOut` with the reason."""
    try:
        before = _size_and_time(path)
        digest = _sha256(path)
    except FileNotFoundError:
        raise _LeftOut("changed") from None        # removed since the folder was listed
    except OSError:
        raise _LeftOut("not_opened") from None     # another program holds it
    own = reader(path, ebook_meta=ebook_meta)
    try:
        after = _size_and_time(path)
    except OSError:
        raise _LeftOut("changed") from None
    if before != after:
        raise _LeftOut("changed")
    return before, digest, own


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
        (building / PAGE_FILE).write_bytes(page_bytes(record))
        _move(building, work / sheet)
    finally:
        _remove(building)
    return record["proofs"]


def _move(source: Path, target: Path, *, over: bool = False) -> None:
    """Rename ``source`` to ``target``; with ``over``, onto a file that is already there.

    Windows can hold a new file for a moment (a virus scanner), and then refuses the rename.
    """
    for attempt in range(_ATTEMPTS):
        try:
            (os.replace if over else os.rename)(source, target)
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


def page_bytes(record: dict, guess: dict | None = None, answers: dict | None = None) -> bytes:
    """``sheet.html`` as it is written. A file name can hold half a surrogate pair, which UTF-8 cannot."""
    return cover_sheet_page.render_page(record, guess, answers).encode("utf-8", "replace")


def replace_files(folder: Path, contents: dict[str, bytes]) -> None:
    """Write each file beside its place and rename it over the old one. A failure leaves the old files."""
    mark = secrets.token_hex(4)
    written = {name: folder / f"{name}.writing-{mark}" for name in contents}
    before: dict[str, bytes | None] = {}
    try:
        for name, data in contents.items():
            written[name].write_bytes(data)
        for name in contents:
            target = folder / name
            old = target.read_bytes() if target.is_file() else None
            _move(written[name], target, over=True)
            before[name] = old
    except BaseException:
        for name, old in before.items():       # a later file failed: put the earlier ones back
            try:
                if old is None:
                    (folder / name).unlink(missing_ok=True)
                else:
                    (folder / name).write_bytes(old)
            except OSError:                    # go on with the others; the first failure is the one raised
                logger.warning("an earlier file of the sheet could not be put back")
        raise
    finally:
        for path in written.values():
            path.unlink(missing_ok=True)


# =========================================================================== guess
def find_sheet(work: Path, sheet: str | None) -> Path:
    """The folder of the named sheet, or of the newest one."""
    sheets = _sheets(work)
    if not sheets:
        raise Refused("no_sheet", EXIT_REFUSED)
    if sheet is None:
        return max(sheets)[2]
    for _, _, folder in sheets:            # only a folder that is there: the argument is never a path
        if folder.name == sheet:
            return folder
    raise Refused("unknown_sheet", EXIT_REFUSED)


def _words(arguments: Sequence[str], allowed: dict[str, str]) -> list[tuple[str, str]]:
    pairs = []
    for argument in arguments:
        row_id, separator, word = argument.partition("=")
        if not row_id or not separator or word not in allowed:
            raise Refused("bad_word", EXIT_REFUSED)
        pairs.append((row_id, word))
    return pairs


def record_guess(*, work_dir: Path, sheet: str | None, poor: Sequence[str], look: Sequence[str]) -> dict[str, Any]:
    """Replace the sheet's guess, write its page again and return the ``cover_sheet_guessed`` line."""
    folder = find_sheet(work_dir, sheet)
    record = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
    if (folder / ANSWERS_FILE).exists():
        raise Refused("answers_taken", EXIT_REFUSED)
    poor_pairs = _words(poor, cover_sheet_page.REASON_WORDS)
    look_pairs = _words(look, cover_sheet_page.MARK_WORDS)
    ids = [row_id for row_id, _ in poor_pairs + look_pairs]
    if len(set(ids)) != len(ids):
        raise Refused("duplicate_id", EXIT_REFUSED)
    if set(ids) - {row["id"] for row in record["rows"]}:
        raise Refused("unknown_id", EXIT_REFUSED)
    # The session saw only what is on a proof page, and of a row without a picture it saw a grey tile:
    # no cover to call poor. (Such a row is ticked by the tool, or marked as not read.)
    if set(ids) - {row_id for page in record["proofs"] for row_id in page["ids"]}:
        raise Refused("not_on_proofs", EXIT_REFUSED)
    if set(ids) & {row["id"] for row in record["rows"] if not row["cover"]}:
        raise Refused("no_picture", EXIT_REFUSED)

    guess = {"schema": GUESS_SCHEMA, "sheet": record["sheet"], "poor": dict(poor_pairs), "look": dict(look_pairs)}
    replace_files(folder, {GUESS_FILE: json.dumps(guess, indent=1).encode("utf-8"),
                           PAGE_FILE: page_bytes(record, guess)})
    by_reason = Counter(word for _, word in poor_pairs)
    by_mark = Counter(word for _, word in look_pairs)
    logger.info("guess recorded: poor=%d look=%d", len(poor_pairs), len(look_pairs))
    return {
        "event": "cover_sheet_guessed", "sheet": record["sheet"], "poor": len(poor_pairs), "look": len(look_pairs),
        "by_reason": {word: by_reason[word] for word in cover_sheet_page.REASON_WORDS},
        "by_mark": {word: by_mark[word] for word in cover_sheet_page.MARK_WORDS},
        "exit_code": EXIT_OK,
    }


# =========================================================================== the check of an answers file
def _is_tick(value: object) -> bool:
    return type(value) is bool


def _is_detail(value: object) -> bool:
    return isinstance(value, str) and not clean_detail(value)[1]


def _is_id(value: object) -> bool:
    return isinstance(value, str) and _HEX_ID.fullmatch(value) is not None


def _is_time(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 40 or not _ISO_TIME.fullmatch(value):
        return False
    try:
        datetime.datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


_ANSWER_VALUES = {
    "saved": _is_time, "save_id": _is_id, "page_id": _is_id,
    "based_on": lambda value: value is None or _is_id(value), "looked_at_all": _is_tick,
}
_ROW_VALUES = {"replace": _is_tick, "title": _is_detail, "author": _is_detail, "own": _is_tick}


def check_answers(data: object, record: dict) -> None:
    """Refuse an answers file that is not wholly right for this sheet. ``record`` is its ``rows.json``.

    Raises :class:`Refused` (exit 2) with a fixed code. No code repeats anything from the file.
    """
    def refuse(reason: str) -> None:
        raise Refused(reason, EXIT_REFUSED)

    if not isinstance(data, dict) or data.get("schema") != cover_sheet_page.ANSWERS_SCHEMA:
        refuse("bad_file")
    if data.get("sheet") != record["sheet"]:
        refuse("unknown_sheet")
    if data.get("rows_digest") != record["rows_digest"]:
        refuse("changed:rows")
    if set(data) - set(cover_sheet_page.ANSWER_KEYS):
        refuse("bad_value:unknown_key")       # the key's own name is not repeated
    for key, good in _ANSWER_VALUES.items():
        if key not in data or not good(data[key]):
            refuse(f"bad_value:{key}")
    if "rows" not in data:
        refuse("incomplete")
    rows = data["rows"]
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        refuse("bad_value:rows")
    if [row.get("id") for row in rows] != [row["id"] for row in record["rows"]]:
        refuse("incomplete")
    for row in rows:
        if set(row) - set(cover_sheet_page.ANSWER_ROW_KEYS):
            refuse("bad_value:unknown_key")
        for key, good in _ROW_VALUES.items():
            if key not in row or not good(row[key]):
                refuse(f"bad_value:{key}")


# =========================================================================== take
def newest_answers_file(downloads: Path) -> Path:
    """The newest answers file of any sheet in the folder, by modification time, then by name."""
    found = []
    try:
        for path in downloads.iterdir():
            if _ANSWERS_NAME.fullmatch(path.name) and path.is_file():
                found.append((path.stat().st_mtime_ns, path.name, path))
    except (FileNotFoundError, NotADirectoryError):
        pass
    if not found:
        raise Refused("no_file", EXIT_REFUSED)
    return max(found)[2]


def _read_answers(path: Path) -> dict:
    """An answers file as far as its schema name. :func:`check_answers` judges the rest."""
    try:
        if path.stat().st_size > MAX_ANSWERS_BYTES:
            raise Refused("bad_file", EXIT_REFUSED)
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        raise Refused("bad_file", EXIT_REFUSED) from None
    if not isinstance(data, dict) or data.get("schema") != cover_sheet_page.ANSWERS_SCHEMA:
        raise Refused("bad_file", EXIT_REFUSED)
    return data


_LINK_KEYS = ("save_id", "based_on", "page_id", "saved")     # what makes a save a step on the way back


def _link_of(save: Mapping) -> dict:
    return {key: save[key] for key in _LINK_KEYS}


def _recorded_saves(sheet_dir: Path) -> list[dict]:
    """The saves that ``take`` recorded for the sheet, oldest first: of each its id, what it started from,
    its page and its time, and nothing of a book.

    Answers by rule are in no folder, and the taken answers are written over by the next ones. This list
    keeps the way back through them (:func:`_goes_back_to_all`). A list that cannot be read is no list.
    """
    try:
        saves = [_link_of(save) for save in json.loads((sheet_dir / SAVES_FILE).read_bytes())["saves"]]
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return []
    if not all(_ANSWER_VALUES[key](save[key]) for save in saves for key in _LINK_KEYS):
        return []
    return saves


def _earlier_saves(sheet_dir: Path, record: dict, beside: Path) -> list[dict]:
    """The sheet's taken answers, and every right answers file of this sheet in the folder ``beside``."""
    saves = []
    for path in sorted(beside.iterdir()) if beside.is_dir() else ():
        match = _ANSWERS_NAME.fullmatch(path.name)
        if not match or match[1] != record["sheet"] or not path.is_file():
            continue
        try:
            data = _read_answers(path)
            check_answers(data, record)
        except Refused:
            continue                       # not a save
        saves.append(data)
    taken = sheet_dir / ANSWERS_FILE
    if taken.is_file():
        try:
            data = _read_answers(taken)
            check_answers(data, record)
        except Refused:                    # what it holds is not known, so nothing can go back to it
            raise Refused("not_based_on_last", EXIT_REFUSED) from None
        saves.append(data)
    return saves


def _saved_at(answers: dict) -> datetime.datetime:
    saved = datetime.datetime.fromisoformat(answers["saved"])
    return saved if saved.tzinfo else saved.replace(tzinfo=datetime.timezone.utc)


def _goes_back_to_all(new: dict, saves: Sequence[dict], links: Sequence[dict] = ()) -> bool:
    """True when every save is ``new`` or one it goes back to, directly or through the others.

    A save goes back to the one it started from, and to an earlier one (or one of the same time) of the
    same open page. ``links`` are saves that ``take`` recorded and that may be in no folder any more
    (:func:`_recorded_saves`): the way back leads through them, and none of them has to be reached. So a
    save that was overruled, and is in no such list, stands in the way as before.
    """
    not_reached = {save["save_id"]: save for save in saves}
    not_reached.pop(new["save_id"], None)
    ways = {link["save_id"]: link for link in links}
    reached = [new]
    while reached and not_reached:
        later = reached.pop()
        for save_id, save in list(not_reached.items()):
            if later["based_on"] == save_id or (later["page_id"] == save["page_id"]
                                                and _saved_at(save) <= _saved_at(later)):
                reached.append(not_reached.pop(save_id))
        if later["based_on"] in ways:      # each link once, so links that name each other end the walk
            reached.append(ways.pop(later["based_on"]))
    return not not_reached


def _taken_counts(record: dict, guess: dict, answers: dict) -> dict[str, Any]:
    """The counts of the ``cover_sheet_taken`` line. What started ticked comes from the sheet alone."""
    poor, look = guess.get("poor", {}), guess.get("look", {})
    pairs = list(zip(record["rows"], answers["rows"]))
    ticked = [(row, answer) for row, answer in pairs if answer["replace"]]
    ticked_ids = {row["id"] for row, _ in ticked}
    by_reason = Counter(poor[row_id] for row_id in ticked_ids if row_id in poor)
    years = [row["year"] for row, _ in ticked if row["year"] is not None]
    return {
        "rows": len(pairs),
        "looked_at_all": answers["looked_at_all"],
        "ticked": len(ticked),
        "ticked_no_cover": sum(row["state"] == "no_cover" for row, _ in ticked),
        "ticked_unreadable": sum(row["state"].startswith("unreadable:") for row, _ in ticked),
        "ticked_by_reason": {word: by_reason[word] for word in cover_sheet_page.REASON_WORDS},
        "ticked_by_joe_alone": sum(not cover_sheet_page.starts_ticked(row, guess) for row, _ in ticked),
        "guess_kept": len(ticked_ids & set(poor)),
        "guess_removed": len(set(poor) - ticked_ids),
        "marked_ticked": len(ticked_ids & set(look)),
        "marked_left": len(set(look) - ticked_ids),
        "own": sum(answer["own"] for _, answer in pairs),
        "ticked_own": sum(answer["own"] for _, answer in ticked),
        "usable_details": sum(not is_missing_title(answer["title"].strip())
                              and not is_missing_author(answer["author"].strip()) for _, answer in ticked),
        "details_corrected": sum(any(answer[key].strip() != (row[key] or "").strip() for key in ("title", "author"))
                                 for row, answer in ticked),
        "ticked_with_year": len(years),
        "ticked_before_1970": sum(year < 1970 for year in years),
    }


def take_answers(*, work_dir: Path, file: Path | None, downloads: Path, replace: bool = False) -> dict[str, Any]:
    """Check an answers file, record it and return the ``cover_sheet_taken`` line. Raises :class:`Refused`."""
    source = "file"
    if file is None:
        source, file = "downloads", newest_answers_file(downloads)
    elif not file.is_file():
        raise Refused("no_file", EXIT_REFUSED)
    answers = _read_answers(file)
    sheet = answers.get("sheet")
    # The shape first: the value from the file is never used to build a path.
    if not isinstance(sheet, str) or not _SHEET_ID.fullmatch(sheet):
        raise Refused("unknown_sheet", EXIT_REFUSED)
    try:
        folder = find_sheet(work_dir, sheet)
    except Refused:                        # of take, a work folder without sheets is an unknown sheet too
        raise Refused("unknown_sheet", EXIT_REFUSED) from None
    record = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
    check_answers(answers, record)
    if not replace and not _goes_back_to_all(answers, _earlier_saves(folder, record, file.parent),
                                             _recorded_saves(folder)):
        raise Refused("not_based_on_last", EXIT_REFUSED)
    return _record_answers(folder, record, _guess_of(folder), answers, source)


def _guess_of(folder: Path) -> dict:
    guess_file = folder / GUESS_FILE
    return json.loads(guess_file.read_text(encoding="utf-8")) if guess_file.is_file() else {}


def _taken(folder: Path, record: dict) -> dict | None:
    """The sheet's taken answers, or None: there are none, or they cannot be read. Nothing goes on from
    answers that cannot be read, and :func:`_earlier_saves` refuses them unless they are to be replaced."""
    taken = folder / ANSWERS_FILE
    if not taken.is_file():
        return None
    try:
        answers = _read_answers(taken)
        check_answers(answers, record)
    except Refused:
        return None
    return answers


def take_by_rule(*, work_dir: Path, sheet: str | None, downloads: Path, tick: Sequence[str] = (),
                 untick: Sequence[str] = (), replace: bool = False,
                 now: Callable[[], datetime.datetime] | None = None) -> dict[str, Any]:
    """Record a sheet's answers without its page and return the ``cover_sheet_taken`` line.

    The answers are what the page would save untouched (the guess, or the answers taken before), with the
    rows of ``tick`` and ``untick`` set as Joe said. A save of his own that these answers do not go back to
    is not overruled without ``replace``. Raises :class:`Refused`.
    """
    folder = find_sheet(work_dir, sheet)
    record = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
    named = [*tick, *untick]
    if len(set(named)) != len(named):
        raise Refused("duplicate_id", EXIT_REFUSED)
    if set(named) - {row["id"] for row in record["rows"]}:
        raise Refused("unknown_id", EXIT_REFUSED)
    taken = _taken(folder, record)
    if taken is None and not (folder / GUESS_FILE).is_file():
        raise Refused("no_guess", EXIT_REFUSED)       # no reading of the covers to go by
    guess = _guess_of(folder)

    saved = (now or (lambda: datetime.datetime.now(datetime.timezone.utc)))().astimezone(datetime.timezone.utc)
    answers = cover_sheet_page.untouched_answers(
        record, guess, taken, saved=saved.isoformat(timespec="milliseconds").replace("+00:00", "Z"),   # as the page
        save_id=secrets.token_hex(16), page_id=secrets.token_hex(16))
    for row in answers["rows"]:
        if row["id"] in named:
            row["replace"] = row["id"] in tick
    check_answers(answers, record)
    if not replace and not _goes_back_to_all(answers, _earlier_saves(folder, record, downloads),
                                             _recorded_saves(folder)):
        raise Refused("not_based_on_last", EXIT_REFUSED)
    return _record_answers(folder, record, guess, answers, "rule")


def _record_answers(folder: Path, record: dict, guess: dict, answers: dict, source: str) -> dict[str, Any]:
    """Write checked answers, the page from them and the pages of the ticked rows; return the line."""
    counts = _taken_counts(record, guess, answers)
    # The answers that are written over go on the list too: a sheet from before the list has them only here.
    links = _recorded_saves(folder)
    for save in (_taken(folder, record), answers):
        if save is not None and all(link["save_id"] != save["save_id"] for link in links):
            links.append(_link_of(save))
    # A hosted session opens these pages: no book that Joe calls his own here, and render_proofs leaves off
    # those the build marked own.
    shown = [row for row, answer in zip(record["rows"], answers["rows"])
             if answer["replace"] and not answer["own"]]
    mark = secrets.token_hex(4)
    ticked = folder / TICKED_DIR
    building, aside = folder / f"{TICKED_DIR}.building-{mark}", folder / f"{TICKED_DIR}.old-{mark}"
    try:
        pages = cover_sheet_page.render_proofs(shown, folder, stem=f"{building.name}/{TICKED_DIR}")
        # The earlier pages leave their place before the answers are written. They may show a book that
        # Joe has since called his own, so no failure further on may leave them standing beside the new
        # answers.
        if ticked.exists():
            _move(ticked, aside)
        try:
            replace_files(folder, {
                ANSWERS_FILE: json.dumps(answers, indent=1, ensure_ascii=False).encode("utf-8"),
                PAGE_FILE: page_bytes(record, guess, answers),
                SAVES_FILE: json.dumps({"schema": SAVES_SCHEMA, "saves": links}, indent=1).encode("utf-8"),
            })
        except BaseException:
            if aside.exists():
                _move(aside, ticked)       # nothing was written, so the sheet is as it was
            raise
        if building.exists():
            try:
                _move(building, ticked)
            except OSError:
                # The answers are recorded and the earlier pages are gone, so this is not "error": taking
                # the same file again writes the pages.
                raise Refused("ticked_pages_failed") from None
    finally:
        _remove(building)
        _remove(aside)
    logger.info("answers taken: rows=%d ticked=%d proof_pages=%d", counts["rows"], counts["ticked"], len(pages))
    # A save from the page that does not say "I looked at every cover" still needs that look. Answers by
    # rule were asked for without it.
    done = counts["looked_at_all"] or source == "rule"
    return {"event": "cover_sheet_taken", "sheet": record["sheet"], "source": source, **counts,
            "ticked_proof_pages": len(pages), "exit_code": EXIT_OK if done else EXIT_LOOK}


# =========================================================================== build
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
        "exit_code": EXIT_LOOK if states["unreadable"] or left_out else EXIT_OK,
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
    newest = _newest_sheet(work_dir) if new else None

    rows: list[dict] = []
    pictures: dict[str, bytes] = {}
    left_out: list[dict] = []
    for path in _book_files(kindle_dir, newest):
        try:
            stamp, digest, details = _read_book(path, ebook_meta, reader)
        except _LeftOut as exc:
            left_out.append({"file": path.name, "reason": str(exc)})
            logger.info("a file was left out: %s", exc)
            continue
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
                     description="EB-496: a contact sheet of the converted books' covers. The books are only read.",
                     epilog="Stdout is one JSON line of counts, ids and fixed codes. Exit codes: 0 done; 1 done, "
                            "and something needs a look; 2 refused, nothing written; 3 usage, config or "
                            "infrastructure error.")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", allow_abbrev=False, help="read the Kindle folder and write a sheet")
    build.add_argument("--new", action="store_true",
                       help="only files written since the newest sheet, and those it left out")
    build.add_argument("--own", action="append", default=[], metavar="PATTERN",
                       help="the file name of a book of your own, or a pattern for it (* and ?, any case), "
                            "e.g. \"Course*\": on no proof page. May repeat. SB_* always counts. It is not "
                            "remembered: give it to every build")
    build.add_argument("--kindle-dir", help="the folder of Kindle files (default: paths.kindle)")
    build.add_argument("--work-dir", help=f"where the sheets go (default: {ENV_DIR}, else "
                                          "%%LOCALAPPDATA%%\\EbookAutomation\\cover-sheet)")
    build.add_argument("--config", type=Path, help="settings.json to read the paths from")

    guess = commands.add_parser(
        "guess", allow_abbrev=False, help="record the first guess and write the page again",
        description="Record the first guess and write the page again. Each call replaces the whole guess, so "
                    "give every pair of every proof page in one call, e.g. --poor c004=slip c019=blank "
                    "--look c007=unsure. A grey tile is a row without a picture and takes no word.")
    guess.add_argument("--sheet", help="the sheet id (default: the newest sheet)")
    guess.add_argument("--work-dir", help="where the sheets are (as for build)")
    guess.add_argument("--poor", action="extend", nargs="+", default=[], metavar="ID=REASON",
                       help=f"a cover to tick; reasons: {', '.join(cover_sheet_page.REASON_WORDS)}")
    guess.add_argument("--look", action="extend", nargs="+", default=[], metavar="ID=MARK",
                       help=f"a cover to mark without a tick; marks: {', '.join(cover_sheet_page.MARK_WORDS)}")

    take = commands.add_parser(
        "take", allow_abbrev=False, help="check and record a saved answers file, or the answers by rule",
        description="Check and record an answers file saved from the page. With --by-rule no file is read: "
                    "the sheet's guess (or the answers taken before) is recorded as the answer, with the rows "
                    "of --tick and --untick set as Joe said, e.g. take --by-rule --tick c018 c031.")
    take.add_argument("--file", help="the answers file (default: the newest one in the Downloads folder)")
    take.add_argument("--by-rule", action="store_true",
                      help="record the sheet without its page: what the page would save untouched. It never "
                           "says that every cover was looked at")
    take.add_argument("--sheet", help="with --by-rule: the sheet id (default: the newest sheet)")
    take.add_argument("--tick", action="extend", nargs="+", default=[], metavar="ID",
                      help="with --by-rule: a row to replace, on Joe's word")
    take.add_argument("--untick", action="extend", nargs="+", default=[], metavar="ID",
                      help="with --by-rule: a row to keep, on Joe's word")
    take.add_argument("--replace", action="store_true",
                      help="with --file or --by-rule: take the answers even when they do not go back to the "
                           "earlier ones")
    take.add_argument("--downloads", help="where the browser saves (default: Downloads in your user folder)")
    take.add_argument("--work-dir", help="where the sheets are (as for build)")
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
        if args.command == "guess":
            work = work_folder(args.work_dir).resolve()
            _check_work_folder(work, None)
            return _emit(record_guess(work_dir=work, sheet=args.sheet, poor=args.poor, look=args.look))
        if args.command == "take":
            for_rule = args.sheet is not None or args.tick or args.untick
            if (args.by_rule and args.file is not None) or (for_rule and not args.by_rule) \
                    or (args.replace and args.file is None and not args.by_rule):
                raise Refused("usage")
            work = work_folder(args.work_dir).resolve()
            _check_work_folder(work, None)
            downloads = Path(args.downloads) if args.downloads else Path.home() / "Downloads"
            if args.by_rule:
                return _emit(take_by_rule(work_dir=work, sheet=args.sheet, downloads=downloads, tick=args.tick,
                                          untick=args.untick, replace=args.replace))
            return _emit(take_answers(work_dir=work, file=None if args.file is None else Path(args.file),
                                      downloads=downloads, replace=args.replace))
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
    except KeyboardInterrupt:              # stopped by hand: still one line, and no traceback
        logger.error("cover sheet stopped: interrupted")
        return _refuse("interrupted", EXIT_ERROR)
    except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a file name
        logger.error("cover sheet stopped: %s", type(exc).__name__)
        return _refuse("error", EXIT_ERROR)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
