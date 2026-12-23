"""EB-366 Unit 5: the pilot's frame, draw and privacy pre-screen.

The frame is the list of files a sample is drawn from. Every directory entry the lister meets gets
exactly one *frame state* and a reason, so the counts always reconcile to the listing:

    hash_error > skipped_by_lister / frame_error > was_trial_control > unsupported_format > settling
              > fragment_member > duplicate > in_frame

(the first that applies wins; a skipped file is never hashed, so it cannot also be a hash error).
``was_trial_control``: the content is a file a trial already sent to the model as a control book. It is
counted in the frame and never sampled, so no key row can have had model output before the seal.

The pilot has its own lister because ``scan._iter_book_files`` has no depth limit, drops hidden,
system and dot files without a note, and never returns files outside ``BOOK_EXTS``. Hashing uses
``move.sha256_file``, which raises: an unreadable file becomes ``hash_error`` and can never join a
duplicate group (``scan._hash_file`` returns an empty hash on error, which would merge them all).

Privacy: nothing in this module logs or prints a file name. Output is counts and row ids only.
The pre-screen is row by row: a blank row is private, there is no way to clear the whole sample at
once, and the local pattern check on names can only make a row private.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import random
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection

from .card import NO_FIT, SHELF_SEP, shelf_values
from .fragments import detect_fragment_sets
from .move import sha256_file
from .pathsafe import sanitize_component
from .reparse import has_reparse_in_ancestry
from .taxonomy import Taxonomy
from .textprobe import SUPPORTED_EXTS

REVIEW_DIR_NAME = "_Needs_Review"

SRC_REVIEW = "review"
SRC_DOWNLOADS = "downloads"
SRC_SHELF = "shelf"
SOURCES = (SRC_DOWNLOADS, SRC_REVIEW, SRC_SHELF)  # also the priority order for "counted under"
_ID_PREFIX = {SRC_REVIEW: "P", SRC_DOWNLOADS: "D", SRC_SHELF: "S"}

STATE_IN_FRAME = "in_frame"
STATE_SKIPPED = "skipped_by_lister"
STATE_UNSUPPORTED = "unsupported_format"
STATE_SETTLING = "settling"
STATE_FRAGMENT = "fragment_member"
STATE_DUPLICATE = "duplicate"
STATE_HASH_ERROR = "hash_error"
STATE_FRAME_ERROR = "frame_error"
STATE_CONTROL = "was_trial_control"
ALL_STATES = (
    STATE_IN_FRAME, STATE_SKIPPED, STATE_FRAME_ERROR, STATE_UNSUPPORTED,
    STATE_SETTLING, STATE_FRAGMENT, STATE_DUPLICATE, STATE_HASH_ERROR, STATE_CONTROL,
)

ROLE_PILOT = "pilot"
ROLE_DEV = "dev"
ROLE_RESERVE = "reserve"
ROLE_KEY = "key"
ROLE_SHELVED = "shelved"

NAME_NAMED = "named"
NAME_OPAQUE = "opaque"

DECISION_CLEARED = "cleared"
DECISION_PRIVATE = "private"
_DECISIONS = ("", DECISION_CLEARED, DECISION_PRIVATE)
_LIBRARY_KINDS = ("book", "paper_or_article", "periodical")
_SHEET_KINDS = _LIBRARY_KINDS + ("non_library_document",)  # the four truth kinds; "cannot_tell" is not a decision
_ROW_ID_SHAPE = re.compile(r"[PDS]-[0-9a-f]{10}")

DEPTH_TOP = "top"  # Downloads: the files directly in the folder
DEPTH_ALL = "all"  # Downloads: those, and the files in every folder below it
DOWNLOADS_DEPTHS = (DEPTH_TOP, DEPTH_ALL)

DEFAULT_SETTLE_S = 600
DEFAULT_PILOT_SIZE = 50
DEFAULT_DEV_SIZE = 15
DEFAULT_BLIND_SIZE = 15
MIN_OPAQUE_BLIND = 5

_HIDDEN, _SYSTEM, _REPARSE = 0x2, 0x4, 0x400
_PARTIAL_SUFFIXES = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".tmp")


class SourceError(RuntimeError):
    """A configured source is missing or cannot be listed. Never treated as an empty source."""

    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source}: {reason}")
        self.source = source
        self.reason = reason


@dataclass
class Entry:
    source: str
    path: Path
    size: int = 0
    mtime_ns: int = 0
    shelf: tuple[str, str] | None = None
    state: str | None = None
    reason: str = ""
    content_hash: str = ""
    also_shelved: bool = False


# =========================================================================== listing
def _file_attrs(entry: os.DirEntry) -> int:
    try:
        return getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        return 0


def _skip_reason(entry: os.DirEntry) -> str | None:
    if entry.name.startswith("."):
        return "dot_name"
    attrs = _file_attrs(entry)
    if attrs & _REPARSE or entry.is_symlink():
        return "reparse_point"
    if attrs & (_HIDDEN | _SYSTEM):
        return "hidden_or_system"
    return None


def _scan_tree(
    root: Path,
    source: str,
    *,
    max_depth: int | None,
    shelf: tuple[str, str] | None = None,
    force_error: str | None = None,
) -> list[Entry]:
    """Depth-first, deterministic, never follows links. Every file, and every directory that is
    *not* descended into, becomes one entry. A directory that is descended into is structure."""
    out: list[Entry] = []
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            if has_reparse_in_ancestry(current):
                out.append(Entry(source, current, state=STATE_SKIPPED, reason="reparse_in_ancestry", shelf=shelf))
                continue
            children = sorted(os.scandir(current), key=lambda e: e.name.casefold())
        except PermissionError:
            out.append(Entry(source, current, state=STATE_SKIPPED, reason="permission_denied", shelf=shelf))
            continue
        except OSError:
            out.append(Entry(source, current, state=STATE_SKIPPED, reason="unreadable_directory", shelf=shelf))
            continue
        subdirs: list[Path] = []
        for child in children:
            path = Path(child.path)
            reason = _skip_reason(child)
            if reason:
                out.append(Entry(source, path, state=STATE_SKIPPED, reason=reason, shelf=shelf))
                continue
            try:
                is_dir = child.is_dir(follow_symlinks=False)
            except OSError:
                out.append(Entry(source, path, state=STATE_SKIPPED, reason="unreadable_entry", shelf=shelf))
                continue
            if is_dir:
                if max_depth is not None and depth >= max_depth:
                    out.append(Entry(source, path, state=STATE_SKIPPED, reason="subdirectory_not_scanned", shelf=shelf))
                else:
                    subdirs.append(path)
                continue
            try:
                st = child.stat(follow_symlinks=False)
            except OSError:
                out.append(Entry(source, path, state=STATE_SKIPPED, reason="unreadable_entry", shelf=shelf))
                continue
            entry = Entry(source, path, size=st.st_size, mtime_ns=st.st_mtime_ns, shelf=shelf)
            if st.st_size == 0:
                entry.state, entry.reason = STATE_SKIPPED, "zero_byte"
            elif force_error:
                entry.state, entry.reason = STATE_FRAME_ERROR, force_error
            out.append(entry)
        stack.extend((sub, depth + 1) for sub in reversed(subdirs))
    return out


def _check_root(root: Path, source: str) -> None:
    if not root.is_dir():
        raise SourceError(source, "missing")
    try:
        if has_reparse_in_ancestry(root):
            raise SourceError(source, "reparse point in path")
        with os.scandir(root):
            pass
    except SourceError:
        raise
    except OSError:
        raise SourceError(source, "cannot be listed") from None


def shelf_folder_map(taxonomy: Taxonomy) -> dict[str, tuple[str, dict[str, str]]]:
    """On-disk (sanitised) folder name -> (section, {sanitised sub name -> subcategory}).

    ``sanitize_component`` turns a slash into " - ", so the two subcategories that contain one
    have a different name on disk than in the taxonomy.
    """
    mapping: dict[str, tuple[str, dict[str, str]]] = {}
    for section, subs in taxonomy.sections.items():
        key = sanitize_component(section).casefold()
        if key in mapping:
            raise ValueError("two sections share a sanitised folder name")
        sub_map: dict[str, str] = {}
        for sub in subs:
            sk = sanitize_component(sub).casefold()
            if sk in sub_map:
                raise ValueError("two subcategories share a sanitised folder name")
            sub_map[sk] = sub
        mapping[key] = (section, sub_map)
    return mapping


def list_shelves(library_root: Path, taxonomy: Taxonomy) -> list[Entry]:
    """Shelved books: the first two folder names under the library root, mapped to the taxonomy.

    Legacy top-level folders, operational folders and ``_eb87_verify`` are not shelves and are not
    listed. A folder under a section that maps to no subcategory, and a file directly under a
    section, are ``frame_error`` entries (reported, never silently dropped).
    """
    _check_root(library_root, SRC_SHELF)
    mapping = shelf_folder_map(taxonomy)
    out: list[Entry] = []
    for top in sorted(os.scandir(library_root), key=lambda e: e.name.casefold()):
        hit = mapping.get(top.name.casefold())
        if hit is None or not top.is_dir(follow_symlinks=False) or _skip_reason(top):
            continue
        section, subs = hit
        for child in sorted(os.scandir(top.path), key=lambda e: e.name.casefold()):
            path = Path(child.path)
            reason = _skip_reason(child)
            if reason:
                out.append(Entry(SRC_SHELF, path, state=STATE_SKIPPED, reason=reason))
                continue
            if not child.is_dir(follow_symlinks=False):
                size = child.stat(follow_symlinks=False).st_size
                out.append(Entry(SRC_SHELF, path, size=size, state=STATE_FRAME_ERROR, reason="file_outside_subcategory"))
                continue
            sub = subs.get(child.name.casefold())
            if sub is None:
                out.extend(_scan_tree(path, SRC_SHELF, max_depth=None, force_error="unmapped_subcategory"))
            else:
                out.extend(_scan_tree(path, SRC_SHELF, max_depth=None, shelf=(section, sub)))
    return out


def list_sources(
    library_root: Path, downloads_dir: Path, taxonomy: Taxonomy, *, downloads_depth: str = DEPTH_TOP
) -> list[Entry]:
    """``downloads_depth``: ``DEPTH_TOP`` lists the files directly in Downloads and reports each folder as not
    scanned; ``DEPTH_ALL`` goes all the way down, for a folder where each download sits in a folder of its own."""
    if downloads_depth not in DOWNLOADS_DEPTHS:
        raise ValueError("unknown Downloads depth")
    review = library_root / REVIEW_DIR_NAME
    _check_root(review, SRC_REVIEW)
    _check_root(downloads_dir, SRC_DOWNLOADS)
    entries = _scan_tree(review, SRC_REVIEW, max_depth=None)
    entries += _scan_tree(downloads_dir, SRC_DOWNLOADS, max_depth=0 if downloads_depth == DEPTH_TOP else None)
    entries += list_shelves(library_root, taxonomy)
    return entries


# =========================================================================== classification
def _effective_ext(name: str) -> tuple[str, bool]:
    lowered = name.lower()
    for suffix in _PARTIAL_SUFFIXES:
        if lowered.endswith(suffix):
            return Path(lowered[: -len(suffix)]).suffix, True
    return Path(lowered).suffix, False


def classify_entries(
    entries: list[Entry],
    *,
    now: float,
    settle_s: int = DEFAULT_SETTLE_S,
    hasher: Callable[[Path], str] = sha256_file,
    control_hashes: Collection[str] = (),
) -> None:
    """Give every entry exactly one state, by the precedence in the module docstring.
    ``control_hashes``: content hashes of files a trial used as control books (compared by content, so a copy under
    another name is caught)."""
    ordered = sorted(entries, key=lambda e: (e.source, str(e.path).casefold()))

    for e in ordered:  # hash everything the lister did not already set aside
        if e.state is None:
            try:
                e.content_hash = hasher(e.path)
            except (OSError, ValueError):
                e.state, e.reason = STATE_HASH_ERROR, "unreadable"
    controls = set(control_hashes)
    for e in ordered:
        if e.state is None and e.content_hash in controls:
            e.state, e.reason = STATE_CONTROL, "content_was_a_trial_control"

    fragment_members: set[str] = set()
    for source in SOURCES:
        paths = [str(e.path) for e in ordered if e.source == source and e.state is None]
        for verdict in detect_fragment_sets(paths):
            fragment_members.update(verdict.members)

    for e in ordered:
        if e.state is not None:
            continue
        ext, partial = _effective_ext(e.path.name)
        if ext not in SUPPORTED_EXTS:
            e.state, e.reason = STATE_UNSUPPORTED, f"extension {ext or '(none)'}"
        elif e.source == SRC_DOWNLOADS and partial:
            e.state, e.reason = STATE_SETTLING, "partial_download"
        elif e.source == SRC_DOWNLOADS and now - e.mtime_ns / 1e9 < settle_s:
            e.state, e.reason = STATE_SETTLING, "modified_recently"
        elif str(e.path) in fragment_members:
            e.state, e.reason = STATE_FRAGMENT, "part_of_a_split_work"

    candidates = [e for e in ordered if e.state is None]
    by_hash: dict[str, dict[str, list[Entry]]] = {}
    for e in candidates:
        by_hash.setdefault(e.content_hash, {}).setdefault(e.source, []).append(e)
    for groups in by_hash.values():
        shelved = bool(groups.get(SRC_SHELF))
        winner_exists_in_downloads = bool(groups.get(SRC_DOWNLOADS))
        for source in SOURCES:
            members = groups.get(source, [])
            for i, e in enumerate(members):
                if source == SRC_REVIEW and winner_exists_in_downloads:
                    e.state, e.reason = STATE_DUPLICATE, "counted_under_downloads"
                elif i > 0:
                    e.state, e.reason = STATE_DUPLICATE, "same_content_earlier_in_source"
                else:
                    e.state = STATE_IN_FRAME
                    e.also_shelved = shelved and source != SRC_SHELF
    for e in candidates:
        if e.state is None:  # defensive: every entry must end in a state
            e.state = STATE_IN_FRAME


def state_counts(entries: list[Entry]) -> dict[str, dict[str, int]]:
    counts = {s: {st: 0 for st in ALL_STATES} for s in SOURCES}
    for e in entries:
        counts[e.source][e.state or "unclassified"] = counts[e.source].get(e.state or "unclassified", 0) + 1
    return counts


# =========================================================================== names and strata
_GENERIC_WORDS = frozenset(
    "scan scans scanned scanner img image doc docs document documents file files download downloads "
    "untitled copy new page pages pdf epub final version draft temp tmp print output export book ebook".split()
)
_HEXLIKE = re.compile(r"[0-9a-f]{8,}")
_PERSONAL_WORDS = frozenset(
    "resume cv invoice receipt statement tax w2 w4 1099 passport license licence insurance mortgage lease "
    "contract medical bank payslip paystub visa birth certificate ssn court divorce will deed claim "
    "estimate bill diagnosis prescription lab results transcript".split()
)


def classify_name(stem: str) -> str:
    """'named' when the file name reads like a title or author, 'opaque' when it does not.

    This only steers the draw; the answer key records the true name quality.
    """
    s = unicodedata.normalize("NFKC", stem).casefold()
    tokens = [t for t in re.split(r"[\W_]+", s) if t]
    letters = sum(ch.isalpha() for ch in s)
    digits = sum(ch.isdigit() for ch in s)
    if not tokens or letters == 0 or digits > letters:
        return NAME_OPAQUE
    words = [t for t in tokens if t.isalpha() and len(t) >= 3 and t not in _GENERIC_WORDS and not _HEXLIKE.fullmatch(t)]
    if len(words) >= 2 or any(len(w) >= 8 for w in words):
        return NAME_NAMED
    return NAME_OPAQUE


def looks_personal(stem: str) -> bool:
    """Name-pattern check for personal-document words. It can only make a row private."""
    tokens = {t for t in re.split(r"[\W_]+", unicodedata.normalize("NFKC", stem).casefold()) if t}
    return bool(tokens & _PERSONAL_WORDS)


# =========================================================================== rows and the draw
def row_id_for(source: str, content_hash: str) -> str:
    return f"{_ID_PREFIX[source]}-{content_hash[:10]}"


def make_rows(entries: list[Entry]) -> list[dict]:
    rows: list[dict] = []
    seen: set[str] = set()
    for e in sorted(entries, key=lambda e: (e.source, str(e.path).casefold())):
        if e.state != STATE_IN_FRAME:
            continue
        rid = row_id_for(e.source, e.content_hash)
        if rid in seen:
            raise ValueError("row id collision")
        seen.add(rid)
        rows.append(
            {
                "row_id": rid,
                "source": e.source,
                "role": ROLE_KEY if e.source == SRC_DOWNLOADS else (ROLE_SHELVED if e.source == SRC_SHELF else None),
                "content_hash": e.content_hash,
                "path": str(e.path),
                "size": e.size,
                "format": e.path.suffix.lower().lstrip("."),
                "name_class": classify_name(e.path.stem),
                "shelf": list(e.shelf) if e.shelf else None,
                "also_shelved": e.also_shelved,
                "stratum": None,
                "order": None,
            }
        )
    return rows


def allocate(n: int, sizes: dict[str, int]) -> dict[str, int]:
    """Proportional allocation by largest remainder, capped at each stratum's size. Deterministic."""
    keys = sorted(sizes)
    total = sum(sizes.values())
    n = min(n, total)
    if n <= 0 or total == 0:
        return {k: 0 for k in keys}
    quotas = {k: n * sizes[k] / total for k in keys}
    alloc = {k: min(int(quotas[k]), sizes[k]) for k in keys}
    remaining = n - sum(alloc.values())
    while remaining > 0:
        progressed = False
        for k in sorted(keys, key=lambda k: (-(quotas[k] - int(quotas[k])), k)):
            if remaining and alloc[k] < sizes[k]:
                alloc[k] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break
    return alloc


