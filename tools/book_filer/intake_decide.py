"""EB-402 Unit 6: record Joe's decisions, once, by him, at a console, against the sheet as it stands.

Two commands. ``decide`` imports the cells Joe typed into sheet lines. ``approve`` takes a group of rows
that need no decision of their own, by the group's code from the legend. Both only append to the
decision record (``intake_state.append_entries``); neither moves, renames or deletes a file, and
neither calls the model.

What ties a decision to the sheet: a line's token (from the row's id, its content hash and what the
line shows) and a group's code. Both are recomputed from the files as they are now, so a decision made
from a sheet that has since changed is rejected. A token or a code shows that nothing changed since the
sheet was written. It does not show that a row was read.

Every entry's folder and name come from ``intake_dest.destination``, the call the sheet makes, so the
name recorded is the name the sheet showed. The console shows counts, group names, row ids and reason
codes. A file name, a title, a quote or the text of an exception never reaches it.
"""
from __future__ import annotations

import os
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import intake_dest as dest
from . import intake_rows as ir
from . import intake_sheet as sheet
from . import intake_state as st
from . import pilot_key as pk
from . import pilot_run as pr
from .card import SHELF_SEP, _author_sort
from .cardstore import CardStore
from .cli_common import ExitCode, RowFault
from .intake_assess import card_sets
from .taxonomy import Taxonomy

# Reason codes. Fixed text only: these are what the console prints.
R_STALE = "stale"
R_UNKNOWN_ROW = "unknown_row"
R_MOVED = "moved"
R_NO_DECISION = "no_decision"
R_BAD_DECISION = "bad_decision"
R_LOST_CHARACTER = "lost_character"
R_UNKNOWN_SHELF = "unknown_shelf"
R_NEEDS_SHELF = "needs_shelf"
R_FRAGMENT = "fragment_only_skip"
R_COPY_SHELF = "copy_takes_no_shelf"
R_COPY_NAME = "copy_takes_no_name"
R_COPY_DOCUMENT = "copy_is_not_a_document"
R_DOCUMENT_TEXT = "document_takes_no_shelf_or_name"
R_SKIP_TEXT = "skip_takes_nothing"
R_SOURCE = "source_not_available"
R_NAME = "name_not_usable"
R_TOO_LONG = "path_too_long"
R_OUTSIDE = "outside_its_folder"
R_REFUSED = "destination_refused"
R_NAME_TAKEN = "name_taken"
R_DUPLICATE_LINE = "duplicate_line"

_REFUSALS = {dest.REFUSED_BAD_NAME: R_NAME, dest.REFUSED_TOO_LONG: R_TOO_LONG, dest.REFUSED_OUTSIDE: R_OUTSIDE}
_LOST = "\ufffd"  # what decoding a spreadsheet's legacy code page leaves where it lost a character

OUT_OF_DATE = "sheet out of date"
HOW_TYPED = "typed"
HOW_GROUP = "group"


def _claim(folder: Path | str, name: str) -> tuple[str, str]:
    return str(folder).casefold(), name.casefold()


class _Listing:
    """The names in a destination folder, without regard to case. Listed once."""

    def __init__(self) -> None:
        self.cache: dict[str, set[str]] = {}

    def holds(self, folder: Path, name: str) -> bool:
        key = str(folder).casefold()
        if key not in self.cache:
            try:
                self.cache[key] = {n.casefold() for n in os.listdir(folder)}
            except (FileNotFoundError, NotADirectoryError):
                self.cache[key] = set()
        return name.casefold() in self.cache[key]


@dataclass(frozen=True)
class Rejected:
    row_id: str
    reason: str


@dataclass
class Snapshot:
    """The sheet as it would be written now, and what is needed to say where each row would go."""
    built: sheet.Built
    rows: dict[str, ir.Row]
    lines: dict[str, dict]
    cards: dict[str, "sheet._Card"]
    routes: dict[str, str]
    states: dict[str, st.RowState]
    taxonomy: Taxonomy
    roots: dest.Roots
    review_dir: Path
    listing: _Listing
    claims: dict[str, tuple[str, str]]  # row id -> the folder and name its decision holds


