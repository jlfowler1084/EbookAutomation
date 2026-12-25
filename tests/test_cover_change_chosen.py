"""``cover_change.py chosen`` (EB-496 stage 2, Unit 8): the cover a conversion gives the file it is about to write.

A conversion asks with its Kindle folder, the name of the file it will write, its source's digest when it
has one, and a new place for the picture. Every book, sheet, picture and database here is invented, and no
test opens a real Kindle file or a real journal.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_change  # noqa: E402
import cover_file  # noqa: E402
from cover_change_fakes import CANARY, Crash, Shelf, hold, killed_at, pattern_db, sha  # noqa: E402
from cover_file_fakes import picture  # noqa: E402

ONE, TWO = f"{CANARY} One - A. Writer.kfx", f"{CANARY} Two - B. Writer.kfx"
OTHER_NAME = f"{CANARY} One, a new title - A. Writer.kfx"
SHEET, LATER = "20261223-1", "20261224-1"
SOURCE, OTHER, THIRD = "ab" * 32, "cd" * 32, "ef" * 32
NONE = {"event": "cover_chosen", "use": False, "reason": "no_record", "exit_code": 0}


@pytest.fixture
def shelf(tmp_path, capsys) -> Shelf:
    made = Shelf(tmp_path, capsys)
    made.book(ONE, text="The first book.")
    made.book(TWO, text="The second book.")
    made.sheet(SHEET, [("c001", ONE), ("c002", TWO)], ticked=("c001", "c002"))
    return made


def chosen_for(shelf: Shelf, row: str = "c001", seed: int = 2, *more: str) -> str:
    """A cover is offered for a row and put into its book; the picture's digest."""
    digest = shelf.offered(row, picture(seed))
    shelf.apply("--row", row, *more)
    return digest


def second_cover(shelf: Shelf, name: str, seed: int = 3, *more: str, text: str = "Converted again.") -> str:
    """The file under ``name`` is written anew, as a conversion writes it, and gets a cover on a later sheet."""
    shelf.book(name, text=text)
    shelf.sheet(LATER, [("c009", name)], ticked=("c009",))      # a row id of its own: the shelf finds a candidate by it
    digest = shelf.offered("c009", picture(seed), "--sheet", LATER)
    shelf.apply("--row", "c009", "--sheet", LATER, *more)
    return digest


def database_naming(tmp_path: Path, shelf: Shelf, *names: str, source: str = SOURCE) -> str:
    """A pattern database that names ``source`` as the source of these files of the shelf."""
    rows = [(str(shelf.kindle / name), source) for name in names]
    return str(pattern_db(tmp_path / "data" / f"patterns-{source[:2]}.db", rows))


def left_open(patch: pytest.MonkeyPatch, name: str) -> None:
    """Nothing that a run left open for ``name`` can be closed: another program holds the file."""
    real = cover_file._settle_swap

    def held(store, state, intent, io):
        if intent["files"][0]["name"] == name:
            raise PermissionError(13, "held")
        return real(store, state, intent, io)

    patch.setattr(cover_file, "_settle_swap", held)


def record_as_if_changed(shelf: Shelf, name: str, digest: str) -> None:
    """The journal lines a change of another file of the folder would leave: the last change's, under ``name``,
    with the picture of that digest."""
    lines = shelf.journal()
    last = next(line for line in reversed(lines) if line["kind"] == "intent" and line["op"] == "change")
    seq = max(line["seq"] for line in lines if line["kind"] == "intent") + 1
    intent = {**last, "seq": seq, "picture": digest, "files": [{**last["files"][0], "name": name}]}
    with open(shelf.work / "journal.jsonl", "ab") as handle:
        handle.write((json.dumps(intent) + "\n" + json.dumps({"kind": "commit", "seq": seq}) + "\n").encode())


# ---------------------------------------------------------------------------------------------------------------
# The book's cover goes to the conversion that writes it again
# ---------------------------------------------------------------------------------------------------------------

def test_a_chosen_cover_is_handed_to_the_conversion_that_writes_its_book(shelf):
    digest = chosen_for(shelf)

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line == {"event": "cover_chosen", "use": True, "by": "name", "source": "noted", "exit_code": 0}
    assert sha(to.read_bytes()) == digest
    assert shelf.seen() == [(ONE, SOURCE)]              # the conversion showed which source makes this book