def draw_sample(
    rows: list[dict], *, seed: int, pilot_size: int = DEFAULT_PILOT_SIZE, dev_size: int = DEFAULT_DEV_SIZE
) -> dict:
    """Seeded shuffle within strata (format x name class); proportional allocation.

    In each stratum's recorded order the first rows are pilot rows, the next development rows, and
    the rest reserve. A further draw takes the next rows in the same order.
    """
    review = [r for r in rows if r["source"] == SRC_REVIEW]
    strata: dict[str, list[dict]] = {}
    for r in review:
        strata.setdefault(f"{r['format']}-{r['name_class']}", []).append(r)
    sizes = {k: len(v) for k, v in strata.items()}
    pilot_alloc = allocate(pilot_size, sizes)
    dev_alloc = allocate(dev_size, {k: sizes[k] - pilot_alloc[k] for k in sizes})

    record: dict[str, dict] = {}
    for key in sorted(strata):
        ids = sorted(r["row_id"] for r in strata[key])
        random.Random(f"{seed}|{key}").shuffle(ids)
        record[key] = {"order": ids, "pilot": pilot_alloc[key], "dev": dev_alloc[key]}
        by_id = {r["row_id"]: r for r in strata[key]}
        for i, rid in enumerate(ids):
            row = by_id[rid]
            row["stratum"], row["order"] = key, i
            if i < pilot_alloc[key]:
                row["role"] = ROLE_PILOT
            elif i < pilot_alloc[key] + dev_alloc[key]:
                row["role"] = ROLE_DEV
            else:
                row["role"] = ROLE_RESERVE
    return record


