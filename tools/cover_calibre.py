"""Calibre as ``tools/cover_file.py`` uses it: reading a book, the two writers, the unpacked form (EB-496).

Fixed by a probe on scratch copies of real Kindle files (2026-12-24; the plan's Unit 2 has the numbers):

* A Kindle file is a KFX. Its cover is set by ``tools/kfx_cover_only.py``, which calls the KFX Output
  plugin's own library with the cover alone. ``ebook-meta --cover`` is not used: Calibre hands the plugin
  every detail it read and the plugin stores them all again, so a date on the first of a month came back
  as the second (7 files of 7) and an author came back in another form (1 of 7).
* The EPUB beside a Kindle file takes its cover by ``ebook-polish --cover``: the picture is stored as it
  is given and the cover's page is written for its size. ``ebook-meta --cover`` writes the whole block of
  details again, adds an identifier, shrinks the picture and leaves the page at the old size.
* An AZW3 has no writer here (``not_a_kfx``): ``ebook-meta`` stores the picture encoded again, and
  ``ebook-polish`` gives the book another ASIN. None of the 92 Kindle files is one.
* ``ebook-meta`` is run without ``--disallow-rendered-cover``. With it Calibre counts the call as a
  request to set details and writes the file it was asked to read.

A book is compared by its unpacked form (:func:`write_normal_form`): a Kindle file by the EPUB the KFX
Input plugin makes of it, an EPUB by its own members. In that form the OPF is two members, the stored
details and the list and order of the files; a time stamp of the unpacking is left out; and on a page
that shows the cover the cover's own width and height are written as names, so the page of a 1000 x 1500
cover and that of a 1600 x 2400 one are the same page.
"""
from __future__ import annotations

import io
import json
import posixpath
import re
import secrets
import shutil
import subprocess
import tempfile
import urllib.parse
import warnings
import xml.etree.ElementTree as ElementTree
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from PIL import Image

import book_own_cover
import cover_file

SCRIPT = Path(__file__).resolve().with_name("kfx_cover_only.py")
NO_CALIBRE = "no_calibre"
NO_KFX_OUTPUT = "no_kfx_output"
NO_KFX_INPUT = "no_kfx_input"

_READ_BASE_S = 60.0             # as book_own_cover: about 1 s a file, 10.9 s for one of 745 MB
_READ_PER_MB_S = 0.25
_DC = "{http://purl.org/dc/elements/1.1/}"
_OPF = "{http://www.idpf.org/2007/opf}"
_XLINK = "{http://www.w3.org/1999/xlink}"
_CONTAINER = "META-INF/container.xml"
MAX_MEMBERS = 50_000            # an EPUB of more files, or of more bytes once unpacked, is not read
MAX_UNPACKED = 4 << 30
_PAGES = (".xhtml", ".html", ".htm")
_NO_VALUE = frozenset({"unknown", "untitled"})
_UNPACK_TIME = "dcterms:modified"       # the KFX Input plugin writes the time of the unpacking there
_WRITER_CODES = {
    "no_cover_to_replace": cover_file.NO_COVER_TO_REPLACE,
    "cover_kind": cover_file.NO_COVER_TO_REPLACE,
    "first_page_kept": cover_file.COVER_PAGE_KEPT,
}
_PLUGINS = (
    "import json\n"
    "found = {}\n"
    "try:\n"
    "    import calibre.customize.ui as ui\n"
    "    found['kfx_input'] = ui.find_plugin('KFX Input') is not None\n"
    "    try:\n"
    "        from calibre_plugins.kfx_output.kfxlib import YJ_Book, YJ_Metadata\n"
    "        found['kfx_output'] = True\n"
    "    except Exception:\n"
    "        found['kfx_output'] = False\n"
    "except Exception:\n"
    "    pass\n"
    "print(json.dumps(found))\n"
)

Runner = Callable[..., None]


