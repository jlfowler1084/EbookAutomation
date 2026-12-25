"""One book's files take a cover and give it back (EB-496, stage 2, Unit 2; R12, R13, R25).

A book is its Kindle file and, when one lies beside it, the EPUB that is mailed (``<stem>.epub``).

* :func:`change` puts a picture into both by way of copies. Calibre reads a copy under another name and
  writes a new file, and that file must pass four checks before it takes the book's place: it opens, its
  details are as before, the cover read back is the picture byte for byte, and its content is the same.
  A file that fails is thrown away and the book is not touched.
* The details are compared twice: as Calibre reads them, and as the file stores them (in the unpacked
  form). Calibre reads a date on the first of a month as the second, so a writer that stores what was
  read changes the file and the reader shows no difference.
* The first bytes of a row of changes (a chain) are kept in ``kept\\<sha256><ext>``, written once.
  :func:`put_back` brings them back byte for byte, with the file's old time stamp.
* Every change is in the journal before it is made: an intent line, the swap, the tidying, a commit line.
  :func:`settle` closes what a broken run left open, by the digests of the files as they lie.
* A swap never lands on an existing name. The new file is written beside the book, the book is moved
  aside and must then be the file that was read, and only then does the new file take its name.
* A file that another program holds never closes a change. The book gets its name back where that can be
  done, the change stays open in the journal, the outcome is ``file_in_use``, and the next run goes on from
  the files as they lie. While a change is open its book takes no other.
* :func:`cover_for_conversion` tells a conversion which cover the file it is about to write gets (Unit 8;
  R14). A ``seen`` line keeps with a changed file each source that a conversion showed for it.

Nothing here prints or logs. An outcome is a fixed code; it never holds a title or a file name.
The journal and the kept files hold file names and books: they live in the work folder, outside the
repository and outside the Kindle folder, and a session never opens them.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import journal as journal_file  # noqa: E402

NEW_SUFFIX = ".cover-new"       # the new file, beside the book, until it takes the book's name
OLD_SUFFIX = ".cover-old"       # the book moved aside, until the change is committed
PART_PREFIX = ".part-"          # a copy in kept\ or set_aside\ that has no name yet
MAIL_SUFFIX = ".epub"
HELD_TRIES = 8                  # a file another program holds is tried again for about two seconds
HELD_WAIT_S = 0.25
TIME_BASE_S = 300.0             # as for a Calibre step of a conversion (EB-423); a write took 1.4 to 5.2 s
TIME_PER_MB_S = 4.0
KINDLE_SUFFIX = ".kfx"          # the one kind of Kindle file that has a writer (see cover_calibre)
TEMP_ROOM = 4                   # the temp folder holds the copy, the new file and both unpacked
MAX_NAME = 255                  # a file name on NTFS, in the units Windows counts
_PIECE = 1 << 20

CHANGED = "changed"
PUT_BACK = "put_back"
SET_ASIDE = "set_aside"
ALREADY_BACK = "already_back"
NOT_CHANGED = "not_changed"
NOT_DONE = "not_done"
EPUB_LEFT = "epub_left"
FILE_CHANGED = "changed:file"
KEPT_CHANGED = "kept_changed"
RENAMED = "renamed"
FILE_IN_USE = "file_in_use"
NO_SPACE = "no_space"
NOT_A_KFX = "not_a_kfx"
NAME_TOO_LONG = "name_too_long"   # no room for the names this tool needs beside the book
READ_ONLY = "read_only"         # Windows renames such a file and will not remove it
NOT_OPENED = "not_opened"
DETAILS_CHANGED = "details_changed"
NO_COVER_TO_REPLACE = "no_cover_to_replace"
COVER_PAGE_KEPT = "cover_page_kept"
WRITER_FAILED = "writer_failed"   # the writer wrote no file, or said something this tool does not know
COVER_DEGRADED = "cover_degraded"
COPY_CHANGED = "copy_changed"
TEXT_CHANGED = "text_changed"
PICTURES_CHANGED = "pictures_changed"
CONTENTS_CHANGED = "contents_changed"
TIMEOUT = "timeout"
BUSY = "busy"
JOURNAL_UNREADABLE = "journal_unreadable"
AS_APPLIED = "as_applied"       # how a book stands (see standing): it carries the cover this tool put in
NOT_BACK = "not_back"           # its cover was withdrawn, and the file carries it still
CHANGED_SINCE = "changed_since"
MISSING = "missing"
WITHDRAWN = "withdrawn"         # a cover was taken back, and no reason was given
USE = "use"                     # what a conversion is told (see cover_for_conversion): use the chosen cover,
NO_RECORD = "no_record"         # or why not
AMBIGUOUS = "ambiguous"
OTHER_SOURCE = "other_source"
SOURCE_HAS_COVER = "source_has_cover"

_PICTURES = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".jxr", ".bmp", ".tif", ".tiff", ".pdf")
_PAGES = (".html", ".xhtml", ".htm")
_CONTENTS = (".ncx", ".structure")
_DETAILS = (".opf", ".details")
_LINK = re.compile(rb"""(?:href|src)\s*=\s*("[^"]*"|'[^']*')""", re.IGNORECASE)
_SHA256 = re.compile(r"[0-9a-f]{64}")


class Refused(Exception):
    """The command cannot run at all. ``code`` is the fixed reason."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _LeftOpen(Exception):
    """A change that could neither be finished nor taken back now. Its intent stays open in the journal,
    and the next run goes on from the files as they lie."""


_HELD = (PermissionError, _LeftOpen)    # a file that another program holds, and what comes of one


@dataclass(frozen=True)
class Read:
    """What a book file says of itself. ``details`` holds everything a cover change must leave alone."""

    opens: bool
    details: tuple[tuple[str, str], ...] = ()
    cover: bytes | None = None


@dataclass(frozen=True)
class Outcome:
    """What became of one book. ``epub`` says the same of the EPUB beside it, when there is one.

    When it was the EPUB that stopped the book (its copy failed a check, or its swap failed), ``epub``
    is that code too, and ``done`` is False.
    """

    code: str
    done: bool = False
    epub: str | None = None


class Calibre(Protocol):
    """What this module asks of Calibre (``cover_calibre.Calibre``). The tests put a stand-in in its place.

    Every path it is given is a copy under a name that says nothing. ``read`` and ``unpack`` must not
    change the file they read. Each may raise ``subprocess.TimeoutExpired``.
    """

    def read(self, path: Path) -> Read: ...

    def set_cover(self, source: Path, picture_path: Path, target: Path, timeout_s: float) -> str | None:
        """Write ``target``: ``source`` with the picture as its cover and nothing else changed.

        ``source`` is only read. Returns None, or the fixed code of a refusal.
        """

    def unpack(self, path: Path, folder: Path, timeout_s: float) -> bool:
        """Write the book's members into ``folder`` in a form two unpackings of one file agree on."""


