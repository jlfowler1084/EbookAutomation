"""EB-496 Unit 4: ``take``, Joe's answers read back and counted.

The sheets are built by ``cover_sheet.py build`` with a stand-in reader, in temporary folders, and the
Downloads folder is a temporary one too. Two tests build the answers with the page's own script under
Node, and fail without ``node``. All titles, names and pictures here are invented.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

# The helpers and fixtures of the page tests (that module puts ``tools`` on the path).
from test_cover_sheet_page import (CANARY, DAY_NS, EBOOK_META, FOUR, META, Page, build, contents,  # noqa: F401
                                   details, good_answers, guess, kindle, node, page_of, record_of, work)

import cover_sheet  # noqa: E402
import cover_sheet_page  # noqa: E402
from book_own_cover import MAX_DETAIL_CHARS  # noqa: E402

PAGE_A, PAGE_B, PAGE_C, PAGE_D = "a" * 32, "b" * 32, "c" * 32, "d" * 32
SAVE_A, SAVE_B, SAVE_C, SAVE_D = "1" * 32, "2" * 32, "3" * 32, "4" * 32

# FOUR, with the canary in a file name as well as in a title and an author.
BOOKS = {f"A {CANARY} - Ann Smith.kfx": details(f"{CANARY} Slip", f"{CANARY} Writer", year=1969),
         "B Title - Bo Li.kfx": details("Dry Rivers", "Bo Li", year=1970),
         "C Bare.kfx": details("No Picture", None, state="no_cover"),
         "D Plain.kfx": details("Hills", "Cy Young")}


@pytest.fixture(autouse=True)
def never_the_real_folders(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))      # Path.home(), so Downloads
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.delenv(cover_sheet.ENV_DIR, raising=False)


@pytest.fixture
def downloads(tmp_path) -> Path:
    folder = tmp_path / f"downloads {CANARY}"
    folder.mkdir()
    return folder


@pytest.fixture
def folder(kindle, work) -> Path:
    return build(kindle, work, BOOKS)


def answers(folder: Path, *, save: str = SAVE_A, page: str = PAGE_A, based_on: str | None = None,
            minute: int = 0, ticks: tuple[str, ...] = (), looked: bool = True, **edits: dict) -> dict:
    """A right answers file for the sheet. ``edits`` go by row id: ``c002={"title": "x"}``."""
    data = good_answers(record_of(folder))
    data.update(save_id=save, page_id=page, based_on=based_on, looked_at_all=looked,
                saved=f"2026-03-05T12:{minute:02d}:00.000Z")
    for row in data["rows"]:
        row["replace"] = row["id"] in ticks
        row.update(edits.get(row["id"], {}))
    return data


def name_of(folder: Path, number: str = "") -> str:
    return f"cover-sheet-{folder.name}-answers{number}.json"


def put(path: Path, data: object, age: int = 0) -> Path:
    """Write an answers file. A larger ``age`` is an older file."""
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
    written = DAY_NS - age * 10**9
    os.utime(path, ns=(written, written))
    return path


def take(capfd, work: Path, downloads: Path, *options: str) -> tuple[int, dict, str]:
    capfd.readouterr()
    code = cover_sheet.main(["take", "--work-dir", str(work), "--downloads", str(downloads), *options])
    out, err = capfd.readouterr()
    assert len(out.splitlines()) == 1, out
    line = json.loads(out)
    assert line["exit_code"] == code
    return code, line, out + err


def everything(folder: Path) -> dict[str, bytes | None]:
    """Every file and folder of a sheet, byte for byte."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() if path.is_file() else None
            for path in folder.rglob("*")}


def taken(folder: Path) -> dict:
    return json.loads((folder / "answers.json").read_text(encoding="utf-8"))


def assert_refused(capfd, work, downloads, folder, reason: str, *options: str, code: int = 2) -> str:
    before = everything(folder)
    got, line, said = take(capfd, work, downloads, *options)
    assert (got, line) == (code, {"event": "cover_sheet_refused", "reason": reason, "exit_code": code})
    assert everything(folder) == before
    return said


@pytest.fixture
def ticked_ids(monkeypatch) -> list[list[dict]]:
    """What ``render_proofs`` returned, call by call."""
    calls: list[list[dict]] = []
    real = cover_sheet_page.render_proofs

    def render(*args, **kwargs):
        pages = real(*args, **kwargs)
        calls.append(pages)
        return pages

    monkeypatch.setattr(cover_sheet_page, "render_proofs", render)
    return calls


# --------------------------------------------------------------------------- happy paths

def test_two_ticked_of_three_rows_are_recorded_and_counted(capfd, kindle, work, downloads):
    books = dict(list(BOOKS.items())[:3])
    folder = build(kindle, work, books)
    data = answers(folder, ticks=("c001", "c003"))
    put(downloads / name_of(folder), data)

    code, line, _ = take(capfd, work, downloads)

    assert code == 0
    assert line == {
        "event": "cover_sheet_taken", "sheet": folder.name, "source": "downloads", "rows": 3,
        "looked_at_all": True, "ticked": 2, "ticked_no_cover": 1, "ticked_unreadable": 0,
        "ticked_by_reason": {"slip": 0, "blank": 0, "text_page": 0, "other": 0}, "ticked_by_joe_alone": 1,
        "guess_kept": 0, "guess_removed": 0, "marked_ticked": 0, "marked_left": 0, "own": 0, "ticked_own": 0,
        "usable_details": 1, "details_corrected": 0, "ticked_with_year": 1, "ticked_before_1970": 1,
        "ticked_proof_pages": 1, "exit_code": 0}
    assert taken(folder) == data
    assert (folder / "ticked" / "ticked-01.png").is_file()
    assert sorted(path.name for path in folder.iterdir()) == [
        "answers.json", "covers", "proofs", "rows.json", "saves.json", "sheet.html", "ticked"]


def test_the_page_is_written_again_from_the_taken_answers(capfd, work, downloads, folder):
    put(downloads / name_of(folder),
        answers(folder, ticks=("c002", "c004"), c002={"title": "Typed by Joe"}))
    take(capfd, work, downloads)
    page = page_of(folder)
    assert [page.ticked(row_id) for row_id in page.cards] == [False, True, False, True]
    assert page.value("c002", "title") == "Typed by Joe"
    assert "from-answers" in page.ids and "which have been taken" in page.words
    assert page.state()["based_on"] == SAVE_A


