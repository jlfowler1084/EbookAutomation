"""EB-402 Unit 6: `decide` and `approve` record decisions, at a console, and move nothing.

Everything is made up and lives under tmp_path. A sentinel is in the names and texts of the tests that
look at the console.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_book_filer_intake_sheet import SECTION, SHELF, SUB, TAX, Lib, answer, flags  # noqa: E402

from book_filer import intake_decide  # noqa: E402
from book_filer import intake_dest as dest  # noqa: E402
from book_filer import intake_sheet as sheet  # noqa: E402
from book_filer import intake_state as st  # noqa: E402
from book_filer.card import NO_FIT  # noqa: E402
from pilot_fixtures import SENTINEL, put, snapshot  # noqa: E402

SUB_DIR = SUB.replace("/", " - ")


class D(Lib):
    def run(self, command, *answers, console=True, extra=()):
        """Run `decide` or `approve` with the answers given at the prompts. Returns (exit code, prompts)."""
        asked: list[str] = []
        queue = iter(answers)

        def ask(prompt):
            asked.append(prompt)
            if not console:
                raise AssertionError("a command read from a session that has no console")
            return next(queue)

        return self.go(command, *extra, console=lambda: console, ask=ask), asked

    def record(self):
        path = self.review / st.DECISIONS_FILE
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def by_row(self):
        return {e["row_id"]: e for e in self.record()}


@pytest.fixture
def lib(tmp_path):
    return D(tmp_path)


def three_books(lib, extra=""):
    lib.file(f"_Needs_Review/Winter Tale Here{extra}.pdf", answer("Winter Tale"))
    lib.file(f"_Needs_Review/Summer Story Here{extra}.pdf", answer("Summer Story"))
    lib.file(f"_Needs_Review/Autumn Note Here{extra}.pdf", answer("Autumn Note"))
    return lib.build()


# --------------------------------------------------------------------------- approve: a group
def test_a_section_code_records_the_rows_that_need_no_decision_of_their_own(lib, capsys):
    got = three_books(lib)
    lib.file("_Needs_Review/Blank Author Book.pdf", answer("Blank Author", ()), text="Blank Author. The sea was calm that morning.")
    lib.build()
    before = snapshot(lib.w.lib)
    code, asked = lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    assert code == 0 and len(asked) == 1
    record = lib.by_row()
    assert set(record) == {got[n]["row_id"] for n in got}          # the flagged row is not among them
    for name, line in got.items():
        entry = record[line["row_id"]]
        assert (entry["action"], entry["route"], entry["how"], entry["corrected"]) == ("approve", "book", "group", [])
        assert entry["name"] == line["name_on_disk"] and entry["shelf"] == SHELF
        assert Path(entry["folder"]) == lib.w.lib / SECTION / SUB_DIR / "Writer, Ann"
        assert entry["token"] == line["token"] and entry["content_hash"]
    assert [e["n"] for e in st.read_jsonl(lib.review / st.DECISIONS_FILE)] == [1, 2, 3]
    assert snapshot(lib.w.lib) == before                           # nothing in the library changed


def test_what_decide_and_approve_write_is_what_the_reader_reads(lib):
    got = three_books(lib)
    lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    states = st.row_states(lib.review)
    for line in got.values():
        state = states[line["row_id"]]
        assert state.status == st.DECIDED and state.decision["name"] == line["name_on_disk"]
    after = lib.lines()                                             # the rebuilt sheet shows them as decided
    assert all(after[n]["decision"] == "approve" for n in got)
    assert {after[n]["name_on_disk"] for n in got} == {got[n]["name_on_disk"] for n in got}


def test_approve_with_no_group_asks_for_each_code_and_an_empty_answer_passes_over(lib):
    got = three_books(lib)
    lib.file("_Needs_Review/Private Letter Here.pdf", answer("Private Letter", kind="non_library_document"))
    lib.file(f"{SECTION}/{SUB_DIR}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Twin Copy Here.pdf", answer("Twin Copy"), content=b"twin")
    letters = lib.build()
    codes = lib.codes()
    order = [g for g in codes if g in (SECTION, "non-library documents", "duplicates")]
    answers = [codes[g] if g != "non-library documents" else "" for g in order]
    code, asked = lib.run("approve", *answers)
    assert code == 0 and len(asked) == len(order)
    record = lib.by_row()
    assert letters["Private Letter Here.pdf"]["row_id"] not in record     # passed over
    assert record[letters["Twin Copy Here.pdf"]["row_id"]]["route"] == "duplicate"
    assert all(got[n]["row_id"] in record for n in got)


def test_the_documents_group_records_document_entries(lib):
    lib.file("_Needs_Review/Private Letter Here.pdf", answer("Private Letter", kind="non_library_document"))
    line = lib.build()["Private Letter Here.pdf"]
    code, _ = lib.run("approve", lib.codes()["non-library documents"], extra=("non-library documents",))
    entry = lib.by_row()[line["row_id"]]
    assert code == 0 and (entry["action"], entry["route"], entry["shelf"], entry["name"]) == (
        "document", "document", "", "Private Letter Here.pdf")
    assert Path(entry["folder"]).parent == lib.w.root / "docs"


def test_rows_left_out_stay_undecided(lib):
    got = three_books(lib)
    keep = got["Winter Tale Here.pdf"]["row_id"]
    lib.run("approve", lib.codes()[SECTION], extra=(SECTION, "--leave-out", keep))
    assert keep not in lib.by_row() and len(lib.record()) == 2


def test_a_row_added_to_the_section_after_the_sheet_makes_the_code_wrong(lib, capsys):
    three_books(lib)
    old = lib.codes()[SECTION]
    lib.file("_Needs_Review/Winter Light Here.pdf", answer("Winter Light"))      # after the sheet was written
    assert lib.go("assess") == 0                                                   # the row joins the section
    code, _ = lib.run("approve", old, extra=(SECTION,))
    assert code == 2 and lib.record() == []
    assert "wrong code" in capsys.readouterr().out


def test_a_wrong_code_writes_nothing_and_a_no_writes_nothing(lib):
    three_books(lib)
    assert lib.run("approve", "G-0000000000", extra=(SECTION,))[0] == 2 and lib.record() == []
    lib.edit("Winter Tale Here.pdf", decision="approve")
    assert lib.run("decide", "no")[0] == 2 and lib.record() == []


def test_approve_is_refused_for_a_group_with_unimported_cells(lib, capsys):
    got = three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    code, _ = lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    assert code == 2 and lib.record() == []
    assert "run decide first" in capsys.readouterr().out


def test_approve_with_unimported_cells_in_another_group_still_records_this_one(lib):
    got = three_books(lib)
    lib.file("_Needs_Review/Private Letter Here.pdf", answer("Private Letter", kind="non_library_document"))
    lib.build()
    lib.edit("Private Letter Here.pdf", decision="skip")                           # a cell in the documents group
    code, _ = lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    assert len(lib.record()) == 3                                                  # recorded
    assert code == 1                                                               # but the sheet is out of date


# --------------------------------------------------------------------------- decide: typed lines
def test_a_shelf_code_and_approve_is_a_typed_approval_with_a_correction_of_shelf(lib):
    lib.file("_Needs_Review/Zqx Vvv Wwqy.pdf", answer("Zqx Vvv Wwqy", kind="book", shelf=NO_FIT, category="Other"))
    got = lib.build()
    line = got["Zqx Vvv Wwqy.pdf"]
    code_k = next(k for k, v in sheet.shelf_codes(TAX).items() if v == SHELF)
    lib.edit("Zqx Vvv Wwqy.pdf", decision="approve", shelf=code_k)
    assert lib.run("decide", "yes")[0] == 0
    entry = lib.by_row()[line["row_id"]]
    assert (entry["how"], entry["corrected"], entry["shelf"], entry["typed_shelf"]) == ("typed", ["shelf"], SHELF, code_k)
    assert entry["name"].startswith("Writer, Ann - Zqx Vvv Wwqy")
    assert lib.lines()["Zqx Vvv Wwqy.pdf"]["shelf"] == code_k                        # the rebuilt sheet echoes it


def test_a_typed_name_is_a_correction_of_name_and_its_author_folder_is_the_text_before_the_dash(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    line = lib.build()["Winter Tale Here.pdf"]
    lib.edit("Winter Tale Here.pdf", decision="approve", name="Poe, Edgar - The Raven")
    assert lib.run("decide", "yes")[0] == 0
    entry = lib.by_row()[line["row_id"]]
    assert entry["corrected"] == ["name"] and entry["name"] == "Poe, Edgar - The Raven.pdf"
    assert Path(entry["folder"]).name == "Poe, Edgar" and entry["typed_name"] == "Poe, Edgar - The Raven"


def test_approve_typed_alone_on_a_flagged_row_records_the_name_and_shelf_shown(lib):
    lib.file("_Needs_Review/Some Source File.pdf", answer("Real Heading", ()), text="Real Heading. The sea was calm that morning.")
    line = lib.build()["Some Source File.pdf"]
    assert line["needs_its_own_decision"] == "yes"
    lib.edit("Some Source File.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    entry = lib.by_row()[line["row_id"]]
    assert (entry["how"], entry["corrected"], entry["name"], entry["shelf"]) == ("typed", [], line["name_on_disk"], SHELF)
    assert sheet.F_NO_AUTHOR in entry["flags"]


def test_a_marked_name_is_recorded_as_the_sheet_showed_it(lib):
    lib.file("_Needs_Review/Summer Story One.pdf", answer("Summer Story"))
    lib.file("_Inbox/Summer Story Two.pdf", answer("Summer Story"))
    got = lib.build()
    for name in got:
        assert "[sha " in got[name]["name_on_disk"]
        lib.edit(name, decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    record = lib.by_row()
    assert {record[got[n]["row_id"]]["name"] for n in got} == {got[n]["name_on_disk"] for n in got}


def test_document_typed_on_a_row_the_model_called_a_book_records_the_document_route(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    line = lib.build()["Winter Tale Here.pdf"]
    lib.edit("Winter Tale Here.pdf", decision="document")
    assert lib.run("decide", "yes")[0] == 0
    entry = lib.by_row()[line["row_id"]]
    assert (entry["action"], entry["route"], entry["name"]) == ("document", "document", "Winter Tale Here.pdf")
    assert Path(entry["folder"]).parent == lib.w.root / "docs" and entry["shelf"] == ""


def test_a_later_skip_replaces_an_earlier_approval(lib):
    got = three_books(lib)
    lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    lib.edit("Winter Tale Here.pdf", decision="skip")
    assert lib.run("decide", "yes")[0] == 0
    assert st.row_states(lib.review)[got["Winter Tale Here.pdf"]["row_id"]].status == st.SKIPPED
    assert lib.lines()["Winter Tale Here.pdf"]["group"] == "skipped"


def test_a_moved_row_cannot_be_decided_again(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    row_id = lib.build()["Winter Tale Here.pdf"]["row_id"]
    old_sheet = (lib.review / sheet.SHEET_FILE).read_bytes()
    lib.decide(row_id, folder=str(lib.w.lib), name="x.pdf", route="book")
    lib.journal({"state": "intent", "seq": 0, "row_id": row_id, "decision": 1, "src": "a", "dst": "b"},
                {"state": "commit", "seq": 0, "row_id": row_id, "decision": 1})
    (lib.review / sheet.SHEET_FILE).write_bytes(old_sheet)
    lib.edit("Winter Tale Here.pdf", decision="skip")
    code, _ = lib.run("decide", "yes")
    assert code == 1 and "moved=1" in capsys.readouterr().out
    assert len(lib.record()) == 1                                                   # nothing added


# --------------------------------------------------------------------------- decide: lines that are refused
def reasons(capsys):
    """{reason code: count} from the "decide: rejected <code>=<n>: <ids>" lines printed since the last call."""
    return {m[1]: int(m[2]) for m in re.finditer(r"^decide: rejected (\w+)=(\d+):", capsys.readouterr().out, re.M)}


def test_a_shelf_or_a_name_with_no_decision_is_rejected(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    lib.build()
    lib.edit("Winter Tale Here.pdf", shelf="K01a")
    lib.edit("Summer Story Here.pdf", name="Just A Name")
    assert lib.run("decide")[0] == 1 and lib.record() == []
    assert reasons(capsys) == {"no_decision": 2}


@pytest.mark.parametrize("cells, reason", [
    ({"decision": "approve", "shelf": "K99z"}, "unknown_shelf"),
    ({"decision": "approve", "shelf": "A Shelf | That Is Not There"}, "unknown_shelf"),
    ({"decision": "approve", "name": "..."}, "name_not_usable"),
    ({"decision": "approve", "name": "a/../../b"}, "name_not_usable"),
    ({"decision": "approve", "name": "x" * 400}, "path_too_long"),
    ({"decision": "maybe"}, "bad_decision"),
    ({"decision": "skip", "shelf": "K01a"}, "skip_takes_nothing"),
    ({"decision": "document", "name": "Other"}, "document_takes_no_shelf_or_name"),
])
def test_a_line_that_cannot_be_recorded_is_rejected_with_its_reason(lib, capsys, cells, reason):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    got = lib.build()
    lib.edit("Winter Tale Here.pdf", **cells)
    lib.edit("Summer Story Here.pdf", decision="approve")                           # a good line beside it
    assert lib.run("decide", "yes")[0] == 1                                          # the sheet is out of date
    assert reasons(capsys) == {reason: 1}
    record = lib.by_row()
    assert set(record) == {got["Summer Story Here.pdf"]["row_id"]}                   # the good line entered


def test_a_name_with_a_lost_character_is_rejected(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.build()
    lib.edit("Winter Tale Here.pdf", encoding="cp1252", decision="approve", name="CafXX Name")
    path = lib.review / sheet.SHEET_FILE
    path.write_bytes(path.read_bytes().replace(b"CafXX", b"Caf\x81"))   # a byte the Windows code page has no letter for
    assert path.read_bytes().count(b"\x81") == 1
    assert lib.run("decide")[0] == 1 and lib.record() == []
    assert reasons(capsys) == {"lost_character": 1}


def test_a_typed_shelf_on_a_copy_of_a_shelved_file_is_refused(lib, capsys):
    lib.file(f"{SECTION}/{SUB_DIR}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Twin Copy Here.pdf", answer("Twin Copy"), content=b"twin")
    lib.build()
    lib.edit("Twin Copy Here.pdf", decision="approve", shelf="K01a")
    assert lib.run("decide")[0] == 1 and lib.record() == []
    assert reasons(capsys) == {"copy_takes_no_shelf": 1}
    lib.edit("Twin Copy Here.pdf", decision="document", shelf="")
    assert lib.run("decide")[0] == 1 and reasons(capsys) == {"copy_is_not_a_document": 1}


def test_a_typed_name_on_a_copy_of_a_shelved_file_is_refused(lib, capsys):
    lib.file(f"{SECTION}/{SUB_DIR}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Twin Copy Here.pdf", answer("Twin Copy"), content=b"twin")
    lib.build()
    lib.edit("Twin Copy Here.pdf", decision="approve", name="Poe, Edgar - Other")
    assert lib.run("decide")[0] == 1 and lib.record() == []
    assert reasons(capsys) == {"copy_takes_no_name": 1}


def test_a_name_that_differs_from_the_one_the_sheet_showed_is_never_recorded_as_shown(lib, capsys, monkeypatch):
    three_books(lib)
    real = intake_decide._destination                                               # noqa: SLF001

    def drifted(snap, row, route, **kw):
        target = real(snap, row, route, **kw)
        return dest.Destination(target.folder, "Drifted " + target.name, target.flags, target.refusal)

    monkeypatch.setattr(intake_decide, "_destination", drifted)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 1 and reasons(capsys) == {"stale": 1} and lib.record() == []
    lib.edit("Winter Tale Here.pdf", decision="")                                   # take the rejected cell back
    assert lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))[0] == 2     # a group is refused whole
    assert lib.record() == []                                                       # nothing was recorded


def test_a_copy_takes_approve_and_goes_to_the_duplicates_folder(lib):
    lib.file(f"{SECTION}/{SUB_DIR}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Twin Copy Here.pdf", answer("Twin Copy"), content=b"twin")
    line = lib.build()["Twin Copy Here.pdf"]
    lib.edit("Twin Copy Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    entry = lib.by_row()[line["row_id"]]
    assert entry["route"] == "duplicate" and dest.DUPLICATES_DIR in entry["folder"] and entry["shelf"] == ""


def test_approve_on_a_fragment_is_refused_and_skip_is_taken(lib, capsys):
    for i in (1, 2, 3):
        lib.file(f"_Needs_Review/Split Work ({i}).pdf", answer("Split Work"))
    got = lib.build()
    lib.edit("Split Work (1).pdf", decision="approve", shelf="K01a")
    lib.edit("Split Work (2).pdf", decision="document")
    lib.edit("Split Work (3).pdf", decision="skip")
    assert lib.run("decide", "yes")[0] == 1
    assert reasons(capsys) == {"fragment_only_skip": 2}
    assert set(lib.by_row()) == {got["Split Work (3).pdf"]["row_id"]}


def test_approve_on_an_unreadable_row_with_no_shelf_is_refused_and_a_typed_shelf_is_taken(lib, capsys):
    lib.file("_Needs_Review/Silent Harbour By Somebody.pdf", "no text")
    lib.file("_Needs_Review/scan0001.pdf")
    got = lib.build()
    lib.edit("Silent Harbour By Somebody.pdf", decision="approve")
    lib.edit("scan0001.pdf", decision="approve", shelf=SHELF)
    assert lib.run("decide", "yes")[0] == 1
    assert reasons(capsys) == {"needs_shelf": 1}
    entry = lib.by_row()[got["scan0001.pdf"]["row_id"]]
    assert entry["name"] == "scan0001.pdf" and entry["shelf"] == SHELF and entry["corrected"] == ["shelf"]


def test_a_line_that_changed_since_the_sheet_was_written_is_rejected_as_stale_and_the_others_enter(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"), content=b"one")
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    got = lib.build()
    lib.edit("Winter Tale Here.pdf", decision="approve")
    lib.edit("Summer Story Here.pdf", decision="approve")
    lib.file("_Inbox/Winter Tale Again.pdf", answer("Winter Tale"), content=b"one")       # the line now shows a new flag
    assert lib.run("decide", "yes")[0] == 1
    assert reasons(capsys) == {"stale": 1}
    assert set(lib.by_row()) == {got["Summer Story Here.pdf"]["row_id"]}


def test_a_token_from_another_line_is_rejected(lib, capsys):
    got = three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve", token=got["Summer Story Here.pdf"]["token"])
    assert lib.run("decide")[0] == 1 and reasons(capsys) == {"stale": 1} and lib.record() == []


def test_a_row_id_a_spreadsheet_rewrote_matches_no_row(lib, capsys):
    got = three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve", row_id="U-1.23E+11")
    lib.edit("Summer Story Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 1
    assert reasons(capsys) == {"unknown_row": 1}
    assert set(lib.by_row()) == {got["Summer Story Here.pdf"]["row_id"]}


def test_two_typed_names_that_meet_in_one_run_do_not_share_a_file_name(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"), content=b"a")
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"), content=b"b")
    got = lib.build()
    for name in got:
        lib.edit(name, decision="approve", name="Poe, Edgar - Same Title")
    assert lib.run("decide", "yes")[0] == 0
    names = [lib.by_row()[got[n]["row_id"]]["name"] for n in got]
    assert len(set(n.casefold() for n in names)) == 2 and sum("[sha " in n for n in names) == 1


def test_a_typed_name_that_a_shelved_file_holds_gets_the_mark(lib):
    lib.file(f"{SECTION}/{SUB_DIR}/Poe, Edgar/Poe, Edgar - The Raven.pdf", content=b"shelved")
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    line = lib.build()["Winter Tale Here.pdf"]
    lib.edit("Winter Tale Here.pdf", decision="approve", shelf=SHELF, name="Poe, Edgar - The Raven")
    assert lib.run("decide", "yes")[0] == 0
    assert "[sha " in lib.by_row()[line["row_id"]]["name"]


def test_what_the_record_already_holds_is_not_imported_twice(lib, capsys):
    three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    assert lib.run("decide")[0] == 0 and len(lib.record()) == 1
    assert "nothing typed" in capsys.readouterr().out


# --------------------------------------------------------------------------- the console, the sheet, the record
@pytest.mark.parametrize("command", ["decide", "approve"])
def test_each_command_stops_before_it_reads_anything_without_a_console(lib, command, monkeypatch, capsys):
    three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    monkeypatch.setattr(sheet, "read_sheet", lambda *a, **k: pytest.fail("the sheet was read"))
    monkeypatch.setattr(sheet, "build", lambda *a, **k: pytest.fail("the sheet was built"))
    code, asked = lib.run(command, console=False, extra=(SECTION,) if command == "approve" else ())
    assert code == 2 and asked == [] and lib.record() == []
    assert "console" in capsys.readouterr().out


def test_nothing_turns_the_console_test_off(lib):
    for command in ("decide", "approve"):
        for flag in ("--no-console", "--force", "--yes", "--console", "--isatty"):
            assert lib.go(command, flag) == 3


def test_the_sheet_open_in_another_program_records_the_good_lines_and_ends_out_of_date(lib, capsys):
    three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    with open(lib.review / sheet.SHEET_FILE, "rb"):                                  # held open: it cannot be replaced
        code, _ = lib.run("decide", "yes")
    assert code == 1 and len(lib.record()) == 1                                      # recorded, not rolled back
    assert "sheet out of date" in capsys.readouterr().out


def test_a_record_with_a_torn_last_line_gets_the_tail_set_aside(lib):
    got = three_books(lib)
    lib.review.mkdir(parents=True, exist_ok=True)
    (lib.review / st.DECISIONS_FILE).write_bytes(
        json.dumps({"n": 1, "row_id": "U-x", "action": "skip"}).encode() + b"\n" + b'{"n": 2, "row_id": "U-y", "acti')
    lib.edit("Winter Tale Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    assert [e["n"] for e in st.read_jsonl(lib.review / st.DECISIONS_FILE)] == [1, 2]       # whole, in order
    (torn,) = list(lib.review.glob("decisions.torn-*.bin"))
    assert torn.read_bytes() == b'{"n": 2, "row_id": "U-y", "acti'
    assert lib.by_row()[got["Winter Tale Here.pdf"]["row_id"]]["n"] == 2


def test_a_gap_in_the_numbers_is_reported(lib, capsys):
    three_books(lib)
    lib.review.mkdir(parents=True, exist_ok=True)
    (lib.review / st.DECISIONS_FILE).write_text(
        json.dumps({"n": 1, "row_id": "U-x", "action": "skip"}) + "\n" + json.dumps({"n": 3, "row_id": "U-y", "action": "skip"}) + "\n",
        encoding="utf-8")
    lib.edit("Winter Tale Here.pdf", decision="approve")
    assert lib.run("decide", "yes")[0] == 0
    assert "gap in its numbers (1 missing)" in capsys.readouterr().out
    assert [e["n"] for e in lib.record()] == [1, 3, 4]


def test_append_entries_numbers_after_the_highest(tmp_path):
    first = st.append_entries(tmp_path, [{"row_id": "a", "action": "skip"}, {"row_id": "b", "action": "skip"}])
    assert [e["n"] for e in first] == [1, 2]
    assert [e["n"] for e in st.append_entries(tmp_path, [{"row_id": "c", "action": "skip"}])] == [3]
    assert st.numbers_missing(tmp_path) == []
    assert st.append_entries(tmp_path, []) == []


# --------------------------------------------------------------------------- what reaches the console
def test_the_console_shows_counts_ids_and_codes_only(tmp_path, capsys):
    lib = D(tmp_path)
    lib.file(f"_Needs_Review/Winter Tale {SENTINEL}.pdf", answer(f"Winter Tale {SENTINEL}", (f"Ann {SENTINEL}",)),
             text=f"Winter Tale {SENTINEL} by Ann {SENTINEL}. The sea was calm that morning.")
    lib.file(f"_Needs_Review/Summer Story {SENTINEL}.pdf", answer(f"Summer Story {SENTINEL}", (f"Ann {SENTINEL}",)),
             text=f"Summer Story {SENTINEL} by Ann {SENTINEL}. The sea was calm that morning.")
    lib.file(f"_Needs_Review/Private {SENTINEL}.pdf", answer("Private Letter", kind="non_library_document"))
    lib.build()
    capsys.readouterr()
    lib.edit(f"Winter Tale {SENTINEL}.pdf", decision="approve", name=f"Name {SENTINEL}")
    lib.edit(f"Summer Story {SENTINEL}.pdf", decision="approve", shelf="K99")                 # rejected
    lib.run("decide", "yes")
    lib.run("approve", lib.codes()["non-library documents"], extra=("non-library documents",))
    lib.run("approve", "wrong", extra=(SECTION,))
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and "decide:" in seen.out


def test_a_forced_exception_prints_its_class_and_the_row_id_and_nothing_else(tmp_path, capsys, monkeypatch):
    lib = D(tmp_path)
    lib.file(f"_Needs_Review/Winter Tale {SENTINEL}.pdf", answer(f"Winter Tale {SENTINEL}"))
    line = lib.build()[f"Winter Tale {SENTINEL}.pdf"]
    lib.edit(f"Winter Tale {SENTINEL}.pdf", decision="approve")
    capsys.readouterr()

    def boom(*a, **k):
        raise RuntimeError(f"{SENTINEL} C:\\secret\\place")

    monkeypatch.setattr(intake_decide, "judge_line", boom)
    assert lib.run("decide", "yes")[0] == 3
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and f"RuntimeError on row {line['row_id']}" in seen.err
    monkeypatch.setattr(intake_decide, "judge_group_row", boom)
    lib.edit(f"Winter Tale {SENTINEL}.pdf", decision="")
    assert lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))[0] == 3
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and "RuntimeError on row U-" in seen.err


def test_no_decision_command_touches_a_book_file(lib):
    three_books(lib)
    lib.file("_Needs_Review/Private Letter Here.pdf", answer("Private Letter", kind="non_library_document"))
    lib.build()
    before = {k: v[0] for k, v in snapshot(lib.w.lib).items()}
    lib.edit("Winter Tale Here.pdf", decision="approve", name="Poe, Edgar - Moved?")
    lib.run("decide", "yes")
    lib.run("approve", lib.codes()[SECTION], extra=(SECTION,))
    lib.run("approve", lib.codes()["non-library documents"], extra=("non-library documents",))
    after = {k: v[0] for k, v in snapshot(lib.w.lib).items()}
    assert after == before


def test_the_module_has_no_call_that_moves_or_deletes():
    text = (Path(__file__).resolve().parents[1] / "tools" / "book_filer" / "intake_decide.py").read_text(encoding="utf-8")
    for forbidden in ("os.replace", "os.rename", "shutil", "os.remove", "os.unlink", ".unlink(", ".rmdir(", "rmtree",
                      "execute_move", "plan_move", "LocalModelClient", "complete("):
        assert forbidden not in text, forbidden


# --------------------------------------------------------------------------- found by the review of this PR
def test_an_id_a_spreadsheet_rewrote_is_counted_and_never_printed(lib, capsys):
    three_books(lib)
    capsys.readouterr()
    lib.edit("Winter Tale Here.pdf", decision="approve", row_id=f"{SENTINEL} C:\\secret\\name")
    assert lib.run("decide")[0] == 1
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and "unknown_row=1" in seen.out


@pytest.mark.parametrize("extra_group", [True, False])
def test_approve_is_refused_while_the_sheet_holds_a_cell_under_a_rewritten_id(lib, capsys, extra_group):
    three_books(lib)
    lib.edit("Winter Tale Here.pdf", decision="approve", row_id="U-1.23E+11")
    code, _ = lib.run("approve", *([lib.codes()[SECTION]] if True else []), extra=(SECTION,) if extra_group else ())
    assert code == 2 and lib.record() == []
    assert "run decide first" in capsys.readouterr().out


def test_a_leave_out_that_is_not_a_row_stops_before_anything_is_asked(lib, capsys):
    three_books(lib)
    code, asked = lib.run("approve", extra=(SECTION, "--leave-out", "U-000000000000"))
    assert code == 2 and asked == [] and lib.record() == []
    assert "U-000000000000" not in capsys.readouterr().out


def test_a_typed_name_and_a_row_approved_as_shown_never_take_one_file_name(lib):
    lib.file("_Needs_Review/Aaa Tale Here.pdf", answer("Aaa Tale"), content=b"a")
    lib.file("_Needs_Review/Zzz Tale Here.pdf", answer("Zzz Tale"), content=b"z")
    got = lib.build()
    # each row is typed to take the name the other one is shown with
    lib.edit("Aaa Tale Here.pdf", decision="approve", name="Writer, Ann - Zzz Tale")
    lib.edit("Zzz Tale Here.pdf", decision="approve")
    lib.run("decide", "yes")
    names = [e["name"].casefold() for e in lib.record()]
    assert len(names) == len(set(names))
    got2 = lib.by_row()
    assert got2[got["Aaa Tale Here.pdf"]["row_id"]]["name"].startswith("Writer, Ann - Zzz Tale")


def test_a_row_whose_source_is_not_available_cannot_be_approved(lib, capsys, monkeypatch):
    import dataclasses
    from book_filer import intake_rows as ir
    three_books(lib)
    real = intake_decide.take_snapshot

    def vanished(*a, **k):
        snap = real(*a, **k)
        snap.rows = {i: dataclasses.replace(r, state=ir.STATE_MISSING) for i, r in snap.rows.items()}
        return snap

    monkeypatch.setattr(intake_decide, "take_snapshot", vanished)
    lib.edit("Winter Tale Here.pdf", decision="approve")
    lib.edit("Summer Story Here.pdf", decision="skip")
    assert lib.run("decide", "yes")[0] == 1
    assert reasons(capsys) == {"source_not_available": 1} and [e["action"] for e in lib.record()] == ["skip"]


def test_two_lines_for_one_row_are_both_rejected(lib, capsys):
    import csv as csvmod
    three_books(lib)
    path = lib.review / sheet.SHEET_FILE
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csvmod.DictReader(fh))
    first = next(r for r in rows if r["file"] == "Winter Tale Here.pdf")
    first["decision"] = "approve"
    rows.append({**first, "decision": "skip"})
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csvmod.DictWriter(fh, fieldnames=sheet.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    assert lib.run("decide")[0] == 1 and lib.record() == []
    assert reasons(capsys) == {"duplicate_line": 2}


def test_a_void_decision_whose_old_cell_is_still_in_the_sheet_is_not_a_typed_line(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    row_id = lib.build()["Winter Tale Here.pdf"]["row_id"]
    lib.decide(row_id, folder=str(lib.w.lib), name="x.pdf", route="book")
    assert lib.go("sheet") == 0                                     # the sheet now shows "approve", as written by the build
    lib.journal({"state": "skip", "seq": 0, "row_id": row_id, "decision": 1, "outcome": "void", "reason": "destination taken"})
    capsys.readouterr()
    assert lib.run("decide")[0] == 0
    assert "nothing typed" in capsys.readouterr().out
