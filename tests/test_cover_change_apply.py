"""``cover_change.py apply`` and ``undo`` (EB-496 stage 2, Unit 4): candidates go into their books, and come out.

Every book, sheet, picture and database here is invented. The books are the small zips of ``cover_file_fakes``,
and :class:`FakeCalibre` reads and writes them whatever their names end in. No test opens a real Kindle file,
the real pattern database or a connection.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_change  # noqa: E402
import cover_file  # noqa: E402
from cover_change_fakes import CANARY, OLD_TIME_NS, Crash, Shelf, killed_at, sha  # noqa: E402
from cover_file_fakes import FakeCalibre, book_bytes, picture  # noqa: E402

ONE, TWO, THREE = f"{CANARY} One - A. Writer.kfx", f"{CANARY} Two - B. Writer.kfx", f"{CANARY} Three - C. Writer.kfx"
SHEET = "20261223-1"
ROWS = [("c001", ONE), ("c002", TWO), ("c003", THREE)]
ALL = ("c001", "c002", "c003")
SOURCE = "ab" * 32


@pytest.fixture
def shelf(tmp_path, capsys) -> Shelf:
    return shelf_in(tmp_path, capsys)


def shelf_in(folder: Path, capsys) -> Shelf:
    made = Shelf(folder, capsys)
    for name, text in ((ONE, "The first book."), (TWO, "The second book."), (THREE, "The third book.")):
        made.book(name, text=text)
    made.sheet(SHEET, ROWS, ticked=ALL)
    return made


def offer_three(shelf: Shelf) -> list[str]:
    return [shelf.offered(row, picture(seed)) for row, seed in zip(ALL, (2, 3, 4))]


def mail_copy(shelf: Shelf, name: str = ONE, **details) -> Path:
    return shelf.book(Path(name).with_suffix(".epub").name, **{"text": "The mail copy.", **details})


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


def stored_picture(shelf: Shelf, digest: str) -> bytes:
    return (shelf.work / "pictures" / (digest + ".jpg")).read_bytes()


def intents(shelf: Shelf, op: str = "change") -> list[dict]:
    return [line for line in shelf.journal() if line["kind"] == "intent" and line["op"] == op]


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


def beside(path: Path) -> dict[str, tuple[str, int]]:
    """The database and every file beside it: digest and time stamp."""
    return {item.name: (sha(item.read_bytes()), item.stat().st_mtime_ns)
            for item in sorted(path.parent.iterdir()) if item.is_file()}


# ---------------------------------------------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------------------------------------------

def test_every_candidate_goes_into_its_book(shelf):
    digests = offer_three(shelf)
    offered = (shelf.work / "candidates.json").stat().st_mtime_ns
    line = shelf.apply()
    assert (shelf.work / "candidates.json").stat().st_mtime_ns == offered       # nothing to note: not written again

    assert (line["event"], line["sheet"], line["books"], line["changed"]) == ("cover_change_applied", SHEET, 3, 3)
    assert line["by_code"] == {"changed": 3} and line["rows"] == {"changed": ["c001", "c002", "c003"]}
    assert (line["mail_copies"], line["source_unknown"]) == (0, 3) and "settled" not in line
    assert [shelf.cover(name) for name in (ONE, TWO, THREE)] == digests
    assert shelf.kinds() == ["intent:change", "commit"] * 3
    assert [(Path(intent["folder"]), [entry["name"] for entry in intent["files"]], intent["picture"])
            for intent in intents(shelf)] == [(shelf.kindle, [name], digest) for name, digest in zip((ONE, TWO, THREE), digests)]
    assert [intent["record"] for intent in intents(shelf)] == [{"kind": "own_choice"}] * 3
    assert all(path.stat().st_mtime_ns == OLD_TIME_NS for path in shelf.kindle.iterdir())
    assert sorted(path.name for path in shelf.kindle.iterdir()) == sorted([ONE, TWO, THREE])


def test_the_mail_copy_beside_a_book_gets_the_cover_too(shelf):
    epub = mail_copy(shelf)
    digest = shelf.offered("c001", picture(2))
    line = shelf.apply()

    assert (line["changed"], line["mail_copies"], line["rows"]) == (1, 1, {"changed": ["c001"]})
    assert shelf.cover(ONE) == shelf.cover(epub.name) == digest
    assert (shelf.kindle / ONE).stat().st_mtime_ns == epub.stat().st_mtime_ns == OLD_TIME_NS
    assert b"The mail copy." in epub.read_bytes() and b"The first book." in (shelf.kindle / ONE).read_bytes()


def test_a_rehearsal_gives_the_codes_and_changes_nothing(shelf):
    mail_copy(shelf)
    shelf.book(TWO, text="The second book.", with_cover=False)
    shelf.sheet(SHEET, ROWS, ticked=ALL)
    offer_three(shelf)
    before = shelf.lies()

    line = shelf.apply("--rehearse", expect=1)
    assert (line["event"], line["books"], line["changed"], line["mail_copies"]) == ("cover_change_rehearsed", 3, 2, 1)
    assert line["rows"] == {"changed": ["c001", "c003"], "no_cover_to_replace": ["c002"]}
    assert shelf.lies() == before and shelf.journal() == []
    assert not (shelf.work / "kept").exists() and not (shelf.work / "journal.jsonl").exists()
    assert all("tried" not in candidate for candidate in shelf.candidates())

    real = shelf.apply(expect=1)                    # and the real run says the same of every book
    assert (real["event"], real["rows"], real["mail_copies"]) == ("cover_change_applied", line["rows"], 1)
    assert shelf.lies() != before


def test_a_named_row_is_the_only_book_that_changes(shelf):
    digests = offer_three(shelf)
    before = shelf.lies()
    line = shelf.apply("--row", "c002")

    assert (line["books"], line["rows"]) == (1, {"changed": ["c002"]})
    assert shelf.cover(TWO) == digests[1]
    after = shelf.lies()
    assert {name: after[name] for name in (ONE, THREE)} == {name: before[name] for name in (ONE, THREE)}
    assert sorted(after) == sorted(before) and len(intents(shelf)) == 1


def test_several_rows_can_be_named_and_a_book_named_twice_is_one_book(shelf):
    offer_three(shelf)
    line = shelf.apply("--row", "c001", "c003", "--file", ONE)
    assert (line["books"], line["rows"]) == (2, {"changed": ["c001", "c003"]})


def test_a_candidate_that_is_the_files_cover_already_is_not_applied_again(shelf):
    offer_three(shelf)
    shelf.apply()
    lies, journal = shelf.lies(), shelf.journal()

    line = shelf.apply()
    assert (line["changed"], line["rows"]) == (0, {"already_applied": ["c001", "c002", "c003"]})
    assert (shelf.lies(), shelf.journal()) == (lies, journal)
    assert shelf.apply("--row", "c001")["rows"] == {"already_applied": ["c001"]}


def test_a_mail_copy_that_cannot_take_the_cover_stops_its_book_and_no_other(shelf):
    epub = mail_copy(shelf, with_cover=False)
    digests = offer_three(shelf)
    before = shelf.lies()

    line = shelf.apply(expect=1)
    assert line["rows"] == {"changed": ["c002", "c003"], "mail_copy:no_cover_to_replace": ["c001"]}
    assert (line["changed"], line["mail_copies"], line["event"]) == (2, 0, "cover_change_applied")
    after = shelf.lies()
    assert (after[ONE], after[epub.name]) == (before[ONE], before[epub.name])
    assert [shelf.cover(TWO), shelf.cover(THREE)] == digests[1:] and shelf.chosen(ONE) is None


def test_a_mail_copy_held_at_its_swap_puts_the_book_back_as_it_was(shelf, monkeypatch):
    epub = mail_copy(shelf)
    shelf.offered("c001", picture(2))
    before = shelf.lies()
    hold(monkeypatch, epub.name)

    line = shelf.apply(expect=1)
    assert (line["changed"], line["rows"]) == (0, {"mail_copy:file_in_use": ["c001"]})
    assert shelf.lies() == before                   # byte for byte, and to the time stamp
    assert shelf.kinds() == ["intent:change", "closed:not_done"] and shelf.chosen(ONE) is None


def test_a_book_held_at_its_swap_is_not_blamed_on_its_mail_copy(shelf, monkeypatch):
    mail_copy(shelf)
    shelf.offered("c001", picture(2))
    before = shelf.lies()
    hold(monkeypatch, ONE)
    assert shelf.apply(expect=1)["rows"] == {"file_in_use": ["c001"]} and shelf.lies() == before


def test_a_kindle_file_that_cannot_take_the_cover_ends_the_book_and_its_mail_copy_is_not_opened(shelf):
    class Watched(FakeCalibre):
        def __init__(self) -> None:
            super().__init__()
            self.kinds_read: list[str] = []

        def read(self, path):
            self.kinds_read.append(Path(path).suffix)
            return super().read(path)

    shelf.book(TWO, text="The second book.", with_cover=False)
    shelf.sheet(SHEET, ROWS, ticked=ALL)
    epub = mail_copy(shelf, TWO)
    shelf.calibre = Watched()
    shelf.offered("c002", picture(3))
    before = shelf.lies()

    line = shelf.apply(expect=1)
    assert line["rows"] == {"no_cover_to_replace": ["c002"]}        # the book's own code: it was not the mail copy
    assert ".kfx" in shelf.calibre.kinds_read and ".epub" not in shelf.calibre.kinds_read
    assert shelf.lies() == before and epub.is_file()


def test_a_file_that_changed_since_the_offer_is_left(shelf):
    shelf.offered("c001", picture(2))
    converted_again = shelf.book(ONE, text="Converted again.").read_bytes()

    line = shelf.apply(expect=1)
    assert line["rows"] == {"changed:file": ["c001"]} and line["changed"] == 0
    assert (shelf.kindle / ONE).read_bytes() == converted_again and shelf.journal() == []


def test_a_file_converted_again_after_its_cover_went_in_is_not_taken_for_applied(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.book(ONE, text="Converted again.")
    assert shelf.apply(expect=1)["rows"] == {"changed:file": ["c001"]}
    assert shelf.apply("--row", "c001", expect=1)["rows"] == {"changed:file": ["c001"]}


def test_the_code_that_left_a_book_is_kept_with_its_candidate_until_the_cover_goes_in(shelf):
    mail_copy(shelf, THREE, with_cover=False)
    offer_three(shelf)
    first = shelf.book(TWO, text="The second book.").read_bytes()
    shelf.book(TWO, text="Converted again.")
    shelf.apply(expect=1)
    assert [candidate.get("tried") for candidate in shelf.candidates()] == [None, "changed:file", "mail_copy:no_cover_to_replace"]

    (shelf.kindle / TWO).write_bytes(first)         # the file the cover was offered for is back
    written = (shelf.work / "candidates.json").read_bytes()
    assert shelf.apply("--row", "c001")["rows"] == {"already_applied": ["c001"]}
    assert (shelf.work / "candidates.json").read_bytes() == written        # nothing new to note: not written again
    shelf.apply(expect=1)
    assert [candidate.get("tried") for candidate in shelf.candidates()] == [None, None, "mail_copy:no_cover_to_replace"]

    shelf.undo("--row", "c002")
    shelf.book(THREE, text="Converted again.")
    assert shelf.apply(expect=1)["rows"] == {"already_applied": ["c001"], "changed:file": ["c003"], "withdrawn": ["c002"]}
    assert [candidate.get("tried") for candidate in shelf.candidates()] == [None, None, "changed:file"]
    assert all(cover_change._is_candidate(candidate) for candidate in shelf.candidates())


def test_one_book_left_does_not_stop_the_others_and_the_line_says_what_was_done(shelf):
    digests = offer_three(shelf)
    shelf.book(TWO, text="Converted again.")

    line = shelf.apply(expect=1)
    assert (line["event"], line["books"], line["changed"]) == ("cover_change_applied", 3, 2)
    assert line["by_code"] == {"changed": 2, "changed:file": 1}
    assert line["rows"] == {"changed": ["c001", "c003"], "changed:file": ["c002"]}
    assert [shelf.cover(ONE), shelf.cover(THREE)] == [digests[0], digests[2]]


def test_a_found_cover_needs_its_row_still_ticked_and_its_details_as_they_were(shelf):
    shelf.found("c001", picture(2))
    shelf.found("c002", picture(3))
    given = shelf.found("c003", picture(4), found_by="given")
    # Since the lookup, Joe unticked the first row and corrected the titles of the other two.
    shelf.sheet(SHEET, ROWS, ticked=("c002", "c003"),
                titles={"c002": f"{CANARY} corrected", "c003": f"{CANARY} corrected too"})

    line = shelf.apply(expect=1)
    assert line["rows"] == {"changed": ["c003"], "changed:details": ["c002"], "not_ticked": ["c001"]}
    assert shelf.cover(THREE) == given and intents(shelf)[0]["record"] == {"kind": "published", "found_by": "given"}
    assert shelf.apply("--row", "c001", "c002", expect=1)["rows"] == {"changed:details": ["c002"], "not_ticked": ["c001"]}


def test_only_a_known_way_of_finding_is_noted_with_the_change(shelf):
    shelf.found("c001", picture(2))
    path = shelf.work / "candidates.json"
    held = json.loads(path.read_text(encoding="utf-8"))
    for entry in held["candidates"].values():
        entry["found_by"] = "<somewhere>"
    path.write_text(json.dumps(held), encoding="utf-8")

    assert shelf.apply()["rows"] == {"changed": ["c001"]}
    assert intents(shelf)[0]["record"] == {"kind": "published"}
    shelf.undo("--all")
    shelf.found("c001", picture(3))
    shelf.apply()
    assert intents(shelf)[-1]["record"] == {"kind": "published", "found_by": "sheet"}


def test_the_digest_of_a_rows_details_changes_with_each_of_them_and_not_with_the_space_round_them():
    digest = cover_change.details_digest
    first = digest("A Title", "A. Writer", 1990)
    assert first == digest("  A Title ", "A. Writer\n", 1990) and len(first) == 64
    assert len({first, digest("A Title!", "A. Writer", 1990), digest("A Title", "B. Writer", 1990),
                digest("A Title", "A. Writer", 1991), digest("A Title", "A. Writer", None),
                digest("A TitleA. Writer", "", 1990)}) == 6


def test_a_found_cover_whose_details_stand_is_applied(shelf):
    digest = shelf.found("c001", picture(2))
    assert shelf.apply()["rows"] == {"changed": ["c001"]} and shelf.cover(ONE) == digest


def test_a_found_cover_on_a_sheet_without_answers_is_not_applied(shelf):
    shelf.found("c001", picture(2))
    (shelf.sheets / SHEET / "answers.json").unlink()
    assert shelf.apply(expect=1)["rows"] == {"not_ticked": ["c001"]}


def test_a_picture_offered_by_name_is_applied_to_an_unticked_row(shelf):
    shelf.sheet(SHEET, ROWS, ticked=())
    digest = shelf.offered("c001", picture(2))
    assert shelf.apply()["rows"] == {"changed": ["c001"]} and shelf.cover(ONE) == digest


def test_a_file_name_names_the_book_as_its_row_does(shelf):
    digest = shelf.offered("c002", picture(3))
    line = shelf.apply("--file", TWO)
    assert line["rows"] == {"changed": ["c002"]} and shelf.cover(TWO) == digest
    line = shelf.undo("--file", TWO)
    assert line["rows"] == {"put_back": ["c002"]} and shelf.cover(TWO) != digest


def test_an_epub_with_a_longer_name_is_not_the_books_mail_copy(shelf):
    other = shelf.book(f"{Path(ONE).stem} 2.epub", text="Another book.")
    before = shelf.lies()[other.name]
    shelf.offered("c001", picture(2))

    line = shelf.apply()
    assert (line["changed"], line["mail_copies"]) == (1, 0) and shelf.lies()[other.name] == before


def test_a_named_row_without_a_candidate_is_said_so(shelf):
    shelf.offered("c001", picture(2))
    line = shelf.apply("--row", "c001", "c002", expect=1)
    assert line["rows"] == {"changed": ["c001"], "no_candidate": ["c002"]}


def test_with_no_candidate_at_all_nothing_starts(shelf):
    assert shelf.apply(expect=2)["reason"] == "no_candidates"
    shelf.offered("c001", picture(2))
    assert shelf.apply("--sheet", "20261224-9", expect=2)["reason"] == "no_candidates"
    assert shelf.apply("--kindle-dir", str(shelf.kindle.parent / "elsewhere"), expect=2)["reason"] == "no_candidates"
    assert shelf.journal() == []
    assert shelf.apply("--sheet", SHEET, "--kindle-dir", str(shelf.kindle))["rows"] == {"changed": ["c001"]}


def test_candidates_of_two_sheets_are_named_with_their_sheet(shelf):
    shelf.sheet("20261224-1", [("c001", THREE)])
    shelf.offered("c001", picture(2), "--sheet", SHEET)
    shelf.offered("c001", picture(4), "--sheet", "20261224-1")

    line = shelf.apply()
    assert line["sheets"] == [SHEET, "20261224-1"] and "sheet" not in line
    assert line["rows"] == {"changed": [f"{SHEET}/c001", "20261224-1/c001"]}
    assert shelf.apply("--sheet", "20261224-1")["rows"] == {"already_applied": ["c001"]}


def test_a_stored_picture_that_is_gone_or_altered_is_not_applied(shelf):
    first, second = shelf.offered("c001", picture(2)), shelf.offered("c002", picture(3))
    (shelf.work / "pictures" / (first + ".jpg")).unlink()
    (shelf.work / "pictures" / (second + ".jpg")).write_bytes(picture(4))
    before = shelf.lies()

    line = shelf.apply(expect=1)
    assert line["rows"] == {"picture_missing": ["c001", "c002"]} and shelf.lies() == before and shelf.journal() == []


@pytest.mark.parametrize("field, value", [
    ("journal_line", None), ("journal_line", -1), ("journal_line", "0"), ("journal_line", True),
    ("name", "..\\other.kfx"), ("name", "sub/other.kfx"), ("name", ""), ("name", ".."),
    ("picture", "abc"), ("file_sha256", "A" * 64), ("row", "c 1"), ("sheet", "today"), ("kind", "drawn"), ("folder", 7),
])
def test_a_candidates_file_with_an_entry_that_cannot_be_gone_by_stops_apply(shelf, field, value):
    offer_three(shelf)
    path = shelf.work / "candidates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    entry = list(data["candidates"].values())[1]
    if value is None:
        del entry[field]
    else:
        entry[field] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    before = shelf.lies()

    assert shelf.apply(expect=3)["reason"] == "candidates_unreadable"
    assert shelf.apply("--row", "c001", expect=3)["reason"] == "candidates_unreadable"
    assert shelf.lies() == before and shelf.journal() == []


def test_an_error_nobody_foresaw_ends_one_book_and_not_the_run(shelf, caplog):
    class Breaks(FakeCalibre):
        def set_cover(self, source, picture_path, target, timeout_s):
            if b"The second book." in Path(source).read_bytes():
                raise RuntimeError(f"{CANARY} in a message")
            return super().set_cover(source, picture_path, target, timeout_s)

    caplog.set_level(logging.INFO)
    shelf.calibre = Breaks()
    offer_three(shelf)
    before = shelf.lies()[TWO]

    line = shelf.apply(expect=3)
    assert line["rows"] == {"changed": ["c001", "c003"], "error": ["c002"]} and line["error_types"] == ["RuntimeError"]
    assert (line["event"], line["changed"]) == ("cover_change_applied", 2) and shelf.lies()[TWO] == before
    assert CANARY not in shelf.said and CANARY not in caplog.text


def test_a_journal_that_cannot_be_read_half_way_is_said_of_its_book_and_the_line_names_what_was_done(shelf, monkeypatch):
    digests = offer_three(shelf)
    change, calls = cover_file.change, []

    def second_fails(*args, **more):
        calls.append(1)
        if len(calls) == 2:
            raise cover_file.Refused(cover_file.JOURNAL_UNREADABLE)
        return change(*args, **more)

    monkeypatch.setattr(cover_change.cover_file, "change", second_fails)
    line = shelf.apply(expect=3)
    assert (line["event"], line["changed"]) == ("cover_change_applied", 2) and "error_types" not in line
    assert line["rows"] == {"changed": ["c001", "c003"], "journal_unreadable": ["c002"]}
    assert [shelf.cover(ONE), shelf.cover(THREE)] == [digests[0], digests[2]]


def test_a_plugin_that_is_gone_half_way_is_a_fault_of_the_run_too(shelf):
    class PluginGone(FakeCalibre):
        def set_cover(self, source, picture_path, target, timeout_s):
            raise cover_file.Refused("no_kfx_output")

    shelf.calibre = PluginGone()
    shelf.offered("c001", picture(2))
    line = shelf.apply(expect=3)
    assert line["rows"] == {"no_kfx_output": ["c001"]} and shelf.journal() == []


def test_a_second_command_at_the_same_time_is_refused(shelf):
    shelf.offered("c001", picture(2))
    with cover_file.locked(shelf.store):
        assert shelf.apply(expect=2)["reason"] == "busy"
        assert shelf.undo("--all", expect=2)["reason"] == "busy"
    assert shelf.journal() == []


def test_what_a_broken_run_left_is_closed_first_and_counted_in_the_line(shelf, monkeypatch):
    digest = shelf.offered("c001", picture(2))
    with monkeypatch.context() as patch:
        killed_at(patch, "intent_written")
        with pytest.raises(Crash):
            shelf.apply()
    assert shelf.kinds() == ["intent:change"]

    line = shelf.apply()
    assert line["settled"] == {"not_done": 1} and line["rows"] == {"changed": ["c001"]}
    assert list(line)[-1] == "exit_code" and shelf.cover(ONE) == digest
    assert "settled" not in shelf.undo("--row", "c001")


def test_apply_needs_calibre_and_its_kindle_plugins(shelf, monkeypatch):
    class Lacking:
        def missing(self):
            return "no_kfx_output"

    shelf.offered("c001", picture(2))
    shelf.calibre = None
    monkeypatch.setattr(cover_change.cover_calibre.Calibre, "find", classmethod(lambda cls, config=None: None))
    assert shelf.apply(expect=3)["reason"] == "no_calibre"
    assert shelf.undo("--all", expect=3)["reason"] == "no_calibre"
    monkeypatch.setattr(cover_change.cover_calibre.Calibre, "find", classmethod(lambda cls, config=None: Lacking()))
    assert shelf.apply(expect=3)["reason"] == "no_kfx_output"
    assert shelf.apply("--rehearse", expect=3)["reason"] == "no_kfx_output"
    assert shelf.undo("--all", expect=2)["reason"] == "nothing_to_undo"     # undo writes no cover: it asks for no plugin
    assert shelf.journal() == [] and not (shelf.work / "kept").exists()


def test_the_work_folder_is_checked_before_anything_is_made_in_it(shelf, tmp_path):
    shelf.offered("c001", picture(2))
    shelf.apply()
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    for work in (shelf.kindle / "work", tmp_path / "repo" / "work"):
        for argv in (["apply"], ["apply", "--row", "c001"], ["undo", "--all"], ["undo", "--row", "c001"]):
            code = cover_change.main([*argv, "--sheet-dir", str(shelf.sheets), "--work-dir", str(work)], calibre=shelf.calibre)
            assert code == 3 and json.loads(shelf.capsys.readouterr().out)["reason"] == "work_dir_refused"
        assert not work.exists()
    code = cover_change.main(["apply", "--sheet-dir", str(tmp_path / "no sheets"), "--work-dir", str(tmp_path / "named" / "work"),
                              "--kindle-dir", str(tmp_path / "named")], calibre=shelf.calibre)
    assert code == 3 and json.loads(shelf.capsys.readouterr().out)["reason"] == "work_dir_refused"


@pytest.mark.parametrize("argv", [
    ["apply", "--rehearse", "--all"], ["apply", "--row"], ["apply", "--picture", "x.png"], ["apply", "--not-a-cover"],
    ["undo"], ["undo", "--all", "--row", "c001"], ["undo", "--all", "--file", "x.kfx"], ["undo", "--rehearse", "--all"],
    ["undo", "--row"], ["remove", "--all"], ["undo", "--all", "--sheet", SHEET],      # --all is every sheet's books
])
def test_a_command_that_cannot_be_read_is_usage_and_writes_nothing(shelf, argv):
    shelf.offered("c001", picture(2))
    shelf.apply()
    lies, journal = shelf.lies(), shelf.journal()
    assert shelf.command(*argv, expect=3)["reason"] == "usage"
    assert (shelf.lies(), shelf.journal()) == (lies, journal)


def test_no_line_and_no_log_entry_holds_a_title_a_file_name_or_a_path(shelf, caplog, monkeypatch):
    caplog.set_level(logging.INFO)
    said = []
    mail_copy(shelf, with_cover=False)
    offer_three(shelf)
    shelf.book(TWO, text="Converted again.")
    for run in (lambda: shelf.apply("--rehearse", expect=1), lambda: shelf.apply(expect=1),
                lambda: shelf.apply("--file", THREE), lambda: shelf.undo("--file", ONE, THREE, expect=1),
                lambda: shelf.undo("--all", expect=2), lambda: shelf.apply("--file", "no such book.kfx", expect=2)):
        run()
        said.append(shelf.said)
    everything = "".join(said) + caplog.text
    assert CANARY not in everything and "no such book" not in everything
    assert str(shelf.kindle) not in everything and json.dumps(str(shelf.kindle))[1:-1] not in everything
    assert "applied: books=" in caplog.text and "undone: books=" in caplog.text


# ---------------------------------------------------------------------------------------------------------------
# The source the pattern database names
# ---------------------------------------------------------------------------------------------------------------

def test_the_change_notes_the_source_the_pattern_database_names(shelf, tmp_path):
    path = str(shelf.kindle / ONE)
    database = pattern_db(tmp_path / "data" / "patterns.db", [
        (path.replace("\\", "/").upper() if os.name == "nt" else path, SOURCE.upper()),
        (path, SOURCE),                                            # converted twice from the one source
        (str(shelf.kindle / TWO) + ".bak", "cd" * 32), (str(shelf.kindle.parent / "other" / THREE), "ef" * 32),
    ])
    offer_three(shelf)
    before = beside(database)

    line = shelf.apply("--pattern-db", str(database))
    assert (line["changed"], line["source_unknown"]) == (3, 2)
    assert [intent["record"] for intent in intents(shelf)] == [
        {"kind": "own_choice", "source_sha256": SOURCE}, {"kind": "own_choice"}, {"kind": "own_choice"}]
    assert cover_file.chosen_cover(shelf.store, shelf.kindle, ONE).record["source_sha256"] == SOURCE
    assert beside(database) == before               # read, and nothing beside it made or changed


@pytest.mark.parametrize("case", ["no_row", "two_sources", "no_database", "not_a_database", "other_tables", "no_digest"])
def test_without_exactly_one_source_the_cover_is_applied_and_the_source_counted_unknown(shelf, tmp_path, case):
    path, database = str(shelf.kindle / ONE), tmp_path / "patterns.db"
    if case == "no_row":
        pattern_db(database, [(str(shelf.kindle / TWO), SOURCE)])
    elif case == "two_sources":
        pattern_db(database, [(path, SOURCE), (path, "cd" * 32)])
    elif case == "not_a_database":
        database.write_text(f"{CANARY} is no database", encoding="utf-8")
    elif case == "other_tables":
        connection = sqlite3.connect(database)
        connection.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
        connection.commit()
        connection.close()
    elif case == "no_digest":
        pattern_db(database, [(path, "not a digest")])
    digest = shelf.offered("c001", picture(2))

    line = shelf.apply("--pattern-db", str(database))
    assert (line["changed"], line["source_unknown"], line["rows"]) == (1, 1, {"changed": ["c001"]})
    assert intents(shelf)[0]["record"] == {"kind": "own_choice"} and shelf.cover(ONE) == digest
    assert CANARY not in shelf.said


def test_a_database_at_rest_in_wal_mode_is_read_and_no_file_is_made_beside_it(shelf, tmp_path):
    database = pattern_db(tmp_path / "data" / "patterns.db", [(str(shelf.kindle / ONE), SOURCE)], wal=True)
    shelf.offered("c001", picture(2))
    before = beside(database)
    assert sorted(before) == ["patterns.db"]

    assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 0
    assert beside(database) == before


def test_a_row_that_is_only_in_the_databases_log_yet_is_read(shelf, tmp_path):
    database = pattern_db(tmp_path / "data" / "patterns.db", [(str(shelf.kindle / TWO), "cd" * 32)], wal=True)
    writer = sqlite3.connect(database)              # the pipeline has the database open and has just written
    try:
        writer.execute("INSERT INTO books VALUES (7, ?)", (SOURCE,))
        writer.execute("INSERT INTO conversions (book_id, output_file_path) VALUES (7, ?)", (str(shelf.kindle / ONE),))
        writer.commit()
        assert (database.parent / "patterns.db-wal").stat().st_size > 0
        shelf.offered("c001", picture(2))
        before = beside(database)

        assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 0
        after = beside(database)
        assert after["patterns.db"] == before["patterns.db"] and sorted(after) == sorted(before)
    finally:
        writer.close()
    assert intents(shelf)[0]["record"]["source_sha256"] == SOURCE


@pytest.mark.skipif(os.name != "nt", reason="one file under two spellings is a Windows matter")
def test_a_path_is_found_whatever_its_case_and_its_slashes(shelf, tmp_path):
    path = str(shelf.kindle / ONE)
    other = path.replace("\\", "/").upper()
    assert other != path
    database = pattern_db(tmp_path / "data" / "patterns.db", [(other, SOURCE)])     # the one spelling it has
    shelf.offered("c001", picture(2))

    assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 0
    assert intents(shelf)[0]["record"] == {"kind": "own_choice", "source_sha256": SOURCE}


@pytest.mark.skipif(os.name != "nt", reason="one file under two spellings is a Windows matter")
def test_two_spellings_of_one_path_with_two_sources_name_no_source(shelf, tmp_path):
    path = str(shelf.kindle / ONE)
    database = pattern_db(tmp_path / "data" / "patterns.db", [(path, SOURCE), (path.replace("\\", "/").upper(), "cd" * 32)])
    shelf.offered("c001", picture(2))

    assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 1
    assert intents(shelf)[0]["record"] == {"kind": "own_choice"}


def test_an_empty_log_beside_the_database_is_a_database_at_rest(shelf, tmp_path):
    database = pattern_db(tmp_path / "data" / "patterns.db", [(str(shelf.kindle / ONE), SOURCE)], wal=True)
    (database.parent / "patterns.db-wal").write_bytes(b"")
    shelf.offered("c001", picture(2))
    before = beside(database)
    assert sorted(before) == ["patterns.db", "patterns.db-wal"]

    assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 0
    assert beside(database) == before               # an ordinary read-only open would leave a third file here


def test_a_log_that_was_never_written_back_is_read_and_stays_as_it_lies(shelf, tmp_path):
    # As after a run of the pipeline that was killed: rows in the log, and no program that has the database open.
    live = pattern_db(tmp_path / "live" / "patterns.db", [(str(shelf.kindle / TWO), "cd" * 32)], wal=True)
    writer = sqlite3.connect(live)
    try:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO books VALUES (7, ?)", (SOURCE,))
        writer.execute("INSERT INTO conversions (book_id, output_file_path) VALUES (7, ?)", (str(shelf.kindle / ONE),))
        writer.commit()
        shutil.copytree(live.parent, tmp_path / "data")
    finally:
        writer.close()
    database = tmp_path / "data" / "patterns.db"
    before = beside(database)
    assert sorted(before) == ["patterns.db", "patterns.db-shm", "patterns.db-wal"]
    assert (database.parent / "patterns.db-wal").stat().st_size > 0
    shelf.offered("c001", picture(2))

    assert shelf.apply("--pattern-db", str(database))["source_unknown"] == 0
    assert intents(shelf)[0]["record"]["source_sha256"] == SOURCE
    after = beside(database)
    # A connection that may write would write the log back into the database and take the log away.
    assert sorted(after) == sorted(before)
    assert all(after[name][0] == before[name][0] for name in ("patterns.db", "patterns.db-wal"))


def test_the_database_of_the_project_that_owns_the_kindle_folder_is_read_when_none_is_named(tmp_path, capsys):
    project = tmp_path / "project"
    (project / "output").mkdir(parents=True)
    shelf = shelf_in(project / "output", capsys)
    pattern_db(project / "data" / "ebook_patterns.db", [(str(shelf.kindle / ONE), SOURCE.upper())])
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))

    line = shelf.apply("--rehearse")
    assert (line["changed"], line["source_unknown"]) == (2, 1)
    assert shelf.apply()["source_unknown"] == 1
    assert [intent["record"].get("source_sha256") for intent in intents(shelf)] == [SOURCE, None]


# ---------------------------------------------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------------------------------------------

def test_undo_puts_the_book_and_its_mail_copy_back_byte_for_byte(shelf):
    epub = mail_copy(shelf)
    before = shelf.lies()
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    assert shelf.chosen(ONE) == digest and shelf.lies() != before

    line = shelf.undo("--row", "c001")
    assert (line["event"], line["sheet"], line["books"], line["put_back"], line["mail_copies"]) == (
        "cover_change_undone", SHEET, 1, 1, 1)
    assert line["rows"] == {"put_back": ["c001"]} and line["epub_rows"] == {} and line["by_code"] == {"put_back": 1}
    assert shelf.lies() == before                   # the files, their digests and their time stamps
    assert shelf.kinds()[-3:] == ["withdrawal", "intent:put_back", "commit"] and shelf.chosen(ONE) is None
    assert epub.is_file()


def test_a_withdrawn_candidate_is_passed_by_until_its_book_is_named(shelf):
    digests = offer_three(shelf)
    shelf.apply()
    shelf.undo("--row", "c002")
    lies, journal = shelf.lies(), shelf.journal()

    line = shelf.apply()
    assert line["rows"] == {"already_applied": ["c001", "c003"], "withdrawn": ["c002"]} and line["changed"] == 0
    assert (shelf.lies(), shelf.journal()) == (lies, journal)
    assert shelf.apply("--rehearse")["rows"] == line["rows"]

    assert shelf.apply("--row", "c002")["rows"] == {"changed": ["c002"]} and shelf.cover(TWO) == digests[1]
    assert shelf.apply()["rows"] == {"already_applied": ["c001", "c002", "c003"]}    # and it is withdrawn no longer


def test_a_cover_offered_again_after_its_withdrawal_is_a_new_candidate(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.undo("--row", "c001")
    digest = shelf.offered("c001", picture(2))      # Joe offers the same picture once more
    assert shelf.apply()["rows"] == {"changed": ["c001"]} and shelf.cover(ONE) == digest


def test_an_undo_killed_after_its_withdrawal_line_has_withdrawn_the_candidate_all_the_same(shelf, monkeypatch):
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    candidates = (shelf.work / "candidates.json").read_bytes()
    with monkeypatch.context() as patch:
        killed_at(patch, "withdrawn")
        with pytest.raises(Crash):
            shelf.undo("--row", "c001")
    assert shelf.kinds()[-1] == "withdrawal" and shelf.cover(ONE) == digest
    assert (shelf.work / "candidates.json").read_bytes() == candidates      # the withdrawal is in the journal alone

    assert shelf.apply()["rows"] == {"withdrawn": ["c001"]}
    assert shelf.undo("--all")["rows"] == {"put_back": ["c001"]}           # and the undo is finished by the next one
    assert shelf.kinds().count("withdrawal") == 1 and shelf.cover(ONE) != digest


def test_a_file_converted_again_since_is_left_and_its_cover_withdrawn_all_the_same(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    converted_again = shelf.book(ONE, text="Converted again.").read_bytes()

    line = shelf.undo("--row", "c001", expect=1)
    assert (line["put_back"], line["rows"]) == (0, {"changed:file": ["c001"]})
    assert (shelf.kindle / ONE).read_bytes() == converted_again
    assert shelf.kinds()[-1] == "withdrawal" and shelf.chosen(ONE) is None


def test_a_second_undo_finds_the_book_back_and_writes_nothing(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.undo("--row", "c001")
    lies, journal = shelf.lies(), shelf.journal()

    line = shelf.undo("--row", "c001")
    assert (line["put_back"], line["rows"]) == (0, {"already_back": ["c001"]})
    assert (shelf.lies(), shelf.journal()) == (lies, journal)


def test_undo_after_two_covers_puts_the_first_file_back(shelf):
    before = shelf.lies()
    first = shelf.offered("c001", picture(2))
    shelf.apply()
    second = shelf.offered("c001", picture(3))
    assert shelf.apply()["rows"] == {"changed": ["c001"]} and shelf.cover(ONE) == second != first

    assert shelf.undo("--row", "c001")["rows"] == {"put_back": ["c001"]}
    assert shelf.lies() == before


@pytest.mark.parametrize("with_the_new_cover, epub_rows", [(True, {"epub_set_aside": ["c001"]}), (False, {"epub_left": ["c001"]})])
def test_a_mail_copy_built_after_the_change_is_set_aside_only_when_it_carries_the_undone_cover(shelf, with_the_new_cover, epub_rows):
    first = (shelf.kindle / ONE).read_bytes()
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    cover = stored_picture(shelf, digest) if with_the_new_cover else None
    epub = mail_copy(shelf, text="Built at send time.", cover=cover, with_cover=with_the_new_cover)
    built = epub.read_bytes()

    line = shelf.undo("--row", "c001")
    assert (line["rows"], line["epub_rows"], line["mail_copies"]) == ({"put_back": ["c001"]}, epub_rows, 0)
    assert (shelf.kindle / ONE).read_bytes() == first
    aside = shelf.work / "set_aside"
    if with_the_new_cover:
        assert not epub.exists() and [path.read_bytes() for path in aside.iterdir()] == [built]
    else:
        assert epub.read_bytes() == built and not aside.exists()


def test_not_a_cover_is_said_of_a_found_cover_and_goes_into_the_withdrawal(shelf):
    shelf.found("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    lies, journal = shelf.lies(), shelf.journal()

    assert shelf.undo("--row", "c002", "--not-a-cover", expect=3)["reason"] == "usage"     # his own picture
    assert shelf.undo("--row", "c001", "c002", "--not-a-cover", expect=3)["reason"] == "usage"
    assert shelf.undo("--row", "c003", "--not-a-cover", expect=3)["reason"] == "usage"     # a book that was not changed
    assert shelf.undo("--all", "--not-a-cover", expect=3)["reason"] == "usage"
    assert (shelf.lies(), shelf.journal()) == (lies, journal)

    assert shelf.undo("--row", "c001", "--not-a-cover")["rows"] == {"put_back": ["c001"]}
    withdrawal = next(line for line in shelf.journal() if line["kind"] == "withdrawal")
    assert withdrawal["reason"] == "not_a_cover" and withdrawal["name"] == ONE
    assert shelf.undo("--row", "c002")["rows"] == {"put_back": ["c002"]}
    assert "reason" not in [line for line in shelf.journal() if line["kind"] == "withdrawal"][1]


def test_undo_all_goes_on_past_a_held_file_and_a_second_run_finishes_it(shelf, monkeypatch):
    before = shelf.lies()
    offer_three(shelf)
    shelf.apply()
    with monkeypatch.context() as patch:
        hold(patch, TWO)
        line = shelf.undo("--all", expect=1)
    assert (line["books"], line["put_back"]) == (3, 2)
    assert line["rows"] == {"file_in_use": ["c002"], "put_back": ["c001", "c003"]}

    line = shelf.undo("--all")
    assert (line["books"], line["rows"]) == (1, {"put_back": ["c002"]})
    assert shelf.lies() == before and shelf.kinds().count("withdrawal") == 3
    assert shelf.undo("--all", expect=2)["reason"] == "nothing_to_undo"


def test_a_mail_copy_held_at_the_put_back_is_the_one_that_stopped_the_book(shelf, monkeypatch):
    epub = mail_copy(shelf)
    shelf.offered("c001", picture(2))
    shelf.apply()
    changed = shelf.lies()
    with monkeypatch.context() as patch:
        hold(patch, epub.name)
        line = shelf.undo("--row", "c001", expect=1)
    assert (line["rows"], line["epub_rows"], line["mail_copies"]) == ({"mail_copy:file_in_use": ["c001"]}, {}, 0)
    assert shelf.lies() == changed
    assert shelf.undo("--row", "c001")["mail_copies"] == 1


def test_undo_of_a_book_that_was_never_changed_says_so(shelf):
    shelf.offered("c001", picture(2))
    line = shelf.undo("--row", "c001", "c002", expect=1)
    assert line["rows"] == {"not_changed": ["c001", "c002"]} and shelf.journal() == []
    assert shelf.undo("--all", expect=2)["reason"] == "nothing_to_undo"
    assert shelf.undo("--row", "c009", expect=2)["reason"] == "unknown_id"


def test_undo_all_can_be_kept_to_one_kindle_folder(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    assert shelf.undo("--all", "--kindle-dir", str(shelf.kindle.parent / "elsewhere"), expect=2)["reason"] == "nothing_to_undo"
    assert shelf.undo("--all", "--kindle-dir", str(shelf.kindle))["rows"] == {"put_back": ["c001"]}


def test_undo_all_names_a_book_by_the_row_its_candidate_was_offered_for(shelf):
    shelf.sheet("20261224-1", [("c001", THREE)])                    # a newer sheet has the book under another row
    shelf.offered("c003", picture(4), "--sheet", SHEET)
    shelf.apply()
    line = shelf.undo("--all")
    assert (line["sheet"], line["rows"]) == (SHEET, {"put_back": ["c003"]})


def test_undo_puts_a_book_back_though_the_candidates_cannot_be_read(shelf):
    before = shelf.lies()
    shelf.offered("c001", picture(2))
    shelf.apply()
    (shelf.work / "candidates.json").write_text("not json", encoding="utf-8")

    line = shelf.undo("--all")
    assert (line["sheet"], line["rows"]) == (SHEET, {"put_back": ["c001"]})      # the sheet names its row
    assert shelf.lies() == before


def test_a_changed_book_that_no_candidate_and_no_sheet_names_is_put_back_as_unlisted(shelf):
    before = shelf.lies()
    shelf.offered("c001", picture(2))
    shelf.offered("c003", picture(4))
    shelf.apply()
    (shelf.work / "candidates.json").unlink()
    shutil.rmtree(shelf.sheets / SHEET)

    line = shelf.undo("--all")
    assert line["rows"] == {"put_back": ["unlisted-1", "unlisted-2"]} and line["sheets"] == []
    assert shelf.lies() == before and CANARY not in shelf.said


# ---------------------------------------------------------------------------------------------------------------
# What a review found
# ---------------------------------------------------------------------------------------------------------------

def test_not_a_cover_can_be_said_again_after_a_held_file_and_after_a_plain_undo(shelf, monkeypatch):
    shelf.found("c001", picture(2))
    shelf.found("c002", picture(3))
    shelf.apply()
    with monkeypatch.context() as patch:
        hold(patch, ONE, TWO)
        assert shelf.undo("--row", "c001", "--not-a-cover", expect=1)["rows"] == {"file_in_use": ["c001"]}
        assert shelf.undo("--row", "c002", expect=1)["rows"] == {"file_in_use": ["c002"]}      # and no reason given
    assert shelf.undo("--row", "c001", "c002", "--not-a-cover")["rows"] == {"put_back": ["c001", "c002"]}
    reasons = [(line["name"], line.get("reason")) for line in shelf.journal() if line["kind"] == "withdrawal"]
    assert reasons == [(ONE, "not_a_cover"), (TWO, None), (TWO, "not_a_cover")]
    # Of a book that is back there is nothing left to say it of.
    assert shelf.undo("--row", "c001", "--not-a-cover", expect=3)["reason"] == "usage"


def test_a_candidates_file_that_cannot_be_written_after_the_books_changed_still_gives_the_line(shelf, monkeypatch):
    offer_three(shelf)
    with monkeypatch.context() as patch:
        hold(patch, TWO)

        def refuse(store, candidates):
            raise PermissionError(13, "held")

        patch.setattr(cover_change, "_write_candidates", refuse)
        line = shelf.apply(expect=3)
    assert line["event"] == "cover_change_applied" and line["tries_noted"] is False
    assert line["rows"] == {"changed": ["c001", "c003"], "file_in_use": ["c002"]}
    assert CANARY not in shelf.said
    assert "tries_noted" not in shelf.apply()


@pytest.mark.parametrize("file", ["..\\outside.kfx", "sub/inside.kfx", "C:\\elsewhere\\book.kfx",
                                  "\\\\host\\share\\book.kfx", "..", ""])
def test_a_sheet_row_whose_file_is_no_bare_name_is_passed_over(shelf, file):
    path = shelf.sheets / SHEET / "rows.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["rows"][0]["file"] = file
    path.write_text(json.dumps(record), encoding="utf-8")
    assert shelf.run("--row", "c001", "--cut-proof", expect=2)["reason"] == "unknown_id"
    assert shelf.run("--row", "c002", "--cut-proof")["event"] == "cover_change_cut_proof"


@pytest.mark.parametrize("tried", [5, ["x"], "A Title Of A Book", "", "a" * 65])
def test_a_candidate_whose_tried_code_is_no_code_makes_the_file_unreadable(shelf, tried):
    shelf.offered("c001", picture(2))
    path = shelf.work / "candidates.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    next(iter(data["candidates"].values()))["tried"] = tried
    path.write_text(json.dumps(data), encoding="utf-8")
    assert shelf.apply(expect=3)["reason"] == "candidates_unreadable"


def test_a_tried_code_the_tool_wrote_itself_is_read_again(shelf, monkeypatch):
    shelf.book(Path(ONE).with_suffix(".epub").name, text="A mail copy.", with_cover=False)
    shelf.offered("c001", picture(2))
    assert shelf.apply(expect=1)["rows"] == {"mail_copy:no_cover_to_replace": ["c001"]}
    assert shelf.candidates()[0]["tried"] == "mail_copy:no_cover_to_replace"
    assert shelf.apply(expect=1)["rows"] == {"mail_copy:no_cover_to_replace": ["c001"]}


def test_a_mail_copy_that_an_undo_had_to_leave_goes_when_the_row_is_undone_again(shelf):
    first = (shelf.kindle / ONE).read_bytes()
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    epub = mail_copy(shelf, text="Built at send time.", cover=stored_picture(shelf, digest), with_cover=True)
    built = epub.read_bytes()
    os.chmod(epub, stat.S_IREAD)
    try:
        line = shelf.undo("--row", "c001")
        assert (line["rows"], line["epub_rows"]) == ({"put_back": ["c001"]}, {"epub_left": ["c001"]})
    finally:
        os.chmod(epub, stat.S_IREAD | stat.S_IWRITE)

    line = shelf.undo("--row", "c001")
    assert (line["rows"], line["epub_rows"], line["exit_code"]) == ({"already_back": ["c001"]}, {"epub_set_aside": ["c001"]}, 0)
    assert not epub.exists() and (shelf.kindle / ONE).read_bytes() == first
    assert [path.read_bytes() for path in (shelf.work / "set_aside").iterdir()] == [built]