def test_a_filled_in_title_is_usable_and_corrected_and_a_handle_author_is_not_usable(
        capfd, kindle, work, downloads):
    folder = build(kindle, work, {"A.kfx": details(None, "Ann Smith", year=1950),
                                  "B.kfx": details("Hills", "moocow", year=2001),
                                  "C.kfx": details("Unticked", None)})
    put(downloads / name_of(folder),
        answers(folder, ticks=("c001", "c002"), c001={"title": " Water Wells "}, c003={"title": "changed"}))
    _, line, _ = take(capfd, work, downloads)
    assert (line["usable_details"], line["details_corrected"]) == (1, 1)
    assert (line["ticked_with_year"], line["ticked_before_1970"]) == (2, 1)


def test_the_guess_and_the_marks_are_counted(capfd, kindle, work, downloads):
    folder = build(kindle, work, {**BOOKS, "E Extra.kfx": details("Fields", "Di Ray")})
    guess(capfd, work, "--poor", "c001=slip", "c002=blank", "--look", "c004=title_page", "c005=unsure")
    put(downloads / name_of(folder), answers(folder, ticks=("c001", "c004")))
    _, line, _ = take(capfd, work, downloads)
    assert line["ticked_by_reason"] == {"slip": 1, "blank": 0, "text_page": 0, "other": 0}
    assert (line["guess_kept"], line["guess_removed"], line["ticked_by_joe_alone"]) == (1, 1, 1)
    assert (line["marked_ticked"], line["marked_left"]) == (1, 1)
    assert "Guess: a library slip." in page_of(folder).cards["c001"]


def test_an_unreadable_row_that_is_ticked_is_counted(capfd, kindle, work, downloads):
    folder = build(kindle, work, {"A.kfx": details(), "B.kfx": details(state="unreadable:timeout")})
    put(downloads / name_of(folder), answers(folder, ticks=("c002",)))
    _, line, _ = take(capfd, work, downloads)
    assert (line["ticked_unreadable"], line["usable_details"], line["ticked_proof_pages"]) == (1, 0, 1)


def test_the_ticked_pages_hold_the_ticked_ids_without_joes_own_books(
        capfd, kindle, work, downloads, ticked_ids):
    folder = build(kindle, work, {**BOOKS, "SB_notes.kfx": details("Notes", "Me")})
    ticked_ids.clear()                                   # the build drew its own pages
    # c002: Joe's mark. c005: the build's mark, which Joe's answer does not lift.
    put(downloads / name_of(folder), answers(
        folder, ticks=("c001", "c002", "c004", "c005"), c002={"own": True}, c005={"own": False}))
    _, line, _ = take(capfd, work, downloads)
    pages, = ticked_ids
    assert [row_id for page in pages for row_id in page["ids"]] == ["c001", "c004"]
    assert (line["own"], line["ticked_own"], line["ticked"]) == (1, 1, 4)


def test_earlier_ticked_pages_do_not_stay_behind(capfd, kindle, work, downloads):
    folder = build(kindle, work, {f"B{n:02d}.kfx": details() for n in range(21)})
    every = tuple(f"c{n:03d}" for n in range(1, 22))
    put(downloads / name_of(folder), answers(folder, ticks=every))
    _, line, _ = take(capfd, work, downloads)
    assert line["ticked_proof_pages"] == 2
    assert sorted(path.name for path in (folder / "ticked").iterdir()) == ["ticked-01.png", "ticked-02.png"]

    put(downloads / name_of(folder, " (1)"),
        answers(folder, save=SAVE_B, based_on=SAVE_A, minute=1, ticks=("c001",)), age=-1)
    take(capfd, work, downloads)
    assert [path.name for path in (folder / "ticked").iterdir()] == ["ticked-01.png"]

    put(downloads / name_of(folder, " (2)"), answers(folder, save=SAVE_C, based_on=SAVE_B, minute=2), age=-2)
    _, line, _ = take(capfd, work, downloads)
    assert line["ticked_proof_pages"] == 0 and not (folder / "ticked").exists()
    assert not [path for path in folder.iterdir() if path.name.startswith("ticked")]


def test_not_looked_at_all_is_recorded_and_exits_1(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c001",), looked=False))
    code, line, _ = take(capfd, work, downloads)
    assert (code, line["looked_at_all"], line["ticked"]) == (1, False, 1)
    assert taken(folder)["looked_at_all"] is False


def test_taking_the_same_file_twice_gives_the_same_line(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)))
    _, first, _ = take(capfd, work, downloads)
    before = everything(folder)
    _, second, _ = take(capfd, work, downloads)
    assert first == second
    assert everything(folder) == before


# --------------------------------------------------------------------------- which file

@pytest.mark.parametrize("number", [" (1)", "(1)"], ids=["chrome", "firefox"])
def test_the_newer_numbered_copy_is_taken(capfd, work, downloads, folder, number):
    put(downloads / name_of(folder), answers(folder), age=60)
    put(downloads / name_of(folder, number),
        answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=5, ticks=("c001",)))
    code, line, _ = take(capfd, work, downloads)
    assert (code, line["ticked"]) == (0, 1)
    assert taken(folder)["save_id"] == SAVE_B


def test_a_file_of_another_name_in_downloads_is_never_read(capfd, work, downloads, folder):
    data = answers(folder)
    for name in ["answers.json", name_of(folder) + ".bak", "x" + name_of(folder), name_of(folder, " (x)"),
                 name_of(folder, " - Copy")]:
        put(downloads / name, data, age=-100)
    (downloads / name_of(folder, " (9)")).mkdir()
    assert_refused(capfd, work, downloads, folder, "no_file")


def test_downloads_is_the_users_folder_unless_named(capfd, work, folder, tmp_path):
    users = tmp_path / "user" / "Downloads"
    users.mkdir(parents=True)
    put(users / name_of(folder).upper(), answers(folder))
    capfd.readouterr()
    assert cover_sheet.main(["take", "--work-dir", str(work)]) == 0
    assert json.loads(capfd.readouterr().out)["source"] == "downloads"


