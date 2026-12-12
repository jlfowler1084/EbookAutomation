"""EB-406 Unit 4: measuring the DGX Spark through the EB-366 pilot (R2), and nothing else.

Nothing in production intake imports this module. ``tools/book_intake_pilot.py --machine spark`` is the only
caller, and ``tests/test_book_intake_cli.py`` scans the import graph of ``tools/book_intake.py`` to prove it.

What is here:

* :class:`SparkMeasurementClient` -- the EB-366 :class:`LocalModelClient` pointed at the Spark. It overrides only
  ``__init__`` (the target comes from ``llm.targets.spark``; no ``IntakeConfig`` is ever built, so production
  intake's port and endpoint refusals do not apply to it, and it cannot be built from intake settings) and
  ``probe_identity`` (Unit 1's identity: SecondBrain's tunnel check, then ``/tier-status``). The request body,
  seed, schema, thinking-off setting and attempt cap are inherited, so ``request_settings()`` and the design
  digest are the frozen ones. The session is the same locked-down one: loopback only, ``trust_env = False``,
  no redirects.
* :func:`find_passing_probe_record` and :func:`moved_key_rows` -- what ``preflight --machine spark`` checks.
* :func:`compare_builds` and :func:`render_markdown` -- the paired R2 comparison. It applies the scorer's own
  ``verdict()`` and a margin frozen here; it does not change the scorer or its thresholds.

Everything printed or written from here is counts, row ids (content hashes) and fixed codes.
"""
from __future__ import annotations

import json
import logging
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import requests
from requests.adapters import BaseAdapter, HTTPAdapter

from llm_targets.identity import (
    SPARK_IDENTITY_FIELDS,
    TargetConfig,
    TargetIdentity,
    load_targets_from_file,
    read_identity,
)

from . import pilot_frame as pf
from . import pilot_run as pr
from . import pilot_score as ps
from .config import validate_loopback_url
from .local_model import (
    DEFAULT_MAX_ATTEMPTS,
    SEED,
    Identity,
    LocalModelClient,
    _connect_url,  # noqa: PLC2701 - the same package; the one rewrite of localhost to the literal address
)
from .move import sha256_file

logger = logging.getLogger(__name__)

PROBE_SHAPE = "intake_json_schema"
PROBE_RECORD_GLOB = "probe-spark-*.json"

# --------------------------------------------------------------------------- the frozen R2 margin
# Frozen here, before any Spark run: per source, the Spark's right-as-shown count is no more than
# R2_RIGHT_MARGIN below the Blackwell's; in total, its non-library-shown-as-library count is no more than
# R2_NONLIB_MARGIN above the Blackwell's. Both are counted on the same paired rows.
R2_RIGHT_MARGIN = 2
R2_NONLIB_MARGIN = 1
MARGIN_TEXT = (
    f"R2 margin (frozen): per source, the Spark's right-as-shown count is no more than {R2_RIGHT_MARGIN} below the "
    f"Blackwell's; in total, its non-library-shown-as-library count is no more than {R2_NONLIB_MARGIN} above the "
    "Blackwell's. Both counted on the paired rows."
)
COMPARE_SCHEMA = "eb403-r2-compare-v1"
PROVISIONAL_TEXT = "provisional by the frozen rule"

GATE_PASS = "pass"
GATE_FAIL = "fail"
GATE_COULD_NOT_ASSESS = "could_not_assess"


