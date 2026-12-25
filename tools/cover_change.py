"""Give a converted book a better cover, and take it back (EB-496, stage 2).

    cover_change.py offer (--row ID | --file NAME) [--sheet S] --picture FILE
    cover_change.py offer (--row ID | --file NAME) [--sheet S] --cut-proof
    cover_change.py offer (--row ID | --file NAME) [--sheet S] --cut LEFT,TOP,RIGHT,BOTTOM
    cover_change.py find  [--row ID ... | --file NAME ...] [--sheet S] [--title T] [--author A] [--year Y]
    cover_change.py apply [--row ID ... | --file NAME ...] [--sheet S] [--rehearse]
    cover_change.py undo  (--row ID ... | --file NAME ... | --all) [--sheet S] [--not-a-cover]
    cover_change.py result [--sheet S] [--log-dir DIR]
    cover_change.py chosen --kindle-dir=DIR --name=FILE --to=FILE [--source-sha256=HEX] [--source-brings-cover]

``offer`` makes a picture the candidate cover of one book of a contact sheet (``tools/cover_sheet.py``):
a picture file of Joe's own, or a part cut out of the cover the book holds (the front of a jacket).
The picture goes through the one picture rule (``tools/cover_picture.py``). No book is changed by it.

* A book is named by its row on a sheet, or by its file name. Any row may be named, ticked or not.
* ``--cut-proof`` writes the book's own cover under a numbered grid; ``--cut`` takes four fractions read off
  that grid. Both write a page into ``cut\\``, which a session may open, so both refuse a book that any
  sheet marks as Joe's own (``not_on_proofs``).
* For a book this tool changed before, the cover that is cut is the first one: the kept file's.

``find`` looks up the published cover of every ticked book of a sheet that has no candidate
(``tools/cover_lookup.py``), and makes each one it finds the book's candidate. **It sends title words and an
author's family name to the book sites**, and changes no book.

* It goes by the title and the author in the sheet's answers, the year the file gives, and the language the
  file gives. ``--title``, ``--author`` and ``--year`` take their place for one named book.
* A sheet that cannot be read stops it (``sheet_unreadable``): it may be the one that calls a book Joe's own.
* Never asked about, named or not: a book of Joe's own (``own``, by any sheet's mark on its KFX or its AZW3),
  one without a usable
  title or author (``details_missing``) or without a year (``no_year``), a row that is not ticked
  (``not_ticked``), a file that is not the one the sheet was built from (``changed:file``) and one Calibre
  cannot read (``not_opened``).
* Left alone unless it is named: a book with a candidate (``has_candidate``, or ``found`` by an earlier run),
  one whose cover was taken back (``withdrawn``, or ``published_not_a_cover``), and one the sites gave a whole
  answer about for the same details. That answer counts in the line as if it were given now, so a line always
  says how all the books of the run stand.
* Three books in a row that could not be asked about end the asking (``blocked``); the rest are
  ``not_asked``, and the next run asks them. Every answer is written down as it comes.

``apply`` puts every candidate into its book and into the EPUB that is mailed, when one lies beside it
(``tools/cover_file.py``): all candidates that were not withdrawn, or those of the books named.
``--rehearse`` makes and checks the copies and swaps nothing: the same codes, on the real folder.
``undo`` withdraws a book's cover and puts its first files back, byte for byte.

* A book and its mail copy have one outcome. When the EPUB stops the book the code is ``mail_copy:<code>``.
* A cover the lookup found is applied only while its book is ticked, by the newest sheet with answers that has
  the book, no sheet calls it Joe's own, and the details it was found by are as they were on the sheet it was
  found for, with none corrected on a later one (``not_ticked``, ``own``, ``changed:details``). A detail that the
  command gave is not compared. A sheet that cannot be read stops the command, as it stops ``find``.
* The change notes the kind of cover and, when the pattern database names exactly one source for the
  file's path, that source's SHA-256. The database is only read.

``result`` writes ``result\\<sheet>\\result.html`` for Joe (``tools/cover_result_page.py``): for every ticked book
of a sheet and every book changed by name, the cover before and now, where it came from or why nothing
changed, whether the book can be mailed, and whether the daily logs say it was mailed before. A session
opens no file of that folder.

``chosen`` is asked by a conversion (``Convert-ToKindle``) that is about to write a file into the Kindle
folder: does the book have a chosen cover? On "use" the picture is written to ``--to``, a new file the
conversion names, and takes the place of page 1. The answer goes by the journal
(``cover_file.cover_for_conversion``): the cover that stands under the file's name, compared without its
ending, or, where none stands there, what was done last for that name and for the source being converted.
No book is touched.

* ``use: false`` comes with a ``reason``: ``no_record``, ``other_source`` (the book's source was seen, and
  this is another file), ``source_has_cover`` (the source's own cover stays), ``ambiguous``, and, with exit 1,
  ``picture_changed`` (the stored picture is not the one chosen).
* A conversion that got a cover shows which source makes the book. That is noted in the journal
  (``source``: ``noted``, ``known``, ``unknown`` without a digest, ``not_noted`` while another command
  holds the work folder or has just changed the book; the cover is handed out all the same).

Every command but ``chosen`` first closes what a broken run left open (``settled`` in its line),
``result`` and ``offer`` included: that can give a book its name back, or finish a change or an undo that
was begun. A change that meets a file another program holds stays open (``file_in_use``) and is tried
again by the next command.

Stdout is one JSON line of counts, row ids and fixed codes. No line and no log entry holds a title, an
author, a file name or a path. The work folder holds file names and pictures: it is never inside a
repository or inside the Kindle folder, and a session opens ``cut\\`` and ``rehearsal\\`` of it and nothing
else. Exit codes: 0 done; 1 done, and some books were left with a code; 2 refused, nothing written;
3 usage, config or infrastructure error.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import cover_calibre  # noqa: E402
import cover_file  # noqa: E402
import cover_lookup  # noqa: E402
import cover_picture  # noqa: E402
import cover_result_page  # noqa: E402
import cover_sheet  # noqa: E402
import llm_calllog  # noqa: E402
from book_filer.cli_common import ExitCodeParser  # noqa: E402
from book_own_cover import clean_detail, find_ebook_meta, is_missing_author, is_missing_title, read_own  # noqa: E402
from cover_lookup_ask import Asker, Edition  # noqa: E402

logger = logging.getLogger(__name__)

EXIT_OK, EXIT_LOOK, EXIT_REFUSED, EXIT_ERROR = 0, 1, 2, 3
ENV_DIR = "EBOOK_COVER_CHANGE_DIR"      # the same folder as the lookup's (tools/cover_lookup.py)
CANDIDATES_FILE = "candidates.json"
CANDIDATES_SCHEMA = "cover-change-candidates/1"
LOOKUPS_FILE = "lookups.json"           # what the lookup said of each book
LOOKUPS_SCHEMA = "cover-change-lookups/1"
CUT_DIR = "cut"
RESULT_DIR, RESULT_FILE = "result", "result.html"
OWN_CHOICE, CUT, PUBLISHED = "own_choice", "cut", "published"       # how a candidate came to be
BY_SHEET, BY_GIVEN = "sheet", "given"   # a published cover was found by the sheet's details, or by one or more given
_DETAILS = ("title", "author", "year")  # what a book is looked up by, and what a command can give
NOT_A_COVER = "not_a_cover"             # why a published cover was withdrawn
MAIL_COPY = "mail_copy:"                # before a code: it was the EPUB that stopped the book
FOUND, HAS_CANDIDATE, WITHDRAWN, NOT_TICKED = "found", "has_candidate", cover_file.WITHDRAWN, "not_ticked"
PUBLISHED_NOT_A_COVER = "published_not_a_cover"
NOT_ASKED = "not_asked"                 # the run ended before its turn came
COULD_NOT_ASK = "could_not_ask"         # the start of the codes of a lookup that got no whole answer
_FINE = frozenset({cover_file.CHANGED, cover_file.PUT_BACK, cover_file.ALREADY_BACK, "already_applied", WITHDRAWN})
_HAS_ITS_COVER = frozenset({FOUND, HAS_CANDIDATE, WITHDRAWN})       # a row that ``find`` leaves nothing to do for
_LEFT_FOR_STAGE_3 = ("none_found", "no_cover", "year_differs", "no_year", PUBLISHED_NOT_A_COVER)
_ROW_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CODE = re.compile(r"[a-z_:]{1,64}")    # a code this tool gives: never a title, a name or a path
_PROOF_HEIGHT = 1_000
_GAP = 24
MAX_SITE_TEXT = 300                     # letters kept of a title or of the authors a book site gives
YEARS = range(1400, 2100)               # the years a lookup can match
BLOCKED_AFTER = 3                       # so many books in a row that could not be asked about end a run
BOOK_PAUSE_S = 3.0                      # between two books of a lookup, on top of the pace of its requests
NOTE_TRIES = 8                          # a source is noted under the lock: tried for about two seconds
NOTE_WAIT_S = 0.25
_MAILED = re.compile(r"SendToKindle: EMAIL SUCCESS -- '(.+)' sent to ")      # the module's line for a mail that went
_SOURCES_SQL = ("SELECT c.output_file_path, b.source_file_hash FROM conversions c JOIN books b ON b.id = c.book_id "
                "WHERE c.output_file_path IS NOT NULL AND b.source_file_hash IS NOT NULL")


class Refused(Exception):
    """The command stops. ``reason`` is a fixed code; ``fields`` go into its line."""

    def __init__(self, reason: str, code: int = EXIT_ERROR, **fields: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.fields = fields


@dataclass(frozen=True)
class Tools:
    """What a command is given from outside. A test puts stand-ins here."""

    reader: Callable | None = None                  # reads a book's own cover (``book_own_cover.read_own``)
    find_meta: Callable | None = None               # finds Calibre's ``ebook-meta``
    calibre: cover_file.Calibre | None = None       # reads, writes and unpacks a book (``cover_calibre.Calibre``)
    look_up: Callable = cover_lookup.look_up        # asks the book sites about one book
    asker: Asker | None = None                      # sends the lookup's requests
    sleep: Callable[[float], None] = time.sleep


@dataclass(frozen=True)
class Book:
    """One book of a sheet: the row that names it, where it lies, and whether any sheet calls it Joe's own."""

    sheet: str
    row: dict
    kindle: Path
    own: bool = False

    @property
    def path(self) -> Path:
        return self.kindle / self.row["file"]

    @property
    def key(self) -> str:
        return _key(self.kindle, self.row["file"])