def test_a_named_file_is_taken_whatever_its_name(capfd, work, downloads, folder, tmp_path):
    named = put(tmp_path / "mine.json", answers(folder))
    code, line, _ = take(capfd, work, downloads, "--file", str(named))
    assert (code, line["source"]) == (0, "file")


@pytest.mark.parametrize("missing", ["empty", "no_downloads", "no_named_file", "named_folder"])
def test_no_file_is_refused(capfd, work, downloads, folder, tmp_path, missing):
    options = {"no_named_file": ("--file", str(tmp_path / f"{CANARY}.json")),
               "named_folder": ("--file", str(tmp_path))}.get(missing, ())
    where = tmp_path / f"{CANARY} gone" if missing == "no_downloads" else downloads
    assert CANARY not in assert_refused(capfd, work, where, folder, "no_file", *options)


def test_replace_without_a_file_is_a_usage_error(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder))
    assert_refused(capfd, work, downloads, folder, "usage", "--replace", code=3)


def test_take_in_a_work_folder_inside_a_git_work_tree_is_refused(capfd, tmp_path, downloads):
    (tmp_path / "tree" / ".git").mkdir(parents=True)
    code, line, _ = take(capfd, tmp_path / "tree" / "work", downloads)
    assert (code, line["reason"]) == (3, "work_dir_refused")


# --------------------------------------------------------------------------- the strict reading

def test_a_bom_at_the_start_is_allowed(capfd, work, downloads, folder):
    put(downloads / name_of(folder), b"\xef\xbb\xbf" + json.dumps(answers(folder)).encode("utf-8"))
    assert take(capfd, work, downloads)[0] == 0


def test_a_file_over_the_limit_is_refused_without_being_read(capfd, work, downloads, folder, monkeypatch):
    text = json.dumps(answers(folder)).encode("utf-8")
    exact = put(downloads / name_of(folder), text + b" " * (cover_sheet.MAX_ANSWERS_BYTES - len(text)))
    assert take(capfd, work, downloads)[0] == 0
    put(exact, exact.read_bytes() + b" ")
    real = Path.read_bytes

    def read(path):
        assert path != exact, "read although it is too large"
        return real(path)

    before = everything(folder)
    monkeypatch.setattr(Path, "read_bytes", read)
    code, line, _ = take(capfd, work, downloads, "--file", str(exact))
    monkeypatch.undo()
    assert (code, line["reason"]) == (2, "bad_file")
    assert everything(folder) == before


@pytest.mark.parametrize("data", [
    f"not json {CANARY}".encode(), b"\xff\xfe\x00", b"[" * 100_000, b"[]", b"null",
    json.dumps({"schema": CANARY}).encode(), b"9" * 5000,
], ids=["text", "not_utf8", "deep", "list", "null", "other_schema", "long_number"])
def test_a_file_that_is_no_answers_file_is_bad_file(capfd, work, downloads, folder, data):
    put(downloads / name_of(folder), data)
    assert CANARY not in assert_refused(capfd, work, downloads, folder, "bad_file")


@pytest.mark.parametrize("sheet", ["..\\..\\x", "../../x", 20260305, None, "20260305-9", f"{CANARY}"])
def test_a_sheet_that_is_not_there_is_unknown_and_builds_no_path(capfd, work, downloads, folder, tmp_path, sheet):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "rows.json").write_text("not json", encoding="utf-8")   # reading it would be "error"
    data = answers(folder)
    if sheet is None:
        del data["sheet"]
    else:
        data["sheet"] = sheet
    put(downloads / name_of(folder), data)
    outside = everything(tmp_path)
    assert_refused(capfd, work, downloads, folder, "unknown_sheet")
    assert everything(tmp_path) == outside


@pytest.mark.parametrize("sheet", ["..\\..\\x", "../../x", 20260305, None])
def test_a_value_that_is_not_a_sheet_id_never_reaches_the_search(
        capfd, work, downloads, folder, monkeypatch, sheet):
    put(downloads / name_of(folder), {**answers(folder), "sheet": sheet})

    def searched(*args):
        raise AssertionError("searched")

    monkeypatch.setattr(cover_sheet, "find_sheet", searched)
    assert_refused(capfd, work, downloads, folder, "unknown_sheet")


def test_a_work_folder_without_a_sheet_is_unknown_sheet(capfd, work, downloads):
    data = {"schema": cover_sheet_page.ANSWERS_SCHEMA, "sheet": "20260305-1"}
    put(downloads / "cover-sheet-20260305-1-answers.json", data)
    code, line, _ = take(capfd, work, downloads)
    assert (code, line["reason"]) == (2, "unknown_sheet")
    assert not work.exists()


def _with(change):
    def apply(data: dict) -> dict:
        change(data)
        return data
    return apply


@pytest.mark.parametrize("change, reason", [
    (lambda data: data.update(rows_digest=CANARY), "changed:rows"),
    (lambda data: data["rows"].pop(), "incomplete"),
    (lambda data: data["rows"].append({**data["rows"][0], "id": "c099"}), "incomplete"),
    (lambda data: data["rows"][0].update(replace="yes"), "bad_value:replace"),
    (lambda data: data["rows"][0].update(title=f"{CANARY}\t"), "bad_value:title"),
    (lambda data: data["rows"][0].update(title=CANARY * 100), "bad_value:title"),
    (lambda data: data.update({CANARY: 1}), "bad_value:unknown_key"),
], ids=["digest", "row_left_out", "row_too_many", "tick_word", "control", "too_long", "unknown_key"])
def test_a_wrong_answers_file_changes_nothing(capfd, caplog, work, downloads, folder, change, reason):
    caplog.set_level(logging.DEBUG)
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)), age=60)
    take(capfd, work, downloads)
    put(downloads / name_of(folder, " (1)"),
        _with(change)(answers(folder, save=SAVE_B, based_on=SAVE_A, minute=1)))
    caplog.clear()
    said = assert_refused(capfd, work, downloads, folder, reason)
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    assert CANARY not in said


# --------------------------------------------------------------------------- a save goes back to earlier ones