def test_a_source_is_noted_once(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)

    line, _ = shelf.ask(ONE, source=SOURCE)

    assert (line["use"], line["by"], line["source"]) == (True, "source", "known")
    assert shelf.seen() == [(ONE, SOURCE)]


def test_two_conversions_that_ask_at_once_note_the_source_once(shelf):
    chosen_for(shelf)
    store = cover_file.Store(shelf.work)
    answer = cover_file.cover_for_conversion(store, shelf.kindle, ONE, source=SOURCE)
    for _ in range(2):                                  # both were told "not seen yet" before either wrote
        with cover_file.locked(store):
            assert cover_file.note_seen(store, answer.folder, answer.name, SOURCE, after=answer.after)
    assert shelf.seen() == [(ONE, SOURCE)]


def test_a_source_is_noted_only_for_the_change_the_conversion_was_answered_for(shelf):
    chosen_for(shelf)
    store = cover_file.Store(shelf.work)
    answer = cover_file.cover_for_conversion(store, shelf.kindle, ONE, source=SOURCE)
    second_cover(shelf, ONE, text="Another book took the name meanwhile.")

    assert cover_change._note_source(store, answer, SOURCE) is False
    assert shelf.seen() == []
    assert shelf.ask(ONE, source=OTHER)[0]["source"] == "noted"         # the new book's own source is not refused


def test_a_source_is_not_noted_for_a_cover_that_was_taken_back_meanwhile(shelf):
    chosen_for(shelf)
    store = cover_file.Store(shelf.work)
    answer = cover_file.cover_for_conversion(store, shelf.kindle, ONE, source=SOURCE)
    shelf.undo("--row", "c001")
    assert cover_change._note_source(store, answer, SOURCE) is False and shelf.seen() == []


def test_a_note_that_was_not_written_is_not_called_noted(shelf, monkeypatch):
    chosen_for(shelf)
    monkeypatch.setattr(cover_file, "note_seen", lambda *args, **kwargs: False)
    assert shelf.ask(ONE, source=SOURCE)[0]["source"] == "not_noted"


def test_a_digest_in_capitals_is_the_same_source(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE.upper())
    assert shelf.seen() == [(ONE, SOURCE)]
    assert shelf.ask(ONE, source=SOURCE)[0]["source"] == "known"


def test_a_source_that_was_seen_gets_the_cover_under_another_name(shelf):
    digest = chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)

    assert (line["use"], line["by"]) == (True, "source")
    assert sha(to.read_bytes()) == digest and shelf.seen() == [(ONE, SOURCE)]


def test_a_source_the_pattern_database_named_gets_the_cover_under_another_name(shelf, tmp_path):
    digest = chosen_for(shelf, "c001", 2, "--pattern-db", database_naming(tmp_path, shelf, ONE))

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)

    assert (line["use"], line["by"], line["source"]) == (True, "source", "noted")
    assert sha(to.read_bytes()) == digest
    assert shelf.seen() == [(ONE, SOURCE)]              # noted with the record's own file, not with the new name


def test_the_name_decides_without_its_ending(shelf):
    digest = chosen_for(shelf)                          # a conversion that falls back to AZW3 writes the same name
    line, to = shelf.ask(Path(ONE).with_suffix(".azw3").name, source=SOURCE)
    assert (line["use"], line["by"]) == (True, "name") and sha(to.read_bytes()) == digest


@pytest.mark.skipif(os.name != "nt", reason="Windows compares names without regard to case")
def test_the_folder_and_the_name_are_compared_as_windows_compares_them(shelf):
    digest = chosen_for(shelf)
    line, to = shelf.ask(ONE.upper(), kindle=str(shelf.kindle).upper() + "\\")
    assert line["use"] and sha(to.read_bytes()) == digest


def test_a_cover_chosen_for_the_new_name_of_a_book_wins_over_the_one_it_came_with(shelf):
    first = chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    assert shelf.ask(OTHER_NAME, source=SOURCE)[0]["by"] == "source"    # under a new title: the cover it had
    second = second_cover(shelf, OTHER_NAME)                            # ... and there another one is chosen

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)

    assert (line["use"], line["by"], line["source"]) == (True, "name", "noted")
    assert sha(to.read_bytes()) == second != first
    assert shelf.ask(OTHER_NAME, source=SOURCE)[0]["by"] == "source"    # the source is this record's too now
    assert sha(shelf.ask(ONE, source=SOURCE)[1].read_bytes()) == first  # and the old name keeps its own cover