class Calibre:
    """The installed Calibre. ``folder`` holds ``ebook-meta``, ``ebook-polish`` and ``calibre-debug``."""

    def __init__(self, folder: Path, *, run: Runner | None = None) -> None:
        self.folder = Path(folder)
        self._run = run or book_own_cover.run_calibre

    @classmethod
    def find(cls, config_path: Path | None = None) -> Calibre | None:
        reader = book_own_cover.find_ebook_meta(config_path)
        return cls(reader.parent) if reader else None

    def _program(self, name: str) -> Path:
        suffix = ".exe" if (self.folder / (name + ".exe")).is_file() else ""
        return self.folder / (name + suffix)

    def missing(self) -> str | None:
        """The code of what a cover change needs and this Calibre lacks; None when all is there."""
        if not all(self._program(name).is_file() for name in ("ebook-meta", "ebook-polish", "calibre-debug")):
            return NO_CALIBRE
        with _temp_folder() as folder:
            said = folder / "plugins.json"
            try:
                self._run([str(self._program("calibre-debug")), "-c", _PLUGINS], 120.0, stdout=said)
            except (OSError, subprocess.TimeoutExpired):
                return NO_CALIBRE
            found = _last_json_line(said)
        if not found.get("kfx_output"):
            return NO_KFX_OUTPUT
        if not found.get("kfx_input"):
            return NO_KFX_INPUT
        return None

    # -- what cover_file asks ---------------------------------------------------------------------------------
    def read(self, path: Path) -> cover_file.Read:
        path = Path(path)
        if path.suffix.lower() == cover_file.MAIL_SUFFIX:
            return read_epub(path)
        with _temp_folder() as folder:
            opf, cover = folder / "read.opf", folder / "read.cover"
            limit = _READ_BASE_S + _READ_PER_MB_S * path.stat().st_size / (1 << 20)
            # No --disallow-rendered-cover: with it Calibre writes the file it reads.
            self._run([str(self._program("ebook-meta")), str(path), "--to-opf", str(opf), "--get-cover", str(cover)], limit)
            try:
                details = opf_details(opf.read_bytes(), path.stem)
            except (OSError, ElementTree.ParseError, ValueError, LookupError):
                return cover_file.Read(opens=False)
            data = cover.read_bytes() if cover.is_file() else None
        named = any(key.split(":")[0] in ("title", "creator") for key, _ in details)
        return cover_file.Read(opens=named or bool(data), details=details, cover=data or None)

    def set_cover(self, source: Path, picture_path: Path, target: Path, timeout_s: float) -> str | None:
        source, target = Path(source), Path(target)
        kind = source.suffix.lower()
        if kind == cover_file.MAIL_SUFFIX:
            self._run([str(self._program("ebook-polish")), "--cover", str(picture_path), str(source), str(target)], timeout_s)
            return None if target.is_file() else cover_file.WRITER_FAILED
        if kind != cover_file.KINDLE_SUFFIX:
            return cover_file.NOT_A_KFX
        with _temp_folder() as folder:
            said = folder / "writer.json"
            self._run([str(self._program("calibre-debug")), "-e", str(SCRIPT), "--", str(source), str(picture_path),
                       str(target)], timeout_s, stdout=said)
            code = _last_json_line(said).get("code")
        if code == "ok" and target.is_file():
            return None
        _unlink(target)
        if code == "no_plugin":
            raise cover_file.Refused(NO_KFX_OUTPUT)
        return _WRITER_CODES.get(code, cover_file.WRITER_FAILED)

    def unpack(self, path: Path, folder: Path, timeout_s: float) -> bool:
        path, folder = Path(path), Path(folder)
        if path.suffix.lower() == cover_file.MAIL_SUFFIX:
            return write_normal_form(path, folder)
        epub = folder.with_name(folder.name + ".epub")
        try:
            self._run([str(self._program("calibre-debug")), "-r", "KFX Input", "--", str(path), str(epub)], timeout_s)
            return epub.is_file() and write_normal_form(epub, folder)
        finally:
            _unlink(epub)


# ---------------------------------------------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------------------------------------------

def opf_details(data: bytes, stem: str) -> tuple[tuple[str, str], ...]:
    """What an OPF says of a book: title, authors, date, identifiers, language, publisher and the rest.

    Left out: a title or an author that is the file's own name or Calibre's word for none (Calibre makes
    them up), and the identifier Calibre invents anew at every reading of a file that has none.
    """
    root = ElementTree.fromstring(data)
    none = _NO_VALUE | {stem.replace("_", " ").casefold(), stem.casefold()}
    found: list[tuple[str, str]] = []
    for element in root.iter():
        local = element.tag.rsplit("}", 1)[-1]
        if element.tag.startswith(_DC):
            text = "".join(element.itertext()).strip()
            scheme = next((value for key, value in element.attrib.items() if key.rsplit("}", 1)[-1] == "scheme"), "")
            role = next((value for key, value in element.attrib.items() if key.rsplit("}", 1)[-1] == "role"), "")
            if local in ("title", "creator") and text.casefold() in none:
                continue
            if local == "identifier" and scheme.casefold() == "calibre":
                continue
            found.append((":".join(part for part in (local, scheme.casefold(), role) if part), text))
        elif local == "meta" and element.attrib.get("name"):
            found.append(("meta:" + element.attrib["name"], element.attrib.get("content", "")))
    return tuple(sorted(found))