def test_of_two_saves_from_one_page_the_second_is_taken_and_the_first_is_not(capfd, work, downloads, folder):
    first = put(downloads / name_of(folder), answers(folder, ticks=("c001",)), age=60)
    # Without "based_on": the open page alone says that the second goes back to the first.
    put(downloads / name_of(folder, " (1)"), answers(folder, save=SAVE_B, minute=1, ticks=("c001", "c002")))
    code, line, _ = take(capfd, work, downloads)
    assert (code, line["ticked"]) == (0, 2)
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--file", str(first))


def test_a_save_that_loaded_the_first_is_taken(capfd, work, downloads, folder):
    first = answers(folder, ticks=("c001",), c002={"title": "Kept"})
    put(downloads / name_of(folder), first, age=60)
    put(downloads / name_of(folder, " (1)"), answers(
        folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=1, ticks=("c001", "c004"),
        c002={"title": "Kept"}))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0
    assert [row["replace"] for row in taken(folder)["rows"]] == [True, False, False, True]
    assert taken(folder)["rows"][1]["title"] == "Kept"


def three_sittings(folder: Path, downloads: Path) -> tuple[Path, Path, Path]:
    a = put(downloads / name_of(folder), answers(folder), age=60)
    b = put(downloads / name_of(folder, " (1)"),
            answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=1), age=30)
    c = put(downloads / name_of(folder, " (2)"),
            answers(folder, save=SAVE_C, page=PAGE_C, based_on=SAVE_B, minute=2, ticks=("c001",)))
    return a, b, c


def test_a_chain_of_three_sittings_is_taken(capfd, work, downloads, folder):
    three_sittings(folder, downloads)
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_C


def test_a_chain_with_its_middle_gone_is_refused_unless_replaced(capfd, work, downloads, folder):
    _, b, c = three_sittings(folder, downloads)
    b.unlink()
    assert_refused(capfd, work, downloads, folder, "not_based_on_last")
    code, _, _ = take(capfd, work, downloads, "--file", str(c), "--replace")
    assert code == 0 and taken(folder)["save_id"] == SAVE_C


def test_the_chain_goes_on_from_the_taken_answers(capfd, work, downloads, folder):
    a = put(downloads / name_of(folder), answers(folder), age=60)
    take(capfd, work, downloads)
    a.unlink()
    b = put(downloads / name_of(folder, " (1)"),
            answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=1), age=30)
    c = put(downloads / name_of(folder, " (2)"),
            answers(folder, save=SAVE_C, page=PAGE_B, based_on=SAVE_B, minute=2))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_C
    assert b.is_file() and c.is_file()


@pytest.mark.parametrize("take_first", [False, True], ids=["first_not_taken", "open_since_before_the_take"])
def test_a_save_that_never_loaded_the_earlier_answers_is_refused(capfd, work, downloads, folder, take_first):
    first = put(downloads / name_of(folder), answers(folder, minute=5, ticks=("c001",)), age=60)
    if take_first:
        take(capfd, work, downloads)
        first.unlink()                                     # only the taken answers know of it
    other = put(downloads / name_of(folder, " (1)"),
                answers(folder, save=SAVE_B, page=PAGE_B, minute=9, ticks=("c002",)))
    assert_refused(capfd, work, downloads, folder, "not_based_on_last")
    code, _, _ = take(capfd, work, downloads, "--file", str(other), "--replace")
    assert code == 0 and taken(folder)["save_id"] == SAVE_B


def test_of_two_saves_of_one_page_at_one_time_the_newer_file_is_taken(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)), age=60)
    put(downloads / name_of(folder, " (1)"), answers(folder, save=SAVE_B, ticks=("c002",)))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_B


@pytest.mark.parametrize("earlier_written", [False, True], ids=["download_cancelled", "both_written"])
def test_a_later_save_of_a_page_written_from_taken_answers_is_taken(
        capfd, work, downloads, folder, earlier_written):
    put(downloads / name_of(folder), answers(folder), age=60)
    take(capfd, work, downloads)
    # The page does not chain its saves: B and C both go back to A, the save the page was written from.
    if earlier_written:
        put(downloads / name_of(folder, " (1)"),
            answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=1), age=30)
    put(downloads / name_of(folder, " (2)"),
        answers(folder, save=SAVE_C, page=PAGE_B, based_on=SAVE_A, minute=2, ticks=("c001",)))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_C


def test_the_earlier_of_two_saves_of_one_page_is_refused_after_a_take(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder), age=60)
    take(capfd, work, downloads)
    put(downloads / name_of(folder, " (1)"),
        answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=2), age=30)
    c = put(downloads / name_of(folder, " (2)"),
            answers(folder, save=SAVE_C, page=PAGE_B, based_on=SAVE_A, minute=1, ticks=("c001",)))
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--file", str(c))


def test_answers_for_an_older_sheet_go_into_that_sheet(capfd, kindle, work, downloads):
    older = build(kindle, work, BOOKS)
    newer = build(kindle, work, BOOKS, now=DAY_NS + 10**12)
    untouched = everything(newer)
    put(downloads / name_of(older), answers(older, ticks=("c001",)))

    code, line, _ = take(capfd, work, downloads)

    assert (code, line["sheet"]) == (0, older.name)
    assert taken(older)["save_id"] == SAVE_A
    assert everything(newer) == untouched


def test_a_file_that_fails_the_check_is_no_save(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, save=SAVE_B, page=PAGE_B))
    put(downloads / name_of(folder, " (1)"), b"not json", age=60)
    put(downloads / name_of(folder, " (2)"), {**answers(folder), "rows_digest": "0" * 64}, age=60)
    put(downloads / "cover-sheet-20200101-1-answers.json", answers(folder), age=60)
    assert take(capfd, work, downloads)[0] == 0


def test_taken_answers_that_cannot_be_read_are_not_replaced_unasked(capfd, work, downloads, folder):
    named = put(downloads / name_of(folder), answers(folder))
    (folder / "answers.json").write_text("{}", encoding="utf-8")
    assert_refused(capfd, work, downloads, folder, "not_based_on_last")
    assert take(capfd, work, downloads, "--file", str(named), "--replace")[0] == 0


def test_times_compare_across_zones_and_without_one():
    def save(save_id: str, saved: str) -> dict:
        return {"save_id": save_id, "page_id": PAGE_A, "based_on": None, "saved": saved}

    early, late = save(SAVE_A, "2026-03-05T12:30:00"), save(SAVE_B, "2026-03-05T12:00:00-01:00")
    assert cover_sheet._goes_back_to_all(late, [early])
    assert not cover_sheet._goes_back_to_all(early, [late])


