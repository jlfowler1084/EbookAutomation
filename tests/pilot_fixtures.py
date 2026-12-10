"""Shared fixtures for the EB-366 pilot tests: a fake library, review pile and Downloads folder.

Everything is built under ``tmp_path`` from invented names. ``SENTINEL`` is planted in file and
folder names so tests can prove it never reaches the console.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer.local_model import Identity  # noqa: E402
from book_filer.pathsafe import sanitize_component  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402

SENTINEL = "ZQXSENT4417"
NOW = 1_800_000_000.0  # a fixed "current time" for settle-window tests
OLD = 3 * 86400


def put(path: Path, content: bytes | None = None, *, age_s: float = OLD, now: float = NOW) -> Path:
    """Write a file with distinct (or given) bytes and set its modification time ``age_s`` before ``now``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if content is None:
        content = (f"unique-bytes::{path.name}::{path.parent.name}\n" * 8).encode("utf-8")
    path.write_bytes(content)
    stamp = now - age_s
    os.utime(path, (stamp, stamp))
    return path


def snapshot(root: Path) -> dict[str, tuple[str, int]]:
    """{relative path: (sha256, mtime_ns)} for every file under ``root``."""
    out: dict[str, tuple[str, int]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
    return out


def names(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def identity(weights: str = "Weights-A.gguf", *, known: bool = True) -> Identity:
    if not known:
        return Identity.unknown("test")
    fp = hashlib.sha256(weights.encode()).hexdigest()
    return Identity(
        known=True, tier="flash", selection_id="sel-1", backend_model="m", weights_file=weights,
        quantisation="QTEST", n_ctx=131072, build="b1", total_slots=1, fingerprint=fp,
    )


class FakeClient:
    """Stands in for LocalModelClient where only the identity probe is needed."""

    def __init__(self, ident: Identity | None = None) -> None:
        self.ident = ident or identity()
        self.probes = 0

    def probe_identity(self) -> Identity:
        self.probes += 1
        return self.ident


@dataclass
class World:
    root: Path
    lib: Path
    review: Path
    downloads: Path
    work: Path
    settings: Path
    taxonomy = load_taxonomy()
    created: dict[str, Path] = field(default_factory=dict)

    def shelf_dir(self, section_index: int, sub_index: int, author: str = "Author One") -> Path:
        section = list(self.taxonomy.sections)[section_index]
        sub = self.taxonomy.sections[section][sub_index]
        return self.lib / sanitize_component(section) / sanitize_component(sub) / sanitize_component(author)

    def shelf_pair(self, section_index: int, sub_index: int) -> tuple[str, str]:
        section = list(self.taxonomy.sections)[section_index]
        return section, self.taxonomy.sections[section][sub_index]


def make_world(tmp_path: Path, *, with_downloads: bool = True, with_review: bool = True) -> World:
    lib = tmp_path / "Books"
    review = lib / "_Needs_Review"
    downloads = tmp_path / "Downloads"
    work = tmp_path / "work"
    lib.mkdir(parents=True)
    if with_review:
        review.mkdir()
    if with_downloads:
        downloads.mkdir()
    for op in ("_Inbox", "_Quarantine", "_Duplicates_Pending", "_Trash_Pending", "_Migration_Manifests"):
        (lib / op).mkdir(exist_ok=True)
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "library": {
                    "library_root": str(lib),
                    "calibre_library": str(tmp_path / "calibre"),
                    "audio_root": str(lib / "Audio_Books"),
                    "documents_root": str(tmp_path / "docs"),
                    "materialize_mode": "copy",
                    "trash_retention_days": 30,
                    "operational_folders": ["_Inbox", "_Needs_Review", "_Quarantine", "_Duplicates_Pending",
                                            "_Trash_Pending", "_Migration_Manifests"],
                    "scan_exclude": ["Audio_Books"],
                    "max_path_length": 240,
                    "intake": {
                        "model_base_url": "http://127.0.0.1:8000/v1",
                        "model_alias": "sb-chat",
                        "props_url": "http://127.0.0.1:8082/props",
                        "download_source": str(downloads),
                        "working_root": str(work),
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    return World(tmp_path, lib, review, downloads, work, settings)


NAMED = [
    "Jane Austen - Pride and Prejudice", "Marcus Aurelius - Meditations Collected", "Edward Gibbon - Decline and Fall",
    "Homer - The Iliad Translated", "Dante Alighieri - Divine Comedy", "Leo Tolstoy - War and Peace",
    "Mary Shelley - Frankenstein Modern Prometheus", "Charles Darwin - Origin of Species", "Plato - The Republic Dialogues",
    "Virgil - The Aeneid Verse Translation", "Adam Smith - Wealth of Nations", "Niccolo Machiavelli - The Prince Annotated",
]


def populate_review(world: World, *, pdf_named: int, pdf_opaque: int, epub_named: int, epub_opaque: int = 0) -> list[Path]:
    """Review-pile files across the four strata, each with distinct bytes."""
    made: list[Path] = []
    for i in range(pdf_named):
        made.append(put(world.review / f"{NAMED[i % len(NAMED)]} vol{i:03d}.pdf"))
    for i in range(pdf_opaque):
        made.append(put(world.review / f"scan{i:04d}.pdf"))
    for i in range(epub_named):
        made.append(put(world.review / f"{NAMED[(i + 3) % len(NAMED)]} edition{i:03d}.epub"))
    for i in range(epub_opaque):
        made.append(put(world.review / f"a1b2c3d4e5f6a7{i:02d}.epub"))
    return made
