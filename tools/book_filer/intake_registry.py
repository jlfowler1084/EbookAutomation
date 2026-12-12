"""EB-402 Unit 2: the sets of cards that were measured against the pilot's sealed key.

A set is one design surface (prompt, card format, reader and grounding versions, limits, request
settings, taxonomy) on one served build. The tracked file ``config/book-intake-measured.json`` lists
each set that was scored, with the decision for each source the pilot sampled. A card from a set
registered "show" is shown, one from a set registered "do not show" is withheld, and one from a set
that is not listed is shown with a flag and needs its own decision.

The entries hold digests, settings and decisions only. No entry is made on a person's word: one comes
from a frozen design and a scored run.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import pilot_key as pk

SHOW = "show"
DO_NOT_SHOW = "do not show"
NOT_MEASURED = "not measured"
SOURCE_NOT_MEASURED = "source not measured"
NO_SET = "no measured set"
BUILD = "build"
SAMPLED_SOURCES = ("review", "downloads")
PROPOSED_FILE = "proposed-measured-entry.json"
_ENTRY_KEYS = ("surface", "surface_digest", "fingerprint", "date", "decisions", "design_digest", "key_digest")


class RegistryError(RuntimeError):
    """Messages are fixed phrases."""


@dataclass(frozen=True)
class Entry:
    surface: dict
    surface_digest: str
    fingerprint: str
    date: str
    decisions: dict
    design_digest: str
    key_digest: str


@dataclass(frozen=True)
class Standing:
    status: str
    differs: tuple[str, ...] = ()  # when not measured: the parts that differ from a measured set
    flags: tuple[str, ...] = ()


def surface_digest(surface: dict) -> str:
    return pk._digest(surface)  # noqa: SLF001 - same package


def _flatten(surface: dict) -> dict:
    flat: dict = {}
    for name, value in surface.items():
        if isinstance(value, dict):
            flat.update({f"{name}.{k}": v for k, v in value.items()})
        else:
            flat[name] = value
    return flat


def surface_differences(a: dict, b: dict) -> list[str]:
    """The names of the parts that differ, never their values."""
    fa, fb = _flatten(a), _flatten(b)
    return sorted(k for k in set(fa) | set(fb) if fa.get(k) != fb.get(k))


def _entry(raw: object) -> Entry:
    if not isinstance(raw, dict) or any(k not in raw for k in _ENTRY_KEYS):
        raise RegistryError("an entry is missing a field")
    surface, decisions = raw["surface"], raw["decisions"]
    if not isinstance(surface, dict) or surface_digest(surface) != raw["surface_digest"]:
        raise RegistryError("an entry's surface does not match its digest")
    if not isinstance(decisions, dict) or any(decisions.get(s) not in (SHOW, DO_NOT_SHOW) for s in SAMPLED_SOURCES):
        raise RegistryError("an entry's decisions are not show or do not show for each sampled source")
    if not all(isinstance(raw[k], str) and raw[k] for k in _ENTRY_KEYS if k not in ("surface", "decisions")):
        raise RegistryError("an entry has an empty field")
    return Entry(**{k: raw[k] for k in _ENTRY_KEYS})


def load_registry(path: Path) -> list[Entry]:
    """The measured sets. A missing file means none; a file that cannot be trusted is refused."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RegistryError("the registry cannot be read") from None
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("sets"), list):
        raise RegistryError("the registry has an unknown shape")
    entries = [_entry(raw) for raw in data["sets"]]
    if len({(e.surface_digest, e.fingerprint) for e in entries}) != len(entries):
        raise RegistryError("a set is listed twice")
    return entries