# --------------------------------------------------------------------------- nothing is said, nothing half done

@pytest.mark.parametrize("failing", ["answers.json", "sheet.html", "saves.json", "pages"])
def test_a_take_that_cannot_be_written_leaves_everything_as_it_was(
        capfd, caplog, work, downloads, folder, monkeypatch, failing):
    caplog.set_level(logging.DEBUG)
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)), age=60)
    take(capfd, work, downloads)
    put(downloads / name_of(folder, " (1)"),
        answers(folder, save=SAVE_B, based_on=SAVE_A, minute=1, ticks=("c002", "c004")))
    real = os.replace

    def replace(source, target):
        if Path(target).name == failing:
            raise OSError(f"cannot write {CANARY}")
        real(source, target)

    def render(*args, **kwargs):
        raise OSError(f"cannot draw {CANARY}")

    if failing == "pages":
        monkeypatch.setattr(cover_sheet_page, "render_proofs", render)
    else:
        monkeypatch.setattr(cover_sheet.os, "replace", replace)
    caplog.clear()
    said = assert_refused(capfd, work, downloads, folder, "error", code=3)
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    assert CANARY not in said


def second_take_while_a_rename_fails(capfd, work, downloads, folder, monkeypatch, fails) -> tuple[int, dict, dict]:
    """A take that draws a ticked page, then a second one during which the renames ``fails`` names fail.

    Returns the second take's exit code and line, and the sheet as it was before it.
    """
    said_in_log: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda record: said_in_log.append(record.getMessage() + str(record.exc_info or ""))
    level = cover_sheet.logger.level
    cover_sheet.logger.addHandler(handler)
    cover_sheet.logger.setLevel(logging.DEBUG)
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)), age=60)
    take(capfd, work, downloads)
    # c001 is on the first take's page, and these answers call it Joe's own book.
    put(downloads / name_of(folder, " (1)"),
        answers(folder, save=SAVE_B, based_on=SAVE_A, minute=1, ticks=("c002", "c004"), c001={"own": True}))
    before = everything(folder)
    real = os.rename

    def rename(source, target):
        if fails(Path(source), Path(target)):
            raise OSError(f"cannot move {CANARY}")
        real(source, target)

    monkeypatch.setattr(cover_sheet.os, "rename", rename)
    try:
        code, line, said = take(capfd, work, downloads)
    finally:
        cover_sheet.logger.removeHandler(handler)
        cover_sheet.logger.setLevel(level)
    assert said_in_log and CANARY not in said + "".join(said_in_log)
    return code, line, before


def test_earlier_ticked_pages_that_cannot_be_moved_stop_the_take_before_anything_is_written(
        capfd, work, downloads, folder, monkeypatch):
    code, line, before = second_take_while_a_rename_fails(
        capfd, work, downloads, folder, monkeypatch, lambda source, target: source.name == "ticked")
    assert (code, line["reason"]) == (3, "error")
    assert taken(folder)["save_id"] == SAVE_A
    assert everything(folder) == before


def test_new_ticked_pages_that_cannot_be_put_in_place_leave_no_earlier_page_standing(
        capfd, work, downloads, folder, monkeypatch):
    failing = [True]
    code, line, _ = second_take_while_a_rename_fails(
        capfd, work, downloads, folder, monkeypatch,
        lambda source, target: failing[0] and target.name == "ticked")
    assert (code, line["reason"]) == (3, "ticked_pages_failed")
    assert taken(folder)["save_id"] == SAVE_B              # the answers are recorded
    assert not [path for path in folder.iterdir() if path.name.startswith("ticked")]

    failing[0] = False                                     # taking the same save again draws the pages
    code, line, _ = take(capfd, work, downloads)
    assert (code, line["ticked_proof_pages"]) == (0, 1)
    assert [path.name for path in (folder / "ticked").iterdir()] == ["ticked-01.png"]


def test_a_first_take_that_cannot_be_written_leaves_the_sheet_as_it_was(
        capfd, caplog, work, downloads, folder, monkeypatch):
    caplog.set_level(logging.DEBUG)
    put(downloads / name_of(folder), answers(folder, ticks=("c001",)))
    page = (folder / "sheet.html").read_bytes()
    real, moved = os.replace, []

    def replace(source, target):
        moved.append(Path(target).name)
        if len(moved) == 2:                # answers.json is in place, the page is not
            raise OSError(f"cannot write {CANARY}")
        real(source, target)

    monkeypatch.setattr(cover_sheet.os, "replace", replace)
    caplog.clear()
    said = assert_refused(capfd, work, downloads, folder, "error", code=3)

    assert moved == ["answers.json", "sheet.html"]
    assert not (folder / "answers.json").exists() and not (folder / "ticked").exists()
    assert (folder / "sheet.html").read_bytes() == page
    assert not [path for path in folder.iterdir()
                if ".writing-" in path.name or path.name.startswith("ticked")]
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    assert CANARY not in said


def test_the_happy_path_says_no_name_title_or_author(capfd, caplog, work, downloads, folder):
    caplog.set_level(logging.DEBUG)
    put(downloads / name_of(folder), answers(folder, ticks=("c001", "c002"), c002={"author": f"{CANARY} New"}))
    capfd.readouterr()
    _, _, said = take(capfd, work, downloads)
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    for secret in (CANARY, "Ann Smith", "Bo Li", "Dry Rivers", ".kfx", "downloads "):
        assert secret not in said


# --------------------------------------------------------------------------- the whole way, under Node

