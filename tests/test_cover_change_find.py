"""``cover_change.py find`` (EB-496 stage 2, Unit 10): the published cover is looked up for the ticked books.

Every book, sheet, title, picture and answer of a book site here is invented. The lookup is a stand-in, but
for the last tests, where the real one asks a stand-in for the sites. No test opens a connection, and a
socket that tried to connect would fail the test.
"""
from __future__ import annotations

import functools
import html
import json
import logging
import re
import socket
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_change  # noqa: E402
from book_own_cover import OwnDetails  # noqa: E402
import cover_file  # noqa: E402
import cover_lookup  # noqa: E402
import cover_picture  # noqa: E402
import cover_result_page  # noqa: E402
from cover_change_fakes import CANARY, Shelf, sha  # noqa: E402
from cover_file_fakes import picture  # noqa: E402
from cover_lookup import Outcome  # noqa: E402
from cover_lookup_ask import AskFailed, Asker, Edition, Reply  # noqa: E402

SHEET, LATER = "20261223-1", "20261224-1"
IDS = tuple(f"c00{n}" for n in range(1, 7))
ISBN = "9780000000019"


def name(n: int) -> str:
    return f"{CANARY} Book {n} - Writer {n}.kfx"


ROWS = [(row, name(n)) for n, row in enumerate(IDS, 1)]


@pytest.fixture(autouse=True)
def no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


@pytest.fixture
def shelf(tmp_path, capsys) -> Shelf:
    made = Shelf(tmp_path, capsys)
    for n in range(1, 7):
        made.book(name(n), text=f"Book number {n}.")
    made.sheet(SHEET, ROWS, ticked=IDS)
    return made


def title(row: str) -> str:
    return f"{CANARY} title of {row}"


def found(seed: int = 2, **edition: object) -> Outcome:
    checked = cover_picture.check(picture(seed))
    assert checked.ok
    given = {"id": "OL1M", "title": f"{CANARY} Site Title", "subtitle": "A Long Subtitle", "authors": (f"{CANARY} Site Author",),
             "year": 1990, "languages": ("eng",), "isbns": (ISBN,), **edition}
    return Outcome("found", kind="title_author_year", edition=Edition(**given), route="google", cover=checked, tried=1)


def none_found() -> Outcome:
    return Outcome("none_found")


def differs(distance: int | None) -> Outcome:
    return Outcome("year_differs", year_distance=distance, year_band=cover_lookup.year_band(distance))


def small(width: int, height: int) -> Outcome:
    return Outcome("too_small", small=(width, height))


def busy(code: str = "throttled") -> Outcome:
    return Outcome(f"could_not_ask:{code}")


def answers(shelf: Shelf, **by_row: object) -> None:
    for row, answer in by_row.items():
        shelf.lookup.answers[title(row)] = answer


def card(shelf: Shelf, row: str, sheet: str = SHEET) -> str:
    body = re.search(rf'<article class="card[^"]*" id="card-{row}">(.*?)</article>', shelf.page(sheet), re.DOTALL).group(1)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


# ---------------------------------------------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------------------------------------------

def test_every_ticked_row_ends_in_one_code_and_a_found_cover_becomes_its_candidate(shelf):
    answers(shelf, c001=found(), c002=small(300, 450), c003=Outcome("no_cover"), c004=differs(1), c005=none_found(), c006=busy())
    before = shelf.lies()

    line = shelf.find(expect=1)
    assert line["event"] == "cover_change_looked_up" and line["sheet"] == SHEET
    assert (line["books"], line["asked"], line["blocked"]) == (6, 6, False)
    assert line["by_code"] == {"could_not_ask:throttled": 1, "found": 1, "no_cover": 1, "none_found": 1, "too_small": 1,
                               "year_differs": 1}
    assert line["rows"]["found"] == ["c001"] and sum(line["by_code"].values()) == line["books"]
    assert shelf.lies() == before and shelf.journal() == [], "no book is changed by it"

    (candidate,) = shelf.candidates()
    digest = cover_picture.check(picture(2)).sha256
    assert (candidate["row"], candidate["kind"], candidate["found_by"], candidate["picture"]) == ("c001", "published", "sheet",
                                                                                                digest)
    assert candidate["file_sha256"] == sha((shelf.kindle / name(1)).read_bytes())
    assert candidate["details"] == cover_change.details_digest(title("c001"), f"{CANARY} author", 1990)
    assert candidate["edition"] == {"title": f"{CANARY} Site Title: A Long Subtitle", "author": f"{CANARY} Site Author",
                                    "year": 1990, "isbn": ISBN, "match": "title_author_year"}
    assert shelf.pictures() == [digest + ".jpg"]


def test_a_book_is_asked_about_by_the_sheets_answers_its_files_year_and_its_own_language(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"), titles={"c001": f"  {CANARY} corrected "},
                authors={"c001": f"{CANARY} Someone Else"}, years={"c001": 1987})
    shelf.languages[name(1)] = "de"
    shelf.find(expect=1)
    assert shelf.lookup.asked == [
        cover_lookup.Book(f"{CANARY} corrected", f"{CANARY} Someone Else", 1987, "de"),
        cover_lookup.Book(title("c002"), f"{CANARY} author", 1990, None)], "ticked rows alone, in the sheet's order"