def take_snapshot(rows: ir.RowSet, *, taxonomy: Taxonomy, roots: dest.Roots, review_dir: Path, entries: list,
                  ignore_check: Callable[[Path], bool] | None, forbidden_roots: list[Path]) -> Snapshot:
    built = sheet.build(rows, taxonomy=taxonomy, roots=roots, review_dir=review_dir, entries=entries,
                        ignore_check=ignore_check, forbidden_roots=forbidden_roots)
    states = st.row_states(review_dir)
    sets = [(s, pr.all_states(s.state_dir)) for s in card_sets(review_dir)]
    stores: dict[Path, CardStore] = {}

    def store_for(card_set) -> CardStore:
        if card_set.folder not in stores:
            stores[card_set.folder] = CardStore(card_set.folder, ignore_check=ignore_check,
                                                forbidden_roots=forbidden_roots)
        return stores[card_set.folder]

    by_id = {r.row_id: r for r in rows.rows}
    lines = {x["row_id"]: x for x in built.lines}
    cards, routes = {}, {}
    for row_id in lines:
        row = by_id[row_id]
        cards[row_id] = sheet._find_card(row, sets, entries, taxonomy, store_for)  # noqa: SLF001 - same package
        routes[row_id] = sheet._route_of(row, cards[row_id])  # noqa: SLF001
    claims = {row_id: _claim(s.decision["folder"], s.decision["name"])
              for row_id, s in states.items() if s.status == st.DECIDED and s.decision}
    return Snapshot(built=built, rows=by_id, lines=lines, cards=cards, routes=routes, states=states,
                    taxonomy=taxonomy, roots=roots, review_dir=Path(review_dir), listing=_Listing(), claims=claims)


# =========================================================================== destinations
def resolve_shelf(text: str, taxonomy: Taxonomy) -> tuple[str, str] | None:
    """A shelf by its code from the legend (K01a) or in full ("Section | Subcategory")."""
    shelves = sheet.shelf_codes(taxonomy)
    wanted = text.strip()
    if not wanted:
        return None
    full = shelves.get(wanted[:1].upper() + wanted[1:3] + wanted[3:].lower()) if wanted[:1].upper() == "K" else None
    if full is None:
        folded = " ".join(wanted.casefold().replace(SHELF_SEP.strip(), " | ").split())
        full = next((v for v in shelves.values() if " ".join(v.casefold().split()) == folded), None)
    if full is None:
        return None
    section, _, sub = full.partition(SHELF_SEP)
    return section, sub


def _destination(snap: Snapshot, row: ir.Row, route: str, *, shelf: tuple[str, str] | None,
                 typed_name: str, as_shown: bool) -> dest.Destination:
    """Where the row would go. ``as_shown`` asks for exactly what the sheet showed: the name is marked when,
    and only when, the line carries the flag. Otherwise the folders and the other decisions are consulted."""
    line = snap.lines[row.row_id]
    card = snap.cards[row.row_id].card
    others = {claim for row_id, claim in snap.claims.items() if row_id != row.row_id}
    if as_shown:
        marked = dest.FLAG_IN_USE in line["flags"].split("; ")

        def taken(folder: Path, name: str) -> bool:
            return marked
    else:
        def taken(folder: Path, name: str) -> bool:
            return _claim(folder, name) in others or snap.listing.holds(folder, name)

    common = {"roots": snap.roots, "content_hash": row.content_hash, "ext": row.path.suffix, "taken": taken}
    if route == dest.ROUTE_DUPLICATE:
        return dest.destination(route, relative=row.path.relative_to(row.source_root).as_posix(), **common)
    if route == dest.ROUTE_DOCUMENT:
        return dest.destination(route, name=row.path.stem, **common)
    if shelf is None:
        return dest.Destination(refusal=dest.REFUSED_BAD_NAME)
    if typed_name:
        return dest.destination(route, shelf=shelf, name=typed_name, typed=True, **common)
    author = _author_sort(card["authors"][0]) if card and card.get("authors") else ""
    if card and card.get("title"):
        return dest.destination(route, shelf=shelf, author=author, title=card["title"], year=card.get("year"), **common)
    return dest.destination(route, shelf=shelf, author=author, name=row.path.stem, **common)


def _shown_shelf(snap: Snapshot, row_id: str) -> tuple[str, str] | None:
    card = snap.cards[row_id].card
    return tuple(card["shelf"]) if card and card.get("shelf") else None  # type: ignore[return-value]


