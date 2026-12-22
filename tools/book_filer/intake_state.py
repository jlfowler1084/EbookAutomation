"""EB-402 Unit 5: the decision record's format, and the one answer to "where is this row now".

The decision record is append-only, one JSON object a line, with a running number on every entry. Each
batch has its own journal. The journals are only read here. The record is written by ``decide`` and
``approve`` (Unit 6) through ``append_entries``; a missing record means no row is decided.

An entry: ``n``, ``row_id``, ``action``, and for an approval ``content_hash``, ``route``, ``shelf``,
``name``, ``folder``, ``token``, ``flags``, ``how``, ``corrected``, ``typed_shelf``, ``typed_name``,
``time``. A journal record: ``state`` (intent, commit, skip), ``seq``, ``row_id``, ``decision`` (the
entry's number), and for intent ``src`` and ``dst``, for skip ``outcome`` (void, retry) and ``reason``.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

DECISIONS_FILE = "decisions.jsonl"
BATCHES_DIR = "batches"
JOURNAL_FILE = "journal.jsonl"

ACTION_APPROVE = "approve"
ACTION_SKIP = "skip"
ACTION_DOCUMENT = "document"
ACTION_UNDONE = "undone"

OPEN = "open"
DECIDED = "decided"
SKIPPED = "skipped"
MOVED = "moved"


class StateError(RuntimeError):
    """A record that cannot be read. The reason names the file's role, never its content."""


@dataclass(frozen=True)
class RowState:
    status: str = OPEN
    decision: dict | None = None
    batch: str = ""
    src: str = ""
    dst: str = ""
    void_reason: str = ""


def read_jsonl(path: Path) -> list[dict]:
    """Every whole line. A last line with no line break is a write that was cut off and is left out."""
    if not path.exists():
        return []
    out: list[dict] = []
    for line in path.read_bytes().split(b"\n")[:-1]:
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except ValueError:
            raise StateError(f"a line of {path.name} cannot be read") from None
        out.append(record)
    return out


def numbers_missing(review_dir: Path) -> list[int]:
    """The numbers below the highest one that no entry carries. A gap means a line was lost."""
    numbers = {entry["n"] for entry in read_jsonl(Path(review_dir) / DECISIONS_FILE)}
    return sorted(set(range(1, max(numbers, default=0) + 1)) - numbers)


def set_aside_torn_tail(review_dir: Path) -> bool:
    """A record that does not end in a line break ends in a write that was cut off. Appending to it would
    glue the next entry onto the torn text and make both unreadable. The torn tail goes to a side file
    (``decisions.torn-N.bin``, never read back) and the record is cut back to its last whole line.
    Returns True when a tail was set aside."""
    review_dir = Path(review_dir)
    path = review_dir / DECISIONS_FILE
    if not path.exists():
        return False
    data = path.read_bytes()
    if not data or data.endswith(b"\n"):
        return False
    cut = data.rfind(b"\n") + 1
    index = 1
    while (review_dir / f"decisions.torn-{index}.bin").exists():
        index += 1
    side = review_dir / f"decisions.torn-{index}.bin"
    with open(side, "xb") as fh:
        fh.write(data[cut:])
        fh.flush()
        os.fsync(fh.fileno())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data[:cut])
    os.replace(tmp, path)
    return True


def append_entries(review_dir: Path, entries: list[dict]) -> list[dict]:
    """Number the entries after the highest number in the record and append them in one write, flushed
    to disk before this returns. A torn tail is set aside first. Returns the numbered entries."""
    review_dir = Path(review_dir)
    review_dir.mkdir(parents=True, exist_ok=True)
    set_aside_torn_tail(review_dir)
    path = review_dir / DECISIONS_FILE
    last = max((entry["n"] for entry in read_jsonl(path)), default=0)
    numbered = [{**entry, "n": last + offset} for offset, entry in enumerate(entries, start=1)]
    if numbered:
        text = "".join(json.dumps(entry, sort_keys=True) + "\n" for entry in numbered)
        with open(path, "ab") as fh:
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
    return numbered


def row_states(review_dir: Path) -> dict[str, RowState]:
    """{row id: state} for every row a decision or a journal speaks of."""
    review_dir = Path(review_dir)
    latest: dict[str, dict] = {}
    undone: dict[str, int] = {}  # row id -> number of its last "undone" entry
    for entry in sorted(read_jsonl(review_dir / DECISIONS_FILE), key=lambda e: e["n"]):
        latest[entry["row_id"]] = entry
        if entry["action"] == ACTION_UNDONE:
            undone[entry["row_id"]] = entry["n"]

    moved: dict[str, tuple[str, str, str, int]] = {}  # row id -> batch, src, dst, decision
    voided: dict[str, tuple[int, str]] = {}
    for journal in sorted((review_dir / BATCHES_DIR).glob(f"*/{JOURNAL_FILE}")):
        intents: dict[str, dict] = {}
        for record in read_jsonl(journal):
            row_id, state = record.get("row_id"), record.get("state")
            if state == "intent":
                intents[row_id] = record
            elif state == "commit":
                intent = intents.get(row_id, {})
                moved[row_id] = (journal.parent.name, intent.get("src", ""), intent.get("dst", ""), record["decision"])
            elif state == "skip" and record.get("outcome") == "void":
                voided[row_id] = (record["decision"], record.get("reason", ""))

    out: dict[str, RowState] = {}
    for row_id in set(latest) | set(moved):
        entry = latest.get(row_id)
        action = entry["action"] if entry else None
        move = moved.get(row_id)
        if move and not undone.get(row_id, 0) > move[3]:
            out[row_id] = RowState(MOVED, entry, batch=move[0], src=move[1], dst=move[2])
        elif action in (ACTION_APPROVE, ACTION_DOCUMENT):
            void = voided.get(row_id)
            if void and void[0] == entry["n"]:
                out[row_id] = RowState(OPEN, void_reason=void[1])
            else:
                out[row_id] = RowState(DECIDED, entry)
        elif action == ACTION_SKIP:
            out[row_id] = RowState(SKIPPED, entry)
        else:
            out[row_id] = RowState(OPEN)
    return out