def test_a_source_under_the_name_of_another_book_gets_the_cover_of_its_own_record(shelf):
    chosen_for(shelf, "c001", 2)
    second = chosen_for(shelf, "c002", 3)
    shelf.ask(ONE, source=SOURCE)                       # each book's source was seen
    shelf.ask(TWO, source=OTHER)

    line, to = shelf.ask(ONE, source=OTHER)             # the second book is converted under the first one's name

    assert (line["use"], line["by"], line["source"]) == (True, "source", "known")
    assert sha(to.read_bytes()) == second


def test_a_folder_given_from_where_the_command_ran_is_the_same_folder_to_a_conversion(shelf, monkeypatch, tmp_path):
    monkeypatch.chdir(shelf.kindle.parent)
    digest = chosen_for(shelf, "c001", 2, "--kindle-dir", shelf.kindle.name)
    monkeypatch.chdir(tmp_path.parent)                  # a conversion runs somewhere else

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line["use"] and sha(to.read_bytes()) == digest


def test_without_the_sources_digest_the_name_decides(shelf):
    digest = chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)

    line, to = shelf.ask(ONE)

    assert (line["use"], line["by"], line["source"]) == (True, "name", "unknown")
    assert sha(to.read_bytes()) == digest and shelf.seen() == [(ONE, SOURCE)]


# ---------------------------------------------------------------------------------------------------------------
# No cover of this book's
# ---------------------------------------------------------------------------------------------------------------

def test_without_a_journal_nothing_is_chosen_and_nothing_is_made(shelf):
    line, to = shelf.ask(ONE, source=SOURCE)
    assert line == NONE
    assert not to.exists() and not shelf.work.exists()


def test_a_book_without_a_chosen_cover_gets_none(shelf):
    chosen_for(shelf)
    line, to = shelf.ask(TWO, source=SOURCE)
    assert line == NONE and not to.exists() and shelf.seen() == []


def test_the_same_name_in_another_folder_is_another_book(shelf, tmp_path):
    chosen_for(shelf)
    line, to = shelf.ask(ONE, source=SOURCE, kindle=tmp_path / "elsewhere")
    assert line == NONE and not to.exists() and shelf.seen() == []


def test_a_cover_that_was_taken_back_is_not_handed_out(shelf):
    chosen_for(shelf)
    shelf.undo("--row", "c001")
    line, to = shelf.ask(ONE, source=SOURCE)
    assert line == NONE and not to.exists() and shelf.seen() == []