def _entry(snap: Snapshot, row: ir.Row, *, action: str, route: str = "", shelf: tuple[str, str] | None = None,
           target: dest.Destination | None = None, how: str, corrected: tuple[str, ...] = (),
           typed_shelf: str = "", typed_name: str, now: float) -> dict:
    line = snap.lines[row.row_id]
    entry = {
        "row_id": row.row_id, "action": action, "content_hash": row.content_hash, "token": line["token"],
        "flags": [f for f in line["flags"].split("; ") if f], "how": how, "corrected": list(corrected),
        "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
    }
    if action != st.ACTION_SKIP:
        entry.update(route=route, shelf=SHELF_SEP.join(shelf) if shelf else "", name=target.name,
                     folder=str(target.folder), typed_shelf=typed_shelf, typed_name=typed_name)
    return entry


# =========================================================================== one typed line
def typed_lines(snap: Snapshot, review_dir: Path) -> list[dict]:
    """The lines of the sheet on disk where Joe typed something that the record does not already hold."""
    path = Path(review_dir) / sheet.SHEET_FILE
    if not path.exists():
        return []
    on_disk = sheet.read_sheet(path)
    written = pk.read_json(Path(review_dir) / sheet.WRITTEN_FILE, {})  # what the last build put there
    out = []
    for line in on_disk:
        cells = [line[c] for c in sheet.JOE_COLUMNS]
        current = snap.lines.get(line["row_id"])
        recorded = [current[c] for c in sheet.JOE_COLUMNS] if current else ["", "", ""]
        if any(cells) and cells != recorded and cells != written.get(line["row_id"], ["", "", ""]):
            out.append(line)
    return out


def judge_line(snap: Snapshot, typed: dict, now: float) -> dict | Rejected:
    """The entry for one typed line, or the reason it is rejected."""
    row_id = typed["row_id"]
    state = snap.states.get(row_id)
    if state is not None and state.status == st.MOVED:
        return Rejected(row_id, R_MOVED)
    line, row = snap.lines.get(row_id), snap.rows.get(row_id)
    if line is None or row is None:
        return Rejected(row_id, R_UNKNOWN_ROW)
    if typed["token"] != line["token"]:
        return Rejected(row_id, R_STALE)

    decision, shelf_cell, name_cell = (typed[c].strip() for c in sheet.JOE_COLUMNS)
    if _LOST in decision + shelf_cell + name_cell:
        return Rejected(row_id, R_LOST_CHARACTER)
    if not decision:
        return Rejected(row_id, R_NO_DECISION)
    action = decision.casefold()
    if action not in (st.ACTION_APPROVE, st.ACTION_SKIP, st.ACTION_DOCUMENT):
        return Rejected(row_id, R_BAD_DECISION)

    if action == st.ACTION_SKIP:
        if shelf_cell or name_cell:
            return Rejected(row_id, R_SKIP_TEXT)
        return _entry(snap, row, action=action, how=HOW_TYPED, typed_name="", now=now)

    if ir.FLAG_FRAGMENT in row.flags:
        return Rejected(row_id, R_FRAGMENT)
    if row.state != ir.STATE_LISTED:
        return Rejected(row_id, R_SOURCE)

    shown_route = snap.routes[row_id]
    shelf = None
    if ir.FLAG_SHELVED_COPY in row.flags:
        if shelf_cell:
            return Rejected(row_id, R_COPY_SHELF)
        if name_cell:
            return Rejected(row_id, R_COPY_NAME)
        if action == st.ACTION_DOCUMENT:
            return Rejected(row_id, R_COPY_DOCUMENT)
        route = dest.ROUTE_DUPLICATE
    elif action == st.ACTION_DOCUMENT:
        if shelf_cell or name_cell:
            return Rejected(row_id, R_DOCUMENT_TEXT)
        route = dest.ROUTE_DOCUMENT
    elif shelf_cell:
        shelf = resolve_shelf(shelf_cell, snap.taxonomy)
        if shelf is None:
            return Rejected(row_id, R_UNKNOWN_SHELF)
        route = dest.ROUTE_BOOK
    else:
        route = shown_route  # a book or a document: a copy was dealt with above
        if not route:
            return Rejected(row_id, R_NEEDS_SHELF)
        if route == dest.ROUTE_DOCUMENT and name_cell:
            return Rejected(row_id, R_DOCUMENT_TEXT)
        if route == dest.ROUTE_BOOK:
            shelf = _shown_shelf(snap, row_id)

    corrected = tuple(c for c, text in (("shelf", shelf_cell), ("name", name_cell)) if text)
    as_shown = not corrected and route == shown_route
    target = _destination(snap, row, route, shelf=shelf, typed_name=name_cell, as_shown=as_shown)
    if target.refusal:
        return Rejected(row_id, _REFUSALS.get(target.refusal, R_REFUSED))
    if as_shown and sheet.safe_cell(target.name) != line["name_on_disk"]:
        return Rejected(row_id, R_STALE)  # the files differ from the sheet's own line
    if as_shown and _claim(target.folder, target.name) in {c for r, c in snap.claims.items() if r != row_id}:
        return Rejected(row_id, R_NAME_TAKEN)  # another decision of this record or run holds the shown name
    final_action = st.ACTION_DOCUMENT if route == dest.ROUTE_DOCUMENT else st.ACTION_APPROVE
    return _entry(snap, row, action=final_action, route=route, shelf=shelf, target=target, how=HOW_TYPED,
                  corrected=corrected, typed_shelf=shelf_cell, typed_name=name_cell, now=now)


