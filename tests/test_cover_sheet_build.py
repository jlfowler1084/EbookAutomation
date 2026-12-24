"""EB-496 Unit 2: ``cover_sheet.py build``, the rows, the covers and the proof pages.

Unit 1's ``read_own`` is played by a stand-in, and every folder is temporary. The last test uses the
installed Calibre on three invented books. All titles, names and pictures here are invented.
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageChops

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_sheet  # noqa: E402
import cover_sheet_page  # noqa: E402
from book_own_cover import OwnDetails, find_ebook_meta  # noqa: E402

CANARY = "ZEBRAQUARTZ"
EBOOK_META = Path("C:/nowhere/ebook-meta.exe")     # never started: the stand-in reads instead
CURLY = "It’s [1] a Book - Ann Smith.kfx"
DAY = datetime.datetime(2026, 3, 5, 12, 0, 0)
DAY_NS = int(DAY.timestamp()) * 1_000_000_000
HOUR_NS = 3600 * 1_000_000_000


def jpeg(colour: tuple[int, int, int] = (20, 90, 160), size: tuple[int, int] = (300, 400)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, "JPEG")
    return out.getvalue()


class Reader:
    """Stands in for ``book_own_cover.read_own``. ``states`` and ``effects`` go by file name."""

    def __init__(self, states: dict[str, str] | None = None, effects: dict | None = None) -> None:
        self.states = states or {}
        self.effects = effects or {}
        self.seen: list[str] = []

    def __call__(self, path: Path, *, ebook_meta: Path) -> OwnDetails:
        self.seen.append(path.name)
        if path.name in self.effects:
            self.effects[path.name](path)
        state = self.states.get(path.name, "cover")
        if state.startswith("unreadable:"):
            return OwnDetails(state=state)
        picture = jpeg() if state == "cover" else None
        return OwnDetails(
            state=state, title=f"{CANARY} title", author=f"{CANARY} writer", year=1987,
            title_missing=False, author_missing=False,
            cover_sha256=hashlib.sha256(picture).hexdigest() if picture else None, cover_jpeg=picture,
        )


@pytest.fixture(autouse=True)
def never_the_real_folders(tmp_path, monkeypatch) -> None:
    """A test that forgets ``--work-dir`` must not reach the user's own work folder."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.delenv(cover_sheet.ENV_DIR, raising=False)


@pytest.fixture
def kindle(tmp_path) -> Path:
    folder = tmp_path / "kindle"
    folder.mkdir()
    return folder


@pytest.fixture
def work(tmp_path) -> Path:
    return tmp_path / "work"


def put(folder: Path, name: str, written_ns: int = DAY_NS - HOUR_NS, data: bytes | None = None) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if data is not None else f"invented {name}".encode())
    os.utime(path, ns=(written_ns, written_ns))
    return path


def build(capfd, kindle: Path, work: Path, *options: str, reader=None, now: int = DAY_NS,
          find_meta=lambda config: EBOOK_META) -> tuple[int, dict, str]:
    """Run the command. Returns the exit code, the one line of stdout and all that was said."""
    code = cover_sheet.main(["build", "--kindle-dir", str(kindle), "--work-dir", str(work), *options],
                            reader=reader or Reader(), now=lambda: now, find_meta=find_meta)
    out, err = capfd.readouterr()
    assert len(out.splitlines()) == 1, out
    line = json.loads(out)
    assert line["exit_code"] == code
    return code, line, out + err


def rows_of(work: Path, sheet: str) -> dict:
    return json.loads((work / sheet / "rows.json").read_text(encoding="utf-8"))


def files_of(work: Path, sheet: str) -> list[str]:
    return [row["file"] for row in rows_of(work, sheet)["rows"]]


def on_proofs(data: dict) -> list[str]:
    return [row_id for page in data["proofs"] for row_id in page["ids"]]


def snapshot(folder: Path) -> list[tuple]:
    return sorted(
        (str(path.relative_to(folder)), path.stat().st_size, path.stat().st_mtime_ns,
         hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
        for path in folder.rglob("*"))


def nothing_written(work: Path) -> bool:
    return not work.exists() or not list(work.iterdir())


def said_with_log(said: str, caplog) -> str:
    return said + "\n".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)


# --------------------------------------------------------------------------- the Kindle folder is only read