def test_every_ticked_book_with_a_cover_is_exit_0(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    answers(shelf, c001=found(2), c002=found(3))
    line = shelf.find()
    assert line["by_code"] == {"found": 2} and line["exit_code"] == 0


def test_a_book_of_joes_own_or_without_usable_details_or_a_year_is_never_asked_about(shelf):
    shelf.sheet(SHEET, ROWS, ticked=IDS, marked_own=("c001",), titles={"c002": "someTitle", "c003": "  "},
                authors={"c004": "Unknown"}, years={"c005": None})
    line = shelf.find(expect=1)
    assert line["rows"] == {"details_missing": ["c002", "c003", "c004"], "no_year": ["c005"], "none_found": ["c006"],
                            "own": ["c001"]}
    assert shelf.lookup.titles == [title("c006")] and line["asked"] == 1
    assert shelf.asked == [name(6)], "and its file is not read either"
    # Naming the rows changes none of it.
    line = shelf.find("--row", "c001", "c002", "c005", expect=1)
    assert line["rows"] == {"details_missing": ["c002"], "no_year": ["c005"], "own": ["c001"]} and line["asked"] == 0


def test_a_row_that_only_an_older_sheet_marks_as_own_is_own(shelf):
    shelf.sheet(SHEET, ROWS, ticked=IDS, marked_own=("c002",))
    shelf.sheet(LATER, [("c001", name(2)), ("c002", name(3))], ticked=("c001", "c002"))
    line = shelf.find(expect=1)
    assert line["sheet"] == LATER and line["rows"] == {"none_found": ["c002"], "own": ["c001"]}
    assert len(shelf.lookup.asked) == 1


def test_a_file_that_is_not_the_one_the_sheet_judged_is_not_asked_about(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003"))
    shelf.book(name(1), text="Converted again.")
    (shelf.kindle / name(2)).unlink()
    line = shelf.find(expect=1)
    assert line["rows"] == {"changed:file": ["c001", "c002"], "none_found": ["c003"]} and line["asked"] == 1


def test_a_file_that_calibre_cannot_read_is_not_asked_about_and_one_whose_cover_alone_it_cannot_is(shelf, monkeypatch):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003"))
    reads = {name(1): OwnDetails(state="unreadable:timeout"),
             name(2): OwnDetails(state="unreadable:cover_not_image", title="T"),
             name(3): OwnDetails(state="unreadable:cover_too_large", author="A")}
    monkeypatch.setattr(shelf, "reader", lambda path, **_: reads[Path(path).name])
    line = shelf.find(expect=1)
    assert line["rows"] == {"none_found": ["c002", "c003"], "not_opened": ["c001"]}


def test_between_two_books_there_is_a_pause_and_none_before_the_first(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003", "c004"), years={"c002": None})
    shelf.find(expect=1)
    assert shelf.slept == [cover_change.BOOK_PAUSE_S] * 2 and len(shelf.lookup.asked) == 3


# ---------------------------------------------------------------------------------------------------------------
# The counts
# ---------------------------------------------------------------------------------------------------------------

def test_the_line_gives_the_years_the_sizes_the_full_lists_and_what_is_left_for_stage_3(tmp_path, capsys):
    shelf = Shelf(tmp_path, capsys)
    ends = ([differs(1)] * 1 + [differs(2), differs(5)] + [differs(6)] * 3 + [differs(None)] * 4            # 10
            + [small(200, 299)] * 1 + [small(210, 300), small(260, 399)] + [small(300, 499)] * 3            # 6
            + [none_found()] * 2 + [Outcome("no_cover", list_full=True)] * 3 + [found(2, id="OL2M")]
            + [Outcome("found", kind="title_author_year", edition=Edition("OL3M", "T"), route="google", list_full=True,
                       cover=cover_picture.check(picture(3)), tried=1)])
    rows = [(f"c{n:03d}", name(n)) for n in range(1, len(ends) + 3)]
    for n in range(1, len(rows) + 1):
        shelf.book(name(n), text=f"Book number {n}.")
    last, before_it = rows[-1][0], rows[-2][0]
    shelf.sheet(SHEET, rows, ticked=tuple(row for row, _ in rows), years={before_it: None}, titles={last: "Untitled"})
    for (row, _), end in zip(rows, ends):
        shelf.lookup.answers[title(row)] = end

    line = shelf.find(expect=1)
    assert line["books"] == 25 and line["asked"] == 23
    assert line["year_differs"] == {"1": 1, "2_to_5": 2, "more": 3, "no_date": 4}
    assert line["too_small"] == {"300_to_399": 2, "400_to_499": 3, "under_300": 1}
    assert line["lists_full"] == 4
    assert line["left_for_stage_3"] == {"without_too_small": 16, "with_too_small": 22}
    assert line["by_code"] == {"details_missing": 1, "found": 2, "no_cover": 3, "no_year": 1, "none_found": 2, "too_small": 6,
                               "year_differs": 10}
    # The same numbers come from what was written down: nothing is asked again.
    again = shelf.find(expect=1)
    assert again["asked"] == 0 and {**again, "asked": 23} == line


# ---------------------------------------------------------------------------------------------------------------
# A second run
# ---------------------------------------------------------------------------------------------------------------

def test_a_second_run_asks_only_what_could_not_be_asked_before(shelf):
    answers(shelf, c001=found(), c002=small(300, 450), c003=Outcome("no_cover"), c004=differs(1),
            c006=[busy(), busy("partial"), none_found()])
    first = shelf.find(expect=1)
    assert first["rows"]["could_not_ask:throttled"] == ["c006"]
    del shelf.lookup.asked[:]

    second = shelf.find(expect=1)
    assert shelf.lookup.titles == [title("c006")] and second["asked"] == 1
    assert second["rows"] == {**{code: rows for code, rows in first["rows"].items() if code != "could_not_ask:throttled"},
                              "could_not_ask:partial": ["c006"]}, "each book's last answer still counts"
    third = shelf.find(expect=1)
    assert third["rows"]["none_found"] == ["c005", "c006"] and len(shelf.lookup.asked) == 2
    assert shelf.find(expect=1)["asked"] == 0


def test_a_row_that_is_named_is_asked_again_whatever_its_last_answer(shelf):
    answers(shelf, c001=[found(2), found(3)], c005=[none_found(), small(300, 450), none_found()])
    shelf.find(expect=1)
    line = shelf.find("--row", "c001", "c005", expect=1)
    assert line["books"] == line["asked"] == 2 and line["rows"] == {"found": ["c001"], "too_small": ["c005"]}
    (candidate,) = shelf.candidates()
    assert candidate["picture"] == cover_picture.check(picture(3)).sha256
    line = shelf.find("--file", name(5), expect=1)
    assert line["asked"] == 1 and line["rows"] == {"none_found": ["c005"]}


def test_a_title_corrected_since_is_asked_about_anew(shelf):
    answers(shelf, c001=found())
    shelf.lookup.answers[f"{CANARY} corrected"] = found(3)
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003"))
    shelf.find(expect=1)
    del shelf.lookup.asked[:]
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003"), titles={"c001": f"{CANARY} corrected", "c002": f"{CANARY} other"})
    line = shelf.find(expect=1)
    assert shelf.lookup.titles == [f"{CANARY} corrected", f"{CANARY} other"], "the third row's details are as they were"
    assert line["rows"] == {"found": ["c001"], "none_found": ["c002", "c003"]}
    assert shelf.apply()["rows"] == {"changed": ["c001"]}, "the new candidate goes by the corrected details"


def test_a_cover_found_for_an_earlier_file_is_looked_up_for_the_file_a_new_sheet_was_built_from(shelf):
    answers(shelf, c001=found())
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.find()
    shelf.book(name(1), text="Converted again.")
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    line = shelf.find()
    assert line["asked"] == 1 and line["rows"] == {"found": ["c001"]}
    assert shelf.apply()["rows"] == {"changed": ["c001"]}
    # The cover is in the book now: a sheet built from the changed file asks nothing more.
    shelf.sheet("20261225-1", ROWS, ticked=("c001",))
    assert shelf.find()["asked"] == 0


def test_a_book_with_a_picture_of_joes_own_or_a_cut_is_left_alone_and_one_taken_back_says_so(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002", "c003"))
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply("--row", "c002")
    shelf.undo("--row", "c002")
    line = shelf.find(expect=1)
    assert line["rows"] == {"has_candidate": ["c001"], "none_found": ["c003"], "withdrawn": ["c002"]} and line["asked"] == 1
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    assert shelf.find()["exit_code"] == 0
    # Named, it is asked: a cover that is found takes the place of the one offered, and "none" leaves it.
    assert shelf.find("--row", "c001", expect=1)["rows"] == {"none_found": ["c001"]}
    assert [entry["kind"] for entry in shelf.candidates()] == ["own_choice", "own_choice"]
    answers(shelf, c001=found(4))
    assert shelf.find("--row", "c001")["rows"] == {"found": ["c001"]}
    assert sorted(entry["kind"] for entry in shelf.candidates()) == ["own_choice", "published"]


def test_a_book_that_was_changed_is_looked_up_by_the_file_the_sheet_was_built_from(shelf):
    """Its own file holds another cover by now; the first one is kept, and says which language it is in."""
    first = sha((shelf.kindle / name(1)).read_bytes())
    shelf.offered("c001", picture(5))
    shelf.apply()
    shelf.languages[f"{first}.kfx"] = "de"
    del shelf.asked[:]
    shelf.find("--row", "c001", expect=1)
    assert shelf.asked == [f"{first}.kfx"] and shelf.lookup.asked[-1].language == "de"


def test_a_cover_found_for_old_details_is_looked_up_anew_whatever_other_cover_the_book_carries(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(5))
    shelf.apply()
    answers(shelf, c001=found(2))
    shelf.find("--row", "c001")
    path = shelf.sheets / SHEET / "answers.json"
    path.write_text(path.read_text(encoding="utf-8").replace(title("c001"), f"{CANARY} corrected"), encoding="utf-8")
    line = shelf.find(expect=1)
    assert line["rows"] == {"none_found": ["c001"]} and shelf.lookup.titles == [title("c001"), f"{CANARY} corrected"]


def test_an_earlier_answer_counts_no_more_once_a_picture_of_joes_own_is_offered(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=Outcome("year_differs", year_distance=3, list_full=True))
    assert shelf.find(expect=1)["lists_full"] == 1
    shelf.offered("c001", picture(5))
    line = shelf.find()
    assert line["rows"] == {"has_candidate": ["c001"]} and line["lists_full"] == 0 and line["year_differs"] == {}


def test_a_published_cover_undone_as_no_cover_is_not_looked_up_again_unless_named(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    answers(shelf, c001=[found(2), found(2)], c002=found(3))
    shelf.find()
    shelf.apply()
    shelf.undo("--row", "c001", "--not-a-cover")
    shelf.undo("--row", "c002")
    line = shelf.find(expect=1)
    assert line["asked"] == 0 and line["rows"] == {"published_not_a_cover": ["c001"], "withdrawn": ["c002"]}
    assert line["left_for_stage_3"] == {"without_too_small": 1, "with_too_small": 1}

    line = shelf.find("--row", "c001")
    assert line["asked"] == 1 and line["rows"] == {"found": ["c001"]}
    assert shelf.find(expect=0)["rows"] == {"found": ["c001"], "withdrawn": ["c002"]}, "a new candidate waits"
    assert shelf.apply()["rows"] == {"changed": ["c001"], "withdrawn": ["c002"]}


def test_not_a_cover_is_read_from_the_journal_without_a_candidate(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    shelf.find()
    shelf.apply()
    shelf.undo("--row", "c001", "--not-a-cover")
    (shelf.work / "candidates.json").unlink()
    (shelf.work / "lookups.json").unlink()
    line = shelf.find(expect=1)
    assert line["asked"] == 0 and line["rows"] == {"published_not_a_cover": ["c001"]}
    # A picture offered since is what the book has now.
    shelf.offered("c001", picture(5))
    assert shelf.find()["rows"] == {"has_candidate": ["c001"]}


# ---------------------------------------------------------------------------------------------------------------
# The sites do not answer
# ---------------------------------------------------------------------------------------------------------------

def test_three_failures_in_a_row_end_the_asking_and_the_next_run_asks_the_rest(shelf):
    shelf.sheet(SHEET, ROWS, ticked=IDS, years={"c005": None})
    answers(shelf, c001=none_found(), **{row: [busy(), none_found()] for row in ("c002", "c003", "c004")})
    line = shelf.find(expect=1)
    assert line["blocked"] is True and line["asked"] == 4
    assert line["rows"] == {"could_not_ask:throttled": ["c002", "c003", "c004"], "no_year": ["c005"], "none_found": ["c001"],
                            "not_asked": ["c006"]}
    line = shelf.find(expect=1)
    assert line["blocked"] is False and line["asked"] == 4 and line["by_code"] == {"no_year": 1, "none_found": 5}


def test_an_answer_between_two_failures_starts_the_count_anew(shelf):
    answers(shelf, c001=busy(), c002=busy("partial"), c003=none_found(), c004=busy(), c005=busy("picture"))
    line = shelf.find(expect=1)
    assert line["asked"] == 6 and line["blocked"] is False


def test_what_was_answered_before_a_run_was_stopped_is_kept(shelf):
    answers(shelf, c001=found(), c002=none_found(), c003=KeyboardInterrupt())
    assert shelf.find(expect=3)["reason"] == "interrupted"
    del shelf.lookup.asked[:]
    shelf.lookup.answers.pop(title("c003"))
    line = shelf.find(expect=1)
    assert shelf.lookup.titles == [title(row) for row in ("c003", "c004", "c005", "c006")]
    assert line["rows"] == {"found": ["c001"], "none_found": ["c002", "c003", "c004", "c005", "c006"]}


def test_an_error_nobody_foresaw_ends_its_book_and_not_the_run(shelf):
    answers(shelf, c001=RuntimeError(f"{CANARY} in a message"), c002=found())
    line = shelf.find(expect=3)
    assert line["rows"]["error"] == ["c001"] and line["rows"]["found"] == ["c002"] and line["error_types"] == ["RuntimeError"]
    assert CANARY not in shelf.said
    del shelf.lookup.asked[:]
    shelf.lookup.answers.pop(title("c001"))
    shelf.find(expect=1)
    assert shelf.lookup.titles == [title("c001")], "it is asked again"


# ---------------------------------------------------------------------------------------------------------------
# Details given on the command, and which sheet counts
# ---------------------------------------------------------------------------------------------------------------

def test_details_given_for_one_named_book_take_the_place_of_the_sheets(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"), titles={"c001": "Unknown"}, years={"c001": None, "c002": None})
    shelf.lookup.answers[f"{CANARY} Given"] = found()
    line = shelf.find("--row", "c001", f"--title={CANARY} Given", f"--author={CANARY} Giver", "--year", "1987")
    assert line["rows"] == {"found": ["c001"]} and CANARY not in shelf.said
    assert shelf.lookup.asked == [cover_lookup.Book(f"{CANARY} Given", f"{CANARY} Giver", 1987, None)]
    (candidate,) = shelf.candidates()
    assert candidate["found_by"] == "given"
    assert shelf.apply()["rows"] == {"changed": ["c001"]}, "although the sheet's title is another"
    # Only the year: the rest comes from the sheet.
    shelf.find("--file", name(2), "--year", "1988", expect=1)
    assert shelf.lookup.asked[-1] == cover_lookup.Book(title("c002"), f"{CANARY} author", 1988, None)


def test_the_answer_to_given_details_stands_for_a_run_that_names_nothing(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    shelf.find("--row", "c001", "--year", "1950", expect=1)
    answers(shelf, c002=[found()])
    shelf.find("--row", "c002", "--year", "1950")
    line = shelf.find(expect=1)
    assert line["asked"] == 0 and line["rows"] == {"found": ["c002"], "none_found": ["c001"]}


@pytest.mark.parametrize("argv", [
    ("--title", "T"), ("--author", "A"), ("--year", "1987"), ("--title", "T", "--row", "c001", "c002"),
    ("--year", "1987", "--file", name(1), name(2)), ("--year", "1987", "--row", "c001", "--file", name(2)),
    ("--row", "c001", "--year", "nineteen"), ("--row", "c001", "--year", "87"), ("--row", "c001", "--year", "19870"),
    ("--rehearse",), ("--all",), ("c001",),
])
def test_details_are_for_exactly_one_named_book_and_a_wrong_command_is_usage(shelf, argv):
    line = shelf.find(*argv, expect=3)
    assert line["reason"] == "usage" and shelf.lookup.asked == [] and not shelf.work.exists()


def test_a_row_that_is_not_ticked_is_not_asked_about_also_when_named(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c002",))
    assert shelf.find("--row", "c001", expect=1)["rows"] == {"not_ticked": ["c001"]}
    path = shelf.sheets / SHEET / "answers.json"        # only a plain yes is a tick
    path.write_text(path.read_text(encoding="utf-8").replace('"replace": false', '"replace": "false"'), encoding="utf-8")
    assert shelf.find("--row", "c001", expect=1)["rows"] == {"not_ticked": ["c001"]}
    assert shelf.lookup.asked == []


def test_the_newest_answer_for_a_book_says_whether_it_is_ticked(shelf):
    """Joe unticked the first book on a later sheet, and that sheet does not have the second."""
    answers(shelf, c001=found(2), c002=found(3))
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    shelf.find()
    shelf.sheet(LATER, [("c009", name(1))], ticked=())
    assert shelf.apply(expect=1)["rows"] == {"changed": ["c002"], "not_ticked": ["c001"]}
    assert shelf.find("--sheet", SHEET, expect=1)["rows"] == {"found": ["c002"], "not_ticked": ["c001"]}
    assert shelf.find("--sheet", SHEET, "--row", "c001", expect=1)["rows"] == {"not_ticked": ["c001"]}
    assert len(shelf.lookup.asked) == 2
    # A sheet without answers says nothing of a book.
    shelf.sheet(LATER, [("c009", name(1))])
    (shelf.sheets / LATER / "answers.json").unlink()
    assert shelf.apply()["rows"] == {"already_applied": ["c002"], "changed": ["c001"]}


def test_a_title_corrected_on_the_sheet_of_the_lookup_counts_also_with_a_later_sheet(shelf):
    """A later sheet starts from the file's own details: that corrects nothing."""
    shelf.sheet(SHEET, ROWS, ticked=("c001",), titles={"c001": f"{CANARY} corrected"})
    shelf.lookup.answers[f"{CANARY} corrected"] = found()
    shelf.find()
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    assert shelf.apply()["rows"] == {"changed": ["c001"]}


def test_the_newest_sheet_is_asked_about_and_one_without_answers_or_ticks_is_refused(shelf):
    shelf.sheet(LATER, ROWS[:2])
    assert shelf.find(expect=2)["reason"] == "no_answers"
    assert shelf.find("--sheet", SHEET, expect=1)["books"] == 6
    shelf.sheet(LATER, ROWS[:2], ticked=())
    assert shelf.find(expect=2)["reason"] == "nothing_ticked"
    assert shelf.find("--sheet", "20200101-1", expect=2)["reason"] == "unknown_sheet"
    assert shelf.find("--row", "c077", expect=2)["reason"] == "unknown_id"


def test_a_named_book_whose_newest_sheet_has_no_answers_is_refused_and_not_called_one_without_a_title(shelf):
    shelf.sheet(LATER, ROWS[:2])
    assert shelf.find("--row", "c001", expect=2)["reason"] == "no_answers"
    assert shelf.find("--row", "c001", "--title", "T", expect=2)["reason"] == "no_answers", "the author is still missing"
    assert shelf.lookup.asked == [] and not (shelf.work / "lookups.json").exists()
    assert shelf.find("--row", "c001", "--sheet", SHEET, expect=1)["rows"] == {"none_found": ["c001"]}
    shelf.find("--row", "c001", "--title", "T", "--author", "A", expect=1)
    assert shelf.lookup.asked[-1] == cover_lookup.Book("T", "A", 1990, None), "nothing of the answers is needed"


# ---------------------------------------------------------------------------------------------------------------
# What a run must not lose: a mark, a tick, a correction, a word taken back (found in review)
# ---------------------------------------------------------------------------------------------------------------

def damaged(path: Path, how: str, patch: pytest.MonkeyPatch) -> None:
    """A file of a sheet that is there and cannot be gone by."""
    held = path.read_bytes()
    if how == "a_mark_before_it":
        path.write_bytes(b"\xef\xbb\xbf" + held)
    elif how == "cut_off":
        path.write_bytes(held[:-5])
    elif how == "too_deep":
        path.write_text("[" * 100_000, encoding="utf-8")
    elif how == "another_file":
        path.write_text('{"rows": {}}', encoding="utf-8")
    elif how == "a_row_that_is_none":
        path.write_text(json.dumps({**json.loads(held), "rows": [*json.loads(held)["rows"], 7]}), encoding="utf-8")
    elif how == "an_id_that_is_a_number":
        rows = json.loads(held)["rows"]
        path.write_text(json.dumps({**json.loads(held), "rows": [*rows[:-1], {**rows[-1], "id": 7}]}), encoding="utf-8")
    elif how == "a_mark_that_is_no_yes_or_no":
        path.write_bytes(held.replace(b'"own": true', b'"own": "true"').replace(b'"own": false', b'"own": 0'))
        assert path.read_bytes() != held
    else:
        read = Path.read_text

        def refuse(self: Path, *args: object, **options: object) -> str:
            if self == path:
                raise PermissionError(13, "held")
            return read(self, *args, **options)

        patch.setattr(Path, "read_text", refuse)


HOW = ("a_mark_before_it", "cut_off", "too_deep", "another_file", "a_row_that_is_none", "an_id_that_is_a_number",
       "a_mark_that_is_no_yes_or_no", "held")


@pytest.mark.parametrize("how", HOW)
@pytest.mark.parametrize("file", ["rows.json", "answers.json"])
def test_a_sheet_that_cannot_be_read_stops_the_lookup_before_anything_is_asked(shelf, monkeypatch, file, how):
    """It may be the one that calls a book Joe's own, and marks are not carried over to a later sheet."""
    shelf.sheet(SHEET, ROWS, ticked=("c001",), marked_own=("c002",))
    shelf.sheet(LATER, ROWS, ticked=("c001", "c002"))
    damaged(shelf.sheets / SHEET / file, how, monkeypatch)
    for argv in ((), ("--row", "c002", "--sheet", LATER), ("--file", name(2))):
        line = shelf.find(*argv, expect=3)
        assert line["reason"] == "sheet_unreadable" and shelf.lookup.asked == [], argv
    assert shelf.asked == [] and not (shelf.work / "lookups.json").exists()


def test_a_sheet_without_its_rows_stops_the_lookup_too(shelf):
    shelf.sheet(LATER, ROWS, ticked=IDS)
    (shelf.sheets / SHEET / "rows.json").unlink()
    assert shelf.find(expect=3)["reason"] == "sheet_unreadable" and shelf.lookup.asked == []


@pytest.mark.parametrize("how", HOW)
def test_an_untick_that_cannot_be_read_stops_a_published_cover_and_no_other(shelf, monkeypatch, how):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    answers(shelf, c001=found(2))
    shelf.find(expect=1)
    shelf.offered("c002", picture(5))
    shelf.sheet(LATER, ROWS[:1], ticked=())
    damaged(shelf.sheets / LATER / "answers.json", how, monkeypatch)
    before = shelf.lies()
    for argv in ((), ("--rehearse",), ("--row", "c001", "--sheet", SHEET)):
        assert shelf.apply(*argv, expect=3)["reason"] == "sheet_unreadable", argv
    assert shelf.lies() == before and "change" not in str(shelf.kinds())
    # Joe's own picture does not hang on a tick, and a change can always be taken back.
    assert shelf.apply("--row", "c002")["rows"] == {"changed": ["c002"]}
    assert shelf.undo("--row", "c002")["rows"] == {"put_back": ["c002"]}


def test_a_mark_on_the_azw3_of_a_book_holds_for_its_kfx_and_the_other_way(shelf):
    """An AZW3 fallback and the KFX made later are one book to Joe."""
    others = [("c011", name(1)[:-4] + ".azw3"), ("c012", name(2)[:-4] + ".AZW3")]
    for _, file in others:
        shelf.book(file, text="As AZW3.")
    shelf.sheet(SHEET, [*others, *ROWS[:3]], ticked=("c001", "c002", "c003", "c011", "c012"), marked_own=("c011", "c002"))
    rows = {"none_found": ["c003"], "own": ["c011", "c012", "c001", "c002"]}
    assert shelf.find(expect=1)["rows"] == rows and shelf.lookup.titles == [title("c003")]
    assert shelf.find("--row", "c001", "c012", expect=1)["rows"] == {"own": ["c001", "c012"]}


def test_a_book_marked_as_own_after_its_cover_was_found_gets_no_published_cover(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    shelf.find()
    shelf.sheet(LATER, [("c009", name(1))], ticked=("c009",), marked_own=("c009",))
    for argv in ((), ("--rehearse",), ("--row", "c001", "--sheet", SHEET)):
        assert shelf.apply(*argv, expect=1)["rows"] == {"own": ["c001"]}, argv
    shelf.offered("c001", picture(5), "--sheet", SHEET)
    assert shelf.apply()["rows"] == {"changed": ["c001"]}, "a picture of his own he can always put in"


@pytest.mark.parametrize("given", [("--year", "1988"), ("--author", "A"), ("--year", "1988", "--author", "A")], ids=str)
def test_a_title_corrected_after_other_details_were_given_counts(shelf, given):
    """Only what the command gave stands in place of the sheet's: the title came from the sheet."""
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    answers(shelf, c001=found())
    shelf.find("--row", "c001", *given)
    shelf.find("--row", "c002", *given, expect=1)
    assert shelf.find(expect=1)["asked"] == 0, "nothing was corrected"
    assert shelf.apply("--rehearse")["rows"] == {"changed": ["c001"]}
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"), titles={"c001": f"{CANARY} one", "c002": f"{CANARY} two"})
    assert shelf.apply(expect=1)["rows"] == {"changed:details": ["c001"]}
    del shelf.lookup.asked[:]
    assert shelf.find(expect=1)["asked"] == 2 and shelf.lookup.titles == [f"{CANARY} one", f"{CANARY} two"]


def test_a_title_that_was_given_is_not_compared_with_the_sheets(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.lookup.answers["T"] = found()
    shelf.find("--row", "c001", "--title", "T")
    shelf.sheet(SHEET, ROWS, ticked=("c001",), titles={"c001": f"{CANARY} corrected"})
    assert shelf.find()["asked"] == 0 and shelf.apply("--rehearse")["rows"] == {"changed": ["c001"]}
    shelf.sheet(SHEET, ROWS, ticked=("c001",), authors={"c001": f"{CANARY} corrected"})
    assert shelf.apply("--rehearse", expect=1)["rows"] == {"changed:details": ["c001"]}, "the author came from the sheet"


def test_a_cover_found_by_a_corrected_title_waits_also_on_a_later_sheet_that_corrects_nothing(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",), titles={"c001": f"{CANARY} corrected"})
    shelf.lookup.answers[f"{CANARY} corrected"] = found(2)
    answers(shelf, c001=found(3))
    shelf.find()
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    line = shelf.find()
    assert line["asked"] == 0 and line["rows"] == {"found": ["c001"]}, "the file's own title finds another cover"
    assert shelf.apply()["rows"] == {"changed": ["c001"]}
    assert shelf.cover(name(1)) == cover_picture.check(picture(2)).sha256


def test_a_title_corrected_on_a_later_sheet_counts_for_a_cover_that_waits(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found(2))
    shelf.lookup.answers[f"{CANARY} corrected"] = found(3)
    shelf.find()
    shelf.sheet(LATER, [("c007", name(1))], ticked=("c007",), titles={"c007": f"{CANARY} corrected"})
    assert shelf.apply("--rehearse", expect=1)["rows"] == {"changed:details": ["c001"]}
    line = shelf.find()
    assert line["asked"] == 1 and line["rows"] == {"found": ["c007"]}
    # One more sheet, with nothing corrected: the last correction still holds.
    shelf.sheet("20261225-1", ROWS, ticked=("c001",))
    assert shelf.find()["asked"] == 0 and shelf.apply()["rows"] == {"changed": ["c007"]}
    assert shelf.cover(name(1)) == cover_picture.check(picture(3)).sha256


def test_a_title_corrected_on_an_earlier_sheet_says_nothing_of_a_cover_found_since(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",), titles={"c001": f"{CANARY} earlier"})
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    shelf.find()
    assert shelf.find()["asked"] == 0 and shelf.apply()["rows"] == {"changed": ["c001"]}


def test_a_book_converted_again_after_its_cover_went_in_is_asked_about_on_a_new_sheet(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=[found(2), found(3)])
    shelf.find()
    shelf.apply()
    shelf.book(name(1), text="Converted again.")
    assert shelf.find(expect=1)["rows"] == {"changed:file": ["c001"]}, "the sheet judged another file"
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    line = shelf.find()
    assert line["asked"] == 1 and line["rows"] == {"found": ["c001"]}
    assert shelf.apply()["rows"] == {"changed": ["c001"]}


def test_a_row_for_another_file_is_not_asked_about_once_the_book_carries_a_cover(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.book(name(1), text="Another book under the name.")
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(5), "--sheet", LATER)
    shelf.apply()
    line = shelf.find("--sheet", SHEET, "--row", "c001", expect=1)
    assert line["rows"] == {"changed:file": ["c001"]} and shelf.lookup.asked == []
    assert shelf.find("--sheet", LATER, "--row", "c001", expect=1)["asked"] == 1, "the first file of the change"


def test_a_sheet_built_between_two_covers_of_one_book_still_names_it(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(4))
    shelf.apply()
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    answers(shelf, c001=[found(2), found(3), none_found()])
    shelf.find("--row", "c001", "--sheet", LATER)
    shelf.apply()
    assert shelf.find()["rows"] == {"found": ["c001"]} and len(shelf.lookup.asked) == 1
    assert shelf.find("--row", "c001", "--sheet", LATER)["asked"] == 1
    # A third cover on the same first file: what the first one left is remembered still.
    shelf.apply()
    assert shelf.find("--row", "c001", "--sheet", LATER, expect=1)["rows"] == {"none_found": ["c001"]}
    # Another file under the name, and the sheet names it no longer.
    shelf.book(name(1), text="Converted again.")
    assert shelf.find("--row", "c001", "--sheet", LATER, expect=1)["rows"] == {"changed:file": ["c001"]}


def test_a_cover_of_an_earlier_file_under_the_name_does_not_make_the_row_this_books(shelf):
    """The first file got a cover; another file took its name and got one as well."""
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(4))
    shelf.apply()
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    shelf.book(name(1), text="Another book under the name.")
    shelf.sheet("20261225-1", ROWS, ticked=("c001",))
    shelf.offered("c001", picture(5), "--sheet", "20261225-1")
    shelf.apply()
    for sheet in (SHEET, LATER):
        assert shelf.find("--row", "c001", "--sheet", sheet, expect=1)["rows"] == {"changed:file": ["c001"]}, sheet
    assert shelf.lookup.asked == []


def test_a_picture_offered_for_an_earlier_file_does_not_stand_for_the_file_of_a_new_sheet(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(5))
    shelf.book(name(1), text="Converted again.")
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    line = shelf.find(expect=1)
    assert line["rows"] == {"changed:file": ["c001"]} and line["asked"] == 0, "it is offered anew, and not replaced"
    assert shelf.apply(expect=1)["rows"] == {"changed:file": ["c001"]}


def test_a_cover_taken_back_stays_so_without_a_candidate(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=[found(2), found(3)])
    shelf.find()
    shelf.apply()
    shelf.undo("--row", "c001")
    (shelf.work / "candidates.json").unlink()
    (shelf.work / "lookups.json").unlink()
    line = shelf.find()
    assert line["asked"] == 0 and line["rows"] == {"withdrawn": ["c001"]}
    assert shelf.find("--row", "c001")["rows"] == {"found": ["c001"]} and shelf.apply()["rows"] == {"changed": ["c001"]}
    (shelf.work / "candidates.json").unlink()
    (shelf.work / "lookups.json").unlink()
    line = shelf.find()
    assert line["asked"] == 0 and line["rows"] == {"found": ["c001"]}, "the cover that stands now was not taken back"
    shelf.book(name(1), text="Converted again.")
    shelf.sheet(LATER, ROWS, ticked=("c001",))
    answers(shelf, c001=none_found())
    assert shelf.find(expect=1)["asked"] == 1, "nor is it in the file that lies there now"


def test_a_book_that_carries_a_picture_of_joes_own_is_left_alone_without_a_candidate(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.offered("c001", picture(5))
    shelf.apply()
    (shelf.work / "candidates.json").unlink()
    line = shelf.find()
    assert line["asked"] == 0 and line["rows"] == {"has_candidate": ["c001"]}


def test_a_run_the_sites_did_not_answer_leaves_the_earlier_answers_as_they_were(shelf):
    five = IDS[:5]
    shelf.sheet(SHEET, ROWS, ticked=five)
    answers(shelf, c004=small(300, 450), **{row: [none_found(), busy()] for row in five[:3]})
    first = shelf.find(expect=1)
    line = shelf.find("--row", *five, expect=1)
    assert line["blocked"] and line["rows"] == {"could_not_ask:throttled": list(five[:3]), "not_asked": ["c004", "c005"]}
    assert line["too_small"] == {}, "the line says how this run went"
    again = shelf.find(expect=1)
    assert again["asked"] == 0 and again["rows"] == first["rows"] and again["too_small"] == {"400_to_499": 1}
    assert "300 x 450" in (shelf.result() and card(shelf, "c004"))


def test_a_failure_takes_the_place_of_an_answer_to_other_details(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    shelf.find(expect=1)
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"), titles={"c001": f"{CANARY} corrected"})
    shelf.lookup.answers[f"{CANARY} corrected"] = busy()
    answers(shelf, c002=busy())
    shelf.find("--row", "c001", expect=1)
    shelf.find("--row", "c002", "--year", "1988", expect=1)
    assert shelf.result()["by_outcome"] == {"could_not_ask:throttled": 2}


def test_the_last_of_two_failures_is_the_one_that_is_told(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=[busy(), busy("no_connection")])
    shelf.find(expect=1)
    shelf.find(expect=1)
    assert shelf.result()["by_outcome"] == {"could_not_ask:no_connection": 1}


def test_a_failure_with_given_details_does_not_leave_the_answer_to_others_that_were_given(shelf):
    """Which details were given is written down, and not what they said."""
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=[none_found(), busy()])
    shelf.find("--row", "c001", "--year", "1988", expect=1)
    shelf.find("--row", "c001", "--year", "1989", expect=1)
    assert shelf.result()["by_outcome"] == {"could_not_ask:throttled": 1}


def test_an_answer_that_cannot_be_written_down_ends_the_asking(shelf, monkeypatch):
    """What is not written down would be asked again: a title is not sent for nothing."""
    write = cover_change._write_file

    def full(path: Path, data: bytes) -> None:
        if path.name == "lookups.json":
            raise OSError(28, "no space")
        write(path, data)

    monkeypatch.setattr(cover_change, "_write_file", full)
    line = shelf.find(expect=3)
    assert line["asked"] == 1 and line["blocked"] is True and line["error_types"] == ["OSError"]
    monkeypatch.undo()
    del shelf.lookup.asked[:]
    shelf.find(expect=1)
    assert len(shelf.lookup.asked) == 6


def test_a_kindle_folder_that_is_not_there_is_said_once(shelf, tmp_path):
    line = shelf.find("--kindle-dir", str(tmp_path / "nowhere"), expect=3)
    assert line["reason"] == "no_kindle_folder" and shelf.lookup.asked == []


# ---------------------------------------------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------------------------------------------

def test_a_second_command_and_a_missing_calibre_ask_nothing(shelf, capsys):
    with cover_file.locked(shelf.store):
        assert shelf.find(expect=2)["reason"] == "busy"
    code = cover_change.main(["find", "--work-dir", str(shelf.work), "--sheet-dir", str(shelf.sheets)],
                             find_meta=lambda config: None, look_up=shelf.lookup)
    line = json.loads(capsys.readouterr().out)
    assert (code, line["reason"]) == (3, "no_calibre") and shelf.lookup.asked == []


def test_without_any_sheet_nothing_is_asked(tmp_path, capsys):
    shelf = Shelf(tmp_path, capsys)
    assert shelf.find(expect=2)["reason"] == "no_sheet"


@pytest.mark.parametrize("held", ["[]", "{", "[" * 100_000, '{"schema": "another/1", "lookups": {}}',
                                  '{"schema": "cover-change-lookups/1", "lookups": {"k": {"code": "<b>"}}}',
                                  '{"schema": "cover-change-lookups/1", "lookups": {"k": 7}}'],
                         ids=["a_list", "cut_off", "too_deep", "another_schema", "an_entry_without_its_fields", "a_number"])
def test_answers_that_cannot_be_read_stop_the_command_and_nothing_is_asked(shelf, held):
    shelf.work.mkdir()
    (shelf.work / "lookups.json").write_text(held, encoding="utf-8")
    assert shelf.find(expect=3)["reason"] == "lookups_unreadable" and shelf.lookup.asked == []
    assert shelf.result(expect=3)["reason"] == "lookups_unreadable"


@pytest.mark.parametrize("wrong", [
    {"code": "<b>"}, {"code": None}, {"details": "abc"}, {"details": None}, {"given": "year"}, {"given": ["day"]},
    {"given": [["year"]]}, {"given": None}, {"asked": 1},
    {"list_full": None}, {"year_distance": "3"}, {"year_distance": -1}, {"year_distance": True}, {"small": 300},
    {"small": [300]}, {"small": [300, "450"]}, {"small": [300, -1]}, {"small": "ab"},
], ids=str)
def test_an_answer_with_a_field_that_cannot_be_gone_by_stops_the_command(shelf, wrong):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.find(expect=1)
    path = shelf.work / "lookups.json"
    held = json.loads(path.read_text(encoding="utf-8"))
    (entry,) = held["lookups"].values()
    entry.update({"year_distance": 3, "small": [300, 450]})
    path.write_text(json.dumps(held), encoding="utf-8")
    assert shelf.find(expect=1)["asked"] == 0, "a sound one"
    entry.update(wrong)
    path.write_text(json.dumps(held), encoding="utf-8")
    assert shelf.find(expect=3)["reason"] == "lookups_unreadable" and len(shelf.lookup.asked) == 1


@pytest.mark.parametrize("given", ["year", ["day"], [["year"]], None, {"year": 1}], ids=str)
def test_a_found_cover_that_says_wrongly_what_was_given_stops_the_command(shelf, given):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    shelf.find()
    path = shelf.work / "candidates.json"
    held = json.loads(path.read_text(encoding="utf-8"))
    (entry,) = held["candidates"].values()
    assert entry["given"] == []
    entry["given"] = given
    path.write_text(json.dumps(held), encoding="utf-8")
    assert shelf.find(expect=3)["reason"] == "candidates_unreadable"


def test_no_line_and_no_log_entry_holds_a_title_an_author_a_file_name_or_an_isbn(shelf, caplog):
    caplog.set_level(logging.DEBUG)
    answers(shelf, c001=found(), c002=small(300, 450), c003=busy(), c004=RuntimeError(CANARY), c005=differs(3))
    shelf.find(expect=3)
    said = shelf.said
    shelf.apply()
    said += shelf.said
    shelf.result()
    said += shelf.said + caplog.text
    assert CANARY not in said and ISBN not in said and str(shelf.work) not in said


# ---------------------------------------------------------------------------------------------------------------
# The result page
# ---------------------------------------------------------------------------------------------------------------

def test_the_page_says_why_each_book_got_no_published_cover(shelf):
    shelf.sheet(SHEET, ROWS, ticked=IDS, years={"c006": None})
    answers(shelf, c001=none_found(), c002=Outcome("no_cover"), c003=small(300, 450), c004=differs(4), c005=busy())
    shelf.find(expect=1)
    line = shelf.result()
    assert line["by_outcome"] == {"could_not_ask:throttled": 1, "no_cover": 1, "no_year": 1, "none_found": 1, "too_small": 1,
                                  "year_differs": 1}
    assert "Not changed: Open Library lists no edition of it" in card(shelf, "c001")
    assert "no book site has a cover of it" in card(shelf, "c002")
    assert "too small: 300 x 450 pixels" in card(shelf, "c003")
    assert "the nearest edition is 4 years away" in card(shelf, "c004")
    assert "did not answer" in card(shelf, "c005") and "gives no year" in card(shelf, "c006")


def test_the_page_says_so_when_a_book_was_left_out_or_not_reached(shelf):
    shelf.sheet(SHEET, ROWS, ticked=IDS, marked_own=("c001",), titles={"c002": "Unknown"})
    answers(shelf, c003=busy(), c004=busy(), c005=busy())
    shelf.find(expect=1)
    line = shelf.result()
    assert line["by_outcome"] == {"could_not_ask:throttled": 3, "details_missing": 1, "not_asked": 1, "own": 1}
    assert "your own book: no published cover is looked up for it or put in" in card(shelf, "c001")
    assert "no title or no author" in card(shelf, "c002") and "before this book was reached" in card(shelf, "c006")


def test_a_cover_that_was_found_and_whose_candidate_is_gone_is_no_reason(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    shelf.find()
    (shelf.work / "candidates.json").unlink()
    assert shelf.result()["by_outcome"] == {"no_candidate": 1}


@pytest.mark.parametrize("edition", [None, "a text", [], {}, {"title": ""}, {"title": None}, {"title": 7}], ids=repr)
def test_an_edition_without_a_title_is_not_spoken_of(edition):
    assert cover_result_page.edition_words(edition) is None


def test_an_edition_without_an_author_is_named_by_its_title_alone():
    said = cover_result_page.edition_words({"title": "T", "author": "", "year": 1990})
    assert said == 'The published cover is of "T", 1990.'


def test_an_answer_to_details_that_changed_since_is_not_shown(shelf):
    three = ("c001", "c002", "c003")
    shelf.sheet(SHEET, ROWS, ticked=three)
    shelf.find(expect=1)
    shelf.find("--row", "c002", "--year", "1950", expect=1)
    shelf.find("--row", "c003", "--title", "T", "--year", "1950", expect=1)
    assert shelf.result()["by_outcome"] == {"none_found": 3}
    shelf.sheet(SHEET, ROWS, ticked=three, titles={row: f"{CANARY} corrected" for row in three})
    assert shelf.result()["by_outcome"] == {"no_candidate": 2, "none_found": 1}, "only the third went by a title given"


def test_the_page_names_the_edition_beside_the_book_while_it_waits_and_when_it_is_in(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found())
    words = (f'The published cover is of "{CANARY} Site Title: A Long Subtitle" by {CANARY} Site Author, 1990, ISBN {ISBN} '
             "(the same title, author and year).")
    shelf.find()
    shelf.result()
    assert "A cover is offered and not put in yet." in card(shelf, "c001") and words in card(shelf, "c001")
    shelf.apply()
    # Another cover is offered since: the page still says what is in the book.
    shelf.offered("c001", picture(5))
    shelf.result()
    assert "Changed: the published cover, found by the title, author and year on the sheet." in card(shelf, "c001")
    assert words in card(shelf, "c001")
    shelf.undo("--row", "c001")
    shelf.result()
    assert "ISBN" not in card(shelf, "c001"), "a book that was put back carries no edition's cover"


def test_an_edition_with_markup_is_shown_as_text_and_a_number_that_is_none_is_left_off(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found(title="<script>alert(1)</script>\x07", subtitle=None, authors=('"><img src=x>', "B. Second")))
    shelf.find()
    path = shelf.work / "candidates.json"
    held = json.loads(path.read_text(encoding="utf-8"))
    (entry,) = held["candidates"].values()
    assert entry["edition"]["title"] == "<script>alert(1)</script>"
    entry["edition"].update(isbn="<b>97800</b>", year="1990<i>", match="<u>")
    path.write_text(json.dumps(held), encoding="utf-8")
    shelf.result()
    page = shelf.page(SHEET)
    assert "<script" not in page and "<img src=x" not in page and "<b>" not in page and "<i>" not in page and "<u>" not in page
    assert '"<script>alert(1)</script>" by "><img src=x> & B. Second.' in card(shelf, "c001") and "97800" not in page


def test_a_sites_text_is_cut_to_a_stated_length_and_holds_nothing_that_cannot_be_written(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    answers(shelf, c001=found(title="x" * 400, subtitle="y" * 400, authors=tuple(f"Name {n:03d}" for n in range(99)) + ("\ud800",)))
    shelf.find()
    (candidate,) = shelf.candidates()
    edition = candidate["edition"]
    assert len(edition["title"]) == len(edition["author"]) == cover_change.MAX_SITE_TEXT
    answers(shelf, c001=found(title="A \ud800 title"))
    shelf.find("--row", "c001")
    shelf.apply()
    shelf.result()
    assert '"A title: A Long Subtitle"' in card(shelf, "c001").replace("  ", " ")


def test_every_code_a_lookup_can_end_in_has_words():
    codes = [code for code in (*cover_lookup.OUTCOMES, *cover_lookup.COULD_NOT_ASK, "own", "not_asked", "changed:file",
                               "not_opened", "not_ticked", "error", "kept_changed") if code != "found"]
    for code in codes:
        assert cover_result_page.tried_words(code) != code, code


@pytest.mark.parametrize(("lookup", "words"), [
    ({"small": [300, 450]}, "300 x 450 pixels"), ({"small": None}, "too small"), ({"small": ["<b>", 1]}, "too small"),
    ({"small": [300]}, "too small"), ({}, "too small"), (None, "too small")])
def test_a_size_that_is_none_is_left_off(lookup, words):
    said = cover_result_page.outcome_words({"changed": False, "outcome": "too_small", "lookup": lookup})
    assert words in said and "<b>" not in said and ("pixels" in said) == ("pixels" in words)


@pytest.mark.parametrize(("lookup", "words"), [
    ({"year_distance": 1}, "1 year away"), ({"year_distance": 12}, "12 years away"), ({"year_distance": None}, "gives no year"),
    ({"year_distance": "<b>"}, "gives no year"), (None, "gives no year")])
def test_how_far_the_nearest_edition_lies_is_said(lookup, words):
    said = cover_result_page.outcome_words({"changed": False, "outcome": "year_differs", "lookup": lookup})
    assert words in said and "<b>" not in said


def test_a_later_sheet_names_the_changed_books_by_its_own_ids(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001", "c002"))
    answers(shelf, c001=found(2), c002=found(3))
    shelf.find()
    shelf.apply()
    shelf.sheet(LATER, [("c011", name(2)), ("c012", name(1)), ("c013", name(3))], ticked=("c011",))
    line = shelf.result("--sheet", LATER)
    assert line["by_outcome"] == {"published": 1} and line["named_by_outcome"] == {"published": 1}
    assert line["published"] == ["c011", "c012"], "the covers a session reads by Joe's rule"
    assert "Changed: the published cover" in card(shelf, "c012", LATER)
    assert shelf.undo("--sheet", LATER, "--row", "c011", "--not-a-cover")["by_code"] == {"put_back": 1}
    assert shelf.result("--sheet", LATER)["published"] == ["c012"]


# ---------------------------------------------------------------------------------------------------------------
# With the real lookup, on a stand-in for the sites
# ---------------------------------------------------------------------------------------------------------------

class Sites:
    """Open Library and Google, played: one work with one edition for the title that is asked, and its cover."""

    def __init__(self, cover: object) -> None:
        self.cover = cover
        self.asked: list[str] = []

    def __call__(self, address: str, timeout: float, max_bytes: int) -> Reply:
        self.asked.append(address)
        if "/search.json" in address:
            docs = [{"key": "/works/OL1W", "title": title("c001"), "author_name": [f"{CANARY} author"]}]
            return Reply(200, body=json.dumps({"numFound": 1, "docs": docs}).encode())
        if "/editions.json" in address:
            entry = {"key": "/books/OL1M", "title": title("c001"), "publish_date": "1990", "isbn_13": [ISBN], "covers": [4001],
                     "languages": [{"key": "/languages/eng"}]}
            return Reply(200, body=json.dumps({"size": 1, "entries": [entry]}).encode())
        if "books.google.com" in address:
            return Reply(200, body=b"var _GBSBookInfo = {};")
        if isinstance(self.cover, Exception):
            raise self.cover
        return Reply(200, body=self.cover)


def ask_the_sites(shelf: Shelf, sites: Sites, capsys) -> dict:
    now = [500.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    def clock() -> float:
        return now[0]

    cover_change.main(["find", "--work-dir", str(shelf.work), "--sheet-dir", str(shelf.sheets)], reader=shelf.reader,
                      find_meta=lambda config: Path("ebook-meta"), calibre=shelf.calibre, sleep=sleep,
                      asker=Asker(sites, clock=clock, sleep=sleep), look_up=functools.partial(cover_lookup.look_up, clock=clock))
    shelf.said = "".join(capsys.readouterr())
    return json.loads(shelf.said.splitlines()[0])


def test_found_applied_and_shown(shelf, capsys):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.languages[name(1)] = "en"
    sites = Sites(picture(2, (1200, 1800)))
    line = ask_the_sites(shelf, sites, capsys)
    assert line["rows"] == {"found": ["c001"]} and line["exit_code"] == 0
    assert line["requests"] == len(sites.asked) == 4
    assert line["hosts"] == ["openlibrary.org", "books.google.com", "covers.openlibrary.org"]
    assert CANARY not in shelf.said and ISBN not in shelf.said

    (candidate,) = shelf.candidates()
    assert candidate["size"] == [1200, 1800]
    assert shelf.apply()["rows"] == {"changed": ["c001"]} and shelf.cover(name(1)) == candidate["picture"]
    shelf.result()
    said = card(shelf, "c001")
    assert "Changed: the published cover, found by the title, author and year on the sheet." in said
    assert f'"{title("c001")}" by {CANARY} author, 1990, ISBN {ISBN} (the same title, author and year).' in said


def test_a_book_in_another_language_and_a_site_that_does_not_answer(shelf, capsys):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    shelf.languages[name(1)] = "de"
    assert ask_the_sites(shelf, Sites(picture(2)), capsys)["rows"] == {"none_found": ["c001"]}
    (shelf.work / "lookups.json").unlink()
    shelf.languages[name(1)] = "en"
    assert ask_the_sites(shelf, Sites(AskFailed("timeout")), capsys)["rows"] == {"could_not_ask:partial": ["c001"]}