def judge_group_row(snap: Snapshot, row_id: str, now: float) -> dict | Rejected:
    """The entry for a row a group code takes: the name and shelf the sheet showed."""
    row, line = snap.rows[row_id], snap.lines[row_id]
    route = snap.routes[row_id]
    shelf = _shown_shelf(snap, row_id) if route == dest.ROUTE_BOOK else None
    target = _destination(snap, row, route, shelf=shelf, typed_name="", as_shown=True)
    if target.refusal or sheet.safe_cell(target.name) != line["name_on_disk"]:
        return Rejected(row_id, R_STALE)  # the files differ from the sheet's own line
    if _claim(target.folder, target.name) in {c for r, c in snap.claims.items() if r != row_id}:
        return Rejected(row_id, R_NAME_TAKEN)
    action = st.ACTION_DOCUMENT if route == dest.ROUTE_DOCUMENT else st.ACTION_APPROVE
    return _entry(snap, row, action=action, route=route, shelf=shelf, target=target, how=HOW_GROUP,
                  typed_name="", now=now)


# =========================================================================== commands
Rebuild = Callable[[], str]  # "" when the sheet was rebuilt, otherwise a fixed reason


def _need_console(name: str, console: Callable[[], bool], out: Callable[[str], None]) -> bool:
    if console():
        return True
    out(f"{name}: FAIL needs a console; nothing was read and nothing was recorded")
    return False


def _report_gap(review_dir: Path, name: str, out: Callable[[str], None]) -> None:
    missing = st.numbers_missing(review_dir)
    if missing:
        out(f"{name}: WARN the decision record has a gap in its numbers ({len(missing)} missing)")


def _recorded(name: str, entries: list[dict], out: Callable[[str], None]) -> None:
    kinds = Counter(e["action"] for e in entries)
    out(f"{name}: recorded={len(entries)} " + " ".join(f"{a}={kinds.get(a, 0)}" for a in (
        st.ACTION_APPROVE, st.ACTION_DOCUMENT, st.ACTION_SKIP)) + f" corrected={sum(1 for e in entries if e['corrected'])}")


def _finish(name: str, rebuild: Rebuild, out: Callable[[str], None]) -> int:
    reason = rebuild()
    if reason:
        out(f"{name}: {reason}; the record is complete and was not rolled back")
        return ExitCode.WARN
    out(f"{name}: sheet rebuilt")
    return ExitCode.OK


def run_decide(*, snapshot: Callable[[], Snapshot], review_dir: Path, console: Callable[[], bool],
               ask: Callable[[str], str], now: Callable[[], float], rebuild: Rebuild,
               out: Callable[[str], None]) -> int:
    if not _need_console("decide", console, out):
        return ExitCode.FAIL
    snap = snapshot()
    try:
        typed = typed_lines(snap, review_dir)
    except sheet.SheetError as exc:
        out(f"decide: FAIL {exc.reason}")
        return ExitCode.FAIL
    except PermissionError:
        out("decide: FAIL the sheet cannot be read")
        return ExitCode.FAIL
    good: list[dict] = []
    bad: list[Rejected] = []
    stamp = now()
    seen = Counter(line["row_id"] for line in typed)
    for line in typed:
        if seen[line["row_id"]] > 1:  # two lines for one row: which one was meant cannot be said
            bad.append(Rejected(line["row_id"], R_DUPLICATE_LINE))
            continue
        try:
            judged = judge_line(snap, line, stamp)
        except Exception as exc:  # noqa: BLE001 - only the class and the row id may be printed
            raise RowFault(line["row_id"] if line["row_id"] in snap.lines else "unknown", exc) from None
        if isinstance(judged, Rejected):
            bad.append(judged)
        else:
            good.append(judged)
            if "folder" in judged:  # a later line of this run must see the name this one takes
                snap.claims[judged["row_id"]] = _claim(judged["folder"], judged["name"])
    out(f"decide: typed={len(typed)} good={len(good)} rejected={len(bad)}")
    reasons = Counter(b.reason for b in bad)
    for reason, count in sorted(reasons.items()):
        # an id the sheet carries that this tool never issued (a spreadsheet rewrote it) is text from outside
        ids = sorted({b.row_id for b in bad if b.reason == reason and b.row_id in snap.lines})
        out(f"decide: rejected {reason}={count}: " + " ".join(ids))
    if not typed:
        out("decide: nothing typed in the sheet that the record does not hold")
        return ExitCode.OK
    if not good:
        out("decide: nothing recorded; the rejected lines stay in the sheet")
        return ExitCode.WARN
    if ask(f"decide: record {len(good)} lines? type yes: ").strip().lower() != "yes":
        out("decide: nothing was recorded")
        return ExitCode.FAIL
    _report_gap(review_dir, "decide", out)
    numbered = st.append_entries(review_dir, good)
    _recorded("decide", numbered, out)
    return _finish("decide", rebuild, out)