@dataclass
class _Pick:
    """One book of a run of ``apply`` or ``undo``, and what became of it."""

    book: Book
    candidate: dict | None = None
    code: str = ""
    epub: str | None = None             # what became of the EPUB beside it
    source_known: bool = False
    failed: bool = False                # the run itself failed at this book: an error, a journal that cannot be read
    answer: dict = field(default_factory=dict)      # what Joe answered for its row (``find``)


# =========================================================================== folders and files
def work_folder(cli: str | None) -> Path:
    override = cli or (os.environ.get(ENV_DIR) or "").strip()
    return Path(override) if override else llm_calllog.default_path().parent / "cover-change"


def _check_work_folder(work: Path, kindle_folders: Sequence[Path | str]) -> None:
    """Refuse a place where a book's name or picture could be committed, or would lie among the books."""
    if any((folder / ".git").exists() for folder in (work, *work.parents)):
        raise Refused("work_dir_refused")
    for kindle in kindle_folders:
        kindle = Path(os.path.abspath(kindle))
        if work == kindle or work.is_relative_to(kindle):
            raise Refused("work_dir_refused")


def _write_file(path: Path, data: bytes) -> None:
    """Write a whole file or none of it: beside its place first, written through, then renamed there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{secrets.token_hex(4)}.part")
    try:
        with open(part, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
    finally:
        with contextlib.suppress(OSError):
            part.unlink()


@contextlib.contextmanager
def _locked(store: cover_file.Store) -> Iterator[Counter]:
    """One command at a time on the work folder. What a broken run left is closed first, and counted."""
    try:
        with cover_file.locked(store):
            yield Counter(code for code, _ in cover_file.settle(store))
    except cover_file.Refused as exc:
        soft = exc.code in (cover_file.BUSY, cover_file.KEPT_CHANGED)
        raise Refused(exc.code, EXIT_REFUSED if soft else EXIT_ERROR) from None


def _same_name(one: str, other: str) -> bool:
    return os.path.normcase(one) == os.path.normcase(other)


def _folder_key(folder: Path | str) -> str:
    return os.path.normcase(os.path.abspath(folder))


def _key(folder: Path | str, name: str) -> str:
    return _folder_key(folder) + "|" + os.path.normcase(name)


def _folders(args: Any) -> tuple[Path, Path, cover_file.Store]:
    """The work folder, the sheets' folder and the store. The work folder is checked before anything is made in it:
    against every Kindle folder a book of this command can lie in (the one named, and each sheet's)."""
    work = Path(os.path.abspath(work_folder(args.work_dir)))
    sheets_dir = Path(args.sheet_dir) if args.sheet_dir else cover_sheet.work_folder(None)
    kindle_folders = [record["kindle_dir"] for _, _, record in _sheet_records(sheets_dir)]
    _check_work_folder(work, kindle_folders + ([args.kindle_dir] if args.kindle_dir else []))
    return work, sheets_dir, cover_file.Store(work)


# =========================================================================== the sheets
def _sheet_records(sheets_dir: Path) -> list[tuple[str, Path, dict]]:
    """(sheet id, folder, record) of every sheet that can be read, oldest first."""
    found = []
    for _, _, folder in sorted(cover_sheet._sheets(sheets_dir)):
        try:
            record = json.loads((folder / "rows.json").read_text(encoding="utf-8"))
            rows = [row for row in record["rows"]
                    if isinstance(row, dict) and isinstance(row.get("file"), str) and isinstance(row.get("sha256"), str)
                    and isinstance(row.get("id"), str) and _ROW_ID.fullmatch(row["id"]) and _bare_name(row["file"])]
            found.append((folder.name, folder, {**record, "rows": rows, "kindle_dir": str(record["kindle_dir"])}))
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            logger.warning("a sheet without readable rows was passed over")
    return found


def _check_sheets(sheets_dir: Path) -> None:
    """Refuse when any sheet, or the answers on it, cannot be gone by.

    It may be the one that calls a book Joe's own or that unticks it, and neither is carried over to a later
    sheet. A sheet without an answers file is one that nobody has answered yet.
    """
    def whole(folder: Path, name: str) -> bool:
        rows = json.loads((folder / name).read_text(encoding="utf-8"))["rows"]
        return isinstance(rows, list) and all(isinstance(row["id"], str) and isinstance(row["own"], bool) for row in rows)

    for _, _, folder in cover_sheet._sheets(sheets_dir):
        try:
            sound = whole(folder, "rows.json") and (not (folder / "answers.json").exists() or whole(folder, "answers.json"))
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            sound = False
        if not sound:
            raise Refused("sheet_unreadable")


def _bare_name(name: str) -> bool:
    """Whether a file name is a name and nothing else: it then lies in the folder it is joined to."""
    return name == os.path.basename(name) and name not in ("", ".", "..")


def _answers(folder: Path) -> dict[str, dict]:
    """The answers Joe gave on a sheet, by row id; none when the sheet has none that can be read."""
    try:
        rows = json.loads((folder / "answers.json").read_text(encoding="utf-8"))["rows"]
        return {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _own_files(folder: Path, record: dict) -> set[str]:
    """The file names a sheet calls Joe's own: by its build, or by the answers he gave on it."""
    names = {row["file"] for row in record["rows"] if row.get("own") is True}
    marked = {row_id for row_id, answer in _answers(folder).items() if answer.get("own") is True}
    return names | {row["file"] for row in record["rows"] if row["id"] in marked}


def _own_books(records: Sequence[tuple[str, Path, dict]]) -> set[str]:
    """The books that any sheet calls Joe's own, by their names without the ending: a KFX and its AZW3 are one book."""
    return {_stem(name) for _, folder, record in records for name in _own_files(folder, record)}


def find_book(sheets_dir: Path, *, sheet: str | None, row: str | None, file: str | None,
              kindle_dir: str | None = None) -> Book:
    """The book a command names by ``row`` or by ``file``, on the named sheet or on the newest that has it."""
    records = _sheet_records(sheets_dir)
    if not records:
        raise Refused("no_sheet", EXIT_REFUSED)
    pool = records if sheet is None else [entry for entry in records if entry[0] == sheet]
    if not pool:
        raise Refused("unknown_sheet", EXIT_REFUSED)
    if row is not None:
        hits = [(entry, found) for entry in pool for found in entry[2]["rows"] if found["id"] == row]
        if not hits:
            raise Refused("unknown_id", EXIT_REFUSED)
        if len({os.path.normcase(found["file"]) for _, found in hits}) > 1:
            raise Refused("usage")                      # one row id, two books: the sheet must be named
    else:
        hits = [(entry, found) for entry in pool for found in entry[2]["rows"] if _same_name(found["file"], file)]
        if not hits:
            raise Refused("not_on_a_sheet", EXIT_REFUSED)
    (sheet_id, _, record), found = hits[-1]
    own = _stem(found["file"]) in _own_books(records)
    return Book(sheet_id, found, Path(os.path.abspath(kindle_dir or record["kindle_dir"])), own)


def details_digest(title: str, author: str, year: int | None, given: Sequence[str] = ()) -> str:
    """The digest of a sheet's details, to tell later whether one that a lookup went by was corrected since.

    ``given``: the details the command gave in place of the sheet's; the sheet's say nothing of that lookup.
    """
    held = zip(_DETAILS, (title.strip(), author.strip(), year))
    text = json.dumps([None if key in given else value for key, value in held], ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ticked_files(records: Sequence[tuple[str, Path, dict]]) -> set[str]:
    """The files Joe wants another cover for, in small letters: the newest sheet with answers that has a file decides."""
    ticked: dict[str, bool] = {}
    for _, folder, record in records:
        answers = _answers(folder)
        for row in record["rows"] if answers else ():
            ticked[os.path.normcase(row["file"])] = answers.get(row["id"], {}).get("replace") is True
    return {name for name, wanted in ticked.items() if wanted}


def _details(row: dict, answer: dict, given: dict[str, Any] | None = None) -> tuple[str, str, int | None]:
    """What a book is looked up by: Joe's answers and the year its file gives, or what the command gives in their place."""
    title, author, year = ((given or {}).get(key, held) for key, held in (
        ("title", answer.get("title")), ("author", answer.get("author")), ("year", row.get("year"))))
    return (title.strip() if isinstance(title, str) else "", author.strip() if isinstance(author, str) else "",
            year if type(year) is int else None)


def _went_by(entry: dict, details: tuple[str, str, int | None]) -> bool:
    """Whether a sheet's details are those a book was looked up by, as far as the command gave none in their place."""
    return entry.get("details") == details_digest(*details, entry.get("given", ()))


def _details_stand(records: Sequence[tuple[str, Path, dict]], candidate: dict) -> bool:
    """Whether the details a cover was found by are still those Joe gives.

    They stand on the sheet it was found for. A later sheet starts from what the file itself gives, so it says
    something only where Joe corrected it.
    """
    now = None
    for sheet, folder, record in records:
        answers = _answers(folder)
        for row in record["rows"]:
            if not _same_name(row["file"], candidate["name"]):
                continue
            details = _details(row, answers.get(row["id"], {}))
            corrected = row["id"] in answers and details != _details(row, row)
            if sheet == candidate["sheet"] or corrected:
                now = details
    return now is not None and _went_by(candidate, now)


# =========================================================================== candidates and pictures
def _is_candidate(entry: object) -> bool:
    """Whether an entry of the candidates file can be gone by: its values make paths and labels."""
    if not isinstance(entry, dict):
        return False
    if not all(isinstance(entry.get(key), str) for key in ("folder", "name", "sheet", "row", "file_sha256", "picture", "kind")):
        return False
    return bool(_SHA256.fullmatch(entry["picture"]) and _SHA256.fullmatch(entry["file_sha256"])
                and _ROW_ID.fullmatch(entry["row"]) and cover_sheet._SHEET_ID.fullmatch(entry["sheet"])
                and entry["kind"] in (OWN_CHOICE, CUT, PUBLISHED) and _bare_name(entry["name"])
                and type(entry.get("journal_line")) is int and entry["journal_line"] >= 0
                and _is_given(entry.get("given", []))
                and ("tried" not in entry or (isinstance(entry["tried"], str) and bool(_CODE.fullmatch(entry["tried"])))))


def _is_given(value: object) -> bool:
    return isinstance(value, list) and all(key in _DETAILS for key in value)


def _is_lookup(entry: object) -> bool:
    """Whether an entry of the lookups file can be gone by."""
    def whole(value: object) -> bool:
        return type(value) is int and value >= 0

    if not isinstance(entry, dict):
        return False
    small = entry.get("small")
    return (isinstance(entry.get("code"), str) and bool(_CODE.fullmatch(entry["code"]))
            and isinstance(entry.get("details"), str) and bool(_SHA256.fullmatch(entry["details"]))
            and _is_given(entry.get("given"))
            and isinstance(entry.get("asked"), bool) and isinstance(entry.get("list_full"), bool)
            and (entry.get("year_distance") is None or whole(entry["year_distance"]))
            and (small is None or (isinstance(small, list) and len(small) == 2 and all(map(whole, small)))))


def _read_entries(path: Path, schema: str, kind: str, is_sound: Callable[[object], bool]) -> dict[str, dict]:
    """A file of this tool's with one entry a book, by folder and file name; empty when there is none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data[kind]
        if data["schema"] != schema or not isinstance(entries, dict):
            raise ValueError("another file")
        if not all(is_sound(entry) for entry in entries.values()):
            raise ValueError("an entry that cannot be gone by")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise Refused(kind + "_unreadable") from None
    return entries


def _write_entries(path: Path, schema: str, kind: str, entries: dict[str, dict]) -> None:
    # ASCII only: a file name can hold half a surrogate pair, which UTF-8 cannot.
    _write_file(path, json.dumps({"schema": schema, kind: entries}, indent=1).encode("ascii"))


def read_candidates(work: Path) -> dict[str, dict]:
    """The candidate cover of each book, by folder and file name."""
    return _read_entries(work / CANDIDATES_FILE, CANDIDATES_SCHEMA, "candidates", _is_candidate)


def read_lookups(work: Path) -> dict[str, dict]:
    """What the lookup said of each book, by folder and file name."""
    return _read_entries(work / LOOKUPS_FILE, LOOKUPS_SCHEMA, "lookups", _is_lookup)


def _keep_picture(store: cover_file.Store, checked: cover_picture.Checked) -> None:
    path = store.pictures / (checked.sha256 + ".jpg")
    if cover_file.file_sha256(path) != checked.sha256:
        _write_file(path, checked.jpeg)


def record_candidate(store: cover_file.Store, book: Book, checked: cover_picture.Checked, kind: str, **more: Any) -> None:
    """A new candidate for a book replaces the earlier one.

    It remembers the file it was made for, and how long the journal was: a withdrawal written later
    withdraws it, and one written before does not.
    """
    candidates = read_candidates(store.root)
    candidates[book.key] = {
        "folder": str(book.kindle), "name": book.row["file"], "sheet": book.sheet, "row": book.row["id"],
        "file_sha256": book.row["sha256"], "picture": checked.sha256, "size": list(checked.size), "kind": kind,
        "journal_line": cover_file.journal_lines(store),
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), **more,
    }
    _write_candidates(store, candidates)


def _write_candidates(store: cover_file.Store, candidates: dict[str, dict]) -> None:
    _write_entries(store.root / CANDIDATES_FILE, CANDIDATES_SCHEMA, "candidates", candidates)


# =========================================================================== offer
def offer_picture(store: cover_file.Store, book: Book, picture: Path) -> dict[str, Any]:
    """A picture file of Joe's own becomes the book's candidate."""
    try:
        if picture.stat().st_size > cover_picture.MAX_BYTES:
            raise Refused("picture:" + cover_picture.TOO_LARGE, EXIT_REFUSED)
        data = picture.read_bytes()
    except OSError:
        raise Refused("no_file", EXIT_REFUSED) from None
    checked = cover_picture.check(data)
    if not checked.ok:
        raise Refused("picture:" + checked.code, EXIT_REFUSED)
    _keep_picture(store, checked)
    record_candidate(store, book, checked, OWN_CHOICE)
    logger.info("offered: row=%s kind=%s", book.row["id"], OWN_CHOICE)
    return {"event": "cover_change_offered", "sheet": book.sheet, "row": book.row["id"], "kind": OWN_CHOICE,
            "size": list(checked.size), "exit_code": EXIT_OK}


def _own_cover(store: cover_file.Store, book: Book, reader: Callable, ebook_meta: Path) -> bytes:
    """The cover the book itself holds, at its own size; for a book changed before, the first one."""
    if book.own:
        raise Refused("not_on_proofs", EXIT_REFUSED)    # its pages are opened by a session
    if not book.kindle.is_dir():
        raise Refused("no_kindle_folder")
    kept = cover_file.kept_original(store, book.path)
    if kept is None and cover_file.file_sha256(book.path) != book.row["sha256"]:
        raise Refused("changed:file", EXIT_REFUSED)
    own = reader(kept or book.path, ebook_meta=ebook_meta, keep_cover=True)
    if not own.cover_data:
        raise Refused("no_cover_to_cut", EXIT_REFUSED)
    return own.cover_data


def _page_name(book: Book, kind: str) -> str:
    return f"{book.sheet}-{book.row['id']}-{kind}.jpg"


def offer_cut_proof(store: cover_file.Store, book: Book, reader: Callable, ebook_meta: Path) -> dict[str, Any]:
    """Write the book's own cover under a numbered grid, for choosing a cut, and give its size."""
    data = _own_cover(store, book, reader, ebook_meta)
    grid, size = cover_picture.ruled(data), cover_picture.check(data).source_size
    if grid is None or size is None:
        raise Refused("no_cover_to_cut", EXIT_REFUSED)
    pages = store.root / CUT_DIR
    _write_file(pages / _page_name(book, "grid"), grid)
    with contextlib.suppress(OSError):                  # a cut made on an earlier grid is no longer what was chosen
        (pages / _page_name(book, "cut")).unlink()
    return {"event": "cover_change_cut_proof", "sheet": book.sheet, "row": book.row["id"], "size": list(size),
            "page": f"{CUT_DIR}/{_page_name(book, 'grid')}", "exit_code": EXIT_OK}


def offer_cut(store: cover_file.Store, book: Book, box: tuple[float, float, float, float], reader: Callable,
              ebook_meta: Path) -> dict[str, Any]:
    """A part of the book's own cover becomes its candidate; a page shows the whole and the part."""
    data = _own_cover(store, book, reader, ebook_meta)
    checked = cover_picture.cut(data, *box)
    if checked.code == cover_picture.BAD_CUT:
        raise Refused("usage")
    if not checked.ok:
        raise Refused("picture:" + checked.code, EXIT_REFUSED)      # a part under the floor is never enlarged
    page = _side_by_side(cover_picture.plain(data), checked.jpeg)
    _keep_picture(store, checked)
    record_candidate(store, book, checked, CUT, box=list(box), cut_from=hashlib.sha256(data).hexdigest())
    line = {"event": "cover_change_offered", "sheet": book.sheet, "row": book.row["id"], "kind": CUT,
            "size": list(checked.size), "exit_code": EXIT_OK}
    if page is not None:
        _write_file(store.root / CUT_DIR / _page_name(book, "cut"), page)
        line["page"] = f"{CUT_DIR}/{_page_name(book, 'cut')}"
    logger.info("offered: row=%s kind=%s", book.row["id"], CUT)
    return line


def _side_by_side(whole: bytes | None, part: bytes) -> bytes | None:
    """The whole cover and the part cut from it, beside each other at one height; None when it cannot be drawn."""
    try:
        shown = []
        for data in (whole, part):
            with Image.open(io.BytesIO(data)) as image:
                picture = image.convert("RGB")
            picture.thumbnail((_PROOF_HEIGHT * 4, _PROOF_HEIGHT), Image.Resampling.LANCZOS)
            shown.append(picture)
        width = sum(picture.width for picture in shown) + _GAP * (len(shown) + 1)
        page = Image.new("RGB", (width, _PROOF_HEIGHT + 2 * _GAP), "white")
        left = _GAP
        for picture in shown:
            page.paste(picture, (left, _GAP))
            left += picture.width + _GAP
        out = io.BytesIO()
        page.save(out, "JPEG", quality=85)
    except Exception:  # noqa: BLE001 - a page that cannot be drawn is no page, never an error
        return None
    return out.getvalue()


def offer(args: Any, tools: Tools) -> dict[str, Any]:
    box = _box(args.cut) if args.cut is not None else None
    if (args.row is None) == (args.file is None) or sum((args.picture is not None, args.cut_proof, box is not None)) != 1:
        raise Refused("usage")
    _, sheets_dir, store = _folders(args)
    book = find_book(sheets_dir, sheet=args.sheet, row=args.row, file=args.file, kindle_dir=args.kindle_dir)
    if args.picture is not None:
        with _locked(store) as settled:
            return _with_settled(offer_picture(store, book, Path(args.picture)), settled)
    ebook_meta = (tools.find_meta or find_ebook_meta)(args.config)
    if ebook_meta is None:
        raise Refused("no_calibre")
    with _locked(store) as settled:
        _check_sheets(sheets_dir)               # one that cannot be read may be the one that calls the book his own
        if box is None:
            return _with_settled(offer_cut_proof(store, book, tools.reader or read_own, ebook_meta), settled)
        return _with_settled(offer_cut(store, book, box, tools.reader or read_own, ebook_meta), settled)


def _box(text: str) -> tuple[float, float, float, float]:
    """Four fractions "left,top,right,bottom" of the cover's width and height."""
    try:
        left, top, right, bottom = (float(part) for part in text.split(","))
    except ValueError:
        raise Refused("usage") from None
    if not all(0.0 <= value <= 1.0 for value in (left, top, right, bottom)) or left >= right or top >= bottom:
        raise Refused("usage")
    return left, top, right, bottom


def _with_settled(line: dict[str, Any], settled: Counter) -> dict[str, Any]:
    """The line, with what a broken run had left and this command closed (counts by code)."""
    if settled:
        line = {key: value for key, value in line.items() if key != "exit_code"} | {
            "settled": dict(sorted(settled.items())), "exit_code": line["exit_code"]}
    return line


# =========================================================================== the books of a run
def _calibre(args: Any, tools: Tools, *, writes: bool) -> cover_file.Calibre:
    """Calibre, with what a cover change needs of it when the command writes."""
    if tools.calibre is not None:
        return tools.calibre
    found = cover_calibre.Calibre.find(args.config)
    if found is None:
        raise Refused("no_calibre")
    lacking = found.missing() if writes else None
    if lacking:
        raise Refused(lacking)
    return found


def _named(args: Any, sheets_dir: Path, candidates: dict[str, dict]) -> list[_Pick]:
    """The books a command names by row or by file name, each once."""
    books = [find_book(sheets_dir, sheet=args.sheet, row=row, file=None, kindle_dir=args.kindle_dir) for row in args.row or ()]
    books += [find_book(sheets_dir, sheet=args.sheet, row=None, file=name, kindle_dir=args.kindle_dir) for name in args.file or ()]
    picks: dict[str, _Pick] = {}
    for book in books:
        picks.setdefault(book.key, _Pick(book, candidates.get(book.key)))
    return list(picks.values())


def _of_candidate(candidate: dict) -> Book:
    row = {"id": candidate["row"], "file": candidate["name"], "sha256": candidate["file_sha256"]}
    return Book(candidate["sheet"], row, Path(candidate["folder"]))


def _of_changed(path: Path, sheets_dir: Path, candidates: dict[str, dict]) -> Book:
    """A book of the journal, with the row that names it: its candidate's, else the newest sheet's, else none."""
    candidate = candidates.get(_key(path.parent, path.name))
    if candidate is not None:
        return Book(candidate["sheet"], {"id": candidate["row"], "file": path.name, "sha256": ""}, path.parent)
    try:
        found = find_book(sheets_dir, sheet=None, row=None, file=path.name, kindle_dir=str(path.parent))
        return Book(found.sheet, {"id": found.row["id"], "file": path.name, "sha256": ""}, path.parent)
    except Refused:
        return Book("", {"id": "", "file": path.name, "sha256": ""}, path.parent)


def _labels(picks: Sequence[_Pick]) -> tuple[list[str], dict[str, Any]]:
    """What each book is called in the line: its row id, with its sheet before it once two sheets are in play."""
    sheets = sorted({pick.book.sheet for pick in picks if pick.book.sheet})
    labels, unlisted = [], 0
    for pick in picks:
        if not pick.book.sheet:
            unlisted += 1
            labels.append(f"unlisted-{unlisted}")
        else:
            labels.append(pick.book.row["id"] if len(sheets) == 1 else f"{pick.book.sheet}/{pick.book.row['id']}")
    return labels, ({"sheet": sheets[0]} if len(sheets) == 1 else {"sheets": sheets})


def _by_code(picks: Sequence[_Pick], labels: Sequence[str]) -> tuple[dict[str, int], dict[str, list[str]]]:
    rows: dict[str, list[str]] = {}
    for pick, label in zip(picks, labels):
        rows.setdefault(pick.code, []).append(label)
    rows = dict(sorted(rows.items()))
    return {code: len(found) for code, found in rows.items()}, rows


def _exit_code(picks: Sequence[_Pick], fine: frozenset[str] = _FINE) -> int:
    if any(pick.failed for pick in picks):
        return EXIT_ERROR
    return EXIT_OK if all(pick.code in fine for pick in picks) else EXIT_LOOK


def _each(picks: Sequence[_Pick], one: Callable[[_Pick], None]) -> list[str]:
    """Do ``one`` for every book. An error nobody foresaw ends that book, not the run; its kind is given back.

    Nothing stops the run half way: the line must name every book that was changed before the fault.
    """
    kinds: set[str] = set()
    for pick in picks:
        try:
            one(pick)
        except cover_file.Refused as exc:       # the file module cannot go on: a journal it cannot read, a plugin gone
            pick.code, pick.failed = exc.code, True
        except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a file name
            logger.error("a book was left: %s", type(exc).__name__)
            pick.code, pick.failed = "error", True
            kinds.add(type(exc).__name__)
    return sorted(kinds)


# =========================================================================== find
@dataclass
class _Search:
    """One run of ``find``: what it goes by, and how far it has come."""

    store: cover_file.Store
    tools: Tools
    asker: Asker
    ebook_meta: Path
    records: list[tuple[str, Path, dict]]
    ticked: set[str]                    # the files Joe wants another cover for
    lookups: dict[str, dict]
    given: dict[str, Any]               # details the command gives in place of the sheet's
    named: bool                         # the books were named: each is asked, whatever is known of it
    asked: int = 0
    failures: int = 0                   # books in a row that could not be asked about

    @property
    def blocked(self) -> bool:
        return self.failures >= BLOCKED_AFTER


def _is_whole(lookup: dict) -> bool:
    """Whether the book sites gave a whole answer: it need not be asked for again."""
    return lookup["asked"] and not lookup["code"].startswith(COULD_NOT_ASK)


def _site_text(text: str) -> str:
    """A text of a book site as one line that can be written down and shown, and no longer than stated."""
    return " ".join(clean_detail(text)[0].split())[:MAX_SITE_TEXT].strip()


def _edition(edition: Edition, match: str | None) -> dict[str, Any]:
    """What is kept of the edition a cover was found for: the result page shows it beside the book."""
    return {"title": _site_text(": ".join(part for part in (edition.title, edition.subtitle) if part)),
            "author": _site_text(" & ".join(edition.authors)), "year": edition.year,
            "isbn": edition.isbns[0] if edition.isbns else None, "match": match}


def _settled_before(pick: _Pick, run: _Search, details: tuple[str, str, int | None]) -> str | None:
    """The code of a book this run need not ask about; None for one it has to."""
    book, candidate = pick.book, pick.candidate
    folder, name = book.kindle, book.row["file"]
    carried = cover_file.chosen_cover(run.store, folder, name)
    if carried and cover_file.file_sha256(book.path) == carried.after and (
            candidate is None or carried.picture == candidate["picture"]):
        return FOUND if carried.record.get("kind") == PUBLISHED else HAS_CANDIDATE
    taken_back = cover_file.withdrawal(run.store, folder, name)
    if candidate is None:
        if taken_back:
            return PUBLISHED_NOT_A_COVER if taken_back == NOT_A_COVER else WITHDRAWN
    elif cover_file.withdrawn_since(run.store, folder, name, candidate["picture"], candidate["journal_line"]):
        return PUBLISHED_NOT_A_COVER if taken_back == NOT_A_COVER else WITHDRAWN
    elif candidate["kind"] != PUBLISHED:
        # A picture of his own is never replaced by one that was looked up. For an earlier file it is offered anew.
        same = cover_file.is_same_book(run.store, book.path, candidate["file_sha256"])
        return HAS_CANDIDATE if same else cover_file.FILE_CHANGED
    elif candidate["file_sha256"] == book.row["sha256"] and _details_stand(run.records, candidate):
        return FOUND            # one that waits is of no use for another file or for other details
    before = run.lookups.get(book.key)
    if before and _is_whole(before) and before["code"] != FOUND and _went_by(before, details):
        return before["code"]
    return None


def _find_one(pick: _Pick, run: _Search) -> None:
    book = pick.book
    title, author, year = _details(book.row, pick.answer, run.given)
    on_sheet, given = _details(book.row, pick.answer), sorted(run.given)
    outcome = None
    if book.own:
        pick.code = "own"
    elif os.path.normcase(book.row["file"]) not in run.ticked:
        pick.code = NOT_TICKED
        return
    elif not cover_file.is_same_book(run.store, book.path, book.row["sha256"]):
        pick.code = cover_file.FILE_CHANGED         # the cover Joe judged is not the one it holds
    else:
        settled = None if run.named else _settled_before(pick, run, on_sheet)
        if settled is not None:
            pick.code = settled
            return
        if is_missing_title(title) or is_missing_author(author):
            pick.code = "details_missing"
        elif year is None:
            pick.code = "no_year"
        elif run.blocked:
            pick.code = NOT_ASKED
        else:
            outcome = _ask_about(pick, run, title, author, year)
    logger.info("looked up: row=%s code=%s", book.row["id"], pick.code)
    entry = {
        "sheet": book.sheet, "row": book.row["id"], "code": pick.code, "asked": outcome is not None,
        "given": given, "details": details_digest(*on_sheet, given),
        "year_distance": outcome.year_distance if outcome else None,
        "small": list(outcome.small) if outcome and outcome.small else None,
        "list_full": bool(outcome and outcome.list_full),
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    before = run.lookups.get(book.key)
    if (pick.code == NOT_ASKED or pick.code.startswith(COULD_NOT_ASK)) and before and _is_whole(before) \
            and not given and before["details"] == entry["details"]:
        return                                      # the sites are silent today: what they said before still holds
    try:
        if outcome is not None and outcome.code == FOUND:
            _keep_picture(run.store, outcome.cover)
            record_candidate(run.store, book, outcome.cover, PUBLISHED, given=given, details=entry["details"],
                             found_by=BY_GIVEN if given else BY_SHEET, edition=_edition(outcome.edition, outcome.kind))
        run.lookups[book.key] = entry
        _write_entries(run.store.root / LOOKUPS_FILE, LOOKUPS_SCHEMA, "lookups", run.lookups)
    except OSError:
        run.failures = BLOCKED_AFTER                # an answer that is not written down would be asked for again
        raise


def _ask_about(pick: _Pick, run: _Search, title: str, author: str, year: int) -> cover_lookup.Outcome | None:
    """Ask the book sites about one book; None, with the book's code, when its file does not allow it."""
    book = pick.book
    first = cover_file.kept_original(run.store, book.path) or book.path
    own = (run.tools.reader or read_own)(first, ebook_meta=run.ebook_meta)
    if own.state.startswith("unreadable:") and own.title is None and own.author is None:
        pick.code = "not_opened"                    # nor is its language known, and it could take no cover
        return None
    if run.asked:
        run.tools.sleep(BOOK_PAUSE_S)
    run.asked += 1
    outcome = run.tools.look_up(cover_lookup.Book(title, author, year, own.language), run.asker)
    pick.code = outcome.code
    run.failures = run.failures + 1 if outcome.code.startswith(COULD_NOT_ASK) else 0
    return outcome


def _bands(bands: Sequence[str]) -> dict[str, int]:
    return dict(sorted(Counter(bands).items()))


def find(args: Any, tools: Tools) -> dict[str, Any]:
    given = {key: value for key, value in (("title", args.title), ("author", args.author), ("year", args.year))
             if value is not None}
    named = [*(args.row or ()), *(args.file or ())]
    if (given and len(named) != 1) or given.get("year", YEARS[0]) not in YEARS:
        raise Refused("usage")
    work, sheets_dir, store = _folders(args)
    ebook_meta = (tools.find_meta or find_ebook_meta)(args.config)
    if ebook_meta is None:
        raise Refused("no_calibre")
    with _locked(store) as settled:
        _check_sheets(sheets_dir)
        records = _sheet_records(sheets_dir)
        candidates, lookups = read_candidates(work), read_lookups(work)
        if named:
            picks = _named(args, sheets_dir, candidates)
        else:
            picks = _ticked_books(args, records, candidates)
        answers = {sheet: _answers(folder) for sheet, folder, _ in records}
        if not {"title", "author"} <= given.keys() and not all(answers[pick.book.sheet] for pick in picks):
            raise Refused("no_answers", EXIT_REFUSED)       # a sheet nobody answered yet: an older one may be
        if not all(pick.book.kindle.is_dir() for pick in picks):
            raise Refused("no_kindle_folder")
        for pick in picks:
            pick.answer = answers[pick.book.sheet].get(pick.book.row["id"], {})
        run = _Search(store, tools, tools.asker or Asker(), ebook_meta, records, _ticked_files(records), lookups, given,
                      bool(named))
        kinds = _each(picks, lambda pick: _find_one(pick, run))
    labels, sheets = _labels(picks)
    counts, rows = _by_code(picks, labels)
    known = [(pick.code, lookups[pick.book.key]) for pick in picks
             if pick.book.key in lookups and lookups[pick.book.key]["code"] == pick.code]
    left = sum(counts.get(code, 0) for code in _LEFT_FOR_STAGE_3)
    logger.info("looked up: books=%d asked=%d found=%d", len(picks), run.asked, counts.get(FOUND, 0))
    line = {"event": "cover_change_looked_up", **sheets, "books": len(picks), "asked": run.asked,
            "requests": run.asker.requests, "hosts": list(run.asker.hosts), "by_code": counts, "rows": rows,
            "year_differs": _bands([cover_lookup.year_band(entry["year_distance"]) for code, entry in known
                                    if code == "year_differs"]),
            "too_small": _bands([cover_lookup.small_band(entry["small"] or (0, 0)) for code, entry in known
                                 if code == "too_small"]),
            "lists_full": sum(entry["list_full"] for _, entry in known),
            "left_for_stage_3": {"without_too_small": left, "with_too_small": left + counts.get("too_small", 0)},
            "blocked": run.blocked, **({"error_types": kinds} if kinds else {}),
            "exit_code": _exit_code(picks, _HAS_ITS_COVER)}
    return _with_settled(line, settled)


def _ticked_books(args: Any, records: Sequence[tuple[str, Path, dict]], candidates: dict[str, dict]) -> list[_Pick]:
    """Every ticked row of one sheet: the one named, or the newest."""
    if not records:
        raise Refused("no_sheet", EXIT_REFUSED)
    pool = records if args.sheet is None else [entry for entry in records if entry[0] == args.sheet]
    if not pool:
        raise Refused("unknown_sheet", EXIT_REFUSED)
    sheet, folder, record = pool[-1]
    answers = _answers(folder)
    if not answers:
        raise Refused("no_answers", EXIT_REFUSED)
    own = _own_books(records)
    kindle = Path(os.path.abspath(args.kindle_dir or record["kindle_dir"]))
    books = [Book(sheet, row, kindle, _stem(row["file"]) in own) for row in record["rows"]
             if answers.get(row["id"], {}).get("replace") is True]
    if not books:
        raise Refused("nothing_ticked", EXIT_REFUSED)
    return [_Pick(book, candidates.get(book.key)) for book in books]


# =========================================================================== apply
class _Sources:
    """The source of a Kindle file as the pattern database names it: read once a database, and never written."""

    def __init__(self, given: str | None) -> None:
        self.given = Path(given) if given else None
        self._read: dict[str, dict[str, set[str]]] = {}

    def of(self, book: Path) -> str | None:
        """The SHA-256 of the one source named for the file's full path; None when none is, or two are."""
        database = self.given or book.parent.parent.parent / "data" / "ebook_patterns.db"
        if str(database) not in self._read:
            self._read[str(database)] = _read_sources(database)
        found = self._read[str(database)].get(_path_key(os.path.abspath(book)), set())
        return next(iter(found)) if len(found) == 1 else None


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _read_sources(database: Path) -> dict[str, set[str]]:
    """Every output path of the pattern database with the digests of its sources, in small letters.

    A database at rest (no write-ahead log, or an empty one) is opened as a file that cannot change: an
    ordinary read-only open of a WAL database leaves a ``-shm`` and a ``-wal`` file beside it. One whose
    log holds something is read as any reader reads it, log included; those two files lie there already.
    """
    if not database.is_file():
        return {}
    try:
        log = database.with_name(database.name + "-wal")
        at_rest = not log.is_file() or log.stat().st_size == 0
        how = "?mode=ro&immutable=1" if at_rest else "?mode=ro"
        connection = sqlite3.connect(database.resolve().as_uri() + how, uri=True, timeout=5.0)
        try:
            rows = connection.execute(_SOURCES_SQL).fetchall()
        finally:
            connection.close()
    except (sqlite3.Error, OSError, ValueError):
        logger.warning("the pattern database could not be read: no source is noted")
        return {}
    found: dict[str, set[str]] = {}
    for path, digest in rows:
        if isinstance(path, str) and isinstance(digest, str) and _SHA256.fullmatch(digest.strip().lower()):
            found.setdefault(_path_key(path), set()).add(digest.strip().lower())
    return found


def _still_wanted(sheets_dir: Path, candidate: dict) -> str | None:
    """Why a cover the lookup found is not applied any more; None when it still is to be."""
    records = _sheet_records(sheets_dir)
    if _stem(candidate["name"]) in _own_books(records):
        return "own"
    if os.path.normcase(candidate["name"]) not in _ticked_files(records):
        return NOT_TICKED
    return None if _details_stand(records, candidate) else "changed:details"


def _apply_one(pick: _Pick, store: cover_file.Store, sheets_dir: Path, sources: _Sources, *, named: bool,
               rehearse: bool, calibre: cover_file.Calibre) -> None:
    book, candidate = pick.book, pick.candidate
    if candidate is None:
        pick.code = "no_candidate"
        return
    chosen = cover_file.chosen_cover(store, book.kindle, book.row["file"])
    if chosen and chosen.picture == candidate["picture"] and cover_file.file_sha256(book.path) == chosen.after:
        pick.code = "already_applied"
        return
    if not named and cover_file.withdrawn_since(store, book.kindle, book.row["file"], candidate["picture"],
                                                candidate["journal_line"]):
        pick.code = "withdrawn"                 # Joe took it back: only naming the book applies it again
        return
    if candidate["kind"] == PUBLISHED:
        pick.code = _still_wanted(sheets_dir, candidate) or ""
        if pick.code:
            return
    try:
        picture = (store.pictures / (candidate["picture"] + ".jpg")).read_bytes()
    except OSError:
        picture = b""
    if hashlib.sha256(picture).hexdigest() != candidate["picture"]:
        pick.code = "picture_missing"
        return
    source = sources.of(book.path)
    record = {"kind": candidate["kind"]} | ({"source_sha256": source} if source else {})
    if candidate.get("found_by") in (BY_SHEET, BY_GIVEN):
        record["found_by"] = candidate["found_by"]
    if candidate.get("edition"):
        record["edition"] = candidate["edition"]        # what is in the book, also when another cover is offered later
    outcome = cover_file.change(store, book.path, picture, expected=candidate["file_sha256"], calibre=calibre,
                                record=record, rehearse=rehearse)
    went = outcome.code == cover_file.CHANGED
    pick.code = outcome.code if went or outcome.epub != outcome.code else MAIL_COPY + outcome.code
    pick.epub = outcome.epub
    pick.source_known = source is not None


def _note_tries(store: cover_file.Store, candidates: dict[str, dict], picks: Sequence[_Pick]) -> None:
    """Keep with each candidate the code that left its book unchanged: the result sheet says it in words.

    A candidate that went in has none. One that was passed by as withdrawn keeps what it had.
    """
    stale = False
    for pick in picks:
        if pick.candidate is None or pick.code == "withdrawn":
            continue
        tried = None if pick.code in (cover_file.CHANGED, "already_applied") else pick.code
        if pick.candidate.get("tried") != tried:
            stale = True
            if tried is None:
                del pick.candidate["tried"]
            else:
                pick.candidate["tried"] = tried
    if stale:
        _write_candidates(store, candidates)


def apply(args: Any, tools: Tools) -> dict[str, Any]:
    work, sheets_dir, store = _folders(args)
    named = bool(args.row or args.file)
    calibre = _calibre(args, tools, writes=True)
    with _locked(store) as settled:
        candidates = read_candidates(work)
        if named:
            picks = _named(args, sheets_dir, candidates)
        else:
            picks = [_Pick(_of_candidate(candidate), candidate) for candidate in candidates.values()
                     if args.sheet in (None, candidate["sheet"])
                     and (args.kindle_dir is None or _folder_key(candidate["folder"]) == _folder_key(args.kindle_dir))]
        if not picks:
            raise Refused("no_candidates", EXIT_REFUSED)
        if any(pick.candidate and pick.candidate["kind"] == PUBLISHED for pick in picks):
            _check_sheets(sheets_dir)           # whether it is still wanted is asked of every sheet
        sources = _Sources(args.pattern_db)
        kinds = _each(picks, lambda pick: _apply_one(pick, store, sheets_dir, sources, named=named,
                                                     rehearse=args.rehearse, calibre=calibre))
        noted = True
        if not args.rehearse:
            try:
                _note_tries(store, candidates, picks)
            except OSError as exc:              # the books are changed all the same: the line must still name them
                logger.error("the tries were not noted: %s", type(exc).__name__)
                noted = False
    labels, sheets = _labels(picks)
    counts, rows = _by_code(picks, labels)
    changed = [pick for pick in picks if pick.code == cover_file.CHANGED]
    logger.info("%s: books=%d changed=%d", "rehearsed" if args.rehearse else "applied", len(picks), len(changed))
    line = {"event": "cover_change_rehearsed" if args.rehearse else "cover_change_applied", **sheets,
            "books": len(picks), "changed": len(changed),
            "mail_copies": sum(pick.epub == cover_file.CHANGED for pick in changed),
            "source_unknown": sum(not pick.source_known for pick in changed), "by_code": counts, "rows": rows,
            **({"error_types": kinds} if kinds else {}), **({} if noted else {"tries_noted": False}),
            "exit_code": _exit_code(picks) if noted else EXIT_ERROR}
    return _with_settled(line, settled)


# =========================================================================== undo
def _undo_one(pick: _Pick, store: cover_file.Store, *, reason: str | None, calibre: cover_file.Calibre) -> None:
    outcome = cover_file.put_back(store, pick.book.path, calibre=calibre, reason=reason)
    stopped_by_epub = not outcome.done and outcome.epub == outcome.code
    pick.code = MAIL_COPY + outcome.code if stopped_by_epub else outcome.code
    pick.epub = outcome.epub


def undo(args: Any, tools: Tools) -> dict[str, Any]:
    work, sheets_dir, store = _folders(args)
    named = bool(args.row or args.file)
    if named == bool(args.all) or (args.all and args.sheet):    # --all is every sheet's books: it takes no sheet
        raise Refused("usage")
    calibre = _calibre(args, tools, writes=False)
    with _locked(store) as settled:
        try:
            candidates = read_candidates(work)
        except Refused:                         # they only name the rows here: a book goes back without them
            candidates = {}
        if named:
            picks = _named(args, sheets_dir, candidates)
        else:
            picks = [_Pick(_of_changed(path, sheets_dir, candidates)) for path in cover_file.changed_books(store)
                     if args.kindle_dir is None or _folder_key(path.parent) == _folder_key(args.kindle_dir)]
        if not picks:
            raise Refused("nothing_to_undo", EXIT_REFUSED)
        if args.not_a_cover:                    # said of a cover a book site gave, and of no other
            for pick in picks:                  # also of one withdrawn already, while the file carries it still
                stands = cover_file.standing(store, pick.book.path)        # a book never changed has no record
                if stands.code == cover_file.PUT_BACK or stands.record.get("kind") != PUBLISHED:
                    raise Refused("usage")
        reason = NOT_A_COVER if args.not_a_cover else None
        kinds = _each(picks, lambda pick: _undo_one(pick, store, reason=reason, calibre=calibre))
    labels, sheets = _labels(picks)
    counts, rows = _by_code(picks, labels)
    epub_rows: dict[str, list[str]] = {}
    for pick, label in zip(picks, labels):
        if pick.epub in (cover_file.SET_ASIDE, cover_file.EPUB_LEFT):
            epub_rows.setdefault("epub_set_aside" if pick.epub == cover_file.SET_ASIDE else "epub_left", []).append(label)
    put_back = sum(pick.code == cover_file.PUT_BACK for pick in picks)
    logger.info("undone: books=%d put_back=%d", len(picks), put_back)
    line = {"event": "cover_change_undone", **sheets, "books": len(picks), "put_back": put_back,
            "mail_copies": sum(pick.epub == cover_file.PUT_BACK for pick in picks), "by_code": counts, "rows": rows,
            "epub_rows": dict(sorted(epub_rows.items())), **({"error_types": kinds} if kinds else {}),
            "exit_code": _exit_code(picks)}
    return _with_settled(line, settled)


# =========================================================================== result
def _mailed_before(log_dir: Path) -> tuple[bool, int, set[str]]:
    """Whether the log folder is there, how many daily logs were read, and the names (without their
    endings, in small letters) of the files a mail line names. The address in such a line is not kept."""
    if not log_dir.is_dir():
        return False, 0, set()
    files, names = 0, set()
    for log in sorted(log_dir.glob("ebook-automation-*.log")):
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files += 1
        names.update(_stem(match[1]) for match in _MAILED.finditer(text))
    return True, files, names


def _stem(name: str) -> str:
    return os.path.splitext(name)[0].casefold()


def _uri(path: Path) -> str | None:
    return path.resolve().as_uri() if path.is_file() else None


def _mail_state(book: Path, picture: str, read_mail: Callable) -> str:
    """Whether a changed book can be mailed now, by the EPUB beside it.

    The EPUB itself is asked for its cover, whoever made it: this tool with the book, or a send since.
    Calibre puts a cover into an EPUB byte for byte, so the picture's digest tells.
    """
    epub = book.with_suffix(cover_file.MAIL_SUFFIX)
    if not epub.is_file():
        return "no_mail_copy"
    if epub.stat().st_mtime_ns < book.stat().st_mtime_ns:
        return "mail_copy_older"                # an earlier conversion's text: the pipeline would not mail it
    read = read_mail(epub)
    if not read.opens:
        return "mail_copy_unread"
    if read.cover is None:
        return "mail_copy_no_cover"
    return "mail_ready" if hashlib.sha256(read.cover).hexdigest() == picture else "mail_copy_other_cover"


def _entry(store: cover_file.Store, sheet_folder: Path, kindle: Path, row: dict, answer: dict, candidate: dict | None,
           lookup: dict | None, mailed: set[str], read_mail: Callable) -> dict[str, Any] | None:
    """One book of the result sheet; None for a row that is not ticked and was neither offered a cover nor changed."""
    book = kindle / row["file"]
    stands = cover_file.standing(store, book)
    if stands.code == cover_file.CHANGED_SINCE and cover_file.file_sha256(book) == row["sha256"]:
        # The sheet was built from the file as it lies: what was done to an earlier one under the name is history.
        stands = cover_file.Standing(cover_file.NOT_CHANGED)
    ticked = answer.get("replace") is True
    if not ticked and candidate is None and stands.code == cover_file.NOT_CHANGED:
        return None
    waits = candidate is not None and not cover_file.withdrawn_since(store, kindle, row["file"], candidate["picture"],
                                                                     candidate["journal_line"])
    changed = stands.code == cover_file.AS_APPLIED
    shown, edition = stands.picture, None
    if lookup and not _went_by(lookup, _details(row, answer)):
        lookup = None                           # it was asked about by details that have been corrected since
    if changed:
        kind = stands.record.get("kind")
        outcome = kind if kind in (OWN_CHOICE, CUT, PUBLISHED) else "applied"
        edition = stands.record.get("edition")
    elif stands.code in (cover_file.NOT_BACK, cover_file.CHANGED_SINCE, cover_file.RENAMED):
        outcome = stands.code
    elif not book.is_file():
        outcome = cover_file.MISSING            # gone, after a cover went in or before any did
    elif waits:
        outcome, shown = candidate.get("tried") or "waiting", candidate["picture"]
        edition = candidate.get("edition")
    elif stands.code == cover_file.PUT_BACK:
        outcome = "put_back"
    else:
        outcome = lookup["code"] if lookup and lookup["code"] != FOUND else "no_candidate"
    # The sheet's picture is the cover before the change only when the sheet was built from the first file.
    before_known = stands.code == cover_file.NOT_CHANGED or stands.original == row["sha256"]
    old_cover = _uri(sheet_folder / "covers" / (row["id"] + ".jpg")) if before_known and row.get("cover") else None
    put_in = _uri(store.pictures / (shown + ".jpg")) if shown and _SHA256.fullmatch(shown) else None
    entry = {
        "id": row["id"], "file": row["file"], "title": answer.get("title") or row.get("title"),
        "author": answer.get("author") or row.get("author"), "ticked": ticked, "own": row.get("own") is True
        or answer.get("own") is True, "outcome": outcome, "changed": changed,
        "found_by": stands.record.get("found_by"), "withdrawn_reason": stands.reason, "edition": edition,
        "lookup": lookup,
        "also_waiting": changed and waits and candidate["picture"] != stands.picture, "before_known": before_known,
        "old_cover": old_cover, "new_cover": old_cover if outcome == "put_back" else put_in,
        "withdrawn_cover": put_in if outcome == "put_back" else None,
        "mail": _mail_state(book, stands.picture, read_mail) if changed else None,
        "mailed_before": changed and _stem(row["file"]) in mailed,
    }
    return entry


def result(args: Any, tools: Tools) -> dict[str, Any]:
    work, sheets_dir, store = _folders(args)
    records = _sheet_records(sheets_dir)
    if not records:
        raise Refused("no_sheet", EXIT_REFUSED)
    pool = records if args.sheet is None else [entry for entry in records if entry[0] == args.sheet]
    if not pool:
        raise Refused("unknown_sheet", EXIT_REFUSED)
    sheet, sheet_folder, record = pool[-1]
    answers = _answers(sheet_folder)
    if not answers:
        raise Refused("no_answers", EXIT_REFUSED)
    kindle = Path(args.kindle_dir or record["kindle_dir"])
    read_mail = tools.calibre.read if tools.calibre is not None else cover_calibre.read_epub
    with _locked(store) as settled:
        candidates, lookups = read_candidates(work), read_lookups(work)
        folder_found, logs, mailed = _mailed_before(Path(args.log_dir) if args.log_dir else kindle.parent.parent / "logs")
        entries = [entry for row in record["rows"]
                   if (entry := _entry(store, sheet_folder, kindle, row, answers.get(row["id"], {}),
                                       candidates.get(_key(kindle, row["file"])),
                                       lookups.get(_key(kindle, row["file"])), mailed, read_mail)) is not None]
        on_sheet = {_key(kindle, row["file"]) for row in record["rows"]}
        elsewhere = sum(_key(path.parent, path.name) not in on_sheet for path in cover_file.changed_books(store))
        set_aside = cover_file.set_aside_files(store)
        model = {
            "sheet": sheet, "entries": entries, "elsewhere": elsewhere, "kept_bytes": cover_file.kept_bytes(store),
            "kept_dir": str(store.kept), "set_aside": [{"name": name, "path": str(path)} for name, path in set_aside],
            "logs": {"folder_found": folder_found, "files": logs, "mailed": sum(entry["mailed_before"] for entry in entries)},
            "written": datetime.datetime.now().astimezone().isoformat(timespec="minutes"),
        }
        # A file name can hold half a surrogate pair, which UTF-8 cannot: it is shown with a mark in its place.
        _write_file(work / RESULT_DIR / sheet / RESULT_FILE, cover_result_page.render_page(model).encode("utf-8", "replace"))
    ticked = [entry for entry in entries if entry["ticked"]]
    named = [entry for entry in entries if not entry["ticked"]]
    logger.info("result: sheet=%s entries=%d changed=%d", sheet, len(entries), sum(entry["changed"] for entry in entries))
    line = {"event": "cover_change_result", "sheet": sheet, "ticked": len(ticked), "entries": len(entries),
            "by_outcome": dict(sorted(Counter(entry["outcome"] for entry in ticked).items())),
            "named": len(named), "named_by_outcome": dict(sorted(Counter(entry["outcome"] for entry in named).items())),
            "published": [entry["id"] for entry in entries if entry["outcome"] == PUBLISHED],
            "mailed_before": model["logs"]["mailed"], "logs": logs,
            "mail": {state: [entry["id"] for entry in entries if entry["mail"] == state]
                     for state in sorted({entry["mail"] for entry in entries if entry["mail"]})},
            "kept_bytes": model["kept_bytes"], "set_aside": len(set_aside), "elsewhere": elsewhere,
            "page": f"{RESULT_DIR}/{sheet}/{RESULT_FILE}", "exit_code": EXIT_OK}
    return _with_settled(line, settled)


# =========================================================================== chosen
def _write_new(path: Path, data: bytes) -> None:
    """Write a file that is not there yet: all of it, or nothing is left."""
    try:
        handle = open(path, "xb")  # noqa: SIM115 - closed below, and removed when the write fails
    except FileExistsError:
        raise Refused("usage") from None
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            path.unlink()
        raise


def _note_source(store: cover_file.Store, answer: cover_file.ForConversion, source: str) -> bool:
    """Note the source a conversion showed for a book.

    False when another command held the work folder all the while, or changed the book's record meanwhile.
    """
    for attempt in range(NOTE_TRIES):
        try:
            with cover_file.locked(store):
                return cover_file.note_seen(store, answer.folder, answer.name, source, after=answer.after)
        except cover_file.Refused as exc:
            if exc.code != cover_file.BUSY:
                return False
            if attempt < NOTE_TRIES - 1:
                time.sleep(NOTE_WAIT_S)
        except OSError:
            return False
    return False


def chosen(args: Any, tools: Tools) -> dict[str, Any]:
    """Tell a conversion which cover the file it is about to write gets. Nothing left open is closed here."""
    source = (args.source_sha256 or "").strip().lower() or None
    if not _bare_name(args.name) or (source is not None and not _SHA256.fullmatch(source)):
        raise Refused("usage")
    work = Path(os.path.abspath(work_folder(args.work_dir)))
    _check_work_folder(work, [args.kindle_dir])
    store = cover_file.Store(work)
    try:
        answer = cover_file.cover_for_conversion(store, args.kindle_dir, args.name, source=source,
                                                 brings_cover=args.source_brings_cover)
    except cover_file.Refused as exc:
        raise Refused(exc.code) from None
    line: dict[str, Any] = {"event": "cover_chosen", "use": False}
    if answer.code != cover_file.USE:
        return {**line, "reason": answer.code, "exit_code": EXIT_OK}
    try:
        picture = (store.pictures / (f"{answer.picture}.jpg")).read_bytes()
    except OSError:
        picture = b""
    if hashlib.sha256(picture).hexdigest() != answer.picture:
        logger.warning("the stored picture of a chosen cover is not the one chosen: it is not handed out")
        return {**line, "reason": "picture_changed", "exit_code": EXIT_LOOK}
    _write_new(Path(args.to), picture)
    if source is None:
        noted = "unknown"
    elif answer.known:
        noted = "known"
    else:
        noted = "noted" if _note_source(store, answer, source) else "not_noted"
    return {"event": "cover_chosen", "use": True, "by": answer.by, "source": noted, "exit_code": EXIT_OK}


# =========================================================================== the command line
class _Parser(ExitCodeParser):
    def error(self, message: str) -> None:
        # argparse's message repeats the argument, which can be a file name.
        raise Refused("usage")


def build_parser() -> _Parser:
    parser = _Parser(prog="cover_change.py", allow_abbrev=False,
                     description="EB-496: give a converted book a better cover, and take it back.",
                     epilog="Stdout is one JSON line of counts, row ids and fixed codes. Exit codes: 0 done; 1 done, "
                            "and some books were left with a code; 2 refused, nothing written; 3 usage, config or "
                            "infrastructure error.")
    commands = parser.add_subparsers(dest="command", required=True)

    made = commands.add_parser(
        "offer", allow_abbrev=False, help="make a picture the candidate cover of one book; no book is changed",
        description="Make a picture the candidate cover of one book: a picture file (--picture), or a part of the "
                    "cover the book holds (--cut-proof shows it under a grid, --cut takes the part). E.g. "
                    "offer --row c047 --cut 0.54,0,1,1")
    made.add_argument("--row", metavar="ID", help="the book's row on the sheet")
    made.add_argument("--file", metavar="NAME", help="the book's file name, in place of --row")
    made.add_argument("--picture", metavar="FILE", help="a JPEG or PNG to offer as the cover")
    made.add_argument("--cut-proof", action="store_true",
                      help="write the book's own cover under a numbered grid into cut\\ and print its size")
    made.add_argument("--cut", metavar="L,T,R,B",
                      help="offer the part of the book's own cover between four fractions of its width and height")
    _add_common(made)

    sought = commands.add_parser(
        "find", allow_abbrev=False, help="look up the published covers of the ticked books; no book is changed",
        description="Look up the published cover of every ticked book of a sheet that has no candidate, and make each "
                    "one found the book's candidate. It sends title words and an author's family name to the book "
                    "sites. With --row or --file the books named are asked about again. E.g. find --sheet 20261223-1, "
                    "then apply --rehearse, then apply")
    _add_books(sought)
    sought.add_argument("--title", help="look one named book up by this title and not by the sheet's")
    sought.add_argument("--author", help="look one named book up by this author")
    sought.add_argument("--year", type=int, help="look one named book up by this year and not by its file's")
    _add_common(sought)

    put = commands.add_parser(
        "apply", allow_abbrev=False, help="put the candidates into their books and mail copies",
        description="Put every candidate that was not withdrawn into its book and into the EPUB beside it; with "
                    "--row or --file, the candidates of those books, withdrawn or not. E.g. apply --rehearse, then "
                    "apply --row c018 c031")
    _add_books(put)
    put.add_argument("--rehearse", action="store_true",
                     help="make and check the copies and swap nothing: the same codes, and no book is changed")
    put.add_argument("--pattern-db", metavar="FILE",
                     help="the pattern database that names each book's source (default: data\\ebook_patterns.db of "
                          "the project that owns the Kindle folder); it is only read")
    _add_common(put)

    back = commands.add_parser(
        "undo", allow_abbrev=False, help="withdraw a book's cover and put its first files back",
        description="Withdraw the cover of the books named, or of every changed book (--all), and put their first "
                    "files back byte for byte. E.g. undo --row c018")
    _add_books(back)
    back.add_argument("--all", action="store_true", help="every book that carries a cover of this tool's")
    back.add_argument("--not-a-cover", action="store_true",
                      help="say why: the published cover is no actual cover image. The lookup then leaves the book alone")
    _add_common(back)

    page = commands.add_parser(
        "result", allow_abbrev=False, help="write the page of what became of a sheet's books",
        description="Write result\\<sheet>\\result.html in the work folder: for every ticked book of the sheet and "
                    "every book changed by name, its cover before and now, where it came from or why nothing "
                    "changed, and whether it can be mailed. No cover goes in or out; like every command it first "
                    "closes what a broken run left open. E.g. result --sheet 20261223-1")
    page.add_argument("--log-dir", metavar="DIR",
                      help="the daily logs that say which books were mailed before (default: the logs folder of the "
                           "project that owns the Kindle folder); they are only read")
    _add_common(page)

    asked = commands.add_parser(
        "chosen", allow_abbrev=False, help="tell a conversion which cover the file it is about to write gets",
        description="Asked by Convert-ToKindle before Calibre runs: has the book a chosen cover? On \"use\" the "
                    "picture is written to --to. No book is touched. Give each value in the --name=value form: a "
                    "file name may start with a dash. E.g. chosen --kindle-dir=F:\\kindle --name=Book.kfx "
                    "--to=C:\\Temp\\cover_1.jpg")
    asked.add_argument("--kindle-dir", required=True, metavar="DIR", help="the folder the conversion writes into")
    asked.add_argument("--name", required=True, metavar="FILE", help="the name of the file it is about to write")
    asked.add_argument("--to", required=True, metavar="FILE",
                       help="where the picture is written on \"use\": a file that is not there yet")
    asked.add_argument("--source-sha256", metavar="HEX", help="the SHA-256 of the file being converted")
    asked.add_argument("--source-brings-cover", action="store_true",
                       help="the file being converted holds a cover of its own (an EPUB)")
    asked.add_argument("--work-dir", help=f"the work folder (default: {ENV_DIR}, else "
                                          "%%LOCALAPPDATA%%\\EbookAutomation\\cover-change)")
    return parser


def _add_books(command: Any) -> None:
    command.add_argument("--row", metavar="ID", nargs="+", action="extend", help="the rows of the books")
    command.add_argument("--file", metavar="NAME", nargs="+", action="extend", help="the books' file names")


def _add_common(command: Any) -> None:
    command.add_argument("--sheet", help="the sheet id (default: the newest sheet that has the row or the file)")
    command.add_argument("--kindle-dir", help="the folder of Kindle files (default: the one the sheet was built from)")
    command.add_argument("--work-dir", help=f"the work folder (default: {ENV_DIR}, else "
                                            "%%LOCALAPPDATA%%\\EbookAutomation\\cover-change)")
    command.add_argument("--sheet-dir", help="where the contact sheets are (default: as for cover_sheet.py)")
    command.add_argument("--config", type=Path, help="settings.json to read Calibre's path from")


_COMMANDS: dict[str, Callable[[Any, Tools], dict[str, Any]]] = {"offer": offer, "find": find, "apply": apply,
                                                                  "undo": undo, "result": result, "chosen": chosen}


def _emit(line: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()
    return line["exit_code"]


def _refuse(reason: str, code: int, **fields: Any) -> int:
    return _emit({"event": "cover_change_refused", "reason": reason, **fields, "exit_code": code})


def main(argv: list[str] | None = None, **tools: Any) -> int:
    """Run one command. ``tools``: the fields of :class:`Tools`, when a test puts something in their place."""
    try:
        args = build_parser().parse_args(argv)
        return _emit(_COMMANDS[args.command](args, Tools(**tools)))
    except Refused as exc:
        return _refuse(exc.reason, exc.code, **exc.fields)
    except KeyboardInterrupt:              # stopped by hand: still one line, and no traceback
        logger.error("cover change stopped: interrupted")
        return _refuse("interrupted", EXIT_ERROR)
    except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a file name
        logger.error("cover change stopped: %s", type(exc).__name__)
        return _refuse("error", EXIT_ERROR, error=type(exc).__name__)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
