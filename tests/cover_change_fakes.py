"""An invented shelf for the tests of ``tools/cover_change.py`` (EB-496, stage 2).

A Kindle folder of invented books (the small zips of ``cover_file_fakes``), the contact sheets made of it as
``cover_sheet.py build`` and ``take`` leave them, a work folder, and the command run on them with a stand-in
for Calibre. Every title, author and file name holds ``CANARY``, so a test can ask that no line holds one.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
from pathlib import Path

from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_change  # noqa: E402
import cover_file  # noqa: E402
import cover_lookup  # noqa: E402
import cover_picture  # noqa: E402
import cover_sheet  # noqa: E402
from book_own_cover import OwnDetails  # noqa: E402
from cover_file_fakes import FakeCalibre, book_bytes, cover_in  # noqa: E402

CANARY = "Zanzibar"
OLD_TIME_NS = 1_600_000_000_123_456_700     # a time stamp well in the past, with a part under a second


class Crash(BaseException):
    """The process is killed: nothing after it runs, and no handler of the tool's sees it."""


def killed_at(patch, step_name: str) -> None:
    """The process is killed at one named step of a change or of a put-back."""
    def step(self, name):
        if name == step_name:
            raise Crash

    patch.setattr(cover_file.Io, "step", step)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def jacket(size: tuple[int, int] = (2000, 1500)) -> bytes:
    """A picture wider than high with two different halves: a back on the left, a front on the right."""
    image = Image.new("RGB", size, (40, 60, 120))
    draw = ImageDraw.Draw(image)
    half = size[0] // 2
    for step in range(0, size[1], 50):
        draw.rectangle([0, step, half, step + 20], fill=(200, 200, 60))
        draw.rectangle([half, step, size[0], step + 20], fill=(220, 40, 40))
    draw.ellipse([half + half // 4, size[1] // 4, size[0] - half // 4, 3 * size[1] // 4], fill=(250, 250, 250))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92)
    return out.getvalue()


def size_of(data: bytes) -> list[int]:
    with Image.open(io.BytesIO(data)) as image:
        return list(image.size)


def given(tmp_path: Path, data: bytes, name: str = "given.png") -> Path:
    """A picture file of Joe's own, in a folder whose name must be on no line."""
    path = tmp_path / f"{CANARY} pictures" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


def as_it_lies(folder: Path) -> dict[str, tuple[str, int]]:
    """Every file of a folder: its digest and its time stamp."""
    return {path.name: (sha(path.read_bytes()), path.stat().st_mtime_ns) for path in folder.iterdir()}


def hold(patch, *names: str) -> None:
    """Another program holds these files open: they cannot be renamed."""
    patch.setattr(cover_file, "HELD_TRIES", 2)
    patch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    rename = cover_file.Io.rename

    def held(self, source, target):
        if Path(source).name in names:
            raise PermissionError(13, "held")
        rename(self, source, target)

    patch.setattr(cover_file.Io, "rename", held)


def pattern_db(path: Path, rows: list[tuple[str, str]], *, wal: bool = False) -> Path:
    """A stand-in pattern database: each row is a converted file's path and its source's digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    if wal:
        connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, source_file_hash TEXT)")
    connection.execute("CREATE TABLE conversions (id INTEGER PRIMARY KEY, book_id INTEGER, output_file_path TEXT)")
    for index, (output, digest) in enumerate(rows, 1):
        connection.execute("INSERT INTO books VALUES (?, ?)", (index, digest))
        connection.execute("INSERT INTO conversions (book_id, output_file_path) VALUES (?, ?)", (index, output))
    connection.commit()
    connection.close()
    return path


class Lookup:
    """Stands in for the lookup: what each title ends in, and what it was asked. No request is made."""

    def __init__(self) -> None:
        self.answers: dict[str, object] = {}        # by the title asked; none_found for any other
        self.asked: list[cover_lookup.Book] = []

    def __call__(self, book, asker, **options):
        self.asked.append(book)
        answer = self.answers.get(book.title, cover_lookup.Outcome("none_found"))
        if isinstance(answer, list):                # one answer after the other
            answer = answer.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    @property
    def titles(self) -> list[str]:
        return [book.title for book in self.asked]


class Shelf:
    """A Kindle folder, the sheets made of it, a work folder, and the commands run on them."""

    def __init__(self, tmp_path: Path, capsys) -> None:
        self.kindle, self.work, self.sheets = tmp_path / "kindle", tmp_path / "work", tmp_path / "sheets"
        self.kindle.mkdir()
        self.capsys = capsys
        self.calibre = FakeCalibre()
        self.store = cover_file.Store(self.work)
        self.asked: list[str] = []          # the names of the files whose cover was read
        self.languages: dict[str, str] = {}         # the language a file says it is in, by its name
        self.lookup = Lookup()
        self.slept: list[float] = []
        self.built = 0
        self.asks = 0
        self.said = ""

    def book(self, name: str, **details) -> Path:
        path = self.kindle / name
        path.write_bytes(book_bytes(**details))
        os.utime(path, ns=(OLD_TIME_NS, OLD_TIME_NS))
        return path

    def sheet(self, sheet: str, rows: list[tuple[str, str]], *, own: tuple[str, ...] = (),
              marked_own: tuple[str, ...] = (), ticked: tuple[str, ...] | None = None,
              titles: dict[str, str] | None = None, authors: dict[str, str] | None = None,
              years: dict[str, int | None] | None = None) -> None:
        """A sheet as ``cover_sheet.py build`` leaves it.

        ``marked_own``, ``ticked``, ``titles`` and ``authors`` (a row's as Joe corrected them) are his answers;
        any of them writes the sheet's answers file. ``years``: what a file gives as its year, when not 1990.
        """
        self.built += 1
        folder = self.sheets / sheet
        folder.mkdir(parents=True, exist_ok=True)
        listed = [{"id": row_id, "file": name, "sha256": sha((self.kindle / name).read_bytes()), "state": "cover",
                   "title": f"{CANARY} title of {row_id}", "author": f"{CANARY} author",
                   "year": (years or {}).get(row_id, 1990),
                   "own": row_id in own, "cover": None} for row_id, name in rows]
        for row in listed:                  # the cover each book holds, as the sheet shows it
            held = cover_in(self.kindle / row["file"])
            if held:
                row["cover"] = f"covers/{row['id']}.jpg"
                (folder / "covers").mkdir(exist_ok=True)
                (folder / row["cover"]).write_bytes(held)
        record = {"schema": cover_sheet.SCHEMA, "sheet": sheet, "built_ns": self.built, "kindle_dir": str(self.kindle),
                  "rows": listed, "left_out": []}
        (folder / "rows.json").write_text(json.dumps(record), encoding="utf-8")
        if marked_own or ticked is not None or titles or authors:
            answers = {"rows": [{"id": row["id"], "replace": ticked is None or row["id"] in ticked,
                                 "title": (titles or {}).get(row["id"], row["title"]),
                                 "author": (authors or {}).get(row["id"], row["author"]),
                                 "own": row["id"] in marked_own} for row in listed]}
            (folder / "answers.json").write_text(json.dumps(answers), encoding="utf-8")

    def reader(self, path: Path, *, ebook_meta: Path, keep_cover: bool = False) -> OwnDetails:
        self.asked.append(Path(path).name)
        cover = cover_in(path)
        return OwnDetails(state="cover" if cover else "no_cover", title=f"{CANARY} read title",
                          language=self.languages.get(Path(path).name), cover_data=cover if keep_cover else None)

    def command(self, name: str, *argv: str, expect: int = 0, sheets: bool = True) -> dict:
        """Run one command; its one line of output, with the exit code checked."""
        where = ["--work-dir", str(self.work), *(["--sheet-dir", str(self.sheets)] if sheets else [])]
        code = cover_change.main([name, *argv, *where], reader=self.reader, find_meta=lambda config: Path("ebook-meta"),
                                 calibre=self.calibre, look_up=self.lookup, sleep=self.slept.append)
        out, err = self.capsys.readouterr()
        self.said = out + err
        lines = out.strip().splitlines()
        assert len(lines) == 1, out
        line = json.loads(lines[0])
        assert code == line["exit_code"] == expect, line
        return line

    def run(self, *argv: str, expect: int = 0) -> dict:
        return self.command("offer", *argv, expect=expect)

    def apply(self, *argv: str, expect: int = 0) -> dict:
        return self.command("apply", *argv, expect=expect)

    def undo(self, *argv: str, expect: int = 0) -> dict:
        return self.command("undo", *argv, expect=expect)

    def find(self, *argv: str, expect: int = 0) -> dict:
        return self.command("find", *argv, expect=expect)

    def result(self, *argv: str, expect: int = 0) -> dict:
        """Write the result page. The logs are looked for in ``logs`` beside the shelf unless ``--log-dir`` is given."""
        logs = () if "--log-dir" in argv else ("--log-dir", str(self.work.parent / "logs"))
        return self.command("result", *argv, *logs, expect=expect)

    def page(self, sheet: str) -> str:
        return (self.work / "result" / sheet / "result.html").read_text(encoding="utf-8")

    def ask(self, name: str, *argv: str, source: str | None = None, kindle: Path | str | None = None,
            to: Path | None = None, expect: int = 0) -> tuple[dict, Path]:
        """Ask, as a conversion does, which cover the file it is about to write gets.

        The line, and the place the conversion named for the picture: a new name in a temp folder of its own.
        """
        self.asks += 1
        if to is None:
            to = self.work.parent / "temp" / f"chosen-{self.asks}.jpg"
            to.parent.mkdir(exist_ok=True)
        more = [f"--source-sha256={source}"] if source else []
        line = self.command("chosen", f"--kindle-dir={kindle or self.kindle}", f"--name={name}", f"--to={to}", *more,
                            *argv, expect=expect, sheets=False)
        return line, to

    def seen(self) -> list[tuple[str, str]]:
        """The sources that conversions showed, as the journal holds them: a record's file and a digest."""
        return [(line["name"], line["source_sha256"]) for line in self.journal() if line["kind"] == "seen"]

    def found(self, row: str, data: bytes, *, sheet: str | None = None, found_by: str = "sheet",
              title: str | None = None) -> str:
        """A cover a book site gave becomes a row's candidate, as the lookup records it; the picture's digest.

        ``found_by`` ``sheet``: found by the row's details as the sheet's answers hold them now (or by
        ``title``, the title they held at the time). ``given``: found by details given on the command.
        """
        book = cover_change.find_book(self.sheets, sheet=sheet, row=row, file=None)
        checked = cover_picture.check(data)
        assert checked.ok, checked.code
        given = ["author", "title", "year"] if found_by == "given" else []
        more = {"found_by": found_by, "given": given, "details": cover_change.details_digest(
            title or f"{CANARY} title of {row}", f"{CANARY} author", 1990, given)}
        with cover_file.locked(self.store):
            cover_change._keep_picture(self.store, checked)
            cover_change.record_candidate(self.store, book, checked, cover_change.PUBLISHED, **more)
        return checked.sha256

    def chosen(self, name: str) -> str | None:
        """The digest of the cover the journal says a file carries; None when none, or withdrawn."""
        return cover_file.chosen(self.store, self.kindle, name)

    def cover(self, name: str) -> str | None:
        """The digest of the cover a file in the Kindle folder holds."""
        held = cover_in(self.kindle / name)
        return sha(held) if held else None

    def lies(self) -> dict[str, tuple[str, int]]:
        return as_it_lies(self.kindle)

    def offered(self, row: str, data: bytes, *more: str) -> str:
        """Offer a picture for a row; the picture's digest as it is stored."""
        folder = self.work.parent / f"{CANARY} pictures"
        folder.mkdir(exist_ok=True)
        path = folder / f"{sha(data)[:12]}.png"
        path.write_bytes(data)
        self.run("--row", row, "--picture", str(path), *more)
        return next(entry["picture"] for entry in self.candidates() if entry["row"] == row)

    def candidates(self) -> list[dict]:
        path = self.work / "candidates.json"
        return list(json.loads(path.read_text(encoding="utf-8"))["candidates"].values()) if path.is_file() else []

    def pictures(self) -> list[str]:
        folder = self.work / "pictures"
        return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []

    def cut_pages(self) -> list[str]:
        folder = self.work / "cut"
        return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []

    def journal(self) -> list[dict]:
        path = self.work / "journal.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def kinds(self) -> list[str]:
        return [f"{line['kind']}:{line.get('op') or line.get('as') or ''}".rstrip(":") for line in self.journal()]
