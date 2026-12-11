"""Completion and format gating for staged downloads (EB-401).

A downloader writes incrementally, so a directory listing alone cannot tell a
finished book from a partially written one. This module decides, from a filename
plus the caller-supplied size/mtime/magic bytes, whether a file is finished,
what format it actually is, and what should happen to it.

No filesystem access — the caller reads the bytes and the stat fields. Mirrors
``dedup.py``, so every branch here is unit-testable without a disk.

Two rules drive the design:

* **Torrent partials are named, not sized.** qBittorrent appends ``.!qB`` to
  every incomplete file, so the suffix is authoritative and a size threshold is
  not needed to catch them.
* **The extension lies; the magic bytes do not.** A ``.epub`` carrying a
  ``%PDF-`` header is a normal outcome for scraped ebook sources, so a
  disagreement is a *reclassify*, not a rejection. Only unrecognizable content
  is quarantined.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PureWindowsPath

# Appended by a client to a file it is still writing. Matched case-insensitively
# against the whole tail of the name, because qBittorrent's marker is mixed case
# on disk (!qB) and uTorrent's is !ut.
PARTIAL_SUFFIXES: tuple[str, ...] = (
    ".!qb",          # qBittorrent
    ".!ut",          # uTorrent
    ".!qz",          # qBittorrent portable variants
    ".part",         # Chrome / Firefox / deluge
    ".crdownload",   # Chrome
    ".partial",
    ".opdownload",   # Opera
    ".!d",
    ".!5",
)

# A client staging scratch directory (name starts with '!' by convention).
PARTIAL_DIR_PREFIX = "!"

# Recognized ebook formats and the extensions each one legitimately wears.
_EXT_FAMILIES: dict[str, frozenset[str]] = {
    "epub": frozenset({".epub"}),
    "pdf": frozenset({".pdf"}),
    "mobi": frozenset({".mobi", ".azw", ".azw3", ".prc"}),
    "djvu": frozenset({".djvu", ".djv"}),
    "txt": frozenset({".txt"}),
}

_EPUB_MIMETYPE = "application/epub+zip"

# Canonical extension to write when the magic bytes disagree with the name.
# Not sorted(_EXT_FAMILIES[...][0]) — that would rename a mislabelled MOBI to
# ".azw" because 'azw' sorts before 'mobi'.
_PREFERRED_EXT: dict[str, str] = {
    "epub": ".epub",
    "pdf": ".pdf",
    "mobi": ".mobi",
    "djvu": ".djvu",
    "txt": ".txt",
}


@dataclass(frozen=True)
class Snapshot:
    """Observed stat fields for one path at one point in time."""

    size: int
    mtime_ns: int


@dataclass(frozen=True)
class FormatVerdict:
    fmt: str | None       # epub|pdf|mobi|djvu|txt, None when unrecognized
    recognized: bool
    reason: str
    extension_mismatch: bool = False


@dataclass(frozen=True)
class GateDecision:
    disposition: str      # stage | wait_unstable | skip_partial | quarantine | skip_unsupported
    fmt: str | None
    reason: str


def is_torrent_partial(name: str) -> bool:
    """True when ``name`` is a client's in-progress artifact, not a finished file."""
    lowered = name.lower()
    if lowered.startswith(PARTIAL_DIR_PREFIX):
        return True
    return any(lowered.endswith(suffix) for suffix in PARTIAL_SUFFIXES)


def is_under_partial_dir(rel_parts: tuple[str, ...]) -> bool:
    """True when any ancestor directory is a client scratch directory."""
    return any(part.lower().startswith(PARTIAL_DIR_PREFIX) for part in rel_parts[:-1])


def is_stable(previous: Snapshot | None, current: Snapshot, required_sweeps: int = 2) -> bool:
    """True when the file has been seen unchanged for ``required_sweeps`` sweeps.

    A one-pass sweep cannot sleep and re-stat meaningfully, so stability is
    tracked across invocations: the first sighting records a baseline and a later
    sweep that finds identical size/mtime confirms the writer has finished.
    """
    if required_sweeps <= 1:
        return True
    if previous is None:
        return False
    return previous.size == current.size and previous.mtime_ns == current.mtime_ns


def probe_format(head: bytes, mimetype: str | None = None) -> FormatVerdict:
    """Identify a book from its leading bytes.

    ``head`` is the first few KiB of the file. ``mimetype`` is the text of a
    zip archive's ``mimetype`` entry when the caller could read one, else None;
    it is what separates an EPUB from an arbitrary zip.
    """
    if head.startswith(b"%PDF-"):
        return FormatVerdict("pdf", True, "PDF header %PDF-")
    if head[:8] == b"AT&TFORM":
        return FormatVerdict("djvu", True, "DjVu FORM header")
    if len(head) >= 24 and head[16:24] == b"BOOKMOBI":
        return FormatVerdict("mobi", True, "MOBI/azw3 BOOKMOBI magic at offset 16")
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        if mimetype is not None and mimetype.strip().lower() == _EPUB_MIMETYPE:
            return FormatVerdict("epub", True, "zip container with EPUB mimetype")
        if mimetype is not None:
            return FormatVerdict(None, False, f"zip container, mimetype {mimetype!r} is not EPUB")
        return FormatVerdict(None, False, "zip container with no readable mimetype entry")
    if b"\x00" not in head and head.strip():
        return FormatVerdict("txt", True, "no binary NUL bytes; treated as plain text")
    return FormatVerdict(None, False, "unrecognized magic bytes")


def gate(
    name: str,
    size: int,
    verdict: FormatVerdict,
    stable: bool,
    min_size_bytes: int = 1,
) -> GateDecision:
    """Combine partial/stability/format checks into one disposition."""
    if is_torrent_partial(name):
        return GateDecision("skip_partial", None, f"in-progress marker on {name!r}")
    if size < min_size_bytes:
        return GateDecision("quarantine", None, f"empty or undersized ({size} bytes)")
    if not stable:
        return GateDecision("wait_unstable", None, "first sighting; awaiting a second unchanged sweep")
    if not verdict.recognized or verdict.fmt is None:
        return GateDecision("quarantine", None, verdict.reason)
    return GateDecision("stage", verdict.fmt, verdict.reason)


def corrected_extension(name: str, fmt: str) -> str | None:
    """Return the extension this format requires, or None when the name is already fine."""
    family = _EXT_FAMILIES.get(fmt)
    if family is None:
        return None
    current = PureWindowsPath(name).suffix.lower()
    if current in family:
        return None
    return _PREFERRED_EXT[fmt]
