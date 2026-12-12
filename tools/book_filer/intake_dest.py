"""EB-402 Unit 5: the one destination function.

The sheet uses it now; the decision commands and the mover's check use it later. It gives the folder
and the file name exactly as they will be on disk, or a refusal. It reads nothing and changes nothing:
the caller says which names are taken.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .pathsafe import build_base_name, compute_shelf_path, sanitize_component

ROUTE_BOOK = "book"
ROUTE_DOCUMENT = "document"
ROUTE_DUPLICATE = "duplicate"
DUPLICATES_DIR = "_Duplicates_Pending"

FLAG_SHORTENED = "name shortened"
FLAG_IN_USE = "name in use"

REFUSED_TOO_LONG = "path too long"
REFUSED_BAD_NAME = "name not usable"
REFUSED_OUTSIDE = "outside its folder"

_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


@dataclass(frozen=True)
class Roots:
    library_root: Path
    documents_dir: Path
    max_path_length: int


@dataclass(frozen=True)
class Destination:
    folder: Path | None = None
    name: str = ""
    flags: tuple[str, ...] = ()
    refusal: str = ""


def clean(part: str) -> str:
    """One path segment that can exist on Windows: no control or format characters, no device name."""
    spaced = "".join(" " if ch.isspace() else ch for ch in part)
    visible = "".join(ch for ch in spaced if unicodedata.category(ch) not in ("Cc", "Cf", "Cs"))
    out = sanitize_component(visible)
    # "nul .txt" is a device name to Windows too, and sanitize_component does not see it
    if out.split(".")[0].strip().upper() in _DEVICE_NAMES:
        out = f"_{out}"
    return out


def mark_for(content_hash: str) -> str:
    return f"sha {content_hash[:8]}"


def destination(
    route: str,
    *,
    roots: Roots,
    content_hash: str,
    ext: str,
    taken: Callable[[Path, str], bool],
    shelf: tuple[str, str] | None = None,
    author: str = "",
    title: str = "",
    year: int | None = None,
    name: str = "",
    typed: bool = False,
    relative: str = "",
) -> Destination:
    """``taken(folder, file_name)``: a different file holds that name, compared without regard to case.

    A book is named from ``title`` (with ``author`` and ``year``) or, when there is no title, from
    ``name``: a fallback name, or one Joe typed (``typed``). A document keeps its own ``name``. A
    duplicate keeps its path ``relative`` to its source.
    """
    if typed and _climbs_or_empty(name):
        return Destination(refusal=REFUSED_BAD_NAME)
    if typed and ext and name.lower().endswith(ext.lower()):  # every other caller passes a stem
        name = name[: -len(ext)]
    mark = mark_for(content_hash)

    if route == ROUTE_BOOK and title and not typed:
        if shelf is None:
            return Destination(refusal=REFUSED_BAD_NAME)
        return _named_from_fields(roots, shelf, clean(author or "Unknown"), clean(title), year, mark, ext, taken)

    if route == ROUTE_BOOK:
        if shelf is None:
            return Destination(refusal=REFUSED_BAD_NAME)
        leading = name.split(" - ", 1)[0] if typed and " - " in name else author
        folder = roots.library_root / clean(shelf[0]) / clean(shelf[1]) / clean(leading or "Unknown")
        root, stem, suffix = roots.library_root, clean(name), ext
        may_shorten = not typed
    elif route == ROUTE_DOCUMENT:
        folder = root = roots.documents_dir
        stem, suffix, may_shorten = clean(name), ext, False
    elif route == ROUTE_DUPLICATE:
        parts = [p for p in re.split(r"[/\\]", relative) if p.strip(". ")]
        if not parts:
            return Destination(refusal=REFUSED_BAD_NAME)
        folder = roots.library_root / DUPLICATES_DIR
        for part in parts[:-1]:
            folder /= clean(part)
        last = Path(clean(parts[-1]))
        root, stem, suffix, may_shorten = roots.library_root / DUPLICATES_DIR, last.stem, last.suffix, False
    else:
        raise ValueError("unknown route")

    flags: list[str] = []
    file_name, shortened = _fit(folder, stem, "", suffix, roots.max_path_length, may_shorten)
    if taken(folder, file_name):
        file_name, shortened = _fit(folder, stem, f" [{mark}]", suffix, roots.max_path_length, may_shorten)
        flags.append(FLAG_IN_USE)
    if shortened:
        flags.insert(0, FLAG_SHORTENED)
    return _checked(folder, file_name, root, roots.max_path_length, tuple(flags))


def _climbs_or_empty(name: str) -> bool:
    parts = [p.strip() for p in re.split(r"[/\\]", name)]
    return not name.strip(". /\\") or any(p in (".", "..") for p in parts)


def _fit(folder: Path, stem: str, tail: str, suffix: str, limit: int, may_shorten: bool) -> tuple[str, bool]:
    name = f"{stem}{tail}{suffix}"
    over = len(str(folder / name)) - limit
    if over <= 0 or not may_shorten:
        return name, False
    short = stem[: max(8, len(stem) - over - 1)].rstrip() + "…"
    return f"{short}{tail}{suffix}", True


def _named_from_fields(roots: Roots, shelf: tuple[str, str], author: str, title: str, year: int | None,
                       mark: str, ext: str, taken: Callable[[Path, str], bool]) -> Destination:
    section, sub = clean(shelf[0]), clean(shelf[1])

    def build(disambiguator: str | None) -> tuple[Path, bool]:
        path = compute_shelf_path(roots.library_root, section, sub, author, title, ext, year=year,
                                  disambiguator=disambiguator, max_path_length=roots.max_path_length)
        whole = f"{build_base_name(author, title, year, disambiguator=disambiguator)}{ext}"
        return path, path.name != whole

    path, shortened = build(None)
    flags: list[str] = []
    if taken(path.parent, path.name):
        path, shortened = build(mark)
        flags.append(FLAG_IN_USE)
    if shortened:
        flags.insert(0, FLAG_SHORTENED)
    return _checked(path.parent, path.name, roots.library_root, roots.max_path_length, tuple(flags))


def _checked(folder: Path, name: str, root: Path, limit: int, flags: tuple[str, ...]) -> Destination:
    if len(str(folder / name)) > limit:
        return Destination(refusal=REFUSED_TOO_LONG)
    if root.resolve() not in (folder / name).resolve().parents:
        return Destination(refusal=REFUSED_OUTSIDE)
    return Destination(folder, name, flags)