def test_build_guess_the_pages_script_take_and_build_new(capfd, node, kindle, work, downloads):
    folder = build(kindle, work, FOUR)
    guess(capfd, work, "--poor", "c001=slip", "--look", "c002=title_page")
    page: Page = page_of(folder)
    rows = page.rows()
    rows[1]["replace"] = True
    rows[3]["title"] = "Green Hills"
    built, = node(("buildAnswers", page.state(), rows, META))
    text, = node(("answersText", built["value"]))
    put(downloads / page.state()["file_name"], text["value"].encode("utf-8"))

    code, line, _ = take(capfd, work, downloads)

    assert code == 0
    assert line == {
        "event": "cover_sheet_taken", "sheet": folder.name, "source": "downloads", "rows": 4,
        "looked_at_all": True, "ticked": 3, "ticked_no_cover": 1, "ticked_unreadable": 0,
        "ticked_by_reason": {"slip": 1, "blank": 0, "text_page": 0, "other": 0}, "ticked_by_joe_alone": 1,
        "guess_kept": 1, "guess_removed": 0, "marked_ticked": 1, "marked_left": 0, "own": 0, "ticked_own": 0,
        "usable_details": 2, "details_corrected": 0, "ticked_with_year": 0, "ticked_before_1970": 0,
        "ticked_proof_pages": 1, "exit_code": 0}

    later = kindle / "E Later.kfx"
    later.write_bytes(b"invented later")
    os.utime(later, ns=(DAY_NS + 10**12, DAY_NS + 10**12))
    capfd.readouterr()
    assert cover_sheet.main(["build", "--new", "--kindle-dir", str(kindle), "--work-dir", str(work)],
                            reader=lambda path, *, ebook_meta: details(), now=lambda: DAY_NS + 2 * 10**12,
                            find_meta=lambda config: EBOOK_META) == 0
    assert json.loads(capfd.readouterr().out)["rows"] == 1
    assert contents(folder)["answers.json"]


# --------------------------------------------------------------------------- answers by rule, without the page

def by_rule(capfd, work: Path, downloads: Path, *options: str) -> tuple[int, dict, str]:
    return take(capfd, work, downloads, "--by-rule", *options)


def test_by_rule_records_the_guess_as_the_answers(capfd, kindle, work, downloads):
    folder = build(kindle, work, BOOKS)
    guess(capfd, work, "--poor", "c001=slip", "--look", "c002=unsure")

    code, line, _ = by_rule(capfd, work, downloads)

    assert code == 0                                       # done as asked, though nobody looked
    assert line == {
        "event": "cover_sheet_taken", "sheet": folder.name, "source": "rule", "rows": 4,
        "looked_at_all": False, "ticked": 2, "ticked_no_cover": 1, "ticked_unreadable": 0,
        "ticked_by_reason": {"slip": 1, "blank": 0, "text_page": 0, "other": 0}, "ticked_by_joe_alone": 0,
        "guess_kept": 1, "guess_removed": 0, "marked_ticked": 0, "marked_left": 1, "own": 0, "ticked_own": 0,
        "usable_details": 1, "details_corrected": 0, "ticked_with_year": 1, "ticked_before_1970": 1,
        "ticked_proof_pages": 1, "exit_code": 0}
    recorded = taken(folder)
    assert [row["replace"] for row in recorded["rows"]] == [True, False, True, False]
    assert (recorded["based_on"], recorded["looked_at_all"]) == (None, False)
    cover_sheet.check_answers(recorded, record_of(folder))
    page = page_of(folder)
    assert "from-answers" in page.ids and page.state()["based_on"] == recorded["save_id"]
    assert (folder / "ticked" / "ticked-01.png").is_file()


def test_by_rule_sets_the_rows_joe_named(capfd, kindle, work, downloads):
    folder = build(kindle, work, BOOKS)
    guess(capfd, work, "--poor", "c001=slip", "--look", "c002=unsure")
    code, line, _ = by_rule(capfd, work, downloads, "--tick", "c002", "c004", "--untick", "c001")
    assert code == 0
    assert [row["replace"] for row in taken(folder)["rows"]] == [False, True, True, True]
    assert (line["ticked"], line["ticked_by_joe_alone"], line["guess_removed"], line["marked_ticked"]) == (3, 2, 1, 1)


def test_by_rule_goes_on_from_the_taken_answers_and_keeps_what_joe_saved(capfd, work, downloads, folder):
    put(downloads / name_of(folder),
        answers(folder, ticks=("c004",), c002={"title": "Typed by Joe"}, c001={"own": True}))
    take(capfd, work, downloads)

    code, line, _ = by_rule(capfd, work, downloads, "--tick", "c001")     # the save is still in Downloads

    recorded = taken(folder)
    assert (code, line["source"], line["looked_at_all"]) == (0, "rule", True)
    assert [row["replace"] for row in recorded["rows"]] == [True, False, False, True]
    assert recorded["rows"][1]["title"] == "Typed by Joe" and recorded["rows"][0]["own"] is True
    # His word that he looked at every cover stays; this command never gives it.
    assert (recorded["based_on"], recorded["looked_at_all"]) == (SAVE_A, True)


def test_a_save_from_the_page_goes_on_from_answers_by_rule(capfd, work, downloads, folder):
    guess(capfd, work, "--poor", "c001=slip")
    by_rule(capfd, work, downloads)
    first = taken(folder)["save_id"]
    put(downloads / name_of(folder), answers(folder, save=SAVE_B, page=PAGE_B, based_on=first, ticks=("c002",)))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_B


def test_by_rule_does_not_overrule_a_save_of_joes_own(capfd, work, downloads, folder):
    guess(capfd, work, "--poor", "c001=slip")
    put(downloads / name_of(folder), answers(folder, ticks=("c002",)))     # saved from the page, not taken
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--by-rule")
    code, line, _ = by_rule(capfd, work, downloads, "--replace")
    assert (code, line["source"], line["ticked"]) == (0, "rule", 2)


def test_by_rule_does_not_go_on_from_taken_answers_it_cannot_read(capfd, work, downloads, folder):
    guess(capfd, work, "--poor", "c001=slip")
    (folder / "answers.json").write_text("{}", encoding="utf-8")
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--by-rule")
    code, _, _ = by_rule(capfd, work, downloads, "--replace")
    assert code == 0 and taken(folder)["based_on"] is None


def test_by_rule_needs_no_downloads_folder(capfd, work, folder, tmp_path):
    guess(capfd, work, "--poor", "c001=slip")
    code, line, _ = by_rule(capfd, work, tmp_path / "not there")
    assert (code, line["ticked"]) == (0, 2)