def test_a_cover_that_was_taken_back_is_not_handed_out_under_another_name_either(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    shelf.undo("--row", "c001")
    line, to = shelf.ask(OTHER_NAME, source=SOURCE)     # the book's source, converted under a new title
    assert line == NONE and not to.exists()


def test_a_file_that_was_put_back_has_no_chosen_cover_though_no_line_withdrew_it(shelf):
    chosen_for(shelf)
    shelf.undo("--row", "c001")
    journal = shelf.work / "journal.jsonl"              # the journal of an undo, less the line that withdrew the cover
    lines = journal.read_text(encoding="utf-8").splitlines()
    kept = [line for line in lines if json.loads(line)["kind"] != "withdrawal"]
    journal.write_bytes(("\n".join(kept) + "\n").encode())
    assert len(kept) == len(lines) - 1

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line == NONE and not to.exists()


def test_a_cover_taken_back_from_a_name_is_not_made_up_from_another_record_of_its_source(shelf, tmp_path):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    first = chosen_for(shelf, "c001", 2, "--pattern-db", database)
    chosen_for(shelf, "c002", 3, "--pattern-db", database)
    shelf.undo("--row", "c002")

    line, to = shelf.ask(TWO, source=SOURCE)

    assert line == NONE and not to.exists()                     # the last word on this source was to take one off
    assert shelf.ask(OTHER_NAME, source=SOURCE)[0] == NONE      # ... under a new title too
    assert sha(shelf.ask(ONE, source=SOURCE)[1].read_bytes()) == first      # the file that has its cover keeps it


def test_a_cover_chosen_for_a_source_after_one_was_taken_back_is_the_last_word(shelf, tmp_path):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    chosen_for(shelf, "c001", 2, "--pattern-db", database)
    shelf.undo("--row", "c001")                                 # the first name's cover was taken back ...
    second = chosen_for(shelf, "c002", 3, "--pattern-db", database)     # ... before the second name got one

    line, to = shelf.ask(ONE, source=SOURCE)

    assert (line["use"], line["by"], line["source"]) == (True, "source", "noted")
    assert sha(to.read_bytes()) == second and shelf.seen() == [(TWO, SOURCE)]


def test_a_cover_taken_back_from_a_name_does_not_stand_in_the_way_of_the_books_own(shelf):
    chosen_for(shelf)
    shelf.undo("--row", "c001")                         # a cover under the first name, taken back; no source was seen
    second = second_cover(shelf, OTHER_NAME)            # under a new title the book gets one,
    shelf.ask(OTHER_NAME, source=SOURCE)                # ... and is seen to come from its source

    line, to = shelf.ask(ONE, source=SOURCE)            # converted under the first name again

    assert (line["use"], line["by"], line["source"]) == (True, "source", "known")
    assert sha(to.read_bytes()) == second


def test_a_cover_taken_back_under_a_new_title_does_not_come_back_from_the_first_names_record(shelf):
    first = chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    assert shelf.ask(OTHER_NAME, source=SOURCE)[0]["use"]       # under a new title the book gets the cover it had
    second_cover(shelf, OTHER_NAME, 2)                          # a new sheet: the same picture is put in there ...
    shelf.undo("--row", "c009", "--sheet", LATER)               # ... and taken back

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)

    assert line == NONE and not to.exists()                     # the last word on this name
    assert sha(shelf.ask(ONE, source=SOURCE)[1].read_bytes()) == first      # the first name's file keeps its cover


def test_a_cover_taken_back_from_a_book_whose_source_was_seen_is_no_other_books_cover(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    shelf.undo("--row", "c001")
    assert shelf.ask(ONE, source=OTHER)[0] == NONE              # no cover stands here: not "another source"


def test_a_change_that_is_finished_late_dates_from_when_it_was_asked_for(shelf, tmp_path, monkeypatch):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    chosen_for(shelf, "c002", 3, "--pattern-db", database)
    first = shelf.offered("c001", picture(2))
    with monkeypatch.context() as patch:                        # the first name's change breaks off ...
        killed_at(patch, "moved_in")
        with pytest.raises(Crash):
            shelf.apply("--row", "c001", "--pattern-db", database)
    with monkeypatch.context() as patch:                        # ... and stays open while the second name's cover
        left_open(patch, ONE)                                   # is taken back
        shelf.undo("--row", "c002")
    shelf.command("result")                                     # a later command finishes the change

    assert shelf.ask(OTHER_NAME, source=SOURCE)[0] == NONE      # the last word on this source: a cover taken off
    assert sha(shelf.ask(ONE, source=SOURCE)[1].read_bytes()) == first      # the change was finished


def test_an_undo_that_is_finished_late_dates_from_when_the_cover_was_withdrawn(shelf, tmp_path, monkeypatch):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    chosen_for(shelf, "c001", 2, "--pattern-db", database)
    with monkeypatch.context() as patch:                        # the first name's cover is withdrawn; its file is held
        hold(patch, ONE)
        assert shelf.undo("--row", "c001", expect=1)["rows"] == {"file_in_use": ["c001"]}
    with monkeypatch.context() as patch:
        left_open(patch, ONE)
        second = chosen_for(shelf, "c002", 3, "--pattern-db", database)     # after that the second name gets a cover
    shelf.undo("--row", "c001")                                 # the file is free: the undo is finished

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)

    assert line["use"] and sha(to.read_bytes()) == second       # the cover chosen last