def run_approve(*, snapshot: Callable[[], Snapshot], review_dir: Path, group: str | None, leave_out: list[str],
                console: Callable[[], bool], ask: Callable[[str], str], now: Callable[[], float],
                rebuild: Rebuild, out: Callable[[str], None]) -> int:
    if not _need_console("approve", console, out):
        return ExitCode.FAIL
    snap = snapshot()
    built = snap.built
    if group is not None:
        match = next((g for g in built.codes if g.casefold() == group.strip().casefold()), None)
        if match is None:
            out("approve: FAIL no such group; the groups are those with a code in the legend")
            return ExitCode.FAIL
        groups = [match]
    else:
        groups = [g for g in built.codes if built.takes[g]]
        if not groups:
            out("approve: no group has rows that need no decision of their own")
            return ExitCode.OK

    try:
        unimported = sheet.unimported_rows(review_dir, built)
    except (sheet.SheetError, PermissionError) as exc:
        out("approve: FAIL " + (exc.reason if isinstance(exc, sheet.SheetError) else "the sheet cannot be read"))
        return ExitCode.FAIL

    left_out = set(leave_out)
    if left_out - set(snap.lines):
        out(f"approve: FAIL {len(left_out - set(snap.lines))} of the rows to leave out are not rows of the sheet; "
            "nothing was asked or recorded")
        return ExitCode.FAIL
    stamp, failed = now(), False
    chosen: list[dict] = []
    for name in groups:
        members = {x["row_id"] for x in built.lines if x["group"] == name}
        # a row id a spreadsheet rewrote cannot be placed in a group, so it counts against every group
        if any(r in members or r not in snap.lines for r in unimported):
            out(f"approve: refused {name}: cells you typed are not recorded; run decide first")
            failed = True
            continue
        rows = [r for r in built.takes[name] if r not in left_out]
        if not rows:
            continue
        answer = ask(f"approve: code for {name} ({len(rows)} rows, {len(built.takes[name]) - len(rows)} left out): ")
        if not answer.strip():
            out(f"approve: passed over {name}")
            continue
        if answer.strip() != built.codes[name]:
            out(f"approve: wrong code for {name}; nothing recorded for it")
            failed = True
            continue
        judged = []
        for row_id in rows:
            try:
                judged.append(judge_group_row(snap, row_id, stamp))
            except Exception as exc:  # noqa: BLE001
                raise RowFault(row_id, exc) from None
        refused = [j for j in judged if isinstance(j, Rejected)]
        if refused:  # a group is taken whole or not at all
            for reason, count in sorted(Counter(j.reason for j in refused).items()):
                out(f"approve: refused {name}: {reason}={count}: " + " ".join(sorted(j.row_id for j in refused if j.reason == reason)))
            failed = True
            continue
        chosen.extend(judged)
        for entry in judged:
            snap.claims[entry["row_id"]] = _claim(entry["folder"], entry["name"])
        out(f"approve: accepted {name}: rows={len(rows)}")
    if chosen:
        _report_gap(review_dir, "approve", out)
        numbered = st.append_entries(review_dir, chosen)
        _recorded("approve", numbered, out)
        code = _finish("approve", rebuild, out)
        return ExitCode.FAIL if failed else code
    out("approve: nothing was recorded")
    return ExitCode.FAIL if failed else ExitCode.OK
