"""EB-402 Unit 5: where a row is now, from the decision record and the journals."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import intake_state as st  # noqa: E402


def decisions(review, *entries, torn=""):
    review.mkdir(parents=True, exist_ok=True)
    (review / st.DECISIONS_FILE).write_text("".join(json.dumps(e) + "\n" for e in entries) + torn, encoding="utf-8")


def journal(review, batch, *records):
    folder = review / st.BATCHES_DIR / batch
    folder.mkdir(parents=True, exist_ok=True)
    (folder / st.JOURNAL_FILE).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def entry(n, row="U-a", action=st.ACTION_APPROVE, **extra):
    return {"n": n, "row_id": row, "action": action, **extra}


def record(state, row="U-a", decision=1, **extra):
    return {"state": state, "seq": 0, "row_id": row, "decision": decision, **extra}


def test_no_record_means_no_row_is_decided(tmp_path):
    assert st.row_states(tmp_path / "review") == {}


def test_the_latest_entry_decides_and_a_torn_last_line_is_left_out(tmp_path):
    decisions(tmp_path, entry(1), entry(2, action=st.ACTION_SKIP), entry(3, row="U-b"), torn='{"n": 4, "ro')
    got = st.row_states(tmp_path)
    assert (got["U-a"].status, got["U-b"].status) == (st.SKIPPED, st.DECIDED)


def test_a_broken_whole_line_is_an_error_that_names_the_file_only(tmp_path):
    decisions(tmp_path, entry(1), torn="SENTINEL not json\n")
    with pytest.raises(st.StateError) as caught:
        st.row_states(tmp_path)
    assert "SENTINEL" not in str(caught.value) and st.DECISIONS_FILE in str(caught.value)


def test_a_commit_makes_a_row_moved_and_an_undo_entry_opens_it(tmp_path):
    decisions(tmp_path, entry(1))
    journal(tmp_path, "b1", record("intent", src="from.pdf", dst="to.pdf"), record("commit"))
    moved = st.row_states(tmp_path)["U-a"]
    assert (moved.status, moved.batch, moved.src, moved.dst) == (st.MOVED, "b1", "from.pdf", "to.pdf")
    decisions(tmp_path, entry(1), entry(2, action=st.ACTION_UNDONE))
    assert st.row_states(tmp_path)["U-a"].status == st.OPEN


def test_a_void_skip_opens_the_row_with_its_reason_and_a_retry_does_not(tmp_path):
    decisions(tmp_path, entry(1), entry(2, row="U-b"))
    journal(tmp_path, "b1", record("skip", outcome="void", reason="destination taken"),
            record("skip", row="U-b", decision=2, outcome="retry", reason="file in use"))
    got = st.row_states(tmp_path)
    assert (got["U-a"].status, got["U-a"].void_reason) == (st.OPEN, "destination taken")
    assert got["U-b"].status == st.DECIDED


def test_a_void_of_an_earlier_decision_does_not_cancel_a_later_one(tmp_path):
    decisions(tmp_path, entry(1), entry(2))
    journal(tmp_path, "b1", record("skip", decision=1, outcome="void", reason="source changed"))
    assert st.row_states(tmp_path)["U-a"].status == st.DECIDED


@pytest.mark.parametrize("action, status", [(st.ACTION_APPROVE, st.DECIDED), (st.ACTION_SKIP, st.SKIPPED)])
def test_a_decision_made_after_an_undo_is_not_read_as_moved(tmp_path, action, status):
    decisions(tmp_path, entry(1), entry(2, action=st.ACTION_UNDONE), entry(3, action=action))
    journal(tmp_path, "b1", record("intent", src="from.pdf", dst="to.pdf"), record("commit"))
    assert st.row_states(tmp_path)["U-a"].status == status
