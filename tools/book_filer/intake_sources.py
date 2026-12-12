"""EB-402 Unit 1: which folders are sources, and which files in them are books.

Sources are the review pile, the inbox with its subfolders, and the legacy folders: every top-level
folder of the library that is not a taxonomy section, not an operational folder, not excluded from
scans and does not start with an underscore. A settings list of legacy folders replaces that rule.

A source that is missing, cannot be listed or is reached through a junction stops the command. It is
never read as an empty source.
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import pilot_frame as pf
from .config import LibraryConfig
from .scan import BOOK_EXTS
from .taxonomy import Taxonomy

ROLE_INBOX = "inbox"
ROLE_REVIEW = "review"
ROLE_LEGACY = "legacy"
SOURCE_ROLES = (ROLE_INBOX, ROLE_REVIEW, ROLE_LEGACY)  # also the order rows are listed and asked in
ROLE_SECTION = "section"
ROLE_OPERATIONAL = "operational"
ROLE_EXCLUDED = "excluded"
ROLE_OTHER = "other"  # a top-level folder treated as nothing; counted so a wrong guess is seen

INBOX_DIR_NAME = "_Inbox"
_ROLE_LIBRARY = "library"


@dataclass(frozen=True)
class Source:
    role: str
    root: Path


@dataclass(frozen=True)
class Layout:
    sources: tuple[Source, ...]
    counts: dict[str, int]  # top-level folders per role


@dataclass(frozen=True)
class Listing:
    source: Source
    files: tuple[pf.Entry, ...]  # recognised book formats
    other_paths: tuple[Path, ...]  # files of any other format: never rows, but they mark fragment folders
    skipped: int  # hidden, system, dot-named, empty or unreadable entries


def find_sources(library: LibraryConfig, taxonomy: Taxonomy, legacy_folders: tuple[str, ...] | None = None) -> Layout:
    root = library.library_root
    pf._check_root(root, _ROLE_LIBRARY)  # noqa: SLF001 - same package
    sections = set(pf.shelf_folder_map(taxonomy))
    operational = {n.casefold() for n in library.operational_folders}
    excluded = {n.casefold() for n in library.scan_exclude}
    review, inbox = pf.REVIEW_DIR_NAME.casefold(), INBOX_DIR_NAME.casefold()
    listed = None if legacy_folders is None else {n.casefold() for n in legacy_folders}

    counts: Counter[str] = Counter()
    legacy: list[Path] = []
    seen: set[str] = set()
    with os.scandir(root) as children:
        entries = sorted(children, key=lambda e: e.name.casefold())
    for child in entries:
        try:
            if not child.is_dir():  # follows a link on purpose: a linked folder must be seen, then refused
                continue
        except OSError:
            counts[ROLE_OTHER] += 1
            continue
        key = child.name.casefold()
        seen.add(key)
        if key == review:
            role = ROLE_REVIEW
        elif key == inbox:
            role = ROLE_INBOX
        elif key in sections:
            role = ROLE_SECTION
        elif listed is not None and key in listed:
            role = ROLE_LEGACY
        elif key in operational:
            role = ROLE_OPERATIONAL
        elif key in excluded:
            role = ROLE_EXCLUDED
        elif listed is not None or key.startswith("_") or pf._skip_reason(child) in ("dot_name", "hidden_or_system"):  # noqa: SLF001
            role = ROLE_OTHER
        else:
            role = ROLE_LEGACY
        counts[role] += 1
        if role == ROLE_LEGACY:
            legacy.append(Path(child.path))

    if listed is not None:
        reserved = sections | {review, inbox}
        if listed & reserved:
            raise pf.SourceError(ROLE_LEGACY, "a listed name is not a legacy folder")
        if listed - seen:
            raise pf.SourceError(ROLE_LEGACY, "missing")

    sources = [Source(ROLE_INBOX, root / INBOX_DIR_NAME), Source(ROLE_REVIEW, root / pf.REVIEW_DIR_NAME)]
    sources += [Source(ROLE_LEGACY, path) for path in legacy]
    for source in sources:
        pf._check_root(source.root, source.role)  # noqa: SLF001
    return Layout(tuple(sources), {r: counts[r] for r in (*SOURCE_ROLES, ROLE_SECTION, ROLE_OPERATIONAL,
                                                           ROLE_EXCLUDED, ROLE_OTHER)})


def list_source(source: Source) -> Listing:
    """Every file under one source, split into recognised books and the rest. Reads no file."""
    files: list[pf.Entry] = []
    other: list[Path] = []
    skipped = 0
    for entry in pf._scan_tree(source.root, source.role, max_depth=None):  # noqa: SLF001
        if entry.state == pf.STATE_SKIPPED:
            skipped += 1
        elif entry.path.suffix.lower() in BOOK_EXTS:
            files.append(entry)
        else:
            other.append(entry.path)
    return Listing(source, tuple(files), tuple(other), skipped)