def test_a_put_back_is_a_last_word_too_though_no_line_withdrew_the_cover(shelf, tmp_path):
    database = database_naming(tmp_path, shelf, ONE, TWO)
    chosen_for(shelf, "c001", 2, "--pattern-db", database)
    chosen_for(shelf, "c002", 3, "--pattern-db", database)
    shelf.undo("--row", "c001")
    journal = shelf.work / "journal.jsonl"              # the journal of that undo, less the line that withdrew the cover
    lines = journal.read_text(encoding="utf-8").splitlines()
    journal.write_bytes(("\n".join(line for line in lines if json.loads(line)["kind"] != "withdrawal") + "\n").encode())

    assert shelf.ask(OTHER_NAME, source=SOURCE)[0] == NONE


def test_a_cover_withdrawn_while_its_book_was_open_is_not_handed_out(shelf, monkeypatch):
    chosen_for(shelf)
    hold(monkeypatch, ONE)
    assert shelf.undo("--row", "c001", expect=1)["rows"] == {"file_in_use": ["c001"]}

    line, to = shelf.ask(ONE, source=SOURCE)            # the file carries the cover still, and Joe took it back

    assert line == NONE and not to.exists()


def test_a_cover_withdrawn_while_its_book_was_open_is_the_last_word_on_its_source(shelf, monkeypatch, tmp_path):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    chosen_for(shelf, "c001", 2, "--pattern-db", database)
    chosen_for(shelf, "c002", 3, "--pattern-db", database)
    hold(monkeypatch, ONE)
    assert shelf.undo("--row", "c001", expect=1)["rows"] == {"file_in_use": ["c001"]}

    assert shelf.ask(OTHER_NAME, source=SOURCE)[0] == NONE      # under a new title: none, though the second one stands


def test_the_cover_put_in_after_an_undo_is_the_one_handed_out(shelf):
    first = chosen_for(shelf)
    shelf.undo("--row", "c001")
    second = chosen_for(shelf, "c001", 3)

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line["use"] and sha(to.read_bytes()) == second != first


def test_the_mail_copy_is_no_second_record_of_its_book(shelf):
    epub = shelf.book(Path(ONE).with_suffix(".epub").name, text="The mail copy.")
    chosen_for(shelf)                                   # the book and its mail copy get the first cover
    epub.unlink()
    second = chosen_for(shelf, "c001", 3)               # then the book alone gets another

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line["use"] and sha(to.read_bytes()) == second


# ---------------------------------------------------------------------------------------------------------------
# Another book under the same name
# ---------------------------------------------------------------------------------------------------------------

def test_another_source_under_the_name_of_a_book_whose_source_was_seen_keeps_its_own_cover(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)

    line, to = shelf.ask(ONE, source=OTHER)

    assert line == {"event": "cover_chosen", "use": False, "reason": "other_source", "exit_code": 0}
    assert not to.exists() and shelf.seen() == [(ONE, SOURCE)]


def test_what_the_pattern_database_named_refuses_no_other_source(shelf, tmp_path):
    digest = chosen_for(shelf, "c001", 2, "--pattern-db", database_naming(tmp_path, shelf, ONE))

    line, to = shelf.ask(ONE, source=OTHER)             # the database may be behind: page 1 gives way all the same

    assert (line["use"], line["by"], line["source"]) == (True, "name", "noted")
    assert sha(to.read_bytes()) == digest and shelf.seen() == [(ONE, OTHER)]
    assert shelf.ask(ONE, source=THIRD)[0]["reason"] == "other_source"      # now a conversion has shown the source
    assert shelf.ask(ONE, source=SOURCE)[0]["by"] == "source"               # and the one named is on record still


def test_a_source_that_brings_a_cover_of_its_own_keeps_it_until_it_is_the_books_known_source(shelf):
    digest = chosen_for(shelf)

    line, to = shelf.ask(ONE, "--source-brings-cover", source=SOURCE)

    assert line == {"event": "cover_chosen", "use": False, "reason": "source_has_cover", "exit_code": 0}
    assert not to.exists() and shelf.seen() == []       # and it is not taken for the book's source

    shelf.ask(ONE, source=SOURCE)                       # a conversion without a cover of its own shows the source
    line, to = shelf.ask(ONE, "--source-brings-cover", source=SOURCE)
    assert (line["use"], line["by"]) == (True, "source") and sha(to.read_bytes()) == digest


