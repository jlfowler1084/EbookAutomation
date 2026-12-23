"""EB-494: what tools/text_layer_bench.py takes from a second set: its judging files, its ticket, its kinds of book, and
the failures after which one more run counts. The first set (EB-420) says none of this and behaves as before."""
from __future__ import annotations

import json

import pytest

from test_text_layer_bench import PASSAGE_TEXT, RunWorld, book_html, measures_of, tlb

pymupdf = pytest.importorskip("pymupdf")

FILES = ["hidden_layer_judge.py", "text_layer_judge.py"]


def second_world(tmp_path) -> RunWorld:
    w = RunWorld(tmp_path)
    w.add("F1", "one_font", 24)
    w.write_books()
    w.write_reference("F1")
    w.transcribe("F1", text=PASSAGE_TEXT)
    assert w.run("draw")[0] == 0
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    data.update(schema=tlb.SECOND_SET_SCHEMA, ticket="EB-494", judging_code=FILES,
                second_run_after=["timeout", "identity_unreadable"], code_sha256=tlb.judging_code_sha256(FILES))
    tlb.write_json(w.set_path, data)
    return w


def test_the_digest_covers_every_judging_file_the_set_names(tmp_path):
    w = second_world(tmp_path)
    data, _ = tlb.load_set(w.set_path)
    assert tlb.set_code_sha256(data) == data["code_sha256"] != tlb.judging_code_sha256()


def test_a_set_without_judging_files_keeps_the_first_digest():
    assert tlb.set_code_sha256({}) == tlb.judging_code_sha256() == tlb.judging_code_sha256(["text_layer_judge.py"])


def test_freezing_a_second_set_seals_all_its_judging_files(tmp_path):
    w = second_world(tmp_path)
    assert w.run("draw", "--freeze", "--force")[0] == 0
    assert json.loads(w.set_path.read_text(encoding="utf-8"))["code_sha256"] == tlb.judging_code_sha256(FILES)


def test_a_run_carries_the_ticket_and_counts_for_a_kind_of_layer(tmp_path):
    w = second_world(tmp_path)
    assert w.run("run", "--arm", "text", "--book", "F1")[0] == 0
    (rec,) = w.records("F1", "text")
    assert rec["ticket"] == "EB-494" and rec["role"] == "one_font" and rec["scored"] is True
    assert rec["judging_code_sha256"] == tlb.judging_code_sha256(FILES)


def test_a_second_set_must_be_frozen_before_a_scored_run(tmp_path, capsys):
    w = second_world(tmp_path)
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    tlb.write_json(w.set_path, {**data, "code_sha256": None})
    code, line = w.run("run", "--arm", "text", "--book", "F1", capsys=capsys)
    assert code == 3 and line["reason"] == "not_frozen" and w.child.commands == []


@pytest.mark.parametrize("first, counts", [("timeout", True), ("crash", False)])
def test_one_more_run_counts_after_a_timeout_and_not_after_a_failure_of_the_book(tmp_path, first, counts):
    w = second_world(tmp_path)
    w.child.html = {"text": book_html(), "ocr": book_html()}
    if first == "timeout":
        w.child.timed_out = True
    else:
        w.child.returncode = 1
    w.run("run", "--arm", "text", "--book", "F1")
    w.child.timed_out, w.child.returncode = False, 0
    w.run("run", "--arm", "text", "--book", "F1", "--again")
    one, two = w.records("F1", "text")
    assert one["scored"] is True and one["code"] is not None  # the first record is never rewritten
    assert (two["scored"], two["counts_for_attempt"]) == ((True, 1) if counts else (False, None))
    w.run("measure", "--book", "F1")
    m = measures_of(w, "F1")
    assert m["records"]["text"]["attempt"] == (2 if counts else 1)
    assert [r["attempt"] for r in m["listed"]["text"]] == ([1] if counts else [2])
    assert (m["routes"]["text"]["E"] == 0.0) is counts and m["ticket"] == "EB-494"


def test_a_third_run_never_counts(tmp_path):
    w = second_world(tmp_path)
    w.child.timed_out = True
    w.run("run", "--arm", "text", "--book", "F1")
    w.run("run", "--arm", "text", "--book", "F1", "--again")
    w.child.timed_out = False
    w.run("run", "--arm", "text", "--book", "F1", "--again")
    w.run("measure", "--book", "F1")
    assert measures_of(w, "F1")["routes"]["text"]["code"] == "timeout"
    assert [r["scored"] for r in w.records("F1", "text")] == [True, True, False]


def test_a_machine_that_went_away_allows_one_more_run():
    after = ["timeout", "identity_unreadable"]
    assert tlb.second_run_counts({"second_run_after": after}, "identity_unreadable:tunnel")
    assert not tlb.second_run_counts({"second_run_after": after}, "ocr_not_ok:failed")
    assert not tlb.second_run_counts({"second_run_after": after}, None)
    assert not tlb.second_run_counts({}, "timeout")


def test_in_the_first_set_a_second_run_after_a_timeout_is_still_only_listed(tmp_path):
    w = RunWorld(tmp_path)
    w.add("P1", "problem", 24)
    w.write_books()
    w.write_reference("P1")
    w.transcribe("P1", text=PASSAGE_TEXT)
    assert w.run("draw")[0] == 0 and w.run("draw", "--freeze")[0] == 0
    w.child.timed_out = True
    w.run("run", "--arm", "text", "--book", "P1")
    w.child.timed_out = False
    w.run("run", "--arm", "text", "--book", "P1", "--again")
    w.run("measure", "--book", "P1")
    assert measures_of(w)["routes"]["text"]["code"] == "timeout"
    assert [r["scored"] for r in w.records("P1", "text")] == [True, False]