# =========================================================================== the client
class SparkMeasurementClient(LocalModelClient):
    """``LocalModelClient`` for the Spark. See the module note for exactly what differs."""

    def __init__(
        self,
        target: TargetConfig,
        *,
        identity_reader: Callable[[], TargetIdentity] | None = None,
        transport: BaseAdapter | None = None,
        sleep=time.sleep,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_503_wait_s: int = 300,
        seed: int | None = None,
        call_recorder: Callable[[dict], None] | None = None,
    ) -> None:
        if target.name != "spark":
            raise ValueError("SparkMeasurementClient is built from the spark target only")
        # No IntakeConfig is built: its refusals protect production intake, and this client is not that.
        self._config = None
        self._target = target
        self._call_recorder = call_recorder
        self._base = _connect_url(validate_loopback_url(target.base_url, "spark base_url")).rstrip("/")
        self._props_url = ""  # unused: the Spark has no /props
        self._alias = target.model
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._max_503_wait_s = max_503_wait_s
        self._seed = SEED if seed is None else seed

        session = requests.Session()
        session.trust_env = False  # no proxy, certificate-bundle or credential settings from the process
        session.proxies = {}
        session.max_redirects = 0
        session.mount("http://", transport if transport is not None else HTTPAdapter(max_retries=0))
        self._session = session

        self._read: Callable[[], TargetIdentity] = identity_reader or (
            lambda: read_identity("spark", {"spark": target})
        )
        # what the run summary records about the serving process, filled by every probe
        self._probes = 0
        self._probes_unavailable = 0
        self._shas: list[str] = []
        self._run_ids: list[str] = []
        self._fields: dict = {}
        self._last_sha = ""

    @classmethod
    def from_settings(cls, settings_path: Path | None = None, **kwargs) -> "SparkMeasurementClient":
        """The Spark target from ``llm.targets`` in the settings file (``TargetConfigError`` if it is not valid)."""
        return cls(load_targets_from_file(settings_path)["spark"], **kwargs)

    # ------------------------------------------------------------------ identity
    def probe_identity(self) -> Identity:
        """The Spark's identity now, mapped onto the EB-366 ``Identity``. Never cached; never raises.

        ``fingerprint`` is SecondBrain's hash, ``weights_file`` is checkpoint@revision, ``quantisation`` the
        precision, ``n_ctx`` the context and ``build`` the image id. ``tier``, ``selection_id`` and
        ``backend_model`` stay empty, so ``_headers_match`` has nothing to compare (the Spark sends no
        ``X-SB-*`` headers)."""
        self._probes += 1
        try:
            found = self._read()
        except Exception:  # noqa: BLE001 - a tunnel that is gone is an outcome here, not a crash
            found = None
        if found is None or not found.available:
            self._probes_unavailable += 1
            reason = found.reason if found is not None and found.reason else "probe_failed"
            return Identity.unknown(f"spark_unavailable:{reason}")
        f = found.fields
        if any(k not in f for k in SPARK_IDENTITY_FIELDS) or not found.identity_sha:
            self._probes_unavailable += 1
            return Identity.unknown("spark_unavailable:identity_incomplete")
        if found.identity_sha not in self._shas:
            self._shas.append(found.identity_sha)
        if found.run_id and found.run_id not in self._run_ids:
            self._run_ids.append(found.run_id)
        self._fields = {k: f[k] for k in SPARK_IDENTITY_FIELDS}
        self._last_sha = found.identity_sha
        return Identity(
            known=True,
            weights_file=f"{f['checkpoint']}@{f['revision']}",
            quantisation=str(f["precision"]),
            n_ctx=f["context"],
            build=str(f["image_id"]),
            fingerprint=found.identity_sha,
        )

    def snapshot(self) -> dict:
        """What the probes so far saw: counts, the hash(es) and the ``run_id``(s). Fixed codes and hashes only.

        A second ``run_id`` with the same hash means the serving process was relaunched on the same build; a second
        hash means the build changed."""
        return {
            "machine": pr.MACHINE_SPARK,
            "probes": self._probes,
            "probes_unavailable": self._probes_unavailable,
            "identity_sha": self._last_sha,
            "identity_shas_seen": list(self._shas),
            "fields": dict(self._fields),
            "run_id_first": self._run_ids[0] if self._run_ids else "",
            "run_id_last": self._run_ids[-1] if self._run_ids else "",
            "run_ids": list(self._run_ids),
            "run_id_changed": len(self._run_ids) > 1,
        }


class UnavailableSparkClient(LocalModelClient):
    """Stands where the Spark target cannot be built (``llm.targets.spark`` missing or invalid). Its identity is
    unknown, so the pilot's preflight fails with the reason and no request is ever made."""

    def __init__(self, reason: str) -> None:  # noqa: D107 - deliberately builds nothing
        self._reason = reason

    def probe_identity(self) -> Identity:
        return Identity.unknown(f"spark_unavailable:{self._reason}")

    def snapshot(self) -> dict:
        return {"machine": pr.MACHINE_SPARK, "probes": 0, "probes_unavailable": 0, "identity_sha": "",
                "identity_shas_seen": [], "fields": {}, "run_id_first": "", "run_id_last": "", "run_ids": [],
                "run_id_changed": False}