def draw_downloads(rows: list[dict], *, seed: int, sample_size: int | None) -> dict:
    """With no sample size every in-frame Downloads row stays a key row, and nothing is recorded.

    With one, Downloads is drawn the way the review pile is: a seeded shuffle within strata (format x name
    class) and a proportional allocation. In each stratum's recorded order the first rows are key rows and
    the rest are held in reserve. A reserve row is never on the sheet, in the key or in the run.
    """
    if sample_size is None:
        return {}
    if sample_size < 1:
        raise ValueError("a Downloads sample needs at least one row")
    strata: dict[str, list[dict]] = {}
    for r in rows:
        if r["source"] == SRC_DOWNLOADS:
            strata.setdefault(f"{r['format']}-{r['name_class']}", []).append(r)
    alloc = allocate(sample_size, {k: len(v) for k, v in strata.items()})
    record: dict[str, dict] = {}
    for key in sorted(strata):
        ids = sorted(r["row_id"] for r in strata[key])
        random.Random(f"{seed}|downloads|{key}").shuffle(ids)
        record[key] = {"order": ids, "key": alloc[key]}
        by_id = {r["row_id"]: r for r in strata[key]}
        for i, rid in enumerate(ids):
            row = by_id[rid]
            row["stratum"], row["order"] = key, i
            row["role"] = ROLE_KEY if i < alloc[key] else ROLE_RESERVE
    return record