def _too_large(archive: zipfile.ZipFile) -> bool:
    """Whether a zip names more files, or more bytes once unpacked, than a book is read with."""
    members = archive.infolist()
    return len(members) > MAX_MEMBERS or sum(member.file_size for member in members) > MAX_UNPACKED


def read_epub(path: Path) -> cover_file.Read:
    """An EPUB's details and the picture its own OPF declares as the cover.

    Never ``ebook-meta --get-cover``: for an EPUB without a cover Calibre gives a drawing of the first page.
    A file that cannot be read, whatever the reason, does not open: it never stops the command.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            if _too_large(archive):
                return cover_file.Read(opens=False)
            name = _opf_name(archive)
            data = archive.read(name)
            root = ElementTree.fromstring(data)
            cover = _cover_member(root, name)
            picture = archive.read(cover) if cover and cover in archive.namelist() else None
            return cover_file.Read(opens=True, details=opf_details(data, path.stem), cover=picture or None)
    except Exception:  # noqa: BLE001 - zipfile and zlib raise many kinds: a spoiled, encrypted or oddly packed member
        return cover_file.Read(opens=False)


def _opf_name(archive: zipfile.ZipFile) -> str:
    """The OPF the container names; KeyError when there is none."""
    try:
        container = ElementTree.fromstring(archive.read(_CONTAINER))
        named = next(element.attrib["full-path"] for element in container.iter()
                     if element.tag.rsplit("}", 1)[-1] == "rootfile" and element.attrib.get("full-path"))
        if named in archive.namelist():
            return named
    except (KeyError, StopIteration, ElementTree.ParseError):
        pass
    return next(name for name in sorted(archive.namelist()) if name.lower().endswith(".opf"))


def _local(element: ElementTree.Element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def _cover_member(root: ElementTree.Element, opf_name: str) -> str | None:
    """The member an OPF declares as the cover picture: EPUB 2's ``meta``, or EPUB 3's property."""
    items = {item.attrib.get("id"): item for item in root.iter() if _local(item) == "item"}
    named = next((meta.attrib.get("content") for meta in root.iter()
                  if _local(meta) == "meta" and meta.attrib.get("name") == "cover"), None)
    item = items.get(named) if named else None
    if item is None:
        item = next((entry for entry in items.values()
                     if "cover-image" in (entry.attrib.get("properties") or "").split()), None)
    if item is None or not item.attrib.get("href"):
        return None
    return _resolve(opf_name, item.attrib["href"])


def _resolve(member: str, href: str) -> str:
    """The member a link in ``member`` leads to."""
    target = urllib.parse.unquote(href.split("#", 1)[0])
    return posixpath.normpath(posixpath.join(posixpath.dirname(member), target))


# ---------------------------------------------------------------------------------------------------------------
# The unpacked form
# ---------------------------------------------------------------------------------------------------------------

def write_normal_form(epub: Path, folder: Path) -> bool:
    """Write an EPUB's members into ``folder`` in the form two unpackings of one book agree on.

    False when the file is no EPUB that can be read, or holds a member name that leaves the folder, or
    when the folder already holds something: what an earlier unpacking left there would be compared too.
    """
    folder = Path(folder)
    try:
        if folder.exists() and any(folder.iterdir()):
            return False
        with zipfile.ZipFile(epub) as archive:
            names = [name for name in archive.namelist() if not name.endswith("/")]
            if _too_large(archive) or any(not _safe(name) for name in names):
                return False
            try:
                opf_name = _opf_name(archive)
                opf = ElementTree.fromstring(archive.read(opf_name))
            except (KeyError, StopIteration, ElementTree.ParseError, ValueError, LookupError):
                opf_name, opf = None, None
            cover = _cover_member(opf, opf_name) if opf is not None else None
            size = _picture_size(archive.read(cover)) if cover and cover in names else None
            for name in names:
                data = archive.read(name)
                if name == opf_name:
                    _put(folder, name + ".details", _details_form(opf))
                    _put(folder, name + ".structure", _structure_form(opf))
                    continue
                if cover and name.lower().endswith(_PAGES):
                    data = _cover_page_form(data, name, cover, size) or data
                _put(folder, name, data)
    except Exception:  # noqa: BLE001 - as for read_epub: a member that cannot be unpacked is no form
        return False
    return True


def _safe(name: str) -> bool:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return bool(parts) and not name.startswith(("/", "\\")) and ".." not in parts and ":" not in name


def _put(folder: Path, name: str, data: bytes) -> None:
    target = folder / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def _canonical(element: ElementTree.Element) -> str:
    return ElementTree.canonicalize(ElementTree.tostring(element, encoding="unicode"), strip_text=True)


def _details_form(opf: ElementTree.Element) -> bytes:
    """The stored details: the OPF's ``metadata`` in canonical XML, without the time of the unpacking."""
    lines = []
    for block in opf:
        if _local(block) != "metadata":
            continue
        for entry in block:
            if _local(entry) == "meta" and entry.attrib.get("property") == _UNPACK_TIME:
                continue
            lines.append(_canonical(entry))
    return "\n".join(lines).encode("utf-8")