def test_build_leaves_the_kindle_folder_unchanged(capfd, kindle, work):
    put(kindle, CURLY)
    put(kindle, "Zoë.azw3")
    put(kindle, "SB_notes.kfx")
    put(kindle, "extra.epub")
    put(kindle, ".intermediates/old.kfx")
    before = snapshot(kindle)
    code, _, _ = build(capfd, kindle, work)
    assert code == 0
    assert snapshot(kindle) == before


# --------------------------------------------------------------------------- happy paths

def test_only_kindle_files_in_the_folder_are_rows_and_no_name_is_printed(capfd, caplog, kindle, work):
    caplog.set_level(logging.DEBUG)
    names = [CURLY, "Plain - Bo Li.kfx", "Zoë.AZW3"]
    for name in names:
        put(kindle, name)
    put(kindle, "Plain_visual_qa_report.json")
    put(kindle, "Other.epub")
    put(kindle, ".intermediates/old.kfx")
    (kindle / "folder.kfx").mkdir()

    code, line, said = build(capfd, kindle, work)

    assert code == 0
    assert line == {
        "event": "cover_sheet_built", "sheet": "20260305-1", "rows": 3,
        "states": {"cover": 3, "no_cover": 0, "unreadable": 0}, "unreadable_codes": {},
        "missing_title": 0, "missing_author": 0, "own": 0, "left_out": 0, "proof_pages": 1, "exit_code": 0}
    data = rows_of(work, "20260305-1")
    assert data["schema"] == "cover-sheet-rows/1" and data["sheet"] == "20260305-1"
    assert data["built_ns"] == DAY_NS
    assert data["kindle_dir"] == str(kindle.resolve())
    assert [row["id"] for row in data["rows"]] == ["c001", "c002", "c003"]
    assert [row["file"] for row in data["rows"]] == names
    assert data["rows_digest"] == cover_sheet.rows_digest(data["rows"])
    assert data["left_out"] == []
    assert data["proofs"] == [{"file": "proofs/proof-01.png", "ids": ["c001", "c002", "c003"]}]
    said = said_with_log(said, caplog)
    for secret in [*names, "Ann Smith", "Bo Li", "Zoë", CANARY]:
        assert secret not in said


def test_a_row_holds_the_files_digest_and_details_and_its_cover_as_read(capfd, kindle, work):
    path = put(kindle, CURLY)
    build(capfd, kindle, work)
    row, = rows_of(work, "20260305-1")["rows"]
    assert row == {
        "id": "c001", "file": CURLY, "bytes": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "state": "cover",
        "title": f"{CANARY} title", "author": f"{CANARY} writer", "year": 1987,
        "title_missing": False, "author_missing": False, "title_cleaned": False, "author_cleaned": False,
        "cover_sha256": hashlib.sha256(jpeg()).hexdigest(), "cover": "covers/c001.jpg", "own": False}
    assert (work / "20260305-1" / "covers" / "c001.jpg").read_bytes() == jpeg()


@pytest.mark.parametrize("key", ["id", "file", "sha256", "cover_sha256", "state"])
def test_rows_digest_changes_with_each_bound_key_and_no_other(key):
    rows = [{"id": "c001", "file": "Zoë.kfx", "sha256": "a", "cover_sha256": "b", "state": "cover", "title": "x"}]
    digest = cover_sheet.rows_digest(rows)
    assert cover_sheet.rows_digest([{**rows[0], "title": "y"}]) == digest
    assert cover_sheet.rows_digest([{**rows[0], key: "changed"}]) != digest


def test_an_sb_file_is_joes_own_and_on_no_proof_page(capfd, kindle, work):
    put(kindle, "Plain - Bo Li.kfx")
    put(kindle, "SB_notes.kfx")
    _, line, _ = build(capfd, kindle, work)
    data = rows_of(work, "20260305-1")
    assert [(row["file"], row["own"]) for row in data["rows"]] == [
        ("Plain - Bo Li.kfx", False), ("SB_notes.kfx", True)]
    assert on_proofs(data) == ["c001"]
    assert line["own"] == 1


def test_own_patterns_match_the_file_name_in_any_case_and_keep_it_off_the_proof_pages(capfd, kindle, work):
    for name in ["Course One.kfx", "course two.azw3", "Diary [draft].kfx", "Plain - Bo Li.kfx"]:
        put(kindle, name)
    _, line, _ = build(capfd, kindle, work, "--own", "COURSE*", "--own", "Diary [draft].kfx")
    data = rows_of(work, "20260305-1")
    assert [row["file"] for row in data["rows"] if not row["own"]] == ["Plain - Bo Li.kfx"]
    assert on_proofs(data) == [row["id"] for row in data["rows"] if not row["own"]]
    assert line["own"] == 3


@pytest.mark.parametrize("name, own", [
    ("sb_notes.kfx", True), ("Sb_notes.kfx", True), ("SB_notes.azw3", True), ("sB_notes.kfx", True),
    ("NSB_notes.kfx", False), ("notes sb_.kfx", False),
])
def test_a_name_that_starts_with_sb_in_any_case_is_joes_own(capfd, kindle, work, name, own):
    put(kindle, name)
    _, line, _ = build(capfd, kindle, work)
    data = rows_of(work, "20260305-1")
    assert [row["own"] for row in data["rows"]] == [own]
    assert on_proofs(data) == ([] if own else ["c001"])
    assert line["own"] == int(own)


def test_only_own_books_give_rows_and_no_proof_page(capfd, kindle, work):
    put(kindle, "SB_notes.kfx")
    code, line, _ = build(capfd, kindle, work)
    assert (code, line["rows"], line["proof_pages"]) == (0, 1, 0)
    assert rows_of(work, "20260305-1")["proofs"] == []


def test_the_work_folder_comes_from_the_environment_then_from_the_user_folder(capfd, kindle, tmp_path, monkeypatch):
    put(kindle, "Plain - Bo Li.kfx")
    for expected in [tmp_path / "localappdata" / "EbookAutomation" / "cover-sheet", tmp_path / "from-env"]:
        if expected.name == "from-env":
            monkeypatch.setenv(cover_sheet.ENV_DIR, str(expected))
        code = cover_sheet.main(["build", "--kindle-dir", str(kindle)], reader=Reader(), now=lambda: DAY_NS,
                                find_meta=lambda config: EBOOK_META)
        capfd.readouterr()
        assert code == 0 and (expected / "20260305-1" / "rows.json").is_file()


def test_the_kindle_folder_comes_from_the_config_when_it_is_not_named(capfd, kindle, work, tmp_path):
    put(kindle, "Plain - Bo Li.kfx")
    config = tmp_path / "settings.json"
    config.write_text(json.dumps({"paths": {"kindle": str(kindle)}}), encoding="utf-8")
    code = cover_sheet.main(["build", "--config", str(config), "--work-dir", str(work)],
                            reader=Reader(), now=lambda: DAY_NS, find_meta=lambda path: EBOOK_META)
    assert code == 0
    assert rows_of(work, "20260305-1")["kindle_dir"] == str(kindle.resolve())


def test_two_sheets_on_one_day_end_in_1_and_2(capfd, kindle, work):
    put(kindle, "Plain - Bo Li.kfx")
    _, first, _ = build(capfd, kindle, work)
    _, second, _ = build(capfd, kindle, work, now=DAY_NS + HOUR_NS)
    assert (first["sheet"], second["sheet"]) == ("20260305-1", "20260305-2")
    assert sorted(path.name for path in work.iterdir()) == ["20260305-1", "20260305-2"]


# --------------------------------------------------------------------------- build --new

def test_new_takes_only_the_file_written_after_the_newest_sheet(capfd, kindle, work):
    put(kindle, "Old - Bo Li.kfx")
    build(capfd, kindle, work)
    put(kindle, "Later - Ann Smith.kfx", written_ns=DAY_NS + HOUR_NS)
    _, line, _ = build(capfd, kindle, work, "--new", now=DAY_NS + 2 * HOUR_NS)
    assert files_of(work, line["sheet"]) == ["Later - Ann Smith.kfx"]
    _, everything, _ = build(capfd, kindle, work, now=DAY_NS + 3 * HOUR_NS)
    assert files_of(work, everything["sheet"]) == ["Later - Ann Smith.kfx", "Old - Bo Li.kfx"]


def test_new_goes_by_the_start_of_the_newest_sheet_not_the_first(capfd, kindle, work):
    put(kindle, "Old - Bo Li.kfx")
    build(capfd, kindle, work)
    put(kindle, "Between.kfx", written_ns=DAY_NS + HOUR_NS)
    build(capfd, kindle, work, now=DAY_NS + 2 * HOUR_NS)
    _, line, _ = build(capfd, kindle, work, "--new", now=DAY_NS + 3 * HOUR_NS)
    assert line["rows"] == 0 and line["sheet"] is None


