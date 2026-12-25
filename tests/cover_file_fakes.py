"""Invented books and a stand-in for Calibre, for the tests of ``tools/cover_file.py`` (EB-496).

An invented book is a small zip: an OPF, two pages, a contents list, a plate and (unless left out) a cover.
:class:`FakeCalibre` reads and writes such zips whatever their file name ends in, so a file named ``.kfx``
stands for a Kindle file. Its ``mode`` makes the writer, or the reader, misbehave in one named way.

The stand-in reads as Calibre does where that decides a check:

* a title that is the file's own name is no title (Calibre makes one from the name);
* a date on the first of a month is read as the second. A writer that stores what was read therefore
  changes the file and the reader does not see it (``stores_what_it_read``); 7 of 7 real Kindle files
  did that under ``ebook-meta --cover``.
"""
from __future__ import annotations

import io
import json
import subprocess
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw

import cover_file
import cover_picture

COVER_MEMBER = "images/cover.jpg"
OPF = "content.opf"


def picture(seed: int = 1, size: tuple[int, int] = (600, 900)) -> bytes:
    """An invented cover as this project's own JPEG. Different seeds give clearly different pictures."""
    image = Image.new("RGB", size, ((seed * 70) % 255, (seed * 130) % 255, (seed * 30 + 60) % 255))
    draw = ImageDraw.Draw(image)
    for step in range(0, size[1], 60):
        draw.rectangle([0, step, size[0], step + 20 + seed], fill=((seed * 40 + step) % 255, 200, (step * seed) % 255))
    draw.ellipse([size[0] // 4, size[1] // 4, 3 * size[0] // 4, 3 * size[1] // 4], fill=(250 - seed * 20, 240, 30 * seed))
    out = io.BytesIO()
    image.save(out, "PNG")
    checked = cover_picture.check(out.getvalue())
    assert checked.ok, checked.code
    return checked.jpeg


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
        for name in sorted(members):
            archive.writestr(zipfile.ZipInfo(name, date_time=(2001, 5, 4, 0, 0, 0)), members[name])
    return out.getvalue()


def book_bytes(*, title: str | None = "An Invented Title", author: str | None = "A. Writer", cover: bytes | None = None,
               with_cover: bool = True, text: str = "The first page.", identifier: str = "isbn:9780000000002") -> bytes:
    details = {"title": title, "authors": [author] if author else [], "date": "2001-05-01", "identifiers": [identifier],
               "language": "en", "publisher": "Probe Press", "cover": COVER_MEMBER if with_cover else None}
    members = {
        OPF: json.dumps(details, sort_keys=True).encode(),
        "text/one.html": f"<html><body><p>{text} <a href=\"two.html\">On to the second.</a></p>"
                         "<p><img src=\"../images/plate.png\"/></p></body></html>".encode(),
        "text/two.html": b"<html><body><p>The second page.<a href=\"https://example.org/x\">A web page</a></p></body></html>",
        "toc.ncx": b"<ncx><navPoint><content src=\"text/one.html\"/></navPoint><navPoint><content src=\"text/two.html\"/></navPoint></ncx>",
        "images/plate.png": b"\x89PNG\r\n\x1a\n an invented plate",
    }
    if with_cover:
        members[COVER_MEMBER] = cover if cover is not None else picture(9)
    return _zip(members)


def members_of(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def rebuilt(data: bytes, change) -> bytes:
    """The book with its members passed through ``change(members)`` (a dict, changed in place)."""
    members = members_of(data)
    change(members)
    return _zip(members)


def cover_in(path: Path) -> bytes | None:
    return members_of(Path(path).read_bytes()).get(COVER_MEMBER)


def stored_date(path: Path) -> str:
    return json.loads(members_of(Path(path).read_bytes())[OPF])["date"]


def _as_calibre_reads(date: str) -> str:
    return date[:8] + "02" if date.endswith("-01") else date


class FakeCalibre:
    """Reads, changes and unpacks invented books. ``mode`` names the one thing that goes wrong."""

    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.picture_names: list[str] = []
        self.sources: list[str] = []            # the names of the copies the writer was given to read
        self.targets: list[str] = []            # and of the files it was told to write

    # -- what cover_file asks of Calibre ----------------------------------------------------------------------
    def read(self, path: Path) -> cover_file.Read:
        path = Path(path)
        try:
            members = members_of(path.read_bytes())
            details = json.loads(members[OPF])
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            return cover_file.Read(opens=False)
        if self.mode == "read_writes":          # a reader that writes the file it reads
            path.write_bytes(rebuilt(path.read_bytes(), lambda held: held.update({"read.log": b"read"})))
        shown = dict(details, date=_as_calibre_reads(details["date"]))
        if shown["title"] == path.stem:
            shown["title"] = None
        kept = tuple(sorted((key, json.dumps(value)) for key, value in shown.items() if key != "cover"))
        return cover_file.Read(opens=True, details=kept, cover=members.get(details.get("cover") or ""))

    def set_cover(self, source: Path, picture_path: Path, target: Path, timeout_s: float) -> str | None:
        source, target = Path(source), Path(target)
        self.picture_names.append(Path(picture_path).name)
        self.sources.append(source.name)
        self.targets.append(target.name)
        if self.mode == "hang":
            raise subprocess.TimeoutExpired("writer", timeout_s)
        if self.mode == "refuses":
            return "cover_page_kept"
        if self.mode == "no_file":
            return None
        if self.mode == "nothing":
            target.write_bytes(source.read_bytes())
            return None
        new = Path(picture_path).read_bytes()

        def change(members: dict[str, bytes]) -> None:
            details = json.loads(members[OPF])
            if self.mode == "breaks_the_file":
                members.clear()
                return
            if details.get("cover"):
                members[details["cover"]] = picture(7) if self.mode == "other_picture" else new
            if self.mode == "title":
                details["title"] = "Another Title"
            if self.mode == "names_the_copy":
                details["title"] = details["title"] or target.stem
            if self.mode == "identifier":
                details["identifiers"] = ["isbn:9781111111111"]
            if self.mode == "stores_what_it_read":
                details["date"] = _as_calibre_reads(details["date"])
            if self.mode == "text":
                members["text/two.html"] = members["text/two.html"].replace(b"second page", b"2nd page")
            if self.mode == "markup":
                members["text/two.html"] = members["text/two.html"].replace(b"<p>", b"<p class=\"x\">")
            if self.mode == "picture":
                del members["images/plate.png"]
            if self.mode == "other_plate":
                members["images/plate.png"] = b"\x89PNG\r\n\x1a\n another plate"
            if self.mode == "link":
                members["text/two.html"] = members["text/two.html"].replace(b"https://example.org/x", b"https://example.org/y")
            if self.mode == "contents":
                members["toc.ncx"] = members["toc.ncx"].replace(b"text/two.html", b"text/one.html")
            members[OPF] = json.dumps(details, sort_keys=True).encode()

        target.write_bytes(rebuilt(source.read_bytes(), change))
        return None

    def unpack(self, path: Path, folder: Path, timeout_s: float) -> bool:
        try:
            members = members_of(Path(path).read_bytes())
        except (OSError, zipfile.BadZipFile):
            return False
        for name, data in members.items():
            target = Path(folder) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return True
