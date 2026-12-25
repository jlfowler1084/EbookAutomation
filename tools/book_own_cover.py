"""The title, author, year and cover that a Kindle file itself holds (EB-496).

:func:`read_own` asks Calibre's ``ebook-meta`` about a copy of the file. The title and authors are read
by the rule ``Get-EbookOwnDetails`` uses in ``module/EbookAutomation.psm1`` (EB-475), and the files in
``tests/fixtures/own_details/`` hold the two readers together. They differ on purpose in one place: with
no title, PowerShell returns nothing, and this module still gives the author.

* Calibre fills a missing title from the file name, so it gets a copy under a random name.
* The result is judged by the files Calibre wrote, never by its exit code or by the lines it prints.
* A file that gives no title, no author and no cover is "not read": that is what Calibre returns, with
  exit 0, for a file it cannot read.
* Nothing here prints or logs a title, an author or a file name. The log holds fixed codes and numbers.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import unicodedata
import warnings
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from junk_metadata import is_junk_author, is_junk_title
from proc_tree import ProcessJob, kill_process_tree

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

MAX_DETAIL_CHARS = 500          # a title or an author is cut here (clean_detail)
MAX_COVER_PIXELS = 40_000_000   # real covers reach 2550 x 3300, about 8.4 million
MAX_PICTURE_SIDE = 1000         # the long side of the picture this tool writes
JPEG_QUALITY = 85
WAIT_BASE_S = 60.0              # about 1 s a file, and 10.9 s for one of 745 MB (probe, 2026-12-23)
WAIT_PER_MB_S = 0.25
_DRAIN_S = 10

# "Unknown" is Calibre's word for a missing title or author, "Untitled" our extractor's.
_NO_VALUE = frozenset({"unknown", "untitled"})
_NO_DATE = "0101-01-01"         # what Calibre writes for "no date"
_DATE = re.compile(r"(\d{4})-\d\d-\d\d(?:[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?.*)?")
_DC = "{http://purl.org/dc/elements/1.1/}"
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8}){0,3}")
_NO_LANGUAGE = "und"            # what Calibre writes for "not known"
_AUTHOR_JOIN = " & "

Runner = Callable[[Sequence[str], float], None]


@dataclass(frozen=True)
class OwnDetails:
    """What one book file holds itself. ``state`` is "cover", "no_cover" or "unreadable:<code>"."""

    state: str
    title: str | None = None
    author: str | None = None
    year: int | None = None
    language: str | None = None         # the first language code the file gives, as Calibre writes it
    title_missing: bool = True
    author_missing: bool = True
    title_cleaned: bool = False
    author_cleaned: bool = False
    cover_sha256: str | None = None     # of the cover bytes exactly as Calibre gave them
    cover_jpeg: bytes | None = None     # the picture written again by this tool
    cover_data: bytes | None = None     # the cover bytes themselves, only when asked for (keep_cover)


class _BadCover(Exception):
    """The cover cannot be used. The message is the fixed code."""


def clean_detail(value: str) -> tuple[str, bool]:
    """THE cleaning rule for a title or an author: control characters and U+FEFF go, and the length is cut.

    Returns the cleaned value and whether it changed. Cleaning a cleaned value changes nothing.
    """
    # "Cs" (a lone half of a surrogate pair) cannot be written as UTF-8. U+FEFF (a byte-order mark left in a
    # title) is a space to the page's script and not to Python, so the two would disagree on a value's ends.
    cleaned = "".join(c for c in value
                      if unicodedata.category(c) not in ("Cc", "Cs") and c != "\ufeff")[:MAX_DETAIL_CHARS]
    return cleaned, cleaned != value


def _is_no_value(value: str | None) -> bool:
    return not value or not value.strip() or value.strip().casefold() in _NO_VALUE


def is_missing_title(value: str | None) -> bool:
    """True when a title counts as missing: empty, "Unknown", "Untitled" or junk."""
    return _is_no_value(value) or is_junk_title(value)


def is_missing_author(value: str | None) -> bool:
    """True when an author counts as missing. Of several joined by " & ", every one must be missing."""
    if _is_no_value(value):
        return True
    return all(_is_no_value(name) or is_junk_author(name) for name in value.split(_AUTHOR_JOIN))


def find_ebook_meta(config_path: Path | None = None) -> Path | None:
    """``ebook-meta``, which stands beside the ``ebook-convert`` that ``paths.calibre`` names, or None."""
    config_path = config_path or PROJECT_ROOT / "config" / "settings.json"
    try:
        settings = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
        convert = Path(settings["paths"]["calibre"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not convert.is_absolute():
        convert = PROJECT_ROOT / convert
    reader = convert.with_name("ebook-meta" + convert.suffix)
    return reader if reader.is_file() else None


def run_calibre(argv: Sequence[str], timeout_s: float, *, stdout: Path | None = None) -> None:
    """Run one Calibre command. Its output goes nowhere: it holds the book's details.

    ``stdout`` names a file for what the command prints, for a script of this project that prints fixed
    codes only (``tools/kfx_cover_only.py``); what it writes to stderr still goes nowhere.
    At the time limit the process and everything under it is stopped, and ``TimeoutExpired`` is raised.
    """
    sink = open(stdout, "wb") if stdout is not None else None
    try:
        proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=sink or subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        with ProcessJob.attach(proc, kill_on_close=True) as job:
            try:
                proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                job.terminate()
                kill_process_tree(proc.pid)
                proc.kill()
                proc.wait(timeout=_DRAIN_S)
                raise
    finally:
        if sink is not None:
            sink.close()


def read_own(path: Path, *, ebook_meta: Path, run: Runner | None = None, keep_cover: bool = False) -> OwnDetails:
    """Read the details and the cover that ``path`` holds. The file itself is only read.

    ``run(argv, timeout_s)`` runs Calibre and raises ``subprocess.TimeoutExpired`` at the limit.
    ``keep_cover`` also returns the cover's own bytes (``cover_data``), at the size the file holds it.
    """
    path = Path(path)
    run = run or run_calibre
    folder = Path(tempfile.mkdtemp(prefix="own_cover_"))
    try:
        own = _read_in(folder, path, Path(ebook_meta), run, keep_cover)
    finally:
        _remove(folder)
    logger.debug("own cover: state=%s", own.state)
    return own


def _read_in(folder: Path, path: Path, ebook_meta: Path, run: Runner, keep_cover: bool = False) -> OwnDetails:
    # A random name: a real title could be the same as a fixed one.
    stem = "own" + secrets.token_hex(8)
    copy = folder / (stem + path.suffix.lower())
    opf = folder / (stem + ".opf")
    cover = folder / "cover.jpg"
    try:
        size = path.stat().st_size
        shutil.copyfile(path, copy)
    except OSError:
        return OwnDetails(state="unreadable:copy_failed")

    # These two options only read. --disallow-rendered-cover does not: with it Calibre counts the call as a
    # request to set details and writes the file's details back (a date on the first of a month a day later,
    # an author in the form Calibre sorts by), so what it then reports is not what the file holds (EB-496).
    argv = [str(ebook_meta), str(copy), "--to-opf", str(opf), "--get-cover", str(cover)]
    try:
        run(argv, WAIT_BASE_S + WAIT_PER_MB_S * size / (1024 * 1024))
    except subprocess.TimeoutExpired:
        return OwnDetails(state="unreadable:timeout")

    titles, authors, date, language = _read_opf(opf, stem)
    title, title_cleaned = _cleaned(titles[0] if titles else None)
    author, author_cleaned = _cleaned(_AUTHOR_JOIN.join(authors))
    state = "no_cover" if title or author else "unreadable:nothing_read"
    digest: str | None = None
    picture: bytes | None = None
    held: bytes | None = None
    if cover.is_file():
        try:
            data = cover.read_bytes()
            picture = _rewrite_picture(data)
            digest = hashlib.sha256(data).hexdigest()
            held = data if keep_cover else None
            state = "cover"
        except _BadCover as exc:
            state = f"unreadable:{exc}"
        except OSError:
            state = "unreadable:cover_not_image"
    return OwnDetails(
        state=state, title=title, author=author, year=_year(date), language=language,
        title_missing=is_missing_title(title), author_missing=is_missing_author(author),
        title_cleaned=title_cleaned, author_cleaned=author_cleaned,
        cover_sha256=digest, cover_jpeg=picture, cover_data=held,
    )


def _read_opf(opf: Path, stem: str) -> tuple[list[str], list[str], str | None, str | None]:
    """The titles, the authors, the date and the language of an OPF file; nothing when there is no readable one."""
    try:
        root = ElementTree.fromstring(opf.read_bytes())
    except (OSError, ElementTree.ParseError, ValueError, LookupError):
        return [], [], None, None
    # Each author is tested before the join. The copy's own name is what Calibre makes a title from.
    none = _NO_VALUE | {stem.replace("_", " ").casefold()}

    def held(tag: str) -> list[str]:
        values = ("".join(element.itertext()).strip() for element in root.iter(_DC + tag))
        return [value for value in values if value and value.casefold() not in none]

    date = next((element.text for element in root.iter(_DC + "date") if element.text), None)
    language = next((code for code in held("language")
                     if _LANGUAGE.fullmatch(code) and code.casefold() != _NO_LANGUAGE), None)
    return held("title"), held("creator"), date, language


def _cleaned(value: str | None) -> tuple[str | None, bool]:
    if not value:
        return None, False
    cleaned, changed = clean_detail(value)
    return cleaned or None, changed


def _year(date: str | None) -> int | None:
    """The year of publication. A date with a time of day is the time of conversion, not a year."""
    if not date or date.strip().startswith(_NO_DATE):
        return None
    match = _DATE.fullmatch(date.strip())
    if not match or any(int(part) for part in match.groups()[1:] if part):
        return None
    return int(match.group(1))


def _rewrite_picture(data: bytes) -> bytes:
    """The cover as a JPEG of this tool's own, decoded in full, bounded and laid on white."""
    if not data:
        raise _BadCover("cover_empty")
    try:
        # Pillow's warnings would go to stderr.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
                if image.width * image.height > MAX_COVER_PIXELS:
                    raise _BadCover("cover_too_large")
                image.load()
                if "A" in image.getbands() or "transparency" in image.info:
                    clear = image.convert("RGBA")
                    flat = Image.new("RGB", clear.size, "white")
                    flat.paste(clear, mask=clear.getchannel("A"))
                else:
                    flat = image.convert("RGB")
                flat.thumbnail((MAX_PICTURE_SIDE, MAX_PICTURE_SIDE), Image.Resampling.LANCZOS)
                out = io.BytesIO()
                flat.save(out, "JPEG", quality=JPEG_QUALITY)
    except _BadCover:
        raise
    except Image.DecompressionBombError:
        raise _BadCover("cover_too_large") from None
    except Exception:  # noqa: BLE001 - Pillow raises many kinds; its messages are never passed on
        raise _BadCover("cover_not_image") from None
    return out.getvalue()


def _remove(folder: Path) -> None:
    """Remove the temporary folder. Windows can hold a file for a moment after its process ends."""
    for attempt in range(5):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.2 * (attempt + 1))
    logger.warning("own cover: temporary_folder_left")