def further_rows(manifest: dict, n: int = DEFAULT_PILOT_SIZE) -> list[str]:
    """The next ``n`` reserve rows, allocated proportionally and taken in each stratum's order."""
    reserve_by_stratum: dict[str, list[str]] = {}
    for key, rec in manifest["strata"].items():
        taken = rec["pilot"] + rec["dev"]
        reserve_by_stratum[key] = rec["order"][taken:]
    alloc = allocate(n, {k: len(v) for k, v in reserve_by_stratum.items()})
    out: list[str] = []
    for key in sorted(reserve_by_stratum):
        out.extend(reserve_by_stratum[key][: alloc[key]])
    return sorted(out)


# =========================================================================== manifest
_VOLATILE_KEYS = ("provenance", "created_at")


def build_manifest(
    entries: list[Entry],
    *,
    seed: int,
    pilot_size: int,
    dev_size: int,
    downloads_depth: str = DEPTH_TOP,
    downloads_sample: int | None = None,
    provenance: dict | None = None,
) -> dict:
    """``downloads_depth`` is recorded as the depth the entries were listed at. ``downloads_sample``: see
    ``draw_downloads``."""
    rows = make_rows(entries)
    strata = draw_sample(rows, seed=seed, pilot_size=pilot_size, dev_size=dev_size)
    downloads_strata = draw_downloads(rows, seed=seed, sample_size=downloads_sample)
    counts = state_counts(entries)
    listed = len(entries)
    if sum(sum(c.values()) for c in counts.values()) != listed:
        raise ValueError("frame counts do not reconcile to the listing")
    return {
        "schema": 1,
        "seed": seed,
        "pilot_size": pilot_size,
        "dev_size": dev_size,
        "listing_total": listed,
        "counts": counts,
        "downloads_also_shelved": sum(1 for r in rows if r["source"] == SRC_DOWNLOADS and r["also_shelved"]),
        "downloads": {
            "depth": downloads_depth,
            "sample_size": downloads_sample,
            "in_frame": sum(1 for r in rows if r["source"] == SRC_DOWNLOADS),
            "strata": downloads_strata,
        },
        "strata": strata,
        "rows": sorted(rows, key=lambda r: r["row_id"]),
        "entries": [
            {"source": e.source, "path": str(e.path), "state": e.state, "reason": e.reason}
            for e in sorted(entries, key=lambda e: (e.source, str(e.path).casefold()))
        ],
        "provenance": provenance or {},
    }


