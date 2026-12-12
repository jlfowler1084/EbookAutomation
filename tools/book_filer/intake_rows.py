"""EB-402 Unit 3: one row per source file, with its file facts. No file is changed.

The row list is rebuilt from disk every time, in a fixed order. The hash cache only saves reading a
file again for a listing; the mover never trusts it. The listing ledger records each row id the first
time it is seen.

A row's id is a fixed letter and a hash of the content hash and the path, so it says nothing about the
file and may be printed on a console.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import intake_sources as src
from . import pilot_frame as pf
from . import pilot_key as pk
from .cli_common import RowFault
from .config import LibraryConfig
from .fragments import detect_fragment_sets
from .move import sha256_file
from .taxonomy import Taxonomy
from .textprobe import SUPPORTED_EXTS

FLAG_FRAGMENT = "fragment"
FLAG_SHELVED_COPY = "copy of a shelved file"
FLAG_SAME_BYTES = "same bytes as another unsorted file"
FLAG_FORMAT_NOT_READ = "format not read"
FLAG_OPAQUE = "opaque name"
FLAG_BAD_NAME = "name cannot be encoded"
FILE_FLAGS = (FLAG_FRAGMENT, FLAG_SHELVED_COPY, FLAG_SAME_BYTES, FLAG_FORMAT_NOT_READ, FLAG_OPAQUE, FLAG_BAD_NAME)

STATE_LISTED = "listed"
STATE_MISSING = "source missing"
STATE_UNREADABLE = "source cannot be read"

HASH_CACHE_FILE = "hash_cache.json"
LEDGER_FILE = "listing_ledger.json"


@dataclass(frozen=True)
class Row:
    row_id: str
    source: str  # inbox | review | legacy
    source_root: Path
    path: Path
    content_hash: str  # "" when the file could not be read
    format: str
    size: int
    name_class: str
    flags: tuple[str, ...]
    state: str = STATE_LISTED
    shelved_path: Path | None = None  # the shelved file with the same bytes


@dataclass(frozen=True)
class ShelvedFile:
    path: Path
    content_hash: str


@dataclass(frozen=True)
class RowSet:
    rows: tuple[Row, ...]
    shelved: tuple[ShelvedFile, ...]  # every file under the sections, for names and copies
    other_format: int
    skipped: int


def row_id_for(content_hash: str, relative_path: str) -> str:
    digest = hashlib.sha256(f"{content_hash}\0{relative_path}".encode("utf-8", "surrogatepass")).hexdigest()
    return f"U-{digest[:12]}"


class _Hashes:
    """Hashes cached by path, size and modified time."""

    def __init__(self, path: Path, hasher: Callable[[Path], str]) -> None:
        self.path, self.hasher = path, hasher
        self.old: dict = pk.read_json(path, {})
        self.new: dict = {}

    def of(self, entry: pf.Entry) -> str:
        key = str(entry.path)
        hit = self.old.get(key)
        # no modified time (a file the shelf listing does not stat for it): the size alone cannot vouch
        if hit and entry.mtime_ns and hit[:2] == [entry.size, entry.mtime_ns]:
            digest = hit[2]
        else:
            digest = self.hasher(entry.path)
        self.new[key] = [entry.size, entry.mtime_ns, digest]
        return digest

    def last_known(self, entry: pf.Entry) -> str:
        """For a file that cannot be read now: its hash from the last build, which is kept. A file in
        use for a moment keeps its row id, and so its card."""
        hit = self.old.get(str(entry.path))
        if not hit:
            return ""
        self.new[str(entry.path)] = hit
        return hit[2]

    def save(self) -> None:
        # ASCII: a Windows name may hold a lone surrogate, which UTF-8 cannot write
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.new, sort_keys=True), encoding="ascii")
        os.replace(tmp, self.path)


def _shelved_files(library: LibraryConfig, taxonomy: Taxonomy, hashes: _Hashes) -> tuple[ShelvedFile, ...]:
    out: list[ShelvedFile] = []
    for entry in pf.list_shelves(library.library_root, taxonomy):
        if entry.state == pf.STATE_SKIPPED:
            continue
        try:
            digest = hashes.of(entry)
        except OSError:
            digest = hashes.last_known(entry)  # its name still counts as taken
        out.append(ShelvedFile(entry.path, digest))
    return tuple(out)


def build_rows(
    layout: src.Layout,
    *,
    library: LibraryConfig,
    taxonomy: Taxonomy,
    review_dir: Path,
    now: float,
    hasher: Callable[[Path], str] | None = None,
) -> RowSet:
    hashes = _Hashes(Path(review_dir) / HASH_CACHE_FILE, hasher or sha256_file)
    shelved = _shelved_files(library, taxonomy, hashes)
    on_shelf = {f.content_hash: f.path for f in reversed(shelved) if f.content_hash}

    rows: list[Row] = []
    other = skipped = 0
    for source in layout.sources:
        listing = src.list_source(source)
        other += len(listing.other_paths)
        skipped += listing.skipped
        fragments: set[str] = set()
        everything = [str(e.path) for e in listing.files] + [str(p) for p in listing.other_paths]
        for verdict in detect_fragment_sets(everything):
            fragments.update(verdict.members)
        for entry in sorted(listing.files, key=lambda e: str(e.path).casefold()):
            relative = entry.path.relative_to(library.library_root).as_posix()
            state, content_hash = STATE_LISTED, ""
            try:
                content_hash = hashes.of(entry)
            except FileNotFoundError:
                state = STATE_MISSING
            except OSError:
                state, content_hash = STATE_UNREADABLE, hashes.last_known(entry)
            except Exception as exc:
                raise RowFault(row_id_for("", relative), exc) from exc
            name_class = pf.classify_name(entry.path.stem)
            flags = []
            if str(entry.path) in fragments:
                flags.append(FLAG_FRAGMENT)
            if content_hash in on_shelf:
                flags.append(FLAG_SHELVED_COPY)
            if entry.path.suffix.lower() not in SUPPORTED_EXTS:
                flags.append(FLAG_FORMAT_NOT_READ)
            if name_class == pf.NAME_OPAQUE:
                flags.append(FLAG_OPAQUE)
            if not _encodable(entry.path.name):
                flags.append(FLAG_BAD_NAME)
            rows.append(Row(
                row_id=row_id_for(content_hash, relative), source=source.role, source_root=source.root,
                path=entry.path, content_hash=content_hash, format=entry.path.suffix.lower().lstrip("."),
                size=entry.size, name_class=name_class, flags=tuple(flags), state=state,
                shelved_path=on_shelf.get(content_hash),
            ))

    copies = Counter(r.content_hash for r in rows if r.content_hash)
    rows = [r if copies[r.content_hash] < 2 else _with_flag(r, FLAG_SAME_BYTES) for r in rows]
    if len({r.row_id for r in rows}) != len(rows):
        raise ValueError("row id collision")
    hashes.save()
    _record_first_seen(Path(review_dir) / LEDGER_FILE, rows, now)
    return RowSet(tuple(rows), shelved, other, skipped)


def _encodable(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _with_flag(row: Row, flag: str) -> Row:
    flags = tuple(f for f in FILE_FLAGS if f in row.flags or f == flag)
    return Row(**{**row.__dict__, "flags": flags})


def _record_first_seen(path: Path, rows: list[Row], now: float) -> None:
    ledger = pk.read_json(path) or {"first_build": now, "rows": {}}
    for row in (r for r in rows if r.content_hash):  # a file never read yet has no lasting id
        ledger["rows"].setdefault(row.row_id, {"source": row.source, "first_seen": now})
    pk.write_json(path, ledger)