def test_new_with_nothing_newer_writes_no_folder(capfd, kindle, work):
    put(kindle, "Old - Bo Li.kfx")
    build(capfd, kindle, work)
    reader = Reader()
    code, line, _ = build(capfd, kindle, work, "--new", reader=reader, now=DAY_NS + HOUR_NS)
    assert (code, line["rows"], line["sheet"], line["proof_pages"]) == (0, 0, None, 0)
    assert reader.seen == []
    assert [path.name for path in work.iterdir()] == ["20260305-1"]


def test_new_in_an_empty_work_folder_takes_all_files(capfd, kindle, work):
    put(kindle, "A.kfx")
    put(kindle, "B.azw3")
    work.mkdir()
    code, line, _ = build(capfd, kindle, work, "--new")
    assert (code, line["rows"], line["sheet"]) == (0, 2, "20260305-1")


def test_new_with_only_a_changing_file_writes_no_sheet_and_exits_1(capfd, kindle, work):
    put(kindle, "A.kfx")
    build(capfd, kindle, work)
    put(kindle, "B.kfx", written_ns=DAY_NS + HOUR_NS)
    code, line, _ = build(capfd, kindle, work, "--new", now=DAY_NS + 2 * HOUR_NS,
                          reader=Reader(effects={"B.kfx": _lengthen}))
    assert (code, line["rows"], line["left_out"], line["sheet"]) == (1, 0, 1, None)
    assert [path.name for path in work.iterdir()] == ["20260305-1"]


def test_a_removed_sheet_does_not_give_its_neighbours_number_again(capfd, kindle, work):
    put(kindle, "Plain - Bo Li.kfx")
    build(capfd, kindle, work)
    build(capfd, kindle, work, now=DAY_NS + HOUR_NS)
    shutil.rmtree(work / "20260305-1")
    second = snapshot(work / "20260305-2")
    _, line, _ = build(capfd, kindle, work, now=DAY_NS + 2 * HOUR_NS)
    assert line["sheet"] == "20260305-3"
    assert snapshot(work / "20260305-2") == second


def test_new_passes_over_a_sheet_whose_rows_cannot_be_read_and_says_so(capfd, caplog, kindle, work):
    caplog.set_level(logging.DEBUG)
    old, between, later = f"A {CANARY} old.kfx", f"B {CANARY} between.kfx", f"C {CANARY} later.kfx"
    put(kindle, old)
    build(capfd, kindle, work)
    put(kindle, between, written_ns=DAY_NS + HOUR_NS)
    build(capfd, kindle, work, now=DAY_NS + 2 * HOUR_NS)
    put(kindle, later, written_ns=DAY_NS + 3 * HOUR_NS)
    (work / "20260305-2" / "rows.json").write_text(f"not json {CANARY}", encoding="utf-8")

    caplog.clear()
    _, line, said = build(capfd, kindle, work, "--new", now=DAY_NS + 4 * HOUR_NS)

    assert files_of(work, line["sheet"]) == [between, later]      # by the first sheet
    assert "a sheet without readable rows was passed over" in [record.getMessage() for record in caplog.records]
    said = said_with_log(said, caplog)
    assert CANARY not in said and ".kfx" not in said

    for folder in work.iterdir():
        (folder / "rows.json").write_text(f"not json {CANARY}", encoding="utf-8")
    caplog.clear()
    _, line, said = build(capfd, kindle, work, "--new", now=DAY_NS + 5 * HOUR_NS)
    assert files_of(work, line["sheet"]) == [old, between, later]
    said = said_with_log(said, caplog)
    assert CANARY not in said and ".kfx" not in said


def _refuse_to_open(monkeypatch, name: str, error: type[OSError]) -> None:
    """The one file ``name`` cannot be hashed."""
    real = cover_sheet._sha256

    def sha256(path: Path) -> str:
        if path.name == name:
            raise error(f"cannot open {path}")
        return real(path)

    monkeypatch.setattr(cover_sheet, "_sha256", sha256)