def _find(entries: list[Entry], surface: dict, fingerprint: str) -> tuple[Entry | None, tuple[str, ...]]:
    digest = surface_digest(surface)
    for e in entries:
        if e.surface_digest == digest and e.fingerprint == fingerprint:
            return e, ()
    if not entries:
        return None, (NO_SET,)
    if any(e.surface_digest == digest for e in entries):
        return None, (BUILD,)
    same_build = [e for e in entries if e.fingerprint == fingerprint]
    if same_build:
        return None, tuple(surface_differences(same_build[-1].surface, surface))
    return None, (BUILD, *surface_differences(entries[-1].surface, surface))


def set_standing(entries: list[Entry], surface: dict, fingerprint: str) -> Standing:
    """The set as a whole. "Do not show" means no row of any source would be shown: every source
    needs the review pile's decision, so that decision settles it."""
    entry, differs = _find(entries, surface, fingerprint)
    if entry is None:
        return Standing(NOT_MEASURED, differs)
    return Standing(SHOW if entry.decisions["review"] == SHOW else DO_NOT_SHOW)


def standing_for(entries: list[Entry], surface: dict, fingerprint: str, role: str) -> Standing:
    """What a card of this set is worth for a row from this source.

    A review-pile row uses the review pile's decision. An inbox row is fed from Downloads by the
    stager, so it needs "show" for both sampled sources (an assumption, and recorded as one). Legacy
    folders were not sampled: they use the review pile's decision and carry a flag.
    """
    flags = (SOURCE_NOT_MEASURED,) if role == "legacy" else ()
    entry, differs = _find(entries, surface, fingerprint)
    if entry is None:
        return Standing(NOT_MEASURED, differs, flags)
    needed = SAMPLED_SOURCES if role == "inbox" else ("review",)
    status = SHOW if all(entry.decisions[s] == SHOW for s in needed) else DO_NOT_SHOW
    return Standing(status, (), flags)


def _read(path: Path, what: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RegistryError(f"{what} cannot be read") from None
    if not isinstance(data, dict):
        raise RegistryError(f"{what} has an unknown shape")
    return data


def propose_entry(design_path: Path, run_dir: Path, *, date: str) -> dict:
    """An entry for the set a scored pilot run measured. Copies digests, settings and decisions only.

    The design is the frozen file; the run folder is ``<root>/run/<design>-<build>``, and the key it
    was scored against is ``<root>/key/sealed_key.json``, of which only the two digests are read.
    """
    run_dir = Path(run_dir).resolve()
    doc = _read(design_path, "the frozen design")
    if "design" not in doc or pk.design_digest(doc["design"]) != doc.get("digest"):
        raise RegistryError("the frozen design does not match its digest")
    summary = _read(run_dir / "run_summary.json", "the run summary")
    if summary.get("void"):
        raise RegistryError("that run is void")
    if summary.get("design_digest") != doc["digest"]:
        raise RegistryError("that run was not made under this design")
    if not (run_dir / "report.json").exists():
        raise RegistryError("that run has not been scored")
    result = _read(run_dir / "report.json", "the score report").get("result") or {}
    if result.get("provisional") or not result.get("key_check_passed"):
        raise RegistryError("that run's score is provisional or its key check failed")
    scored = result.get("decisions") or {}
    if any(s not in scored for s in SAMPLED_SOURCES):
        raise RegistryError("that run's score has no decision for each sampled source")
    key = _read(run_dir.parents[1] / pk.KEY_DIR / pk.SEALED_FILE, "the sealed key")
    if key.get("design_digest") != doc["digest"] or not key.get("digest"):
        raise RegistryError("the sealed key does not belong to this design")
    surface = pk.surface_of(doc["design"])
    return {
        "surface": surface,
        "surface_digest": surface_digest(surface),
        "fingerprint": str(summary.get("identity_fingerprint") or ""),
        "date": date,
        # "inconclusive" and "provisional" are read as do not show, as the scorer says
        "decisions": {s: SHOW if scored[s].get("show") == SHOW else DO_NOT_SHOW for s in SAMPLED_SOURCES},
        "design_digest": doc["digest"],
        "key_digest": key["digest"],
    }