def test_a_source_that_brings_a_cover_and_cannot_be_told_keeps_it(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    line, to = shelf.ask(ONE, "--source-brings-cover")
    assert line["reason"] == "source_has_cover" and not to.exists()


def test_two_covers_under_one_name_are_no_answer(shelf):
    chosen_for(shelf)
    record_as_if_changed(shelf, Path(ONE).with_suffix(".azw3").name, sha(picture(5)))

    line, to = shelf.ask(ONE, source=SOURCE)

    assert line == {"event": "cover_chosen", "use": False, "reason": "ambiguous", "exit_code": 0}
    assert not to.exists() and shelf.seen() == []


def test_one_cover_in_two_records_under_one_name_is_one_answer(shelf):
    digest = chosen_for(shelf)
    other = Path(ONE).with_suffix(".azw3").name
    record_as_if_changed(shelf, other, digest)
    line, to = shelf.ask(other, source=SOURCE)
    assert line["use"] and sha(to.read_bytes()) == digest
    assert shelf.seen() == [(other, SOURCE)]            # noted with the record of the name that was asked


def test_one_source_with_two_covers_goes_by_the_name_and_by_the_one_chosen_last_under_a_third(shelf, tmp_path):
    database = database_naming(tmp_path, shelf, ONE, TWO)       # one source was converted under two names
    first = chosen_for(shelf, "c001", 2, "--pattern-db", database)
    second = chosen_for(shelf, "c002", 3, "--pattern-db", database)

    for name, digest in ((ONE, first), (TWO, second)):          # each file keeps the cover that stands under its name
        line, to = shelf.ask(name, source=SOURCE)
        assert (line["use"], line["by"]) == (True, "source") and sha(to.read_bytes()) == digest
    line, to = shelf.ask(OTHER_NAME, source=SOURCE)
    assert line["use"] and sha(to.read_bytes()) == second != first      # under a new title: the one chosen last

    third = chosen_for(shelf, "c001", 4, "--pattern-db", database)      # the first name gets another cover

    line, to = shelf.ask(OTHER_NAME, source=SOURCE)
    assert (line["by"], line["source"]) == ("source", "known") and sha(to.read_bytes()) == third


# ---------------------------------------------------------------------------------------------------------------
# The source a book was seen to come from
# ---------------------------------------------------------------------------------------------------------------

def test_the_source_stays_known_when_the_book_gets_another_cover(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    second = chosen_for(shelf, "c001", 3)

    assert shelf.ask(ONE, source=OTHER)[0]["reason"] == "other_source"
    line, to = shelf.ask(ONE, source=SOURCE)
    assert (line["by"], line["source"]) == ("source", "known") and sha(to.read_bytes()) == second


def test_the_source_stays_known_over_an_undo(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    shelf.undo("--row", "c001")
    chosen_for(shelf, "c001", 3)                        # the same first file gets a cover again
    assert shelf.ask(ONE, source=OTHER)[0]["reason"] == "other_source"


def test_a_book_converted_again_is_a_new_file_whose_source_is_asked_anew(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    digest = second_cover(shelf, ONE, text="Converted again, from a better scan.")     # a new file, on a new sheet

    line, to = shelf.ask(ONE, source=OTHER)

    assert (line["use"], line["source"]) == (True, "noted") and sha(to.read_bytes()) == digest


def test_a_second_cover_for_a_book_converted_again_keeps_the_sources_that_were_seen(shelf, tmp_path):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    second = second_cover(shelf, ONE, 3, "--pattern-db", database_naming(tmp_path, shelf, ONE))

    assert shelf.ask(ONE, source=OTHER)[0]["reason"] == "other_source"  # the database names a source seen before
    line, to = shelf.ask(OTHER_NAME, source=SOURCE)
    assert (line["by"], line["source"]) == ("source", "known") and sha(to.read_bytes()) == second


def test_a_second_cover_for_a_file_from_another_source_starts_without_them(shelf, tmp_path):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    second_cover(shelf, ONE, 3, "--pattern-db", database_naming(tmp_path, shelf, ONE, source=OTHER))

    assert shelf.ask(ONE, source=THIRD)[0]["use"]               # nothing was seen for this file yet


def test_the_cover_of_a_book_converted_again_can_still_be_taken_back(shelf):
    chosen_for(shelf)
    shelf.ask(ONE, source=SOURCE)
    shelf.book(ONE, text="Converted again, with the chosen cover.")
    assert shelf.ask(ONE, source=SOURCE)[0]["use"]              # every later conversion gets the cover too

    line = shelf.undo("--row", "c001", expect=1)                # the file is not the one that was changed ...

    assert line["rows"] == {"changed:file": ["c001"]}
    assert shelf.ask(ONE, source=SOURCE)[0] == NONE             # ... and the next conversion keeps page 1


# ---------------------------------------------------------------------------------------------------------------
# What goes wrong
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("damage", ["changed", "gone"])
def test_a_picture_that_is_not_the_one_chosen_is_not_handed_out(shelf, damage):
    digest = chosen_for(shelf)
    stored = shelf.work / "pictures" / (digest + ".jpg")
    if damage == "changed":
        stored.write_bytes(picture(9))
    else:
        stored.unlink()

    line, to = shelf.ask(ONE, source=SOURCE, expect=1)

    assert line == {"event": "cover_chosen", "use": False, "reason": "picture_changed", "exit_code": 1}
    assert not to.exists() and shelf.seen() == []


def test_a_journal_that_cannot_be_read_gives_no_cover(shelf):
    chosen_for(shelf)
    with open(shelf.work / "journal.jsonl", "ab") as handle:
        handle.write(b"no line of a journal\n{\"kind\": \"closed\", \"seq\": 99}\n")

    line, to = shelf.ask(ONE, source=SOURCE, expect=3)

    assert (line["reason"], line.get("use")) == ("journal_unreadable", None) and not to.exists()


def test_a_line_cut_off_by_a_crash_does_not_swallow_the_source(shelf):
    digest = chosen_for(shelf)
    with open(shelf.work / "journal.jsonl", "ab") as handle:
        handle.write(b'{"kind": "inte')

    line, to = shelf.ask(ONE, source=SOURCE)

    assert (line["use"], line["source"]) == (True, "noted") and sha(to.read_bytes()) == digest
    assert shelf.seen() == [(ONE, SOURCE)]              # every line of the journal is whole again


def test_a_picture_is_never_written_over_a_file(shelf, tmp_path):
    chosen_for(shelf)
    there = tmp_path / "there.jpg"
    there.write_bytes(b"another conversion's cover")

    line, _ = shelf.ask(ONE, source=SOURCE, to=there, expect=3)

    assert line["reason"] == "usage" and there.read_bytes() == b"another conversion's cover"
    assert shelf.seen() == []


def test_a_conversion_gets_its_cover_while_another_command_holds_the_work_folder(shelf, monkeypatch):
    digest = chosen_for(shelf)
    monkeypatch.setattr(cover_change, "NOTE_TRIES", 2)
    monkeypatch.setattr(cover_change, "NOTE_WAIT_S", 0.01)

    with cover_file.locked(shelf.store):
        line, to = shelf.ask(ONE, source=SOURCE)

    assert (line["use"], line["source"], line["exit_code"]) == (True, "not_noted", 0)
    assert sha(to.read_bytes()) == digest and shelf.seen() == []
    assert shelf.ask(ONE, source=SOURCE)[0]["source"] == "noted"        # the next conversion notes it


def test_a_source_is_noted_as_soon_as_the_other_command_lets_go(shelf, monkeypatch):
    chosen_for(shelf)
    monkeypatch.setattr(cover_change, "NOTE_WAIT_S", 0.0)
    real, tries = cover_file.locked, []

    def held_twice(store):
        tries.append(store)
        if len(tries) <= 2:
            raise cover_file.Refused(cover_file.BUSY)
        return real(store)

    monkeypatch.setattr(cover_file, "locked", held_twice)

    line, _ = shelf.ask(ONE, source=SOURCE)

    assert (line["source"], len(tries)) == ("noted", 3) and shelf.seen() == [(ONE, SOURCE)]


def test_a_refusal_that_waiting_does_not_mend_is_not_tried_again(shelf, monkeypatch):
    digest = chosen_for(shelf)
    monkeypatch.setattr(cover_change, "NOTE_WAIT_S", 0.0)
    tries = []

    def refuse(*args, **kwargs):
        tries.append(args)
        raise cover_file.Refused("journal_unreadable")

    monkeypatch.setattr(cover_file, "note_seen", refuse)

    line, to = shelf.ask(ONE, source=SOURCE)

    assert (line["use"], line["source"], len(tries)) == (True, "not_noted", 1)
    assert sha(to.read_bytes()) == digest               # the cover is handed out all the same


def test_a_picture_that_cannot_be_written_whole_leaves_no_file(shelf, monkeypatch):
    chosen_for(shelf)

    def disk_full(_handle):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cover_change.os, "fsync", disk_full)

    line, to = shelf.ask(ONE, source=SOURCE, expect=3)

    assert line["reason"] == "error" and not to.exists()
    assert shelf.seen() == []                           # no cover went out, so no source was shown for it


def test_the_question_closes_nothing_that_a_broken_run_left_open(shelf, monkeypatch):
    first = chosen_for(shelf)
    shelf.offered("c001", picture(3))
    with monkeypatch.context() as patch:
        killed_at(patch, "intent_written")
        with pytest.raises(Crash):
            shelf.apply("--row", "c001")
    before = (shelf.lies(), shelf.journal())

    line, to = shelf.ask(ONE)                           # no source: nothing to note

    assert line["use"] and sha(to.read_bytes()) == first        # the last cover that was committed
    assert (shelf.lies(), shelf.journal()) == before


@pytest.mark.parametrize("wrong", [
    ["--source-sha256=abc"], ["--source-sha256=" + "g" * 64], [f"--name=sub\\{ONE}"], ["--name="], ["--name=.."],
    ["--sheet", SHEET], ["--row", "c001"]])
def test_a_question_that_is_not_one_is_refused(shelf, tmp_path, wrong):
    chosen_for(shelf)
    to = tmp_path / "to.jpg"
    code = cover_change.main(["chosen", f"--kindle-dir={shelf.kindle}", f"--name={ONE}", f"--to={to}", *wrong,
                              "--work-dir", str(shelf.work)])
    line = json.loads(shelf.capsys.readouterr().out)
    assert (code, line["reason"], line["exit_code"]) == (3, "usage", 3) and not to.exists()


@pytest.mark.parametrize("left_out", ["--kindle-dir", "--name", "--to"])
def test_a_question_needs_its_folder_its_name_and_a_place_for_the_picture(shelf, tmp_path, left_out):
    given = {"--kindle-dir": str(shelf.kindle), "--name": ONE, "--to": str(tmp_path / "to.jpg")}
    argv = [f"{key}={value}" for key, value in given.items() if key != left_out]
    code = cover_change.main(["chosen", *argv, "--work-dir", str(shelf.work)])
    assert (code, json.loads(shelf.capsys.readouterr().out)["reason"]) == (3, "usage")


def test_a_name_that_starts_with_a_dash_is_a_name(shelf):
    chosen_for(shelf)
    line, _ = shelf.ask("-o.kfx", source=SOURCE)
    assert line == NONE


def test_the_work_folder_is_never_the_kindle_folder(shelf, tmp_path):
    to = tmp_path / "to.jpg"
    code = cover_change.main(["chosen", f"--kindle-dir={shelf.kindle}", f"--name={ONE}", f"--to={to}",
                              "--work-dir", str(shelf.kindle / "work")])
    line = json.loads(shelf.capsys.readouterr().out)
    assert (code, line["reason"]) == (3, "work_dir_refused") and not (shelf.kindle / "work").exists()


def test_no_line_holds_a_name_or_a_place(shelf, caplog, tmp_path):
    chosen_for(shelf, "c001", 2, "--pattern-db", database_naming(tmp_path, shelf, ONE))
    said = []
    with caplog.at_level(logging.DEBUG):
        for name, more, source, expect in ((ONE, (), SOURCE, 0), (OTHER_NAME, (), SOURCE, 0), (ONE, (), THIRD, 0),
                                           (TWO, (), OTHER, 0), (ONE, ("--source-brings-cover",), None, 0),
                                           (f"sub\\{ONE}", (), None, 3)):
            shelf.ask(name, *more, source=source, expect=expect)
            said.append(shelf.said)
    text = "\n".join(said) + caplog.text
    assert CANARY not in text and str(tmp_path) not in text and "temp" not in text
    assert SOURCE not in text and THIRD not in text     # a source's digest names a file of Joe's