def test_new_takes_a_file_the_newest_sheet_left_out_although_it_is_older(capfd, kindle, work, monkeypatch):
    put(kindle, "A on the sheet.kfx")
    put(kindle, "B held.kfx")
    with monkeypatch.context() as held:
        _refuse_to_open(held, "B held.kfx", PermissionError)
        _, first, _ = build(capfd, kindle, work)
    assert files_of(work, first["sheet"]) == ["A on the sheet.kfx"]
    assert (kindle / "B held.kfx").stat().st_mtime_ns < rows_of(work, first["sheet"])["built_ns"]

    code, line, _ = build(capfd, kindle, work, "--new", now=DAY_NS + HOUR_NS)

    assert (code, line["left_out"]) == (0, 0)
    assert files_of(work, line["sheet"]) == ["B held.kfx"]


@pytest.mark.parametrize("error, reason, words", [
    (PermissionError, "not_opened", "it could not be opened (another program was using it)"),
    (FileNotFoundError, "changed", "it changed while it was read (written again, or removed)"),
])
def test_a_file_that_cannot_be_opened_is_left_out_with_its_reason(
        capfd, caplog, kindle, work, monkeypatch, error, reason, words):
    caplog.set_level(logging.DEBUG)
    name = f"{CANARY} held.kfx"
    put(kindle, "A.kfx")
    put(kindle, name)
    _refuse_to_open(monkeypatch, name, error)

    code, line, said = build(capfd, kindle, work)

    assert (code, line["rows"], line["left_out"], line["exit_code"]) == (1, 1, 1, 1)
    assert rows_of(work, line["sheet"])["left_out"] == [{"file": name, "reason": reason}]
    assert f"<li>{name}: {words}</li>" in (work / line["sheet"] / "sheet.html").read_text(encoding="utf-8")
    assert CANARY not in said_with_log(said, caplog)


# --------------------------------------------------------------------------- proof pages

def make_rows(folder: Path, count: int, *, without_picture: tuple[int, ...] = ()) -> list[dict]:
    (folder / "covers").mkdir(parents=True)
    rows = []
    for number in range(1, count + 1):
        row_id = f"c{number:03d}"
        cover = None if number in without_picture else f"covers/{row_id}.jpg"
        if cover:
            (folder / cover).write_bytes(jpeg())
        rows.append({"id": row_id, "cover": cover, "own": False, "file": f"{CANARY}.kfx", "title": CANARY})
    return rows


def test_n_plus_6_rows_give_two_proof_pages_with_every_id_on_one(tmp_path):
    per_page = 8
    rows = make_rows(tmp_path, per_page + 6, without_picture=(3,))
    rows[1]["own"] = True
    pages = cover_sheet_page.render_proofs(rows, tmp_path, per_page=per_page)
    assert [page["file"] for page in pages] == ["proofs/proof-01.png", "proofs/proof-02.png"]
    assert [len(page["ids"]) for page in pages] == [8, 5]
    assert [row_id for page in pages for row_id in page["ids"]] == [row["id"] for row in rows if not row["own"]]
    for page in pages:
        with Image.open(tmp_path / page["file"]) as picture:
            picture.verify()


def test_about_twenty_covers_go_on_a_page(tmp_path):
    pages = cover_sheet_page.render_proofs(make_rows(tmp_path, 26), tmp_path)
    assert cover_sheet_page.PROOF_PER_PAGE == 20
    assert [len(page["ids"]) for page in pages] == [20, 6]


def test_a_row_without_a_picture_has_a_grey_tile_and_its_id(tmp_path, monkeypatch):
    lettered: list[str] = []
    real = cover_sheet_page.ImageDraw.ImageDraw.text

    def text(draw, position, value, *args, **kwargs):
        lettered.append(value)
        return real(draw, position, value, *args, **kwargs)

    monkeypatch.setattr(cover_sheet_page.ImageDraw.ImageDraw, "text", text)
    rows = make_rows(tmp_path, 2, without_picture=(2,))
    page, = cover_sheet_page.render_proofs(rows, tmp_path)
    assert lettered == ["c001", "c002"]     # ids only: no file name, no title
    with Image.open(tmp_path / page["file"]) as picture:
        assert picture.convert("RGB").getpixel(cover_sheet_page.cell_centre(1)) == cover_sheet_page.TILE