def test_by_rule_goes_to_the_newest_sheet_unless_one_is_named(capfd, kindle, work, downloads):
    older = build(kindle, work, BOOKS)
    guess(capfd, work, "--poor", "c001=slip")
    newer = build(kindle, work, BOOKS, now=DAY_NS + 10**12)
    guess(capfd, work, "--poor", "c002=blank")

    untouched = everything(older)
    _, line, _ = by_rule(capfd, work, downloads)
    assert line["sheet"] == newer.name and everything(older) == untouched

    untouched = everything(newer)
    _, line, _ = by_rule(capfd, work, downloads, "--sheet", older.name)
    assert line["sheet"] == older.name and everything(newer) == untouched


@pytest.mark.parametrize("options, reason", [
    (("--tick", "c009"), "unknown_id"),
    (("--untick", "c0010"), "unknown_id"),
    (("--tick", "c001", "--untick", "c001"), "duplicate_id"),
    (("--tick", "c002", "c002"), "duplicate_id"),
    (("--sheet", "20200101-1"), "unknown_sheet"),
    (("--sheet", "../20260305-1"), "unknown_sheet"),
], ids=["tick_unknown", "untick_unknown", "ticked_and_unticked", "ticked_twice", "other_sheet", "a_path"])
def test_a_by_rule_refusal_changes_nothing(capfd, work, downloads, folder, options, reason):
    guess(capfd, work, "--poor", "c001=slip")
    assert_refused(capfd, work, downloads, folder, reason, "--by-rule", *options)


def test_by_rule_without_a_guess_is_refused(capfd, work, downloads, folder):
    assert_refused(capfd, work, downloads, folder, "no_guess", "--by-rule")


def test_by_rule_in_a_work_folder_without_a_sheet_is_no_sheet(capfd, work, downloads):
    work.mkdir()
    code, line, _ = by_rule(capfd, work, downloads)
    assert (code, line) == (2, {"event": "cover_sheet_refused", "reason": "no_sheet", "exit_code": 2})


@pytest.mark.parametrize("options", [
    ("--by-rule", "--file", "answers.json"), ("--tick", "c001"), ("--untick", "c001"), ("--sheet", "20260305-1"),
    ("--by-rule", "--tick"),
], ids=["with_a_file", "tick_alone", "untick_alone", "sheet_alone", "tick_without_a_row"])
def test_by_rule_options_that_do_not_go_together_are_a_usage_error(capfd, work, downloads, folder, options):
    guess(capfd, work, "--poor", "c001=slip")
    assert_refused(capfd, work, downloads, folder, "usage", *options, code=3)


def test_by_rule_says_no_name_title_or_author(capfd, caplog, work, downloads, folder):
    caplog.set_level(logging.DEBUG)
    guess(capfd, work, "--poor", "c001=slip")
    _, _, said = by_rule(capfd, work, downloads, "--tick", "c002")
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    for secret in (CANARY, "Ann Smith", "Bo Li", "Dry Rivers", ".kfx", "downloads "):
        assert secret not in said


# --------------------------------------------------------------------------- a recorded save stays a link

def recorded(folder: Path) -> list[dict]:
    return json.loads((folder / "saves.json").read_text(encoding="utf-8"))["saves"]


def test_the_way_back_leads_through_answers_by_rule_that_were_written_over(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c004",)))     # Joe's save stays in Downloads
    take(capfd, work, downloads)
    assert by_rule(capfd, work, downloads)[0] == 0
    assert by_rule(capfd, work, downloads, "--tick", "c002")[0] == 0
    # The first answers by rule are in no folder any more, and the save in Downloads is reached through them.
    code, line, _ = by_rule(capfd, work, downloads, "--untick", "c002")
    assert (code, line["ticked"]) == (0, 1)


def test_a_save_from_the_page_goes_back_through_answers_by_rule(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder), age=60)
    take(capfd, work, downloads)
    by_rule(capfd, work, downloads)
    by_rule(capfd, work, downloads, "--tick", "c001")
    put(downloads / name_of(folder, " (1)"), answers(
        folder, save=SAVE_B, page=PAGE_B, based_on=taken(folder)["save_id"], ticks=("c001", "c002")))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_B
    assert take(capfd, work, downloads)[0] == 0            # and the same file again, as after ticked_pages_failed


def test_a_taken_save_that_is_gone_from_downloads_is_still_a_link(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder), age=90)
    take(capfd, work, downloads)
    b = put(downloads / name_of(folder, " (1)"),
            answers(folder, save=SAVE_B, page=PAGE_B, based_on=SAVE_A, minute=1), age=60)
    take(capfd, work, downloads)
    b.unlink()                                             # taken, then deleted; the first save stays
    put(downloads / name_of(folder, " (2)"),
        answers(folder, save=SAVE_C, page=PAGE_C, based_on=SAVE_B, minute=2), age=30)
    take(capfd, work, downloads)
    put(downloads / name_of(folder, " (3)"),
        answers(folder, save=SAVE_D, page=PAGE_D, based_on=SAVE_C, minute=3, ticks=("c001",)))
    code, _, _ = take(capfd, work, downloads)
    assert code == 0 and taken(folder)["save_id"] == SAVE_D


def test_an_older_save_is_not_taken_again_over_answers_by_rule(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c004",)))
    take(capfd, work, downloads)
    by_rule(capfd, work, downloads, "--tick", "c002")
    by_rule(capfd, work, downloads, "--tick", "c001")
    # The newest file in Downloads is the old save. It is on the list, and it does not go on from the answers.
    assert_refused(capfd, work, downloads, folder, "not_based_on_last")


def test_a_save_overruled_by_rule_still_stands_in_the_way(capfd, work, downloads, folder):
    guess(capfd, work, "--poor", "c001=slip")
    put(downloads / name_of(folder), answers(folder, ticks=("c002",)))     # Joe's, never taken
    assert by_rule(capfd, work, downloads, "--replace")[0] == 0
    # A recorded save is a link on the way back, never a way round a save that was not gone back to.
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--by-rule")


def test_the_recorded_saves_are_written_down_once_each_and_without_a_title(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder, ticks=("c001",), c002={"title": f"Typed {CANARY}"}))
    take(capfd, work, downloads)
    take(capfd, work, downloads)                           # the same file again is no second save
    by_rule(capfd, work, downloads)

    saves = recorded(folder)
    assert [save["save_id"] for save in saves] == [SAVE_A, taken(folder)["save_id"]]
    assert all(list(save) == ["save_id", "based_on", "page_id", "saved"] for save in saves)
    assert (saves[0]["page_id"], saves[1]["based_on"]) == (PAGE_A, SAVE_A)
    assert CANARY not in (folder / "saves.json").read_text(encoding="utf-8")


