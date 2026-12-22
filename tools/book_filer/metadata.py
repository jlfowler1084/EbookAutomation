"""Embedded PDF/EPUB metadata extraction (spec §5.2, §6.3).

Always degrades to all-``None`` on any failure — a missing/corrupt file must
never raise into the filer; it simply yields no metadata and falls back to the
filename classifier.
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

# tools/junk_metadata.py: the one junk-metadata rule, shared with pattern_db (EB-438).
# Placeholders ("None", "someTitle") count as missing in every field; untitled-document
# names and Office's "Microsoft Word - <file>" titles as titles; account names, software
# names, the uploader handles of EB-355 and one-word user handles as authors.
import junk_metadata

_DC = "{http://purl.org/dc/elements/1.1/}"
_CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
_YEAR_RE = re.compile(r"(\d{4})")
_ISBN_RE = re.compile(r"(\d{13}|\d{9}[\dXx])")

# PDF authoring tools whose embedded metadata is junk: they inject the filename
# as the title field, the literal "None" as author, and the PDF generation date
# as the year. When the creator/producer matches one of these, the whole embedded
# record is dropped so the filer falls back to the filename parser. Mirrors
# pattern_db._KNOWN_BAD_PDF_TOOLS (SCRUM-323 / EB-351). Tools whose embedded
# metadata is reliable (calibre, Adobe InDesign, Acrobat Distiller) must NOT
# appear here.
_KNOWN_BAD_PDF_TOOLS = ("pdf995", "pdfcreator", "pdfsam", "acrobat pdfwriter")
_MIN_PLAUSIBLE_YEAR = 1450
_MAX_PLAUSIBLE_YEAR = datetime.now().year + 1


def _clean_field(value: str | None) -> str | None:
    """Strip a metadata field; return ``None`` if empty or a literal placeholder."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned or junk_metadata.is_placeholder(cleaned):
        return None
    return cleaned


def _clean_title(value: str | None) -> str | None:
    cleaned = _clean_field(value)
    if cleaned is None or junk_metadata.is_junk_title(cleaned):
        return None
    return cleaned


def _clean_author(value: str | None) -> str | None:
    cleaned = _clean_field(value)
    if cleaned is None or junk_metadata.is_junk_author(cleaned):
        return None
    return cleaned


@dataclass(frozen=True)
class BookMetadata:
    title: str | None
    author: str | None
    year: int | None
    isbn: str | None
    series: str | None = None
    series_index: str | None = None


def _year_from(text: str | None) -> int | None:
    if not text:
        return None
    m = _YEAR_RE.search(text)
    if not m:
        return None
    year = int(m.group(1))
    if year < _MIN_PLAUSIBLE_YEAR or year > _MAX_PLAUSIBLE_YEAR:
        return None
    return year


def _extract_epub(path: Path) -> BookMetadata:
    try:
        with zipfile.ZipFile(path) as zf:
            container = ET.fromstring(zf.read("META-INF/container.xml"))
            rootfile = container.find(".//c:rootfile", _CONTAINER_NS)
            opf = ET.fromstring(zf.read(rootfile.get("full-path")))
    except (KeyError, OSError, zipfile.BadZipFile, ET.ParseError, AttributeError):
        return BookMetadata(None, None, None, None)

    def _txt(tag: str) -> str | None:
        el = opf.find(f".//{_DC}{tag}")
        return el.text.strip() if el is not None and el.text else None

    isbn = None
    for ident in opf.findall(f".//{_DC}identifier"):
        if ident.text:
            m = _ISBN_RE.search(ident.text.replace("-", ""))
            if m:
                isbn = m.group(1)
                break

    return BookMetadata(
        _clean_title(_txt("title")), _clean_author(_txt("creator")), _year_from(_txt("date")), isbn
    )


def _extract_pdf(path: Path) -> BookMetadata:
    try:
        from pypdf import PdfReader

        info = PdfReader(str(path)).metadata
    except Exception:  # pypdf raises a variety of types on malformed PDFs
        return BookMetadata(None, None, None, None)
    if not info:
        return BookMetadata(None, None, None, None)
    # Reject the whole embedded record when a known junk tool produced the PDF —
    # its title/author/year are filename/placeholder/generation-date noise.
    tool = f"{info.creator or ''} {info.producer or ''}".lower()
    if any(bad in tool for bad in _KNOWN_BAD_PDF_TOOLS):
        return BookMetadata(None, None, None, None)
    title = _clean_title(info.title)
    author = _clean_author(info.author)
    year = _year_from(str(info.get("/CreationDate", "")))
    return BookMetadata(title, author, year, None)


def extract_metadata(path: Path) -> BookMetadata:
    """Best-effort embedded metadata; all-``None`` for unknown/unreadable files."""
    ext = Path(path).suffix.lower()
    if ext == ".epub":
        return _extract_epub(Path(path))
    if ext == ".pdf":
        return _extract_pdf(Path(path))
    return BookMetadata(None, None, None, None)