@pytest.mark.parametrize("size", [(100, 400), (800, 400), (60, 80)])
def test_a_cover_is_fitted_into_its_cell_without_distortion(tmp_path, size):
    red = (220, 0, 0)
    rows = make_rows(tmp_path, 1)
    (tmp_path / rows[0]["cover"]).write_bytes(jpeg(red, size))
    page, = cover_sheet_page.render_proofs(rows, tmp_path)
    with Image.open(tmp_path / page["file"]) as picture:
        channels = picture.convert("RGB").split()
    # Red alone: the page is dark and the lettering white.
    strong_red = channels[0].point(lambda v: 255 if v > 180 else 0)
    weak_green = channels[1].point(lambda v: 255 if v < 60 else 0)
    left, top, right, bottom = ImageChops.multiply(strong_red, weak_green).getbbox()
    assert (right - left) / (bottom - top) == pytest.approx(size[0] / size[1], rel=0.02)
    assert right - left <= cover_sheet_page.CELL_WIDTH and bottom - top <= cover_sheet_page.CELL_HEIGHT


# --------------------------------------------------------------------------- rows that need a look

def test_an_unreadable_file_is_a_row_with_its_code_and_exit_1(capfd, kindle, work):
    put(kindle, "A.kfx")
    put(kindle, "B.kfx")
    put(kindle, "C.kfx")
    reader = Reader(states={"B.kfx": "unreadable:timeout", "C.kfx": "no_cover"})
    code, line, _ = build(capfd, kindle, work, reader=reader)
    assert code == 1
    assert line["states"] == {"cover": 1, "no_cover": 1, "unreadable": 1}
    assert line["unreadable_codes"] == {"timeout": 1}
    assert (line["missing_title"], line["missing_author"]) == (1, 1)
    data = rows_of(work, "20260305-1")
    assert [row["state"] for row in data["rows"]] == ["cover", "unreadable:timeout", "no_cover"]
    assert [row["cover"] for row in data["rows"]] == ["covers/c001.jpg", None, None]
    assert on_proofs(data) == ["c001", "c002", "c003"]


def _lengthen(path: Path) -> None:
    before = path.stat()
    with path.open("ab") as handle:
        handle.write(b"more")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def _touch(path: Path) -> None:
    os.utime(path, ns=(DAY_NS, DAY_NS))


@pytest.mark.parametrize("change", [_lengthen, _touch, Path.unlink], ids=["longer", "written_again", "gone"])
def test_a_file_that_changes_while_it_is_read_is_left_out_and_not_a_row(capfd, caplog, kindle, work, change):
    caplog.set_level(logging.DEBUG)
    put(kindle, "A.kfx")
    put(kindle, f"{CANARY} moving.kfx")
    put(kindle, "Z.kfx")
    code, line, said = build(capfd, kindle, work, reader=Reader(effects={f"{CANARY} moving.kfx": change}))
    assert (code, line["rows"], line["left_out"]) == (1, 2, 1)
    data = rows_of(work, "20260305-1")
    assert [(row["id"], row["file"]) for row in data["rows"]] == [("c001", "A.kfx"), ("c002", "Z.kfx")]
    assert data["left_out"] == [{"file": f"{CANARY} moving.kfx", "reason": "changed"}]
    assert CANARY not in said_with_log(said, caplog)


# --------------------------------------------------------------------------- refusals

def test_every_file_unreadable_is_refused_and_nothing_is_written(capfd, kindle, work):
    put(kindle, "A.kfx")
    put(kindle, "B.azw3")
    reader = Reader(states={"A.kfx": "unreadable:nothing_read", "B.azw3": "unreadable:timeout"})
    code, line, _ = build(capfd, kindle, work, reader=reader)
    assert code == 2
    assert line == {"event": "cover_sheet_refused", "reason": "nothing_readable", "exit_code": 2}
    assert nothing_written(work)


def test_a_folder_without_kindle_files_is_nothing_readable(capfd, kindle, work):
    put(kindle, "A.epub")
    code, line, _ = build(capfd, kindle, work)
    assert (code, line["reason"]) == (2, "nothing_readable")
    assert nothing_written(work)


def test_no_kindle_folder_is_exit_3(capfd, tmp_path, work):
    code, line, _ = build(capfd, tmp_path / f"{CANARY} gone", work)
    assert (code, line["reason"]) == (3, "no_kindle_folder")
    assert not work.exists()