def merge_snapshots(prior: dict | None, current: dict) -> dict:
    """One snapshot for a run that took several sessions: the ``run_id``s and hashes seen in any of them."""
    if not prior:
        return current
    run_ids = list(prior.get("run_ids") or [])
    run_ids += [r for r in current.get("run_ids", []) if r not in run_ids]
    shas = list(prior.get("identity_shas_seen") or [])
    shas += [h for h in current.get("identity_shas_seen", []) if h not in shas]
    return {
        **current,
        "probes": int(prior.get("probes", 0)) + int(current.get("probes", 0)),
        "probes_unavailable": int(prior.get("probes_unavailable", 0)) + int(current.get("probes_unavailable", 0)),
        "identity_shas_seen": shas,
        "run_ids": run_ids,
        "run_id_first": run_ids[0] if run_ids else "",
        "run_id_last": run_ids[-1] if run_ids else "",
        "run_id_changed": len(run_ids) > 1,
    }


# =========================================================================== preflight checks
def find_passing_probe_record(folder: Path, identity_sha: str, shape: str = PROBE_SHAPE) -> str | None:
    """The id of a Spark probe record in ``folder`` for this identity hash in which ``shape`` passed, or None.

    The hash must be the one before and after the probe (no drift inside the record), and the record must not
    be a "could not assess". The newest matching record is returned."""
    if not identity_sha or not folder.is_dir():
        return None
    for path in sorted(folder.glob(PROBE_RECORD_GLOB), reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or record.get("target") != "spark" or record.get("could_not_assess"):
            continue
        before = (record.get("identity_before") or {}).get("identity_sha")
        last = (record.get("identity_last") or {}).get("identity_sha")
        if before != identity_sha or last != identity_sha:
            continue
        verdicts = [v for v in record.get("verdicts") or [] if isinstance(v, dict) and v.get("shape") == shape]
        if verdicts and all(v.get("verdict") == "pass" for v in verdicts):
            probe_id = record.get("probe_id")
            return probe_id if isinstance(probe_id, str) else path.stem
    return None


def moved_key_rows(manifest: dict, hasher: Callable[[Path], str] = sha256_file) -> list[str]:
    """Row ids of key and pilot rows whose source is no longer the file the draw recorded: it is gone from its
    recorded path, or the bytes there hash differently. (Once EB-402 moves a file out of the pile, the file is no
    longer at its path.) Ids are content-hash ids; no path or name is returned."""
    moved = []
    for r in pf.key_rows(manifest):
        try:
            same = hasher(Path(r["path"])) == r["content_hash"]
        except OSError:
            same = False
        if not same:
            moved.append(r["row_id"])
    return sorted(moved)


def population_counts(manifest: dict, decisions: dict, truth: dict | None = None) -> list[dict]:
    """Per (source, role): rows the Spark run asks (``compared``) and rows it withholds. With the sealed key's
    ``truth`` ({row_id: record}) also the non-library rows on each side. Counts only."""
    groups: dict[tuple[str, str], dict] = {}
    for rr, m in _run_rows(manifest, decisions):
        g = groups.setdefault((m["source"], m["role"]), {"source": m["source"], "role": m["role"], "compared": 0,
                                                        "withheld": 0, "non_library_compared": 0, "non_library_withheld": 0})
        side = "withheld" if rr.private else "compared"
        g[side] += 1
        if truth is not None and m["role"] != pf.ROLE_SHELVED and truth.get(rr.row_id, {}).get("kind") == ps.NON_LIBRARY:
            g[f"non_library_{side}"] += 1
    return [groups[k] for k in sorted(groups)]


def _run_rows(manifest: dict, decisions: dict):
    by_id = {r["row_id"]: r for r in manifest["rows"]}
    for rr in pr.rows_for_run(manifest, decisions):
        yield rr, by_id[rr.row_id]


# =========================================================================== the paired comparison
def _tally(rows: list[dict]) -> dict:
    verdicts = Counter(ps.verdict(r) for r in rows)
    key_rows = [r for r in rows if not r["dup"] and not r.get("shelved")]
    return {
        "paired_key_rows": len(key_rows),
        "verdicts": {v: verdicts[v] for v in ps.VERDICTS},
        "right_as_shown": verdicts[ps.V_RIGHT],
        "shown": verdicts[ps.V_RIGHT] + verdicts[ps.V_WRONG] + verdicts[ps.V_NL_SHOWN],
        "non_library_shown_as_library": verdicts[ps.V_NL_SHOWN],
    }


def compare_builds(
    blackwell_rows: list[dict],
    spark_rows: list[dict],
    *,
    asked_blackwell: set[str],
    asked_spark: set[str],
    withheld: set[str],
    sources: tuple[str, ...] = ps.SOURCES,
) -> dict:
    """Judge the Spark against the Blackwell on the rows asked of both builds and left out of neither.

    ``*_rows`` are ``_score_input`` rows (one dict per run row, with the card of record and the key's truth);
    ``asked_*`` are the row ids with a run record in that build's folder; ``withheld`` the ids the Spark run
    withheld on purpose. Returns counts only."""
    b = {r["row_id"]: r for r in blackwell_rows}
    s = {r["row_id"]: r for r in spark_rows}
    excluded: Counter = Counter()
    keep: list[str] = []
    for rid in sorted(set(b) & set(s)):
        if rid in withheld:
            excluded["withheld"] += 1
        elif b[rid]["state"] in ps._LEFT_OUT or s[rid]["state"] in ps._LEFT_OUT:  # noqa: SLF001
            excluded["left_out"] += 1  # gone or changed in either build: out of both sides
        elif rid not in asked_blackwell or rid not in asked_spark:
            excluded["not_asked"] += 1
        else:
            keep.append(rid)
    b_paired = ps.dedup([b[rid] for rid in keep])
    s_paired = ps.dedup([s[rid] for rid in keep])

    per_source: dict[str, dict] = {}
    for source in sources:
        bs = _tally([r for r in b_paired if r["source"] == source])
        ss = _tally([r for r in s_paired if r["source"] == source])
        tested = bs["paired_key_rows"] > 0
        per_source[source] = {
            "blackwell": bs, "spark": ss, "tested": tested,
            "right_as_shown_delta": ss["right_as_shown"] - bs["right_as_shown"],
            "right_clause_ok": (ss["right_as_shown"] >= bs["right_as_shown"] - R2_RIGHT_MARGIN) if tested else None,
        }
    nl_b = sum(v["blackwell"]["non_library_shown_as_library"] for v in per_source.values())
    nl_s = sum(v["spark"]["non_library_shown_as_library"] for v in per_source.values())
    total = {"blackwell_non_library_shown_as_library": nl_b, "spark_non_library_shown_as_library": nl_s,
             "delta": nl_s - nl_b, "non_library_clause_ok": nl_s <= nl_b + R2_NONLIB_MARGIN}
    paired_key_rows = sum(v["blackwell"]["paired_key_rows"] for v in per_source.values())
    clauses_ok = all(v["right_clause_ok"] for v in per_source.values() if v["tested"]) and total["non_library_clause_ok"]
    # non-library coverage of the compared population, per source, from the key's labels
    coverage = {}
    for source in sources:
        universe = [r for r in blackwell_rows if r["source"] == source and not r.get("shelved") and r.get("truth")]
        non = [r for r in universe if r["truth"]["kind"] == ps.NON_LIBRARY]
        kept_non = [r for r in b_paired if r["source"] == source and not r["dup"] and not r.get("shelved")
                    and r["truth"]["kind"] == ps.NON_LIBRARY]
        coverage[source] = {"key_rows": len(universe), "non_library_key_rows": len(non), "non_library_compared": len(kept_non)}
    # A clause that could not be tested is not a pass. A failed clause fails the gate; otherwise a source that
    # has key rows but none paired, or non-library key rows of which none was compared, leaves it unassessed.
    # (A source with no key rows at all is not a gap: there was nothing to test.)
    untested = [source for source in sources if coverage[source]["key_rows"] and not per_source[source]["tested"]]
    non_library_untested = (sum(c["non_library_key_rows"] for c in coverage.values()) > 0
                            and not sum(c["non_library_compared"] for c in coverage.values()))
    could_not: list[str] = []
    if not paired_key_rows:
        could_not.append("no row was paired")
    elif clauses_ok:
        could_not += [f"{source}: no paired key row, so its right-as-shown clause was not tested" for source in untested]
        if non_library_untested:
            could_not.append("no non-library key row was compared, so the non-library clause was not tested")
    if could_not:
        gate = GATE_COULD_NOT_ASSESS
    else:
        gate = GATE_PASS if clauses_ok else GATE_FAIL
    return {
        "universe": len(set(b) & set(s)), "paired": len(keep), "paired_key_rows": paired_key_rows,
        "excluded": {k: excluded[k] for k in ("withheld", "left_out", "not_asked")},
        "sources": per_source, "total": total, "non_library_coverage": coverage,
        "untested_sources": untested, "could_not_assess_reasons": could_not,
        "gate": gate,
    }


def departure_line(withheld: int, paired: int, non_library_compared: int, non_library_total: int) -> str:
    return (
        f"Departure from the EB-366 preregistration: the Spark was not asked the {withheld} key and pilot rows whose "
        f"pre-screen decision is private. The compared population is {paired} rows, with {non_library_compared} of "
        f"{non_library_total} true non-library key rows; the non-library comparison is thin and may be skewed toward "
        "one kind of document. The scorer, the frozen rule and its thresholds are unchanged."
    )


def render_markdown(record: dict) -> str:
    """The comparison as a tracked report. Counts, hashes and fixed codes only."""
    lines = [
        "# EB-403 R2: Spark against Blackwell on the EB-366 ground truth",
        "",
        f"Stamp `{record['stamp']}`; design freeze `{record['design_digest']}`; sealed key `{record['key_digest']}`. Counts only.",
        "",
        f"**Gate: {record['gate']}.** " + ("; ".join(record["reasons"]) if record["reasons"] else ""),
        "",
        MARGIN_TEXT,
        "",
        record["departure"],
        "",
        f"The Spark build is {record['spark']['frozen_rule_status']} (withheld rows count as unassessed).",
        "",
        f"Population: {record['population']['universe']} rows in both runs; paired {record['population']['paired']} "
        f"(excluded: withheld {record['population']['excluded']['withheld']}, left out "
        f"{record['population']['excluded']['left_out']}, not asked {record['population']['excluded']['not_asked']}).",
        "",
        "## Builds",
        "",
        f"- Blackwell: build `{record['blackwell']['fingerprint']}`; population {record['blackwell']['population']}; "
        f"repeat check: {record['blackwell']['repeat_check']}.",
        f"- Spark: build `{record['spark']['fingerprint']}`; population {record['spark']['population']}; "
        f"repeat check: {record['spark']['repeat_check']}; quiet window attested at {record['spark']['quiet_attested_at'] or 'never'}.",
    ]
    ident = record["spark"]["identity"]
    if ident.get("fields"):
        lines.append("- Spark identity: " + ", ".join(f"{k}={ident['fields'][k]}" for k in SPARK_IDENTITY_FIELDS if k in ident["fields"]) + ".")
    lines.append(f"- Spark serving process: run ids seen {len(ident.get('run_ids', []))}; "
                 + ("**run_id changed during the run on the same build**" if ident.get("run_id_changed") else "run_id unchanged") + ".")
    blk = record["blackwell"].get("identity") or {}
    if blk:
        lines.append("- Blackwell identity: " + ", ".join(f"{k}={blk[k]}" for k in sorted(blk)) + ".")
    lines += ["", "## Per source", "", "| source | paired key rows | right as shown (Blackwell) | right as shown (Spark) | delta | clause |",
              "|---|---|---|---|---|---|"]
    for source, v in record["sources"].items():
        clause = "not tested" if not v["tested"] else ("ok" if v["right_clause_ok"] else "FAILED")
        lines.append(f"| {source} | {v['blackwell']['paired_key_rows']} | {v['blackwell']['right_as_shown']} | "
                     f"{v['spark']['right_as_shown']} | {v['right_as_shown_delta']:+d} | {clause} |")
    t = record["total"]
    lines += ["", f"Non-library shown as library, in total: Blackwell {t['blackwell_non_library_shown_as_library']}, "
                  f"Spark {t['spark_non_library_shown_as_library']} (delta {t['delta']:+d}); clause "
                  f"{'ok' if t['non_library_clause_ok'] else 'FAILED'}.", "", "## Non-library coverage of the compared rows", ""]
    for source, c in record["non_library_coverage"].items():
        lines.append(f"- {source}: {c['non_library_compared']} of {c['non_library_key_rows']} true non-library key rows compared "
                     f"({c['key_rows']} key rows).")
    lines += ["", "## Verdict counts", ""]
    for source, v in record["sources"].items():
        for build in ("blackwell", "spark"):
            counts = " ".join(f"{k}={n}" for k, n in v[build]["verdicts"].items() if n)
            lines.append(f"- {source} {build}: {counts or 'none'}")
    lines.append("")
    return "\n".join(lines)