class Io:
    """The disk as this module uses it. A test takes its place to break a run off at a step."""

    def sync(self, handle) -> None:
        handle.flush()
        os.fsync(handle.fileno())

    def rename(self, source: Path, target: Path) -> None:
        """Never lands on an existing name. Windows refuses that by itself; elsewhere it is checked first."""
        if os.path.lexists(target):
            raise FileExistsError(17, "the name is taken")
        os.rename(source, target)

    def step(self, name: str) -> None:
        """Called after each step that a later run must be able to go on from."""

    def free_bytes(self, folder: Path) -> int:
        return shutil.disk_usage(folder).free


class Store:
    """The work folder: the journal, the kept originals, the EPUBs set aside and the pictures."""

    def __init__(self, work_dir: Path) -> None:
        self.root = Path(work_dir)
        self.journal = self.root / "journal.jsonl"
        self.kept = self.root / "kept"
        self.set_aside = self.root / "set_aside"
        self.pictures = self.root / "pictures"
        self.lock = self.root / "lock"


# ---------------------------------------------------------------------------------------------------------------
# One command at a time
# ---------------------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def locked(store: Store) -> Iterator[None]:
    """Hold the work folder for one command. The operating system lets go when the process ends."""
    store.root.mkdir(parents=True, exist_ok=True)
    handle = open(store.lock, "a+b")  # noqa: SIM115 - held until the block ends
    try:
        try:
            _lock(handle)
        except OSError:
            raise Refused(BUSY) from None
        try:
            yield
        finally:
            _unlock(handle)
    finally:
        handle.close()


if os.name == "nt":
    import msvcrt

    def _lock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(handle) -> None:
        handle.seek(0)
        with contextlib.suppress(OSError):
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:  # pragma: no cover - the project runs on Windows
    import fcntl

    def _lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# ---------------------------------------------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------------------------------------------