@pytest.mark.parametrize("marker", ["folder", "file"])
def test_a_work_folder_inside_a_git_work_tree_is_refused(capfd, kindle, tmp_path, marker):
    put(kindle, "A.kfx")
    tree = tmp_path / "tree"
    tree.mkdir()
    if marker == "folder":
        (tree / ".git").mkdir()
    else:
        (tree / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    for work in [tree, tree / "deeper" / "work"]:
        code, line, _ = build(capfd, kindle, work)
        assert (code, line["reason"]) == (3, "work_dir_refused")
    assert [path.name for path in tree.iterdir()] == [".git"]


def test_a_work_folder_that_is_the_kindle_folder_or_inside_it_is_refused(capfd, kindle):
    put(kindle, "A.kfx")
    before = snapshot(kindle)
    for work in [kindle, kindle / "sheets", Path(str(kindle).upper()) / "sheets"]:
        code, line, _ = build(capfd, kindle, work)
        assert (code, line["reason"]) == (3, "work_dir_refused")
    assert snapshot(kindle) == before


@pytest.mark.parametrize("inside", ["git_work_tree", "kindle_folder"])
def test_a_relative_work_folder_is_refused_by_where_it_really_lies(capfd, kindle, tmp_path, monkeypatch, inside):
    put(kindle, "A.kfx")
    here = kindle
    if inside == "git_work_tree":
        here = tmp_path / "tree"
        (here / ".git").mkdir(parents=True)
    monkeypatch.chdir(here)
    before = snapshot(here)

    code = cover_sheet.main(["build", "--kindle-dir", str(kindle), "--work-dir", "sheets"],
                            reader=Reader(), now=lambda: DAY_NS, find_meta=lambda config: EBOOK_META)

    assert code == 3
    assert json.loads(capfd.readouterr().out) == {
        "event": "cover_sheet_refused", "reason": "work_dir_refused", "exit_code": 3}
    assert snapshot(here) == before


def test_no_ebook_meta_is_exit_3(capfd, kindle, work):
    put(kindle, "A.kfx")
    reader = Reader()
    code, line, _ = build(capfd, kindle, work, reader=reader, find_meta=lambda config: None)
    assert (code, line["reason"]) == (3, "no_calibre")
    assert reader.seen == [] and not work.exists()


def _fails(path: Path) -> None:
    raise RuntimeError(f"cannot read {CANARY} {path}")


def test_a_reader_that_raises_leaves_no_sheet_and_no_half_built_folder(capfd, caplog, kindle, work):
    caplog.set_level(logging.DEBUG)
    put(kindle, "A.kfx")
    put(kindle, "B.kfx")
    code, line, said = build(capfd, kindle, work, reader=Reader(effects={"B.kfx": _fails}))
    assert code == 3
    assert line == {"event": "cover_sheet_refused", "reason": "error", "exit_code": 3}
    assert nothing_written(work)
    assert CANARY not in said_with_log(said, caplog)


@pytest.mark.parametrize("where", ["render_proofs", "rename"])
def test_a_failure_while_the_sheet_is_written_leaves_no_half_built_folder(
        capfd, caplog, kindle, work, monkeypatch, where):
    caplog.set_level(logging.DEBUG)
    put(kindle, "A.kfx")
    built: list[list[Path]] = []       # main() catches everything, so nothing is asserted in here

    def fail(*args, **kwargs):
        built.append(list(work.glob("*.building-*/rows.json" if where == "rename" else "*.building-*/covers/*")))
        raise OSError(f"cannot write {CANARY}")

    if where == "rename":
        monkeypatch.setattr(cover_sheet.os, "rename", fail)
    else:
        monkeypatch.setattr(cover_sheet.cover_sheet_page, "render_proofs", fail)
    code, line, said = build(capfd, kindle, work)
    assert (code, line["reason"]) == (3, "error")
    assert len(built) == 1 and built[0], "the sheet was not half built when it failed"
    assert nothing_written(work)
    assert CANARY not in said_with_log(said, caplog)


@pytest.mark.parametrize("during", ["reading", "drawing"])
def test_a_build_stopped_by_hand_says_one_line_and_leaves_no_folder(
        capfd, caplog, kindle, work, monkeypatch, during):
    caplog.set_level(logging.DEBUG)
    put(kindle, f"A {CANARY}.kfx")
    put(kindle, f"B {CANARY}.kfx")

    def stop(*args, **kwargs):
        raise KeyboardInterrupt

    reader = Reader()
    if during == "reading":
        reader = Reader(effects={f"B {CANARY}.kfx": stop})
    else:
        monkeypatch.setattr(cover_sheet.cover_sheet_page, "render_proofs", stop)
    try:
        code, line, said = build(capfd, kindle, work, reader=reader)
    except KeyboardInterrupt:                # would end the whole pytest run
        pytest.fail("the interrupt came out of main")

    assert code == 3
    assert line == {"event": "cover_sheet_refused", "reason": "interrupted", "exit_code": 3}
    assert nothing_written(work)
    assert CANARY not in said_with_log(said, caplog)


def test_a_rename_windows_refuses_for_a_moment_is_tried_again(capfd, kindle, work, monkeypatch):
    put(kindle, "A.kfx")
    real, tries = os.rename, []

    def held(source, target):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError("held")
        real(source, target)

    monkeypatch.setattr(cover_sheet.os, "rename", held)
    code, _, _ = build(capfd, kindle, work)
    assert code == 0 and len(tries) == 3
    assert [path.name for path in work.iterdir()] == ["20260305-1"]


@pytest.mark.parametrize("argv", [["build", f"--{CANARY}"], ["build", f"{CANARY}.kfx"], [], [f"{CANARY}"]],
                         ids=["unknown_option", "stray_word", "no_command", "unknown_command"])
def test_a_usage_error_exits_3_not_2_and_repeats_nothing(capfd, argv):
    code = cover_sheet.main(argv)
    out, err = capfd.readouterr()
    assert code == 3
    assert json.loads(out) == {"event": "cover_sheet_refused", "reason": "usage", "exit_code": 3}
    assert CANARY not in out + err


def test_an_unknown_option_exits_3_from_the_command_line(tmp_path):
    done = subprocess.run([sys.executable, str(TOOLS / "cover_sheet.py"), "build", "--nope"],
                          capture_output=True, timeout=60)
    assert done.returncode == 3
    assert json.loads(done.stdout)["reason"] == "usage"


# --------------------------------------------------------------------------- the installed Calibre

INSTALLED = find_ebook_meta()
needs_calibre = pytest.mark.skipif(INSTALLED is None, reason="Calibre is not installed")


def _make_book(folder: Path, path: Path, title: str, author: str, *options: str) -> None:
    page = folder / "page.html"
    page.write_text("<html><body><p>Invented words about water.</p></body></html>", encoding="utf-8")
    convert = INSTALLED.with_name("ebook-convert" + INSTALLED.suffix)
    subprocess.run([str(convert), str(page), str(path), "--title", title, "--authors", author, *options],
                   capture_output=True, check=True, timeout=300)


@needs_calibre
def test_three_books_made_with_calibre_give_one_picture_and_one_proof_page(tmp_path, kindle, work):
    plain = tmp_path / "plain.jpg"
    plain.write_bytes(jpeg())
    _make_book(tmp_path, kindle / "A Covered - Ann Smith.azw3", "Water Wells", "Ann Smith", "--cover", str(plain))
    _make_book(tmp_path, kindle / "B Bare - Bo Li.azw3", "Dry Rivers", "Bo Li")
    put(kindle, "C Nothing.kfx", data=b"not a book")
    before = snapshot(kindle)

    done = subprocess.run(
        [sys.executable, str(TOOLS / "cover_sheet.py"), "build", "--kindle-dir", str(kindle),
         "--work-dir", str(work)], capture_output=True, timeout=600)

    assert done.returncode == 1
    line, = done.stdout.decode("utf-8").splitlines()
    line = json.loads(line)
    assert (line["rows"], line["proof_pages"], line["unreadable_codes"]) == (3, 1, {"nothing_read": 1})
    data = rows_of(work, line["sheet"])
    assert [row["state"] for row in data["rows"]] == ["cover", "no_cover", "unreadable:nothing_read"]
    assert [row["title"] for row in data["rows"]] == ["Water Wells", "Dry Rivers", None]
    sheet = work / line["sheet"]
    assert [path.name for path in (sheet / "covers").iterdir()] == ["c001.jpg"]
    for picture in [sheet / "covers" / "c001.jpg", sheet / "proofs" / "proof-01.png"]:
        with Image.open(picture) as image:
            image.load()
    said = done.stdout + done.stderr
    for secret in [b"Water Wells", b"Dry Rivers", b"Ann Smith", b"Bo Li", b"Nothing.kfx"]:
        assert secret not in said
    assert b"row c001 state=cover" in done.stderr
    assert snapshot(kindle) == before
