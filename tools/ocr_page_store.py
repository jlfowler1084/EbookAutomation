"""EB-413: keep every page a whole-book OCR has transcribed, so one failed page costs one page.

One file per book and setting, outside the repo: ``%LOCALAPPDATA%\\EbookAutomation\\ocr-pages\\<key>.jsonl``
(``EBOOK_OCR_PAGE_DIR`` overrides the folder). Each line is one page. The files hold book text, so they are
never tracked and their names are hashes.

A page is reused only for the same file content, DPI, prompt, model and serving build. When the build
cannot be named, or in a measurement run, there is no store at all: ``open_store`` returns ``None``.

Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import llm_calllog

ENV_DIR = "EBOOK_OCR_PAGE_DIR"
ENV_IDENTITY = "EBOOK_OCR_TARGET_IDENTITY"   # the build hash Convert-ToKindle -OcrTarget pinned


def store_dir() -> Path:
    override = (os.environ.get(ENV_DIR) or "").strip()
    return Path(override) if override else llm_calllog.default_path().parent / "ocr-pages"


def build_identity(resolved: Mapping[str, Any]) -> list[str] | None:
    """What names the build that answers: the pinned hash, else the server's weights file and version."""
    pinned = (os.environ.get(ENV_IDENTITY) or "").strip()
    if pinned:
        return ["pinned", pinned]
    if not resolved.get("model_path"):
        return None
    return ["server", *(str(resolved.get(k)) for k in ("model_served", "model_path", "build_info"))]


class PageStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[int, str]:
        """Every saved page; the newest copy wins. A line cut off by a crash is skipped."""
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return {}
        pages: dict[int, str] = {}
        for line in lines:
            try:
                row = json.loads(line)
                page, text = row["page"], row["text"]
            except (ValueError, KeyError, TypeError):
                continue
            if type(page) is int and isinstance(text, str):
                pages[page] = text
        return pages

    def save(self, page: int, text: str) -> bool:
        """Append one page. A disk error is reported, never raised: the OCR itself is still good."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # The leading newline closes a line that an earlier crash left unfinished.
            with open(self.path, "a", encoding="utf-8", newline="\n") as handle:
                handle.write("\n" + json.dumps({"page": page, "text": text}, ensure_ascii=True) + "\n")
            return True
        except OSError:
            return False


def open_store(pdf_path: str | Path, *, dpi: int, prompt: str, model: str,
               resolved: Mapping[str, Any]) -> PageStore | None:
    if llm_calllog.job_kind() == "measurement":
        return None
    identity = build_identity(resolved)
    if identity is None:
        return None
    try:
        with open(pdf_path, "rb") as handle:
            file_hash = hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None
    settings = json.dumps([dpi, prompt, model, identity])
    settings_hash = hashlib.sha256(settings.encode("utf-8")).hexdigest()
    return PageStore(store_dir() / f"{file_hash[:24]}-{settings_hash[:16]}.jsonl")