def test_the_answers_that_are_written_over_are_written_down_first(capfd, work, downloads, folder):
    put(downloads / name_of(folder), answers(folder))
    take(capfd, work, downloads)
    by_rule(capfd, work, downloads)
    (folder / "saves.json").unlink()                       # a sheet from before the list was kept
    first = taken(folder)["save_id"]
    assert by_rule(capfd, work, downloads)[0] == 0
    assert [save["save_id"] for save in recorded(folder)] == [first, taken(folder)["save_id"]]
    assert by_rule(capfd, work, downloads)[0] == 0         # through the first, to the save in Downloads


@pytest.mark.parametrize("damaged", [
    b"not json", b"[]", b'{"saves": 7}', b'{"saves": [{"save_id": 7}]}', b"[" * 100_000, b"\xff\xfe\xfd",
    json.dumps({"saves": [{"save_id": "5" * 32, "based_on": None, "page_id": "e" * 32,
                           "saved": "yesterday"}]}).encode()],
    ids=["not_json", "a_list", "saves_is_no_list", "a_wrong_id", "nested_too_deep", "not_utf8", "a_wrong_time"])
def test_recorded_saves_that_cannot_be_read_are_no_links(capfd, work, downloads, folder, damaged):
    put(downloads / name_of(folder), answers(folder))
    take(capfd, work, downloads)
    by_rule(capfd, work, downloads)
    by_rule(capfd, work, downloads)                        # the first answers by rule are only in the list now
    (folder / "saves.json").write_bytes(damaged)
    assert_refused(capfd, work, downloads, folder, "not_based_on_last", "--by-rule")
    assert by_rule(capfd, work, downloads, "--replace")[0] == 0
    assert len(recorded(folder)) == 2                      # the list is written again: the head and the new save


def test_a_link_is_a_way_back_and_need_not_be_reached():
    def save(save_id: str, based_on: str | None, page: str = PAGE_A, saved: str = "2026-03-05T12:00:00Z") -> dict:
        return {"save_id": save_id, "page_id": page, "based_on": based_on, "saved": saved}

    first, gone = save(SAVE_A, None), save(SAVE_B, SAVE_A, PAGE_B)
    new = save(SAVE_C, SAVE_B, PAGE_C)
    assert not cover_sheet._goes_back_to_all(new, [first])
    assert cover_sheet._goes_back_to_all(new, [first], [gone])
    assert cover_sheet._goes_back_to_all(save(SAVE_D, None, PAGE_D), [], [gone])           # nothing to reach
    assert not cover_sheet._goes_back_to_all(save(SAVE_D, None, PAGE_D), [first], [gone])  # no way to the link
    # A link reaches an earlier save of its own page, as a save does, and no later one.
    earlier, later = save(SAVE_D, None, PAGE_B, "2026-03-05T11:00:00Z"), save(SAVE_D, None, PAGE_B, "2026-03-05T13:00:00Z")
    assert cover_sheet._goes_back_to_all(new, [earlier], [gone])
    assert not cover_sheet._goes_back_to_all(new, [later], [gone])
    # Links that name each other end the walk; they do not turn it for ever.
    round_and_round = [save(SAVE_B, SAVE_C, PAGE_B), save(SAVE_C, SAVE_B, PAGE_C)]
    assert not cover_sheet._goes_back_to_all(save(SAVE_D, SAVE_B, PAGE_D), [first], round_and_round)


# Details the page's script cleans: a control character, a byte-order mark, no-break spaces at the ends,
# and a title over the limit.
AWKWARD = {"A.kfx": details("  Water\u0007 Wells \ufeff ", "\ufeffAnn\u00a0Smith\u00a0"),
           "B.kfx": details("x" * (MAX_DETAIL_CHARS + 20), None),
           "C.kfx": details(None, "moocow", state="no_cover"),
           "SB_own.kfx": details("Notes", "Me")}


def test_by_rule_gives_the_answers_the_untouched_page_would_save(capfd, node, kindle, work, downloads):
    def as_the_page_saves(page: Page) -> dict:
        state = page.state()
        built, = node(("buildAnswers", state, page.rows(),
                       {**META, "based_on": state["based_on"], "looked_at_all": state["looked_at_all"]}))
        return built["value"]

    def same(recorded: dict, built: dict) -> None:
        assert list(recorded) == list(built) == list(cover_sheet_page.ANSWER_KEYS)
        assert recorded["rows"] == built["rows"]
        for key in ("schema", "sheet", "rows_digest", "based_on", "looked_at_all"):
            assert recorded[key] == built[key]

    folder = build(kindle, work, AWKWARD)
    guess(capfd, work, "--poor", "c001=text_page", "--look", "c002=unsure")
    built = as_the_page_saves(page_of(folder))             # the page as the guess left it
    assert by_rule(capfd, work, downloads)[0] == 0
    first = taken(folder)
    same(first, built)
    assert [(row["replace"], row["own"]) for row in first["rows"]] == [
        (True, False), (False, False), (True, False), (False, True)]
    assert (first["rows"][0]["title"], first["rows"][0]["author"]) == ("Water Wells", "Ann\u00a0Smith")
    assert len(first["rows"][1]["title"]) == MAX_DETAIL_CHARS

    # Then from answers Joe saved on the page: a typed title, and his word that he looked.
    saved = {**first, "save_id": SAVE_B, "page_id": PAGE_B, "based_on": first["save_id"], "looked_at_all": True,
             "rows": [dict(row) for row in first["rows"]]}
    saved["rows"][0]["title"] = "Typed by Joe"
    saved["rows"][1]["replace"] = True
    put(downloads / name_of(folder), saved)
    assert take(capfd, work, downloads)[0] == 0
    built = as_the_page_saves(page_of(folder))             # the page as that take wrote it
    assert by_rule(capfd, work, downloads)[0] == 0
    same(taken(folder), built)
    assert (taken(folder)["based_on"], taken(folder)["looked_at_all"]) == (SAVE_B, True)

