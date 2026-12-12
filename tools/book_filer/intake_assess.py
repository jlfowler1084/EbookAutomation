"""EB-402 Unit 4: cards for rows, made by the local model with the measured prompt.

Each set (design surface and served build) has its own folder under the review folder, with its own
card store and row states. Stage 1 writes nothing into the pilot's store. The engine is the pilot's
``process_rows``, with the file's name in the question as the pilot did for unsorted files.

A row keeps its card: a row is asked only when it has no card outside a "do not show" set, so a
restart of the model server cannot blank the sheet. Opaque-named files and formats the reader does
not take are never sent to the model. No library lock is held; the nightly sweep never calls this.

Nothing here prints a file name, a title or text taken from a file.
"""
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import intake_registry as reg
from . import pilot_frame as pf
from . import pilot_key as pk
from . import pilot_run as pr
from .cardstore import CardStore
from .intake_rows import FLAG_BAD_NAME, STATE_LISTED, Row
from .local_model import Identity
from .taxonomy import Taxonomy
from .textprobe import SUPPORTED_EXTS, Limits, probe_text

SETS_DIR = "sets"
SET_FILE = "set.json"
STATE_DIR = "state"


@dataclass(frozen=True)
class CardSet:
    folder: Path
    surface: dict
    fingerprint: str

    @property
    def state_dir(self) -> Path:
        return self.folder / STATE_DIR


@dataclass(frozen=True)
class AssessResult:
    card_set: CardSet
    to_ask: int
    report: pr.RunReport | None  # None: the opening check failed and no row was asked
    finished_before: int = 0  # askable rows this set had already finished with


def set_for(review_dir: Path, surface: dict, fingerprint: str) -> CardSet:
    name = f"{reg.surface_digest(surface)[:12]}-{fingerprint[:12]}"
    return CardSet(Path(review_dir) / SETS_DIR / name, surface, fingerprint)


def card_sets(review_dir: Path) -> list[CardSet]:
    """Every set that has a folder."""
    base = Path(review_dir) / SETS_DIR
    out: list[CardSet] = []
    for path in sorted(base.glob(f"*/{SET_FILE}")) if base.exists() else []:
        doc = json.loads(path.read_text(encoding="utf-8"))
        out.append(CardSet(path.parent, doc["surface"], doc["fingerprint"]))
    return out


def is_askable(row: Row) -> bool:
    return (row.state == STATE_LISTED and row.name_class == pf.NAME_NAMED
            and row.path.suffix.lower() in SUPPORTED_EXTS and FLAG_BAD_NAME not in row.flags)


def shelf_gone(card: dict, taxonomy: Taxonomy) -> bool:
    """The card names a shelf that the taxonomy in use no longer has."""
    shelf = card.get("shelf")
    return bool(shelf) and shelf[1] not in taxonomy.sections.get(shelf[0], ())


def finished(state: dict) -> bool:
    """The engine will not ask this row again in the set that holds this state."""
    return bool(state) and state.get("state") not in pr._INCOMPLETE  # noqa: SLF001 - same package


def _still_has_shelf(card_set: CardSet, state: dict, current: CardSet, taxonomy: Taxonomy) -> bool:
    if card_set.surface.get("taxonomy_digest") == current.surface.get("taxonomy_digest"):
        return True
    key = state.get("key", "")
    record = pk.read_json(card_set.folder / "answers" / key[:2] / f"{key}.json")
    return record is not None and not shelf_gone(record["card"], taxonomy)


def rows_to_ask(rows: list[Row], *, sets: list[CardSet], current: CardSet, entries: list[reg.Entry],
                taxonomy: Taxonomy) -> list[Row]:
    """Named, readable rows with no card outside a "do not show" set, in the listing's order (inbox
    first). A row whose card would be withheld from the current set is not asked either."""
    held: list[tuple[CardSet, dict]] = [(s, pr.all_states(s.state_dir)) for s in sets]
    out: list[Row] = []
    for row in rows:
        if not is_askable(row):
            continue
        if reg.standing_for(entries, current.surface, current.fingerprint, row.source).status == reg.DO_NOT_SHOW:
            continue
        has_card = any(
            states.get(row.row_id, {}).get("state") == pr.ST_ASSESSED
            and reg.standing_for(entries, s.surface, s.fingerprint, row.source).status != reg.DO_NOT_SHOW
            and _still_has_shelf(s, states[row.row_id], current, taxonomy)
            for s, states in held if s.folder != current.folder
        )
        if not has_card:
            out.append(row)
    return out


def assess(
    rows: list[Row],
    *,
    review_dir: Path,
    entries: list[reg.Entry],
    surface: dict,
    ident: Identity,
    client: object,
    taxonomy: Taxonomy,
    limits: Limits,
    probe: Callable = probe_text,
    token_fn: Callable[[], str] = lambda: secrets.token_hex(4),
    ignore_check: Callable[[Path], bool] | None = None,
    forbidden_roots: list[Path] | tuple = (),
) -> AssessResult:
    current = set_for(review_dir, surface, ident.fingerprint)
    store = CardStore(current.folder, ignore_check=ignore_check, forbidden_roots=forbidden_roots)
    pk.write_json(current.folder / SET_FILE, {"surface": surface, "fingerprint": ident.fingerprint})
    listed = rows_to_ask(rows, sets=card_sets(review_dir), current=current, entries=entries, taxonomy=taxonomy)
    done = pr.all_states(current.state_dir)
    wanted = [r for r in listed if not finished(done.get(r.row_id, {}))]
    before = len(listed) - len(wanted)
    if not wanted:
        return AssessResult(current, 0, pr.RunReport(), before)
    report = pr.run_after_opening(
        [pr.RunRow(r.row_id, r.path, r.content_hash, "with_name", False) for r in wanted],
        opening_root=Path(review_dir), store=store, client=client, ident=ident, taxonomy=taxonomy, limits=limits,
        state_dir=current.state_dir, error_log=Path(review_dir) / pk.READER_LOG, probe=probe, token_fn=token_fn,
        ignore_check=ignore_check, forbidden_roots=forbidden_roots, announce=lambda opening: None,
        invalid_over_session=True,
    )
    return AssessResult(current, len(wanted), report, before)