def file_sha256(path: Path) -> str | None:
    """The file's SHA-256, or None when no file lies there."""
    try:
        with open(path, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return None


def _write_copy(source: Path, target: Path, io: Io) -> str:
    """Copy ``source`` in pieces to the new file ``target``, write it through, and hash what lies there."""
    with open(source, "rb") as read, open(target, "xb") as write:
        while piece := read.read(_PIECE):
            write.write(piece)
        io.sync(write)
    return file_sha256(target) or ""


def _unlink(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)


def _rename_held(io: Io, source: Path, target: Path) -> None:
    """Rename, trying a file that another program holds again for a moment."""
    for attempt in range(HELD_TRIES):
        try:
            io.rename(source, target)
            return
        except PermissionError:
            if attempt == HELD_TRIES - 1:
                raise
            time.sleep(HELD_WAIT_S)


def _units(name: str) -> int:
    """A name's length as Windows counts it: in UTF-16 units."""
    return len(name.encode("utf-16-le", "surrogatepass")) // 2


def _key(folder: Path | str, name: str) -> tuple[str, str]:
    return os.path.normcase(os.path.abspath(str(folder))), os.path.normcase(name)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _time_limit(path: Path) -> float:
    return TIME_BASE_S + TIME_PER_MB_S * path.stat().st_size / (1 << 20)


# ---------------------------------------------------------------------------------------------------------------
# The journal
# ---------------------------------------------------------------------------------------------------------------

def _mend(store: Store, io: Io) -> None:
    """Remove a last line that a crash cut off, so that the next line added starts a line of its own."""
    try:
        data = store.journal.read_bytes()
    except FileNotFoundError:
        return
    whole = data[:data.rfind(b"\n") + 1]
    if whole != data:
        with open(store.journal, "r+b") as handle:
            handle.truncate(len(whole))
            io.sync(handle)


def _records(store: Store) -> list[dict]:
    """The journal's lines. Under the lock, after :func:`_mend`, every line must be whole."""
    try:
        text = store.journal.read_bytes().decode("utf-8", "replace")
    except FileNotFoundError:
        return []
    lines = text.splitlines()
    records: list[dict] = []
    for index, raw in enumerate(lines):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
            if not isinstance(record, dict) or "kind" not in record:
                raise ValueError("no journal line")
        except ValueError:
            if index == len(lines) - 1 and not text.endswith("\n"):
                break                   # a line being written, or cut off: read without the lock
            raise Refused(JOURNAL_UNREADABLE) from None
        records.append(record)
    return records


def _append(store: Store, record: dict) -> None:
    journal_file.append_record(store.journal, {**record, "at": _now()})


@dataclass
class _Chain:
    """One file's row of changes, as the committed lines tell it."""

    original: str | None        # the digest the chain began from; None: no file lay there (an EPUB that came later)
    after: str                  # the digest the last committed change left
    size: int                   # the bytes of that file
    picture: str                # the digest of the picture last put in
    mtime_ns: int | None        # the time stamp the file keeps
    folder: str = ""            # where the file lies, as the change was given it
    name: str = ""
    record: dict = field(default_factory=dict)      # what the command noted with the change
    ended: bool = False         # put back, or set aside
    withdrawn: bool = False
    reason: str | None = None   # why it was withdrawn, when the command said
    seen: set[str] = field(default_factory=set)     # the sources a conversion showed for this file
    past: set[str] = field(default_factory=set)     # what earlier changes of the same first file left
    at: int = 0                 # the journal line that gave the last word on its cover: the change's intent, or
                                # the withdrawal (a put-back's intent where no line withdrew the cover)

    @property
    def live(self) -> bool:
        """The cover stands: it was neither withdrawn nor put back."""
        return not self.ended and not self.withdrawn

    def sources(self) -> set[str]:
        """Every source on record: those seen, and the one the pattern database named when the cover went in."""
        named = self.record.get("source_sha256")
        return self.seen | ({named} if named else set())


@dataclass
class _State:
    chains: dict[tuple[str, str], _Chain] = field(default_factory=dict)
    afters: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    open: list[dict] = field(default_factory=list)
    next_seq: int = 1

    @classmethod
    def of(cls, records: list[dict]) -> _State:
        state = cls()
        intents = {r["seq"]: r for r in records if r.get("kind") == "intent"}
        # A word dates from the line that gave it, not from the one that finished it: a change that was left
        # open is committed by a later command.
        said = {r["seq"]: line for line, r in enumerate(records) if r.get("kind") == "intent"}
        settled: set[int] = set()
        for line, record in enumerate(records):
            kind = record.get("kind")
            if kind == "intent":
                state.next_seq = max(state.next_seq, record["seq"] + 1)
            elif kind == "closed":
                settled.add(record["seq"])
            elif kind == "commit" and record["seq"] in intents:
                settled.add(record["seq"])
                state._commit(intents[record["seq"]], said[record["seq"]])
            elif kind == "withdrawal":
                chain = state.chains.get(_key(record["folder"], record["name"]))
                if chain:
                    chain.withdrawn, chain.reason, chain.at = True, record.get("reason"), line
            elif kind == "seen":
                chain = state.chains.get(_key(record["folder"], record["name"]))
                if chain:
                    chain.seen.add(record["source_sha256"])
        state.open = [intent for seq, intent in sorted(intents.items()) if seq not in settled]
        return state

    def _commit(self, intent: dict, line: int = 0) -> None:
        folder = intent["folder"]
        if intent["op"] == "change":
            for entry in intent["files"]:
                key = _key(folder, entry["name"])
                before = self.chains.get(key)
                self.chains[key] = _Chain(entry["original"], entry["after"], entry["size"], intent["picture"],
                                          entry["mtime_ns"], folder, entry["name"], dict(intent.get("record") or {}),
                                          at=line)
                # The sources seen for the file before stay with the same first file, and with a new file that
                # the pattern database gives one of them as its source: the same book, converted again.
                named = (intent.get("record") or {}).get("source_sha256")
                if before and (before.original == entry["original"] or (named and named in before.seen)):
                    self.chains[key].seen = set(before.seen)
                if before and before.original == entry["original"]:
                    self.chains[key].past = before.past | {before.after}
                self.afters.setdefault(entry["after"], set()).add(key)
        elif intent["op"] == "put_back":
            # The mail copy's row ends with its book's, also when no EPUB lay there to put back.
            names = [entry["name"] for entry in intent["files"]]
            for name in [*names, Path(names[0]).with_suffix(MAIL_SUFFIX).name]:
                chain = self.chains.get(_key(folder, name))
                if chain:
                    chain.ended = True
                    if not chain.withdrawn:     # an undo finished later says nothing new
                        chain.at = line
        elif intent["op"] == "set_aside":
            chain = self.chains.get(_key(folder, intent["name"]))
            if chain:
                chain.ended = True

    def chain(self, path: Path) -> _Chain | None:
        return self.chains.get(_key(path.parent, path.name))

    def has_open(self, book: Path) -> bool:
        """Whether a change of this book, or of the EPUB beside it, was left open."""
        mine = {_key(book.parent, book.name), _key(book.parent, book.with_suffix(MAIL_SUFFIX).name)}
        for intent in self.open:
            names = [intent["name"]] if intent["op"] == "set_aside" else [entry["name"] for entry in intent["files"]]
            if mine & {_key(intent["folder"], name) for name in names}:
                return True
        return False

    def changed_elsewhere(self, digest: str, path: Path) -> bool:
        """Whether ``digest`` is what this tool left under another name or in another folder."""
        return bool(self.afters.get(digest, set()) - {_key(path.parent, path.name)})


@dataclass(frozen=True)
class Chosen:
    """The cover a file carries by this tool's last change, and what that change left and noted."""

    picture: str                # the picture's digest
    after: str                  # the digest of the file as the change left it
    record: dict                # what the command noted: the kind of cover, the source's digest


def chosen_cover(store: Store, folder: Path, name: str) -> Chosen | None:
    """The cover that was chosen for a file and not withdrawn; read without the lock."""
    chain = _State.of(_records(store)).chains.get(_key(folder, name))
    if chain is None or chain.ended or chain.withdrawn:
        return None
    return Chosen(chain.picture, chain.after, dict(chain.record))


def chosen(store: Store, folder: Path, name: str) -> str | None:
    """The digest of the cover that was chosen for a file and not withdrawn; read without the lock."""
    found = chosen_cover(store, folder, name)
    return found.picture if found else None


def withdrawal(store: Store, folder: Path, name: str) -> str | None:
    """Why the cover last put into a file was withdrawn: the reason the command gave, or ``withdrawn`` when it gave
    none. None when the cover stands, or none was ever put in."""
    chain = _State.of(_records(store)).chains.get(_key(folder, name))
    return (chain.reason or WITHDRAWN) if chain is not None and chain.withdrawn else None


def is_same_book(store: Store, book: Path, digest: str) -> bool:
    """Whether ``digest`` is that of the file that lies under a book's name, or of one it came from by this tool's
    changes alone: its first file, or what an earlier change of that file left."""
    live = file_sha256(book)
    if live is None or live == digest:
        return live is not None
    chain = _State.of(_records(store)).chain(book)
    return chain is not None and live == chain.after and digest in {chain.original, *chain.past}


def journal_lines(store: Store) -> int:
    """How many lines the journal holds. A command notes it to tell later what was written since."""
    return len(_records(store))


@dataclass(frozen=True)
class ForConversion:
    """What a conversion does about the cover of the file it is about to write."""

    code: str                   # use, or why no chosen cover is used
    picture: str | None = None  # the digest of the picture to use
    by: str | None = None       # what told that this is the book: its source, or its name
    folder: str = ""            # the file of the record the answer came from,
    name: str = ""
    after: str = ""             # and the digest its change left: a source is noted for that change only
    known: bool = False         # a conversion showed the source for that file before


def _stem(name: str) -> str:
    return os.path.normcase(os.path.splitext(name)[0])


def cover_for_conversion(store: Store, folder: Path | str, name: str, *, source: str | None = None,
                         brings_cover: bool = False) -> ForConversion:
    """The cover chosen for the book that a conversion is about to write as ``name`` into ``folder``.

    ``source`` is the SHA-256 of the file being converted, in small letters, when the conversion has it.
    ``brings_cover``: that file holds a cover of its own (an EPUB), where a PDF has only its first page.

    A book's chosen cover is the picture of its last change, unless it was withdrawn or put back. The
    mail copy beside a book is no record of its own. Read without the lock; nothing is written.

    * A cover that stands under the asked name stays with that file. The name is compared without its
      ending: a conversion that falls back to AZW3 writes the same name with another. A source that
      the record holds, seen or as a hint, makes it a match by source; one that it does not hold, and
      that brings a cover of its own, keeps it (``source_has_cover``). Two such records with
      different pictures are no answer (``ambiguous``).
    * A record that saw its book come from another source is not this book's: it decides nothing here,
      and where nothing else fits the answer is ``other_source``. A hint alone refuses nothing, because
      the database can be behind.
    * Where no cover stands under the name, what was done last decides, among the records of this name
      and those that hold the source under any name. A cover put in is the book's, also under a new
      title; one taken back gives none, whatever an older record holds.
    """
    def holds(chain: _Chain) -> bool:
        return source in chain.sources()

    where, stem, asked = _key(folder, name)[0], _stem(name), os.path.normcase(name)
    here = [chain for (at, _), chain in _State.of(_records(store)).chains.items()
            if at == where and not chain.name.lower().endswith(MAIL_SUFFIX)]
    named = [chain for chain in here if _stem(chain.name) == stem]
    own = [chain for chain in named if holds(chain) or not (source and chain.seen)]
    standing = [chain for chain in own if chain.live]
    if standing:
        if len({chain.picture for chain in standing}) > 1:
            return ForConversion(AMBIGUOUS)
        chain = min(standing, key=lambda chain: os.path.normcase(chain.name) != asked)
    else:
        about = own + [chain for chain in here if holds(chain) and _stem(chain.name) != stem]
        if not about:
            # A cover that stands under the name, and none of it for this source: it is another book's.
            return ForConversion(OTHER_SOURCE if any(chain.live for chain in named) else NO_RECORD)
        chain = max(about, key=lambda chain: chain.at)
        if not chain.live:
            return ForConversion(NO_RECORD)
    if brings_cover and not holds(chain):
        return ForConversion(SOURCE_HAS_COVER)
    return ForConversion(USE, chain.picture, "source" if holds(chain) else "name", chain.folder, chain.name,
                         chain.after, source in chain.seen)


def note_seen(store: Store, folder: Path | str, name: str, source: str, *, after: str,
              io: Io | None = None) -> bool:
    """Write down that a conversion showed ``source`` as the source of a changed file. Run under the lock.

    ``after`` is the digest of the change the conversion was answered for (:class:`ForConversion`). False,
    and nothing is written, when the file's record is no longer that change with its cover standing: the
    answer was read without the lock, and another file may have taken the name since.
    """
    _mend(store, io or Io())
    chain = _State.of(_records(store)).chains.get(_key(folder, name))
    if chain is None or chain.after != after or not chain.live:
        return False
    if source not in chain.seen:
        _append(store, {"kind": "seen", "folder": str(folder), "name": name, "source_sha256": source})
    return True


def withdrawn_since(store: Store, folder: Path, name: str, picture: str, since: int) -> bool:
    """Whether a cover was withdrawn for a file in a line at or after number ``since``, and not put in again after."""
    key = _key(folder, name)
    withdrawn, put_in_again = False, set()
    for record in _records(store)[since:]:
        kind = record.get("kind")
        if kind == "withdrawal":
            if record.get("picture") == picture and _key(record["folder"], record["name"]) == key:
                withdrawn = True
        elif kind == "intent":
            if (record.get("op") == "change" and record.get("picture") == picture
                    and any(_key(record["folder"], entry["name"]) == key for entry in record["files"])):
                put_in_again.add(record["seq"])
        elif kind == "commit" and record["seq"] in put_in_again:
            withdrawn = False
    return withdrawn


def changed_books(store: Store) -> list[Path]:
    """Every Kindle file that carries a cover of this tool's and was not put back, by folder and name."""
    chains = _State.of(_records(store)).chains.values()
    return sorted(Path(chain.folder) / chain.name for chain in chains
                  if not chain.ended and chain.name.lower().endswith(KINDLE_SUFFIX))


@dataclass(frozen=True)
class Standing:
    """How a book stands now, by the journal and by the file that lies under its name."""

    code: str                   # not_changed, as_applied, not_back, put_back, changed_since, missing or renamed
    picture: str | None = None  # the digest of the picture last put in
    record: dict = field(default_factory=dict)      # what the command noted with that change
    reason: str | None = None   # why the cover was withdrawn, when the command said
    original: str | None = None  # the digest of the first file


def standing(store: Store, book: Path) -> Standing:
    """How a book stands now; read without the lock, and nothing is written.

    ``put_back`` only while the first file lies under the name, whoever put it there: a book that was put
    back and converted again since is ``changed_since``. ``renamed``: no file lies under the name, and the
    file this tool left lies in the folder under another.
    """
    book = Path(book)
    chain = _State.of(_records(store)).chain(book)
    if chain is None:
        return Standing(NOT_CHANGED)
    live = file_sha256(book)
    if live is not None and live == chain.original:
        code = PUT_BACK
    elif live is None:
        code = RENAMED if not chain.ended and _lies_under_another_name(book, chain) else MISSING
    elif live == chain.after and not chain.ended:
        code = NOT_BACK if chain.withdrawn else AS_APPLIED
    else:
        code = CHANGED_SINCE
    return Standing(code, chain.picture, dict(chain.record), chain.reason, chain.original)


def set_aside_files(store: Store) -> list[tuple[str, Path]]:
    """The EPUBs an undo moved out of a Kindle folder and that lie in ``set_aside\\`` still: name, and where it lies."""
    records = _records(store)
    done = {record["seq"] for record in records if record.get("kind") == "commit"}
    found = [(record["name"], store.set_aside / (record["sha256"] + MAIL_SUFFIX)) for record in records
             if record.get("kind") == "intent" and record.get("op") == "set_aside" and record["seq"] in done
             and _SHA256.fullmatch(str(record["sha256"]))]      # a digest, never a path
    return [(name, path) for name, path in found if path.is_file()]


def kept_bytes(store: Store) -> int:
    """The room the kept first files take."""
    try:
        return sum(path.stat().st_size for path in store.kept.iterdir() if path.is_file())
    except OSError:
        return 0


def kept_original(store: Store, book: Path) -> Path | None:
    """The kept first file of a book that carries a cover this tool put in; None for any other book.

    None when the book was never changed, was put back, or is not the file this tool left. Raises
    ``Refused(kept_changed)`` when the kept file no longer has its bytes. Run under the lock.
    """
    book = Path(book)
    chain = _State.of(_records(store)).chain(book)
    if chain is None or chain.ended or chain.original is None or file_sha256(book) != chain.after:
        return None
    if not _kept_is_whole(store, chain.original, book):
        raise Refused(KEPT_CHANGED)
    return _kept_path(store, chain.original, book)


# ---------------------------------------------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------------------------------------------

def _kind(name: str) -> str:
    low = name.lower()
    if low.endswith(_PICTURES):
        return "picture"
    if low.endswith(_PAGES):
        return "page"
    if low.endswith(_CONTENTS):
        return "contents"
    if low.endswith(_DETAILS):
        return "details"
    return "other"


_CODE_OF = {"picture": PICTURES_CHANGED, "contents": CONTENTS_CHANGED, "details": DETAILS_CHANGED}


def _members(folder: Path) -> dict[str, Path]:
    return {str(path.relative_to(folder)).replace("\\", "/"): path
            for path in sorted(Path(folder).rglob("*")) if path.is_file()}


def _digest(path: Path) -> str:
    return file_sha256(path) or ""


def content_difference(before: Path, after: Path, *, old_cover: bytes | None, new_cover: bytes) -> str | None:
    """How the unpacked book in ``after`` differs from the one in ``before``, the cover apart; None when not.

    Both folders hold the form ``Calibre.unpack`` writes. Every member must be there in both with the same
    bytes, but for pictures: a picture that differs must have been the old cover and be the new one now,
    byte for byte. The stored details (``.opf``, ``.details``) count as details, the contents list and
    the order of the pages (``.ncx``, ``.structure``) as contents, and so does a page whose links differ.
    """
    one, two = _members(before), _members(after)
    for name in sorted(set(one) ^ set(two)):
        return _CODE_OF.get(_kind(name), TEXT_CHANGED)
    for name in sorted(one):
        first, second = one[name].read_bytes(), two[name].read_bytes()
        if first == second:
            continue
        kind = _kind(name)
        if kind == "picture":
            if first != old_cover or second != new_cover:
                return PICTURES_CHANGED
        elif kind == "page":
            return CONTENTS_CHANGED if sorted(_LINK.findall(first)) != sorted(_LINK.findall(second)) else TEXT_CHANGED
        else:
            return _CODE_OF.get(kind, TEXT_CHANGED)
    return None


def _check_copy(calibre: Calibre, original: Path, digest: str, picture: bytes, picture_path: Path,
                folder: Path) -> tuple[str | None, Path | None]:
    """Have Calibre write ``original`` with the picture as its cover, and check what it wrote.

    Returns ``(None, the checked file)``, or ``(a code, None)``. ``digest`` is that of ``original``.
    """
    suffix = original.suffix
    try:
        before = calibre.read(original)
        if not before.opens:
            return NOT_OPENED, None
        if before.cover is None:
            return NO_COVER_TO_REPLACE, None
        written = folder / (secrets.token_hex(8) + suffix)
        refused = calibre.set_cover(original, picture_path, written, _time_limit(original))
        if refused:
            return refused, None
        if not written.is_file():
            return NOT_OPENED, None
        # Read under a name the writer never saw: a title it made from a file's name then shows.
        checked = folder / (secrets.token_hex(8) + suffix)
        os.rename(written, checked)
        made = file_sha256(checked)
        after = calibre.read(checked)
        if file_sha256(original) != digest or file_sha256(checked) != made:
            return COPY_CHANGED, None       # a reader that writes: nothing it said can be used
        if not after.opens:
            return NOT_OPENED, None
        if after.details != before.details:
            return DETAILS_CHANGED, None
        if after.cover != picture:
            return COVER_DEGRADED, None
        one, two = folder / ("a" + secrets.token_hex(4)), folder / ("b" + secrets.token_hex(4))
        one.mkdir()
        two.mkdir()
        limit = _time_limit(original)
        if not calibre.unpack(original, one, limit) or not calibre.unpack(checked, two, limit):
            return NOT_OPENED, None
    except subprocess.TimeoutExpired:
        return TIMEOUT, None
    difference = content_difference(one, two, old_cover=before.cover, new_cover=picture)
    if difference:
        return difference, None
    if file_sha256(original) != digest or file_sha256(checked) != made:
        return COPY_CHANGED, None
    return None, checked


# ---------------------------------------------------------------------------------------------------------------
# Keeping, swapping
# ---------------------------------------------------------------------------------------------------------------

@dataclass
class _File:
    """One file of a book in a change that is being made."""

    path: Path
    before: str | None          # the digest of the live file; None: no file lies there (a book put back that is gone)
    original: str | None        # the chain's first digest; None for an EPUB that came later
    mtime_ns: int
    new_chain: bool = False
    after: str = ""
    size: int = 0
    source: Path | None = None  # the checked file that takes the book's place

    def entry(self) -> dict:
        return {"name": self.path.name, "before": self.before, "after": self.after, "size": self.size,
                "mtime_ns": self.mtime_ns, "original": self.original}


def _kept_path(store: Store, digest: str, path: Path) -> Path:
    return store.kept / (digest + path.suffix.lower())


def _kept_is_whole(store: Store, digest: str, path: Path) -> bool:
    return file_sha256(_kept_path(store, digest, path)) == digest


def _copy_under_digest(source: Path, folder: Path, digest: str, suffix: str, io: Io) -> bool:
    """Copy ``source`` into ``folder`` as ``<digest><suffix>``; False when its bytes are not ``digest``.

    The copy is written through to disk under a name of its own before it gets that name, so a file with
    a digest for a name always holds those bytes.
    """
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (PART_PREFIX + secrets.token_hex(8))
    try:
        if _write_copy(source, part, io) != digest:
            return False
        try:
            io.rename(part, folder / (digest + suffix))
        except FileExistsError:         # kept already, when the file there holds those bytes
            return file_sha256(folder / (digest + suffix)) == digest
        return True
    finally:
        _unlink(part)


def _drop_aside(store: Store, state: _State, aside: Path) -> None:
    """Remove a file moved aside, but only when its bytes are kept or were made by this tool."""
    digest = file_sha256(aside)
    if digest is None:
        return
    name = aside.name[:-len(OLD_SUFFIX)]
    if _kept_is_whole(store, digest, Path(name)) or digest in state.afters:
        _unlink(aside)


def _swap(folder: Path, entry: dict, source: Path, io: Io) -> str | None:
    """Put ``source`` in the place of one file without ever landing on an existing name; a code when not.

    With a code, the book lies under its name as it was and nothing of the swap lies beside it. Raises
    PermissionError when a file of the swap is held and cannot be removed: the change then stays open.
    """
    live = folder / entry["name"]
    new, old = folder / (entry["name"] + NEW_SUFFIX), folder / (entry["name"] + OLD_SUFFIX)
    _unlink(new)
    if _write_copy(source, new, io) != entry["after"]:
        _unlink(new)
        return FILE_CHANGED
    os.utime(new, ns=(entry["mtime_ns"], entry["mtime_ns"]))
    io.step("new_written")
    if entry["before"] is not None or live.exists():
        try:
            _rename_held(io, live, old)
        except PermissionError:
            _unlink(new)
            return FILE_IN_USE
        except (FileExistsError, FileNotFoundError):
            _unlink(new)
            return FILE_CHANGED
        io.step("moved_aside")
        if file_sha256(old) != entry["before"]:
            # Not the file that was read: it goes back under its name, unless that was taken meanwhile.
            with contextlib.suppress(FileExistsError):
                io.rename(old, live)
            _unlink(new)
            return FILE_CHANGED
    try:
        _rename_held(io, new, live)
    except FileExistsError:             # another program wrote the book's name meanwhile: its file stays
        _unlink(new)
        return FILE_CHANGED
    except PermissionError:             # the new file is held: a scanner reads what was just written
        with contextlib.suppress(FileExistsError, FileNotFoundError):
            _rename_held(io, old, live)         # the book gets its name back before anything else
        _unlink(new)
        return FILE_IN_USE
    io.step("moved_in")
    if file_sha256(live) != entry["after"]:
        return FILE_CHANGED
    return None


def _unswap(folder: Path, entry: dict, io: Io) -> bool:
    """Take a swap back: the file moved aside gets the book's name again.

    False when the files are not what the swap left. A file that is held raises PermissionError.
    """
    live = folder / entry["name"]
    new, old = folder / (entry["name"] + NEW_SUFFIX), folder / (entry["name"] + OLD_SUFFIX)
    if file_sha256(old) != entry["before"] or entry["before"] is None:
        return False
    try:
        if file_sha256(live) == entry["after"]:
            _unlink(new)
            _rename_held(io, live, new)
            io.step("moved_aside")
        if live.exists():
            return False
        _rename_held(io, old, live)
    except (FileExistsError, FileNotFoundError):
        return False
    io.step("moved_in")
    _unlink(new)
    return file_sha256(live) == entry["before"]


def _swap_all(store: Store, state: _State, folder: Path, files: list[_File], io: Io) -> tuple[str, int] | None:
    """Swap every file of a book, or none: a file that fails takes the ones before it back.

    Returns None, or the code and the place of the file that failed (0 is the Kindle file). Raises
    ``_LeftOpen`` when a file could not be taken back or tidied at once: the change then stays open.
    """
    swapped: list[dict] = []
    for index, item in enumerate(files):
        entry = item.entry()
        try:
            code, tidy = _swap(folder, entry, item.source, io), True
        except PermissionError:
            code, tidy = FILE_IN_USE, False
        if code:
            for earlier in reversed(swapped):
                try:
                    tidy = _unswap(folder, earlier, io) and tidy
                except PermissionError:
                    tidy = False
            if not tidy:
                raise _LeftOpen
            _drop_aside(store, state, folder / (entry["name"] + OLD_SUFFIX))
            return code, index
        swapped.append(entry)
    return None


def _finish(store: Store, state: _State, folder: Path, entries: list[dict]) -> None:
    """The files moved aside go, and so does anything this tool left beside the book.

    It runs before the line that closes the change is written, so no closed change has a file left beside
    its book: a file moved aside that stayed would refuse every later change of that book. A run broken
    off in between leaves the change open, and the next run does this again.
    """
    for entry in entries:
        _drop_aside(store, state, folder / (entry["name"] + OLD_SUFFIX))
        _unlink(folder / (entry["name"] + NEW_SUFFIX))


# ---------------------------------------------------------------------------------------------------------------
# A cover goes in
# ---------------------------------------------------------------------------------------------------------------

def change(store: Store, book: Path, picture: bytes, *, expected: str | None, calibre: Calibre,
           io: Io | None = None, record: dict | None = None, rehearse: bool = False) -> Outcome:
    """Put ``picture`` (a JPEG that passed the picture rule) into a book: its Kindle file and its EPUB.

    ``expected`` is the digest of the Kindle file as it was looked at (the sheet row's). The file must
    have it, or be what this tool's last change left. ``record`` is kept with the change (the kind of
    cover, the source's digest) and given back by :func:`chosen_cover`.

    ``rehearse`` makes and checks the copies and stops there: the same codes, and nothing is kept,
    swapped or written into the journal. A rehearsal that would have changed the book says ``changed``
    with ``done`` False.

    A file that another program holds gives ``file_in_use``. When the change had begun by then it stays
    open in the journal, and the next run goes on from the files as they lie.
    """
    io = io or Io()
    book = Path(book)
    if book.suffix.lower() != KINDLE_SUFFIX:
        return Outcome(NOT_A_KFX)
    settle(store, io=io)
    try:
        return _change(store, book, picture, expected, calibre, io, record, rehearse)
    except _HELD:
        return Outcome(FILE_IN_USE)


def _change(store: Store, book: Path, picture: bytes, expected: str | None, calibre: Calibre, io: Io,
            record: dict | None, rehearse: bool) -> Outcome:
    state = _State.of(_records(store))
    if state.has_open(book):
        return Outcome(FILE_IN_USE)
    files = _files_to_change(state, book, expected)
    if isinstance(files, str):
        return Outcome(files)
    for index, item in enumerate(files):        # refused before anything is written
        if _units(item.path.name + NEW_SUFFIX) > MAX_NAME:
            return Outcome(NAME_TOO_LONG)
        if not os.access(item.path, os.W_OK):
            return Outcome(READ_ONLY, epub=READ_ONLY if index else None)
    size = sum(item.path.stat().st_size for item in files)
    store.root.mkdir(parents=True, exist_ok=True)
    if (io.free_bytes(store.root) < 2 * size or io.free_bytes(book.parent) < 2 * size
            or io.free_bytes(Path(tempfile.gettempdir())) < TEMP_ROOM * size):
        return Outcome(NO_SPACE)
    for item in files:
        # What a change replaces is kept first. An EPUB that came after the chain began has no original
        # to go back to, and its bytes are kept all the same: the file moved aside can then be removed.
        keep = item.original if item.original is not None else item.before
        if item.original is not None and not item.new_chain:
            if not _kept_is_whole(store, keep, item.path):
                return Outcome(KEPT_CHANGED)
        elif _kept_path(store, keep, item.path).exists():
            if not _kept_is_whole(store, keep, item.path):
                return Outcome(KEPT_CHANGED)
        elif not rehearse:
            if not _copy_under_digest(item.path, store.kept, keep, item.path.suffix.lower(), io):
                return Outcome(FILE_CHANGED)
            io.step("kept_written")

    digest = hashlib.sha256(picture).hexdigest()
    if not rehearse and file_sha256(store.pictures / (digest + ".jpg")) != digest:
        store.pictures.mkdir(parents=True, exist_ok=True)
        (store.pictures / (digest + ".jpg")).write_bytes(picture)
    folder = Path(tempfile.mkdtemp(prefix="cover_file_"))
    try:
        picture_path = folder / (digest + ".jpg")
        picture_path.write_bytes(picture)
        for index, item in enumerate(files):
            original = folder / (secrets.token_hex(8) + item.path.suffix.lower())
            shutil.copyfile(item.path, original)
            if file_sha256(original) != item.before:
                return Outcome(FILE_CHANGED)
            code, checked = _check_copy(calibre, original, item.before, picture, picture_path, folder)
            if code:
                return Outcome(code, epub=code if index else None)
            item.source, item.after, item.size = checked, file_sha256(checked) or "", checked.stat().st_size

        if rehearse:
            return Outcome(CHANGED, epub=CHANGED if len(files) > 1 else None)
        intent = {"kind": "intent", "seq": state.next_seq, "op": "change", "folder": str(book.parent),
                  "picture": digest, "files": [item.entry() for item in files], "record": dict(record or {})}
        _append(store, intent)
        io.step("intent_written")
        failed = _swap_all(store, state, book.parent, files, io)
        if failed:
            _append(store, {"kind": "closed", "seq": intent["seq"], "as": NOT_DONE})
            return Outcome(failed[0], epub=failed[0] if failed[1] else None)
        _finish(store, state, book.parent, intent["files"])
        _append(store, {"kind": "commit", "seq": intent["seq"]})
        io.step("committed")
    finally:
        _remove(folder)
    return Outcome(CHANGED, done=True, epub=CHANGED if len(files) > 1 else None)


def _files_to_change(state: _State, book: Path, expected: str | None) -> list[_File] | str:
    """The book's files as a change finds them, or the code that refuses it."""
    live = file_sha256(book)
    if live is None:
        return FILE_CHANGED
    chain = state.chain(book)
    goes_on = chain is not None and not chain.ended and live == chain.after
    if not goes_on:
        if state.changed_elsewhere(live, book):
            return RENAMED
        if live != expected:
            return FILE_CHANGED
    files = [_File(book, live, chain.original if goes_on else live, book.stat().st_mtime_ns, new_chain=not goes_on)]

    mail = book.with_suffix(MAIL_SUFFIX)
    mail_live = file_sha256(mail) if mail != book else None
    if mail_live is not None:
        mail_chain = state.chain(mail)
        if not goes_on:
            files.append(_File(mail, mail_live, mail_live, mail.stat().st_mtime_ns, new_chain=True))
        elif mail_chain is None or mail_chain.ended:
            files.append(_File(mail, mail_live, None, mail.stat().st_mtime_ns))     # it came after the chain began
        elif mail_live == mail_chain.after:
            files.append(_File(mail, mail_live, mail_chain.original, mail.stat().st_mtime_ns))
        else:
            return FILE_CHANGED
    return files


# ---------------------------------------------------------------------------------------------------------------
# And comes out again
# ---------------------------------------------------------------------------------------------------------------

def put_back(store: Store, book: Path, *, calibre: Calibre, io: Io | None = None, reason: str | None = None) -> Outcome:
    """Withdraw the cover chosen for a book and put its first files back, byte for byte, where that can be done.

    ``reason`` goes into the withdrawal line (``not_a_cover``: what a book site gave was no cover); one
    given at a later try is written then. A file that another program holds gives ``file_in_use``, as
    for :func:`change`. For a book that is back already, an EPUB that still carries the withdrawn cover
    is set aside: the undo before may have had to leave it.
    """
    io = io or Io()
    book = Path(book)
    settle(store, io=io)
    try:
        return _put_back(store, book, calibre, io, reason)
    except _HELD:
        return Outcome(FILE_IN_USE, epub=EPUB_LEFT if book.with_suffix(MAIL_SUFFIX).is_file() else None)


def _put_back(store: Store, book: Path, calibre: Calibre, io: Io, reason: str | None) -> Outcome:
    state = _State.of(_records(store))
    mail = book.with_suffix(MAIL_SUFFIX)
    if state.has_open(book):
        return Outcome(FILE_IN_USE, epub=EPUB_LEFT if mail.is_file() else None)
    chain = state.chain(book)
    if chain is None:
        return Outcome(NOT_CHANGED)
    live = file_sha256(book)
    if chain.ended:
        if live != chain.original:
            return Outcome(FILE_CHANGED)
        # An EPUB that the undo had to leave (read-only, held, or the run was broken off first) is looked at again.
        return Outcome(ALREADY_BACK, epub=_set_aside(store, mail, chain.picture, calibre, io) if mail.is_file()
                       else None)
    if not chain.withdrawn or (reason and reason != chain.reason):
        _append(store, {"kind": "withdrawal", "folder": str(book.parent), "name": book.name, "picture": chain.picture,
                        **({"reason": reason} if reason else {})})
        io.step("withdrawn")
    left = EPUB_LEFT if mail.is_file() else None
    if live == chain.original:
        return Outcome(ALREADY_BACK, epub=left)
    if live is None:
        if _lies_under_another_name(book, chain):
            return Outcome(RENAMED, epub=left)
    elif live != chain.after:
        return Outcome(FILE_CHANGED, epub=left)
    if not _kept_is_whole(store, chain.original, book):
        return Outcome(KEPT_CHANGED, epub=left)

    files = [_File(book, live, chain.original, chain.mtime_ns, after=chain.original,
                   source=_kept_path(store, chain.original, book))]
    mail_chain, mail_live = state.chain(mail), file_sha256(mail)
    mail_code: str | None = None
    if (mail_live is not None and mail_chain is not None and not mail_chain.ended and mail_chain.original is not None
            and mail_live == mail_chain.after and _kept_is_whole(store, mail_chain.original, mail)):
        files.append(_File(mail, mail_live, mail_chain.original, mail_chain.mtime_ns, after=mail_chain.original,
                           source=_kept_path(store, mail_chain.original, mail)))
        mail_code = PUT_BACK
    for index, item in enumerate(files):
        if item.before is not None and not os.access(item.path, os.W_OK):
            return Outcome(READ_ONLY, epub=READ_ONLY if index else left)
        item.size = item.source.stat().st_size

    intent = {"kind": "intent", "seq": state.next_seq, "op": "put_back", "folder": str(book.parent),
              "picture": chain.picture, "files": [item.entry() for item in files]}
    _append(store, intent)
    io.step("intent_written")
    failed = _swap_all(store, state, book.parent, files, io)
    if failed:
        _append(store, {"kind": "closed", "seq": intent["seq"], "as": NOT_DONE})
        return Outcome(failed[0], epub=failed[0] if failed[1] else left)
    _finish(store, state, book.parent, intent["files"])
    _append(store, {"kind": "commit", "seq": intent["seq"]})
    io.step("committed")

    if mail_live is not None and mail_code is None:
        # An EPUB this tool cannot put back (it came after the chain began, or is not the file the change
        # left): it goes only when it carries the cover being undone.
        mail_code = _set_aside(store, mail, chain.picture, calibre, io)
    return Outcome(PUT_BACK, done=True, epub=mail_code)


def _lies_under_another_name(book: Path, chain: _Chain) -> bool:
    """Whether the file this tool left lies in the book's folder under another name."""
    try:
        others = [path for path in book.parent.iterdir()
                  if path.is_file() and path.name != book.name and path.stat().st_size == chain.size]
    except OSError:
        return False
    return any(file_sha256(path) == chain.after for path in others)


def _set_aside(store: Store, mail: Path, picture_digest: str, calibre: Calibre, io: Io) -> str:
    """Move an EPUB that was built with the undone cover out of the Kindle folder; ``epub_left`` when it stays.

    An EPUB that is held (open in a reader) stays for now: the setting aside is left open, and the next run does it.
    """
    try:
        picture = (store.pictures / (picture_digest + ".jpg")).read_bytes()
    except OSError:
        return EPUB_LEFT
    try:
        if calibre.read(mail).cover != picture or not os.access(mail, os.W_OK):
            return EPUB_LEFT
        digest = file_sha256(mail)
        if digest is None:
            return EPUB_LEFT
        state = _State.of(_records(store))
        intent = {"kind": "intent", "seq": state.next_seq, "op": "set_aside", "folder": str(mail.parent),
                  "name": mail.name, "sha256": digest}
        _append(store, intent)
        return SET_ASIDE if _finish_set_aside(store, intent, io) else EPUB_LEFT
    except (subprocess.TimeoutExpired, PermissionError):
        return EPUB_LEFT


def _finish_set_aside(store: Store, intent: dict, io: Io) -> bool:
    """The copy, then the removal, then the commit. The two folders are on different drives: never a rename."""
    mail = Path(intent["folder"]) / intent["name"]
    digest = intent["sha256"]
    target = store.set_aside / (digest + MAIL_SUFFIX)
    live = file_sha256(mail)
    if live is not None and live != digest:
        _append(store, {"kind": "closed", "seq": intent["seq"], "as": "changed"})
        return False
    if file_sha256(target) != digest:
        if live is None or not _copy_under_digest(mail, store.set_aside, digest, MAIL_SUFFIX, io):
            _append(store, {"kind": "closed", "seq": intent["seq"], "as": "changed"})
            return False
    io.step("set_aside_copied")
    if file_sha256(mail) not in (None, digest):         # replaced since it was copied: not this tool's to remove
        _append(store, {"kind": "closed", "seq": intent["seq"], "as": "changed"})
        return False
    _unlink(mail)
    io.step("set_aside_removed")
    _append(store, {"kind": "commit", "seq": intent["seq"]})
    return True


# ---------------------------------------------------------------------------------------------------------------
# What a broken run left
# ---------------------------------------------------------------------------------------------------------------

def settle(store: Store, *, io: Io | None = None) -> list[tuple[str, str]]:
    """Close every change that a broken run left open, by the files as they lie. Run under the lock.

    Returns what became of each, as ``(code, file name)``; the caller prints the codes only. A change
    that meets a file another program holds is ``file_in_use`` and stays open; the others are closed
    all the same.
    """
    io = io or Io()
    _mend(store, io)
    state = _State.of(_records(store))
    settled: list[tuple[str, str]] = []
    for intent in state.open:
        aside = intent["op"] == "set_aside"
        try:
            if aside:
                code = SET_ASIDE if _finish_set_aside(store, intent, io) else FILE_CHANGED
            else:
                code = _settle_swap(store, state, intent, io)
        except _HELD:
            code = FILE_IN_USE
        settled.append((code, intent["name"] if aside else intent["files"][0]["name"]))
    for folder in (store.kept, store.set_aside):
        if folder.is_dir():
            for part in folder.glob(PART_PREFIX + "*"):
                with contextlib.suppress(PermissionError):
                    _unlink(part)
    return settled


def _settle_swap(store: Store, state: _State, intent: dict, io: Io) -> str:
    folder, entries = Path(intent["folder"]), intent["files"]
    for entry in entries:               # a book moved aside whose name is free again gets it back
        live, old = folder / entry["name"], folder / (entry["name"] + OLD_SUFFIX)
        if not live.exists() and entry["before"] is not None and file_sha256(old) == entry["before"]:
            _rename_held(io, old, live)
            io.step("moved_in")
    lie = [file_sha256(folder / entry["name"]) for entry in entries]
    as_before = [found == entry["before"] for found, entry in zip(lie, entries)]
    as_after = [found == entry["after"] for found, entry in zip(lie, entries)]
    done = PUT_BACK if intent["op"] == "put_back" else CHANGED

    if all(as_before):
        outcome, line = NOT_DONE, {"kind": "closed", "seq": intent["seq"], "as": NOT_DONE}
    elif all(as_after):
        outcome, line = done, {"kind": "commit", "seq": intent["seq"]}
    elif intent["op"] == "change" and as_after[0] and all(as_before[1:]) and _unswap(folder, entries[0], io):
        outcome, line = NOT_DONE, {"kind": "closed", "seq": intent["seq"], "as": NOT_DONE}
    elif intent["op"] == "put_back" and as_after[0] and _put_back_the_rest(store, folder, entries, io):
        outcome, line = done, {"kind": "commit", "seq": intent["seq"]}
    else:
        _finish(store, state, folder, entries)
        _append(store, {"kind": "closed", "seq": intent["seq"], "as": "changed"})
        return FILE_CHANGED

    if outcome == done:                 # a crash can take a time stamp and leave the bytes
        for entry in entries:
            path = folder / entry["name"]
            if path.stat().st_mtime_ns != entry["mtime_ns"]:
                os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]))
    _finish(store, state, folder, entries)
    _append(store, line)
    return outcome


def _put_back_the_rest(store: Store, folder: Path, entries: list[dict], io: Io) -> bool:
    """A put back that was broken off after the Kindle file goes on with the EPUB."""
    for entry in entries[1:]:
        path = folder / entry["name"]
        if file_sha256(path) == entry["after"]:
            continue
        kept = _kept_path(store, entry["after"], path)
        if file_sha256(path) != entry["before"] or file_sha256(kept) != entry["after"]:
            return False
        code = _swap(folder, entry, kept, io)
        if code == FILE_IN_USE:
            raise _LeftOpen             # held: the put back goes on at the next run
        if code:
            return False
    return True


def _remove(folder: Path) -> None:
    """Remove a temporary folder. Windows can hold a file for a moment after its process ends."""
    for attempt in range(5):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.2 * (attempt + 1))