def canonical_manifest(manifest: dict) -> str:
    stable = {k: v for k, v in manifest.items() if k not in _VOLATILE_KEYS}
    return json.dumps(stable, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def manifest_digest(manifest: dict) -> str:
    return hashlib.sha256(canonical_manifest(manifest).encode("utf-8")).hexdigest()


def key_rows(manifest: dict) -> list[dict]:
    return [r for r in manifest["rows"] if r["role"] in (ROLE_PILOT, ROLE_KEY)]


def sheet_rows(manifest: dict) -> list[dict]:
    return [r for r in manifest["rows"] if r["role"] in (ROLE_PILOT, ROLE_KEY, ROLE_DEV)]


# =========================================================================== pre-screen
SHEET_COLUMNS = ["row_id", "role", "path", "size_bytes", "pages", "name_class", "premarked", "decision", "kind", "shelf"]


def write_prescreen_sheet(path: Path, manifest: dict, pages_fn: Callable[[Path], int]) -> int:
    """One line per key row and development row. Returns the number of rows written."""
    rows = sheet_rows(manifest)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(SHEET_COLUMNS)
        for r in sorted(rows, key=lambda r: (r["role"], r["row_id"])):
            premark = looks_personal(Path(r["path"]).stem)
            writer.writerow(
                [
                    r["row_id"], r["role"], r["path"], r["size"], pages_fn(Path(r["path"])), r["name_class"],
                    "name-pattern" if premark else "", DECISION_PRIVATE if premark else "", "", "",
                ]
            )
    os.replace(tmp, path)
    return len(rows)


@dataclass(frozen=True)
class PrescreenResult:
    decisions: dict[str, dict]
    errors: tuple[tuple[str, str], ...]  # (row_id, code); row ids and fixed codes only

    @property
    def ok(self) -> bool:
        return not self.errors


class SheetLine(dict):
    """One sheet row; ``number`` is its line in the file, for messages that must not quote cells."""

    number: int = 0


def read_prescreen_sheet(path: Path) -> list[dict]:
    # errors="replace": a copy Excel saved as ANSI still imports (only the path column can hold such bytes)
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = []
        for row in reader:
            line = SheetLine(row)
            line.number = reader.line_num
            rows.append(line)
        return rows


def _ref(rid: str, line: dict, index: int) -> str:
    """What may be printed about a sheet row: its id when that has the id shape, else its line number."""
    return rid if _ROW_ID_SHAPE.fullmatch(rid) else f"line {getattr(line, 'number', 0) or index + 2}"


def apply_prescreen(manifest: dict, sheet: list[dict], taxonomy: Taxonomy) -> PrescreenResult:
    """Validate Joe's decisions. A blank is private and pending; nothing can clear a row in bulk."""
    expected = {r["row_id"] for r in sheet_rows(manifest)}
    valid_shelves = set(shelf_values(taxonomy))
    errors: list[tuple[str, str]] = []
    decisions: dict[str, dict] = {}
    seen: set[str] = set()
    for index, line in enumerate(sheet):
        rid = (line.get("row_id") or "").strip()
        ref = _ref(rid, line, index)
        if rid in seen:
            errors.append((ref, "duplicate_row"))
            continue
        seen.add(rid)
        if rid not in expected:
            errors.append((ref, "unknown_row"))
            continue
        decision = (line.get("decision") or "").strip().lower()
        kind = (line.get("kind") or "").strip()
        shelf = (line.get("shelf") or "").strip()
        if decision not in _DECISIONS:
            errors.append((rid, "unknown_decision"))
            continue
        entry = {"decision": decision or DECISION_PRIVATE, "pending": decision == "", "kind": "", "shelf": ""}
        if decision != DECISION_CLEARED:
            if kind and kind not in _SHEET_KINDS:
                errors.append((rid, "unknown_kind"))
                continue
            if kind in _LIBRARY_KINDS:
                if not shelf:
                    errors.append((rid, "shelf_required"))
                    continue
                if shelf not in valid_shelves:
                    errors.append((rid, "unknown_shelf"))
                    continue
                entry["shelf"] = shelf
            entry["kind"] = kind
            if decision == DECISION_PRIVATE and not kind:
                entry["pending"] = True  # private, but its kind is still to be given
        decisions[rid] = entry
    for rid in sorted(expected - seen):  # rows missing from the sheet are blank: private and pending
        decisions[rid] = {"decision": DECISION_PRIVATE, "pending": True, "kind": "", "shelf": ""}
    return PrescreenResult(decisions, tuple(sorted(errors)))


def cleared_rows(manifest: dict, decisions: dict[str, dict]) -> list[dict]:
    """The list handed to the second reader: row id and path, cleared rows only."""
    out = [
        {"row_id": r["row_id"], "path": r["path"]}
        for r in sheet_rows(manifest)
        if decisions.get(r["row_id"], {}).get("decision") == DECISION_CLEARED
    ]
    return sorted(out, key=lambda r: r["row_id"])


def pick_blind_labels(
    manifest: dict, decisions: dict[str, dict], *, seed: int, n: int = DEFAULT_BLIND_SIZE, min_opaque: int = MIN_OPAQUE_BLIND
) -> list[str]:
    """About ``n`` cleared key rows by seed, at least ``min_opaque`` of them opaque-named when that many exist."""
    pool = [
        r for r in key_rows(manifest) if decisions.get(r["row_id"], {}).get("decision") == DECISION_CLEARED
    ]
    rng = random.Random(f"{seed}|blind")
    opaque = sorted(r["row_id"] for r in pool if r["name_class"] == NAME_OPAQUE)
    rest = sorted(r["row_id"] for r in pool if r["name_class"] != NAME_OPAQUE)
    rng.shuffle(opaque)
    rng.shuffle(rest)
    picked = opaque[:min_opaque]
    leftovers = opaque[min_opaque:] + rest
    rng.shuffle(leftovers)
    picked += leftovers[: max(0, n - len(picked))]
    return sorted(picked[:n] if len(picked) > n else picked)
