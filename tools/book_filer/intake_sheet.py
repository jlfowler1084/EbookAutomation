"""EB-402 Unit 5: the review sheet, its legend and the list of moved rows.

The sheet is a CSV file with three columns for Joe (decision, shelf, name); every other column is
rewritten on each build. The same files give the same bytes. A token on each line and a code for each
group change when what they cover changes, so a later decision can be tied to the sheet it was read
from. The sheet holds file names and text from files; the console never does.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import string
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import intake_dest as dest
from . import intake_registry as reg
from . import intake_rows as ir
from . import intake_sources as src
from . import intake_state as st
from . import pilot_key as pk
from . import pilot_run as pr
from .card import KIND_NON_LIBRARY, NO_FIT, SHELF_SEP, _author_sort, shelf_values
from .cardstore import CardStore
from .classify import classify_name
from .intake_assess import CardSet, card_sets, is_askable, shelf_gone
from .pilot_score import is_shown
from .taxonomy import Taxonomy

SHEET_FILE = "review_sheet.csv"
LEGEND_FILE = "review_legend.txt"
MOVED_FILE = "moved_rows.csv"
WRITTEN_FILE = "sheet_written.json"  # what the last build put in Joe's three columns

JOE_COLUMNS = ("decision", "shelf", "name")
COLUMNS = (
    "row_id", "token", "group", "file", "folder", "format", "size", "kind", "suggested_shelf", "name_on_disk",
    "quote", "unverified_title", "unverified_author", "unverified_year", "flags", "a_decision_would",
    "needs_its_own_decision", *JOE_COLUMNS,
)
MOVED_COLUMNS = ("row_id", "batch", "first_name", "folder", "present_place", "check_result")

GROUP_NO_FIT = "no fit"
GROUP_DOCUMENTS = "non-library documents"
GROUP_DUPLICATES = "duplicates"
GROUP_FRAGMENTS = "fragments"
GROUP_NO_SUGGESTION = "no suggestion"
GROUP_UNREADABLE = "unreadable"
GROUP_NOT_ASSESSED = "not yet assessed"
GROUP_SKIPPED = "skipped"
_LATER_GROUPS = (GROUP_NO_FIT, GROUP_DOCUMENTS, GROUP_DUPLICATES, GROUP_FRAGMENTS, GROUP_NO_SUGGESTION,
                 GROUP_UNREADABLE, GROUP_NOT_ASSESSED, GROUP_SKIPPED)

F_TITLE = "title not found in the text"
F_AUTHOR = "author not found in the text"
F_NO_AUTHOR = "no author"
F_QUOTE = "quote not found in the text"
F_YEAR = "year not found"
F_SERIES = "series not found"
F_DISAGREE = "keyword rules disagree"
F_NO_OPINION = "keyword rules have no opinion"
F_SAME_WORK = "same work as a shelved file"
F_UNMEASURED = "card from a build that was not measured"
F_WITHHELD = "card withheld"
_BLOCKING = frozenset({
    F_TITLE, F_AUTHOR, F_NO_AUTHOR, F_QUOTE, F_DISAGREE, F_SAME_WORK, F_UNMEASURED, reg.SOURCE_NOT_MEASURED,
    ir.FLAG_SAME_BYTES, dest.FLAG_IN_USE, dest.FLAG_SHORTENED,
})

_BLOCKS = {
    dest.ROUTE_BOOK: _BLOCKING,
    dest.ROUTE_DOCUMENT: frozenset({F_UNMEASURED, reg.SOURCE_NOT_MEASURED, ir.FLAG_SAME_BYTES, dest.FLAG_IN_USE}),
    dest.ROUTE_DUPLICATE: frozenset({ir.FLAG_SAME_BYTES, dest.FLAG_IN_USE}),  # and every legacy row, below
}

_INERT_LEAD = ("=", "+", "-", "@", "\t", "\r", "\n")


class SheetError(RuntimeError):
    """The build stopped. ``reason`` is fixed text; ``row_ids`` are safe to print."""

    def __init__(self, reason: str, row_ids: tuple[str, ...] = ()) -> None:
        super().__init__(reason)
        self.reason, self.row_ids = reason, row_ids


@dataclass(frozen=True)
class Built:
    lines: tuple[dict, ...]
    moved: tuple[dict, ...]
    codes: dict[str, str]
    takes: dict[str, tuple[str, ...]]  # group -> the rows its code would take
    withheld: int
    not_measured: int


@dataclass(frozen=True)
class _Card:
    card: dict | None = None  # a card that may be shown
    state: str = ""  # the row's engine state in the set the card or the failure came from
    flags: tuple[str, ...] = ()
    withheld: bool = False


def safe_cell(value: object) -> str:
    """Control and format characters escaped; a cell a spreadsheet would run as a formula made inert."""
    raw = str(value)
    parts = []
    for ch in raw:
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            short = {"\t": "\\t", "\n": "\\n", "\r": "\\r"}.get(ch)
            parts.append(short or (f"\\x{ord(ch):02x}" if ord(ch) < 256 else f"\\u{ord(ch):04x}"))
        else:
            parts.append(ch)
    text = "".join(parts)
    return "'" + text if raw.startswith(_INERT_LEAD) else text


def shelf_codes(taxonomy: Taxonomy) -> dict[str, str]:
    """A short code for every shelf, in taxonomy order: K01a."""
    out: dict[str, str] = {}
    for number, (section, subs) in enumerate(taxonomy.sections.items(), start=1):
        for letter, sub in zip(string.ascii_lowercase, subs):
            out[f"K{number:02d}{letter}"] = f"{section}{SHELF_SEP}{sub}"
    assert len(out) == len(shelf_values(taxonomy)) - 1  # every shelf but "no fit"
    return out


# =========================================================================== cards
def _find_card(row: ir.Row, sets: list[tuple[CardSet, dict]], entries: list[reg.Entry], taxonomy: Taxonomy,
               store_for: Callable[[CardSet], CardStore]) -> _Card:
    """The card to show for a row: a measured one before one that was not measured, never a withheld one."""
    shown: list[tuple[int, str, dict, reg.Standing]] = []
    other_state, withheld = "", False
    for card_set, states in sets:
        record = states.get(row.row_id)
        if record is None:
            continue
        standing = reg.standing_for(entries, card_set.surface, card_set.fingerprint, row.source)
        if record["state"] != pr.ST_ASSESSED:
            other_state = record["state"]
        elif standing.status == reg.DO_NOT_SHOW:
            withheld = True
        else:
            stored = pr._record_by_id(store_for(card_set), record["key"])  # noqa: SLF001 - same package
            if stored is None or shelf_gone(stored["card"], taxonomy):
                continue  # as if never asked: assess asks again
            rank = 0 if standing.status == reg.SHOW else 1
            shown.append((rank, card_set.folder.name, stored, standing))
    if not shown:
        return _Card(state=other_state, withheld=withheld)
    _, _, stored, standing = min(shown, key=lambda s: s[:2])
    flags = list(standing.flags)
    if standing.status == reg.NOT_MEASURED:
        flags.append(F_UNMEASURED)
    return _Card(card=stored["card"], state=pr.ST_ASSESSED, flags=tuple(flags))


def _card_flags(card: dict) -> list[str]:
    found = set(card.get("flags", ()))
    out = []
    if "title_ungrounded" in found:
        out.append(F_TITLE)
    if "author_ungrounded" in found:
        out.append(F_AUTHOR)
    elif not card.get("authors"):
        out.append(F_NO_AUTHOR)
    if "quote_ungrounded" in found:
        out.append(F_QUOTE)
    if found & {"year_implausible", "year_ungrounded"}:
        out.append(F_YEAR)
    if "series_ungrounded" in found:
        out.append(F_SERIES)
    return out


def _unverified(card: dict) -> dict[str, str]:
    """What the model said where the grounding rule removed it. Never used in the suggested name."""
    raw, found = card.get("raw") or {}, set(card.get("flags", ()))
    return {
        "unverified_title": raw.get("title", "") if "title_ungrounded" in found else "",
        "unverified_author": "; ".join(raw.get("authors", [])) if "author_ungrounded" in found else "",
        "unverified_year": raw.get("year", "") if found & {"year_implausible", "year_ungrounded"} else "",
    }


def _keyword_flag(row: ir.Row, card: dict, taxonomy: Taxonomy) -> str:
    verdict = classify_name(row.path.stem, taxonomy, title=card.get("title") or None)
    if verdict.disposition == "review":
        return F_NO_OPINION
    agrees = verdict.disposition == "shelf" and [verdict.section, verdict.subcategory] == list(card["shelf"])
    return "" if agrees else F_DISAGREE


# =========================================================================== same work
def _fold(text: str) -> str:
    base = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in base.casefold() if ch.isalnum())


def _work_of_shelved(stem: str) -> tuple[str, str] | None:
    """(surname, title) from a shelved name "Author - [Series N] Title (Year) [mark]"."""
    author, sep, rest = stem.partition(" - ")
    if not sep:
        return None
    if rest.startswith("["):
        rest = rest.partition("] ")[2]
    while rest.endswith("]") and " [" in rest:
        rest = rest.rpartition(" [")[0]
    head, _, tail = rest.rpartition(" (")
    if head and tail[:4].isdigit() and tail[4:] == ")":
        rest = head
    return _fold(author.partition(",")[0]), _fold(rest)


# =========================================================================== names taken
class _Folders:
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


def _claim(folder: Path | str, name: str) -> tuple[str, str]:
    return str(folder).casefold(), name.casefold()


# =========================================================================== lines
def _route_of(row: ir.Row, found: _Card) -> str:
    if row.state != ir.STATE_LISTED or ir.FLAG_FRAGMENT in row.flags:
        return ""  # a part of a split work takes no decision but skip, even when it is also a copy
    if ir.FLAG_SHELVED_COPY in row.flags:
        return dest.ROUTE_DUPLICATE
    if found.card is None:
        return ""
    if found.card.get("kind") == KIND_NON_LIBRARY:
        return dest.ROUTE_DOCUMENT
    return dest.ROUTE_BOOK if is_shown(found.card) else ""


def _destination(row: ir.Row, route: str, card: dict | None, roots: dest.Roots,
                 taken: Callable[[Path, str], bool]) -> dest.Destination:
    common = {"roots": roots, "content_hash": row.content_hash, "ext": row.path.suffix, "taken": taken}
    if route == dest.ROUTE_DUPLICATE:
        return dest.destination(route, relative=row.path.relative_to(row.source_root).as_posix(), **common)
    if route == dest.ROUTE_DOCUMENT:
        return dest.destination(route, name=row.path.stem, **common)
    author = _author_sort(card["authors"][0]) if card.get("authors") else ""
    if card.get("title"):
        return dest.destination(route, shelf=tuple(card["shelf"]), author=author, title=card["title"],
                                year=card.get("year"), **common)
    return dest.destination(route, shelf=tuple(card["shelf"]), author=author, name=row.path.stem, **common)


def _group(row: ir.Row, found: _Card, state: st.RowState) -> str:
    if state.status == st.SKIPPED:
        return GROUP_SKIPPED
    if row.state != ir.STATE_LISTED:
        return GROUP_UNREADABLE if row.state == ir.STATE_UNREADABLE else GROUP_NO_SUGGESTION
    if ir.FLAG_FRAGMENT in row.flags:
        return GROUP_FRAGMENTS
    if ir.FLAG_SHELVED_COPY in row.flags:
        return GROUP_DUPLICATES
    card = found.card
    if card is not None:
        if card.get("kind") == KIND_NON_LIBRARY:
            return GROUP_DOCUMENTS
        if is_shown(card):
            return card["shelf"][0]
        return GROUP_NO_FIT if card.get("kind") != "cannot_tell" and not card.get("shelf") else GROUP_NO_SUGGESTION
    if found.state in (pr.ST_NO_TEXT, pr.ST_LIMIT):
        return GROUP_UNREADABLE
    if found.withheld or found.state == pr.ST_INVALID or not is_askable(row):
        return GROUP_NO_SUGGESTION
    return GROUP_NOT_ASSESSED


def build(rows: ir.RowSet, *, taxonomy: Taxonomy, roots: dest.Roots, review_dir: Path, entries: list[reg.Entry],
          ignore_check: Callable[[Path], bool] | None = None, forbidden_roots: list[Path] | tuple = ()) -> Built:
    states = st.row_states(review_dir)
    sets = [(s, pr.all_states(s.state_dir)) for s in card_sets(review_dir)]
    folders = _Folders()
    shelved_works = {w for f in rows.shelved if (w := _work_of_shelved(f.path.stem))}

    listed = [r for r in rows.rows if states.get(r.row_id, st.RowState()).status != st.MOVED]
    stores: dict[Path, CardStore] = {}

    def store_for(card_set: CardSet) -> CardStore:
        if card_set.folder not in stores:  # opening one runs a git check
            stores[card_set.folder] = CardStore(card_set.folder, ignore_check=ignore_check,
                                                forbidden_roots=forbidden_roots)
        return stores[card_set.folder]

    found = {r.row_id: _find_card(r, sets, entries, taxonomy, store_for) for r in listed}
    routes = {r.row_id: _route_of(r, found[r.row_id]) for r in listed}

    # Names: first where each row would go with only today's files in the way, then the rows that would
    # meet each other. Rows with the same bytes are not two files with one name.
    decided = {r.row_id: states[r.row_id].decision for r in listed
               if states.get(r.row_id, st.RowState()).status == st.DECIDED}
    claimed = {_claim(e["folder"], e["name"]) for e in decided.values()}
    wanted: dict[tuple[str, str], set[str]] = {}
    for row in listed:
        skipped = states.get(row.row_id, st.RowState()).status == st.SKIPPED
        if routes[row.row_id] and row.row_id not in decided and not skipped:
            first = _destination(row, routes[row.row_id], found[row.row_id].card, roots, folders.holds)
            if not first.refusal:
                wanted.setdefault(_claim(first.folder, first.name), set()).add(row.content_hash)
    shared = {claim for claim, hashes in wanted.items() if len(hashes) > 1}

    def taken(folder: Path, name: str) -> bool:
        claim = _claim(folder, name)
        return claim in claimed or claim in shared or folders.holds(folder, name)

    lines = []
    for row in listed:
        state = states.get(row.row_id, st.RowState())
        lines.append(_line(row, found[row.row_id], routes[row.row_id], state, taxonomy, roots, taken, shelved_works))

    groups = (*taxonomy.sections, *_LATER_GROUPS)
    order = {name: index for index, name in enumerate(groups)}
    lines.sort(key=lambda x: (order[x["group"]], x["_source"], x["folder"].casefold(), x["file"].casefold(), x["row_id"]))

    codes, takes = {}, {}
    for group in (*taxonomy.sections, GROUP_DOCUMENTS, GROUP_DUPLICATES):
        members = [x for x in lines if x["group"] == group]
        codes[group] = "G-" + _digest([group, [(x["row_id"], x["token"]) for x in members]])[:10]
        takes[group] = tuple(x["row_id"] for x in members
                             if x["needs_its_own_decision"] == "no" and not x["decision"])
    return Built(
        lines=tuple(lines), moved=_moved_rows(states, roots.library_root), codes=codes, takes=takes,
        withheld=sum(1 for f in found.values() if f.withheld and f.card is None),
        not_measured=sum(1 for f in found.values() if F_UNMEASURED in f.flags),
    )


def _digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode("ascii")).hexdigest()


def _line(row: ir.Row, found: _Card, route: str, state: st.RowState, taxonomy: Taxonomy, roots: dest.Roots,
          taken: Callable[[Path, str], bool], shelved_works: set[tuple[str, str]]) -> dict:
    card = found.card if ir.FLAG_SHELVED_COPY not in row.flags and ir.FLAG_FRAGMENT not in row.flags else None
    group = _group(row, found, state)
    entry = state.decision if state.status == st.DECIDED else None

    flags = list(row.flags) + ([row.state] if row.state != ir.STATE_LISTED else [])
    values = dict.fromkeys(("kind", "suggested_shelf", "name_on_disk", "quote", "unverified_title",
                            "unverified_author", "unverified_year"), "")
    if card is not None:
        flags += [*found.flags, *_card_flags(card)]
        values["kind"] = card.get("kind", "")
        values.update(_unverified(card))
        if card.get("kind") != KIND_NON_LIBRARY:
            values["quote"] = card.get("quote", "")
            if card.get("shelf"):
                values["suggested_shelf"] = SHELF_SEP.join(card["shelf"])
            elif card.get("kind") != "cannot_tell":
                category = card.get("suggested_category", "")
                values["suggested_shelf"] = f"{NO_FIT}: {category}" if category else NO_FIT
                values["name_on_disk"] = f"{card.get('suggested_name') or row.path.stem}{row.path.suffix}"
        if is_shown(card):
            flag = _keyword_flag(row, card, taxonomy)
            flags += [flag] if flag else []
            work = (_fold(_author_sort(card["authors"][0]).partition(",")[0]), _fold(card.get("title", ""))) \
                if card.get("authors") and card.get("title") else None
            if work in shelved_works:
                flags.append(F_SAME_WORK)
    elif found.withheld and group == GROUP_NO_SUGGESTION:
        flags.append(F_WITHHELD)

    refusal = ""
    if entry is not None:
        values["name_on_disk"] = entry["name"]
        would = f"move to {_shown_path(Path(entry['folder']) / entry['name'], roots)}"
    elif route:
        target = _destination(row, route, found.card, roots, taken)
        refusal = target.refusal
        flags += target.flags
        if not refusal:
            values["name_on_disk"] = target.name
        if refusal:
            would = f"nothing: {refusal}" + ("; type a name" if route == dest.ROUTE_BOOK else "")
        elif route == dest.ROUTE_DOCUMENT:
            would = "move to the documents folder under its own name"
        else:
            would = f"move to {_shown_path(target.folder / target.name, roots)}"
    elif ir.FLAG_FRAGMENT in row.flags:
        would = "nothing: only skip is accepted"
    else:
        would = "nothing unless you type a shelf"

    if state.void_reason:
        flags.append(f"void: {state.void_reason}")

    # "no" means only that a group approval will take the row
    blocked = bool(route) and (bool(_BLOCKS[route] & set(flags))
                               or (route == dest.ROUTE_DUPLICATE and row.source == src.ROLE_LEGACY))
    needs_own = not route or blocked or bool(refusal) or bool(state.void_reason) or state.status == st.SKIPPED

    joe = _recorded_cells(state)
    line = {
        "row_id": row.row_id, "group": group, "file": row.path.name,
        "folder": row.path.parent.relative_to(roots.library_root).as_posix(), "format": row.format,
        "size": str(row.size), **values, "flags": "; ".join(dict.fromkeys(flags)), "a_decision_would": would,
        "needs_its_own_decision": "yes" if needs_own else "no",
    }
    line = {key: safe_cell(value) for key, value in line.items()}
    line["token"] = "T-" + _digest([row.content_hash, line])[:12]
    line.update(joe)
    line["_source"] = src.SOURCE_ROLES.index(row.source)
    return line


def _shown_path(path: Path, roots: dest.Roots) -> str:
    try:
        return path.relative_to(roots.library_root).as_posix()
    except ValueError:
        return f"the documents folder/{path.name}"


def _recorded_cells(state: st.RowState) -> dict[str, str]:
    entry = state.decision
    if state.status not in (st.DECIDED, st.SKIPPED) or entry is None:
        return dict.fromkeys(JOE_COLUMNS, "")
    corrected = entry.get("corrected", ())
    return {
        "decision": entry["action"],
        "shelf": safe_cell(entry.get("typed_shelf", "")) if "shelf" in corrected else "",
        "name": safe_cell(entry.get("typed_name", "")) if "name" in corrected else "",
    }


def _moved_rows(states: dict[str, st.RowState], library_root: Path) -> tuple[dict, ...]:
    out = []
    for row_id, state in sorted(states.items(), key=lambda kv: (kv[1].batch, kv[0])):
        if state.status != st.MOVED:
            continue
        first = Path(state.src)
        try:
            folder = first.parent.relative_to(library_root).as_posix()
        except ValueError:
            folder = str(first.parent)
        cells = (row_id, state.batch, first.name, folder, state.dst, "")
        out.append({column: safe_cell(value) for column, value in zip(MOVED_COLUMNS, cells)})
    return tuple(out)


# =========================================================================== files
def read_sheet(path: Path) -> list[dict]:
    """The row id, the token and Joe's three columns, by their headers. A spreadsheet saves UTF-8 or
    the Windows code page; both are read."""
    data = Path(path).read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    wanted = ("row_id", "token", *JOE_COLUMNS)
    unreadable = SheetError("the sheet on disk cannot be read back (saved with another separator or encoding, "
                            "or a heading changed); move it aside and run sheet again")
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        # with a heading missing every cell under it would read as blank, and the typing would be lost
        if text.strip() and not set(wanted) <= set(reader.fieldnames or ()):
            raise unreadable
        return [{column: (row.get(column) or "").strip() for column in wanted} for row in reader]
    except csv.Error:
        raise unreadable from None


def unimported_rows(review_dir: Path, built: Built) -> tuple[str, ...]:
    """Rows of the sheet on disk that hold a cell of Joe's which is neither what the last build wrote
    there nor what the decision record holds now. A rebuild would lose it."""
    path = Path(review_dir) / SHEET_FILE
    if not path.exists():
        return ()
    try:
        on_disk = read_sheet(path)
    except PermissionError:
        raise SheetError("the sheet is open in another program") from None
    written = pk.read_json(Path(review_dir) / WRITTEN_FILE, {})
    recorded = {x["row_id"]: [x[c] for c in JOE_COLUMNS] for x in built.lines}
    blank = ["", "", ""]
    out = []
    for line in on_disk:
        cells = [line[c] for c in JOE_COLUMNS]
        row_id = line["row_id"]
        if cells != blank and cells != written.get(row_id, blank) and cells != recorded.get(row_id, blank):
            out.append(row_id if row_id in recorded or row_id in written else "a row whose id was changed")
    return tuple(out)


def _csv_bytes(columns: tuple[str, ...], rows: tuple[dict, ...]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _replace(path: Path, data: bytes, what: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    try:
        os.replace(tmp, path)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise SheetError(f"{what} is open in another program") from None


def legend_text(built: Built, taxonomy: Taxonomy) -> str:
    out = [
        "Review sheet legend",
        "",
        "Every row needs a look. \"no\" under needs_its_own_decision means only that a group approval",
        "will include the row.",
        "",
        "Columns for you: decision (approve, skip, document), shelf (a code below, or in full), name.",
        "The commands that record a decision (decide, approve) are not built yet.",
        "",
        "Shelf codes:",
        *(f"  {code} = {shelf}" for code, shelf in shelf_codes(taxonomy).items()),
        "",
        "Groups, their approval codes and the rows each code would take:",
        *(f"  {group}: code {code} ; {len(built.takes[group])} rows: {' '.join(built.takes[group])}".rstrip()
          for group, code in built.codes.items()),
        "",
    ]
    return "\n".join(out)


def write(review_dir: Path, built: Built, taxonomy: Taxonomy) -> None:
    """The sheet first: when it cannot be replaced, nothing else changes. What it holds in the typed
    columns is recorded straight after it, so a companion file that is open cannot leave the two apart."""
    review_dir = Path(review_dir)
    _replace(review_dir / SHEET_FILE, _csv_bytes(COLUMNS, built.lines), "the sheet")
    pk.write_json(review_dir / WRITTEN_FILE,
                  {x["row_id"]: [x[c] for c in JOE_COLUMNS] for x in built.lines if any(x[c] for c in JOE_COLUMNS)})
    _replace(review_dir / LEGEND_FILE, legend_text(built, taxonomy).encode("utf-8-sig"), "the legend")
    _replace(review_dir / MOVED_FILE, _csv_bytes(MOVED_COLUMNS, built.moved), "the moved rows list")


def counts(built: Built) -> Counter:
    return Counter(x["group"] for x in built.lines)