def _structure_form(opf: ElementTree.Element) -> bytes:
    """The files a book lists (in any order), the order of its pages, and its guide."""
    lines = []
    for block in opf:
        kind = _local(block)
        if kind == "metadata":
            continue
        entries = [_canonical(entry) for entry in block]
        if kind == "manifest":
            entries.sort()
        attributes = json.dumps(sorted(block.attrib.items()))
        lines.append(f"[{kind} {attributes}]")
        lines.extend(entries)
    return "\n".join(lines).encode("utf-8")


def _picture_size(data: bytes) -> tuple[int, int] | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data)) as image:
                return image.size
    except Exception:  # noqa: BLE001 - Pillow raises many kinds
        return None


_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _cover_page_form(data: bytes, name: str, cover: str, size: tuple[int, int] | None) -> bytes | None:
    """A page that shows the cover, in canonical XML with the cover's own width and height named.

    None for a page that does not show the cover, or cannot be parsed: it is then compared as it is.
    Only a number that is the cover's width or height becomes a name, so a page with other sizes on it
    stays different from one that fits its cover.
    """
    try:
        root = ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError):
        return None
    parents = {child: parent for parent in root.iter() for child in parent}
    shown = [element for element in root.iter() if _local(element) in ("image", "img") and any(
        _resolve(name, link) == cover for link in (element.attrib.get(_XLINK + "href"), element.attrib.get("href"),
                                                   element.attrib.get("src")) if link)]
    if not shown:
        return None
    if size:
        names = {str(size[0]): "{cover-width}", str(size[1]): "{cover-height}"}
        if size[0] == size[1]:
            names = {str(size[0]): "{cover-side}"}
        sized: list[ElementTree.Element] = []
        for element in shown:
            sized.append(element)
            parent = parents.get(element)
            while parent is not None:
                if _local(parent) == "svg":
                    sized.append(parent)
                parent = parents.get(parent)
        for element in sized:
            for key in ("width", "height", "viewBox"):
                if key in element.attrib:
                    element.set(key, _NUMBER.sub(lambda found: names.get(found.group(0), found.group(0)), element.attrib[key]))
    return _canonical(root).encode("utf-8")


# ---------------------------------------------------------------------------------------------------------------
# Small things
# ---------------------------------------------------------------------------------------------------------------

class _temp_folder:
    """A temporary folder that goes when the block ends, also when Windows holds a file for a moment."""

    def __enter__(self) -> Path:
        self.path = Path(tempfile.mkdtemp(prefix="cover_calibre_" + secrets.token_hex(2)))
        return self.path

    def __exit__(self, *_exc) -> None:
        shutil.rmtree(self.path, ignore_errors=True)


def _last_json_line(path: Path) -> dict:
    """The last line of a program's output that is a JSON object; {} when there is none."""
    try:
        lines = path.read_bytes().decode("utf-8", "replace").splitlines()
    except OSError:
        return {}
    for line in reversed(lines):
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict):
            return found
    return {}


def _unlink(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass
