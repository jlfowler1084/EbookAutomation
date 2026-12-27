"""EB-366 Stage 0 intake pilot: harness CLI (thin; the logic lives in tools/book_filer/pilot_*.py).

Subcommands: preflight, draw, prescreen, status, freeze, key {packets,truth,blind,seal,purge}, trial, trial-truth,
run, repeat-check, score, compare.

``--machine spark`` (EB-406, on preflight, trial, run, repeat-check and score) measures the DGX Spark on the
same frozen design with every private row withheld; ``compare`` then judges it against the Blackwell on the rows
both were asked. The default, ``--machine blackwell``, is the pilot as it was.

Privacy rules the whole CLI follows:
* Console output is counts and row ids only. File names, titles, quotes and error text never reach
  the console, because a run started from a Claude session puts console output in a cloud
  transcript. A top-level handler prints an exception's class and, when known, a row id.
* Nothing is written inside the library or the download folder; working files live under the
  git-ignored working root, which preflight verifies.
* This script never imports ``tools/scan_bench.py`` (its top-level code imports ``llm_providers``);
  the exit-code convention is copied from it instead.

Exit codes follow the repo's 0/1/2/3 convention: 0 ok, 1 warning, 2 a guardrail failed,
3 infrastructure or usage error.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import os
import secrets
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import metadata  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer import pilot_score as ps  # noqa: E402
from book_filer import spark_measurement as sm  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.cli_common import ExitCode, ExitCodeParser as _ExitCodeParser, RowFault, run_guarded  # noqa: E402,F401 - RowFault is part of this module's surface
from book_filer.cli_common import out as _out  # noqa: E402
from book_filer.config import IntakeConfig, load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import Identity, LocalModelClient  # noqa: E402
from book_filer.taxonomy import Taxonomy, load_taxonomy  # noqa: E402
from llm_calllog import ENV_JOB_KIND  # noqa: E402
from llm_calllog import recorder as call_recorder  # noqa: E402
from book_filer.textprobe import Limits, probe_text  # noqa: E402

log = logging.getLogger("book_intake_pilot")

MANIFEST_FILE = "manifest.json"
SHEET_FILE = "prescreen_sheet.csv"
PRESCREEN_FILE = "prescreen.json"
CLEARED_FILE = "cleared_rows.json"
BLIND_FILE = "blind_labels.json"
DEFAULT_SEED = 366


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _dump(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1) + "\n"


# =========================================================================== context
REPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "batch_reports" / "eb366-intake-pilot"
SPARK_REPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "batch_reports" / "eb403-spark"


class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory, ignore_check, now, pages_fn, probe=None,
                 token_fn=None, spark_client_factory=None) -> None:
        self.args = args
        self.machine = getattr(args, "machine", None) or pr.MACHINE_BLACKWELL
        self.token_fn = token_fn or (lambda: secrets.token_hex(4))
        self.probe = probe or probe_text
        report = getattr(args, "report_dir", None)
        self.report_dir = Path(report) if report else REPORT_DIR
        settings = Path(args.settings) if args.settings else None
        self.library = load_library_config(settings)
        self.intake: IntakeConfig = load_intake_config(settings)
        self.taxonomy: Taxonomy = load_taxonomy(Path(args.taxonomy) if args.taxonomy else None)
        self.client_factory: Callable[[IntakeConfig], object] = client_factory or (lambda cfg: LocalModelClient(cfg, call_recorder=call_recorder("intake")))
        spark_dir = getattr(args, "spark_report_dir", None)
        self.spark_report_dir = Path(spark_dir) if spark_dir else SPARK_REPORT_DIR
        self._spark_client_factory = spark_client_factory or self._default_spark_client
        self._spark_client = None
        if self.machine == pr.MACHINE_SPARK:
            # one client for the whole command, so the run ids the probes see are all in one snapshot
            self.client_factory = lambda cfg: self.spark_client()
        self.ignore_check = ignore_check
        self.now = now or time.time
        self.pages_fn = pages_fn or default_pages
        self.root = self.intake.working_root
        self.identity: Identity | None = None

    def forbidden_roots(self) -> list[Path]:
        return [self.library.library_root, self.intake.resolve_download_source()]

    def _default_spark_client(self):
        try:
            return sm.SparkMeasurementClient.from_settings(
                Path(self.args.settings) if self.args.settings else None, call_recorder=call_recorder("intake"))
        except Exception:  # noqa: BLE001 - a missing or invalid llm.targets.spark is a refusal, not a crash
            return sm.UnavailableSparkClient("target_config")

    def spark_client(self):
        if self._spark_client is None:
            self._spark_client = self._spark_client_factory()
        return self._spark_client

    def spark_snapshot(self) -> dict:
        """What the Spark client's probes saw (hash, run ids). A test double without ``snapshot`` gives none."""
        snap = getattr(self.spark_client(), "snapshot", None)
        return snap() if callable(snap) else {}


def default_pages(path: Path) -> int:
    """Page count via the bounded reader's child process (never opens a file in this process)."""
    from book_filer.textprobe import Limits, probe_text

    limits = Limits(front_pages=1, front_chars=1, evidence_front_pages=1, evidence_tail_pages=0,
                    evidence_chars=1, min_letters=0, time_limit_s=30)
    return probe_text(path, limits).page_count


# =========================================================================== preflight
def run_preflight(ctx: Context, *, need_identity: bool = False) -> tuple[bool, list[str]]:
    """The working root is git-ignored and outside the library and downloads, and the model URLs are
    loopback (checked again here). Commands that call the model also need the served identity known;
    the others (pre-screen, status, freeze, the key, scoring) work with the gateway down."""
    failures: list[str] = []
    try:
        CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    except RootRefused:
        failures.append("working_root")
    try:
        from book_filer.config import validate_loopback_url

        validate_loopback_url(ctx.intake.model_base_url, "model_base_url")
        validate_loopback_url(ctx.intake.props_url, "props_url")
    except ValueError:
        failures.append("model_url")
    if need_identity:
        try:
            identity = ctx.client_factory(ctx.intake).probe_identity()
        except Exception:  # noqa: BLE001 - a dead gateway is a refusal, not a crash
            identity = None
        if identity is None or not identity.known:
            failures.append("identity")
        ctx.identity = identity
    return (not failures), failures


def _preflight_or_report(ctx: Context, *, need_identity: bool = False) -> int | None:
    ok, failures = run_preflight(ctx, need_identity=need_identity)
    if ok:
        return None
    _out("preflight: FAIL " + ",".join(failures))
    return ExitCode.FAIL


def _spark_population_lines(ctx: Context, manifest: dict | None, doc: dict | None) -> None:
    """Withheld and compared counts per source and role (and the non-library ones, once the key is sealed)."""
    if manifest is None or doc is None:
        _out("preflight: population unknown; the manifest or the pre-screen is missing")
        return
    sealed = pk.load_sealed(ctx.root)
    groups = sm.population_counts(manifest, doc["rows"], sealed["rows"] if sealed else None)
    for g in groups:
        line = f"preflight: population source={g['source']} role={g['role']} compared={g['compared']} withheld={g['withheld']}"
        if sealed:
            line += f" non_library_compared={g['non_library_compared']} non_library_withheld={g['non_library_withheld']}"
        _out(line)
    _out(f"preflight: population total compared={sum(g['compared'] for g in groups)} withheld={sum(g['withheld'] for g in groups)}")


def _preflight_spark(ctx: Context) -> int:
    """Everything that must hold before the Spark is asked a question. Counts and fixed codes only."""
    ok, failures = run_preflight(ctx, need_identity=True)
    failures = list(failures)
    ident = ctx.identity
    if ident is None or not ident.known:
        _out(f"preflight: identity unavailable ({ident.reason if ident is not None else 'probe_failed'})")
    else:
        record = sm.find_passing_probe_record(ctx.spark_report_dir, ident.fingerprint)
        if record is None:
            failures.append("no_passing_probe_record")
            _out(f"preflight: no passing {sm.PROBE_SHAPE} probe record for the served identity hash {ident.fingerprint[:12]}")
        else:
            _out(f"preflight: probe record {record} passed {sm.PROBE_SHAPE} for this identity hash")
    manifest, doc = _load_manifest(ctx), _load_prescreen(ctx)
    if manifest is not None:
        moved = sm.moved_key_rows(manifest)
        if moved:
            failures.append("key_rows_moved")
            _out(f"preflight: {len(moved)} key rows are no longer the file the draw recorded (moved, gone or changed): "
                 + " ".join(moved) + "; R2 is recorded as not run once a key row has moved")
    _spark_population_lines(ctx, manifest, doc)
    if failures:
        _out("preflight: FAIL " + ",".join(failures))
        return ExitCode.FAIL
    snap = ctx.spark_snapshot()
    _out(f"preflight: ok machine=spark n_ctx={ident.n_ctx} fingerprint={ident.fingerprint[:12]} run_id={snap.get('run_id_last', '')}")
    return ExitCode.OK


def cmd_preflight(ctx: Context) -> int:
    if ctx.machine == pr.MACHINE_SPARK:
        return _preflight_spark(ctx)
    ok, failures = run_preflight(ctx, need_identity=True)
    if not ok:
        _out("preflight: FAIL " + ",".join(failures))
        return ExitCode.FAIL
    ident = ctx.identity
    _out(f"preflight: ok tier={ident.tier} n_ctx={ident.n_ctx} fingerprint={ident.fingerprint[:12]}")
    return ExitCode.OK


# =========================================================================== draw
def _trial_control_hashes(ctx: Context) -> set[str]:
    """Content hashes of the files a trial used as control books. A listed file with one of these hashes is counted
    in the frame and never sampled, so no key row can have had model output before the seal."""
    ledger = pk.read_json(ctx.root / pk.TRIAL_DIR / pk.TRIAL_INPUTS_FILE, {})
    return {v["content_hash"] for v in ledger.values() if v.get("kind") == "control" and v.get("content_hash")}


def cmd_draw(ctx: Context) -> int:
    failed = _preflight_or_report(ctx, need_identity=True)
    if failed is not None:
        return failed
    manifest_path = ctx.root / MANIFEST_FILE
    if manifest_path.exists():
        _out("draw: FAIL manifest exists; the draw is recorded and is not redone")
        return ExitCode.FAIL

    entries = pf.list_sources(
        ctx.library.library_root, ctx.intake.resolve_download_source(), ctx.taxonomy, downloads_depth=ctx.args.downloads_depth
    )
    pf.classify_entries(entries, now=ctx.now(), settle_s=ctx.args.settle_s, control_hashes=_trial_control_hashes(ctx))
    ident = ctx.identity
    manifest = pf.build_manifest(
        entries,
        seed=ctx.args.seed,
        pilot_size=ctx.args.pilot_size,
        dev_size=ctx.args.dev_size,
        downloads_depth=ctx.args.downloads_depth,
        downloads_sample=ctx.args.downloads_sample,
        provenance={
            "identity_fingerprint": ident.fingerprint,
            "weights_file": ident.weights_file,
            "quantisation": ident.quantisation,
            "n_ctx": ident.n_ctx,
            "build": ident.build,
            "tier": ident.tier,
        },
    )
    sheet_count = pf.write_prescreen_sheet(ctx.root / SHEET_FILE, manifest, ctx.pages_fn)
    _atomic_write(manifest_path, _dump(manifest))  # written last: no manifest unless everything else worked

    _out(f"draw: listed={manifest['listing_total']}")
    for source in pf.SOURCES:
        counts = manifest["counts"][source]
        _out(f"draw: {source} " + " ".join(f"{state}={counts.get(state, 0)}" for state in pf.ALL_STATES))
    roles: dict[str, int] = {}
    for r in manifest["rows"]:
        roles[r["role"]] = roles.get(r["role"], 0) + 1
    _out("draw: roles " + " ".join(f"{k}={roles.get(k, 0)}" for k in (pf.ROLE_PILOT, pf.ROLE_DEV, pf.ROLE_RESERVE, pf.ROLE_KEY, pf.ROLE_SHELVED)))
    downloads = manifest["downloads"]
    downloads_roles = Counter(r["role"] for r in manifest["rows"] if r["source"] == pf.SRC_DOWNLOADS)
    _out(
        f"draw: downloads depth={downloads['depth']} in_frame={downloads['in_frame']}"
        f" key={downloads_roles[pf.ROLE_KEY]} reserve={downloads_roles[pf.ROLE_RESERVE]}"
    )
    _out(f"draw: downloads_also_shelved={manifest['downloads_also_shelved']}")
    _out(f"draw: sheet rows={sheet_count} manifest digest={pf.manifest_digest(manifest)[:12]}")
    return ExitCode.OK


# =========================================================================== prescreen
def _load_manifest(ctx: Context) -> dict | None:
    path = ctx.root / MANIFEST_FILE
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def cmd_prescreen(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    if pk.prescreen_closed(ctx.root):
        _out("prescreen: FAIL closed; key packets has run or the key is sealed")
        return ExitCode.FAIL
    manifest = _load_manifest(ctx)
    if manifest is None:
        _out("prescreen: FAIL no manifest; run draw first")
        return ExitCode.FAIL
    sheet_path = Path(ctx.args.sheet) if ctx.args.sheet else ctx.root / SHEET_FILE
    if not sheet_path.exists():
        _out("prescreen: FAIL no sheet")
        return ExitCode.FAIL

    result = pf.apply_prescreen(manifest, pf.read_prescreen_sheet(sheet_path), ctx.taxonomy)
    if not result.ok:
        _out(f"prescreen: rejected errors={len(result.errors)}")
        for ref, code in result.errors:  # a row id (checked for its shape) or a sheet line number, never cell text
            _out(f"prescreen: {ref if ref.startswith('line ') else 'row ' + ref} {code}")
        return ExitCode.FAIL

    decisions = result.decisions
    cleared = pf.cleared_rows(manifest, decisions)
    blind = pf.pick_blind_labels(manifest, decisions, seed=manifest["seed"])
    by_id = {r["row_id"]: r for r in manifest["rows"]}
    _atomic_write(
        ctx.root / PRESCREEN_FILE,
        _dump({"manifest_digest": pf.manifest_digest(manifest), "seed": manifest["seed"], "rows": decisions}),
    )
    _atomic_write(ctx.root / CLEARED_FILE, _dump(cleared))
    _atomic_write(ctx.root / BLIND_FILE, _dump(blind))

    n_cleared = sum(1 for d in decisions.values() if d["decision"] == pf.DECISION_CLEARED)
    n_private = sum(1 for d in decisions.values() if d["decision"] == pf.DECISION_PRIVATE)
    n_pending = sum(1 for d in decisions.values() if d["pending"])
    _out(f"prescreen: rows={len(decisions)} cleared={n_cleared} private={n_private} pending={n_pending}")
    _out(f"prescreen: cleared_rows={len(cleared)} blind_labels={len(blind)} "
         f"blind_opaque={sum(1 for rid in blind if by_id[rid]['name_class'] == pf.NAME_OPAQUE)}")
    return ExitCode.WARN if n_pending else ExitCode.OK


# =========================================================================== status
def cmd_status(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    manifest = _load_manifest(ctx)
    if manifest is None:
        _out("status: manifest absent")
    else:
        _out(f"status: manifest present digest={pf.manifest_digest(manifest)[:12]} rows={len(manifest['rows'])}")
    prescreen_path = ctx.root / PRESCREEN_FILE
    if prescreen_path.exists():
        rows = json.loads(prescreen_path.read_text(encoding="utf-8"))["rows"]
        _out("status: prescreen present "
             f"cleared={sum(1 for d in rows.values() if d['decision'] == pf.DECISION_CLEARED)} "
             f"private={sum(1 for d in rows.values() if d['decision'] == pf.DECISION_PRIVATE)} "
             f"pending={sum(1 for d in rows.values() if d['pending'])}")
    else:
        _out("status: prescreen absent")
    for label, name in (("cleared_rows", CLEARED_FILE), ("blind_labels", BLIND_FILE)):
        path = ctx.root / name
        count = len(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None
        _out(f"status: {label} " + ("absent" if count is None else f"count={count}"))
    design = pk.load_design(ctx.root)
    _out("status: design " + ("absent" if design is None else f"frozen digest={design['digest']}"))
    packets = ctx.root / pk.PACKETS_DIR
    _out(f"status: packets count={sum(1 for _ in packets.glob('*.txt')) if packets.exists() else 0}")
    _out(f"status: truth rows={len(pk.load_truth(ctx.root))} blind rows={len(pk.load_blind(ctx.root))}")
    sealed = pk.load_sealed(ctx.root)
    _out("status: key " + ("unsealed" if sealed is None else f"sealed digest={sealed['digest'][:12]} rows={len(sealed['rows'])}"
                          f" amendments={len(pk.amendments(ctx.root))}"))
    answers = ctx.root / "answers"
    _out(f"status: answers records={sum(1 for _ in answers.glob('*/*.json')) if answers.exists() else 0}")
    return ExitCode.OK


# =========================================================================== freeze and key
def _load_prescreen(ctx: Context) -> dict | None:
    return pk.read_json(ctx.root / PRESCREEN_FILE)


def _taxonomy_path(ctx: Context) -> Path | None:
    return Path(ctx.args.taxonomy) if ctx.args.taxonomy else None


def _limits_from_args(pairs: list[str]) -> Limits:
    from dataclasses import fields

    allowed = {f.name: f.type for f in fields(Limits)}
    values: dict[str, int] = {}
    for pair in pairs:
        name, sep, raw = pair.partition("=")
        if not sep or name not in allowed or not raw.lstrip("-").isdigit():
            raise ValueError("limit must be NAME=INT with a known name")
        values[name] = int(raw)
    return Limits(**values)


def cmd_freeze(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    manifest = _load_manifest(ctx)
    if manifest is None:
        _out("freeze: FAIL no manifest; run draw first")
        return ExitCode.FAIL
    a = ctx.args
    try:
        limits = _limits_from_args(a.limit)
        rules = pk.Rules(
            tolerable_misfile_rate=a.tolerable_misfile_rate, show_share_min=a.show_share, show_lb_min=a.show_lb,
            nonlib_shown_max=a.nonlib_shown_max, shelved_miss_max=a.shelved_miss_max,
            skim_min_rows=a.skim_min_rows, skim_lb_min=a.skim_lb,
        )
    except ValueError:
        _out("freeze: FAIL a limit or rule is invalid")
        return ExitCode.FAIL
    try:
        result = pk.freeze(ctx.root, manifest, ctx.taxonomy, taxonomy_path=_taxonomy_path(ctx), limits=limits,
                           rules=rules, report_dir=ctx.report_dir)
    except pk.OrderRefused as exc:
        _out(f"freeze: FAIL {exc}")
        return ExitCode.FAIL
    _out(f"freeze: design digest={result['digest']} manifest digest={result['design']['manifest_digest'][:12]}")
    _out(f"freeze: taxonomy digest={result['design']['taxonomy_digest'][:12]} preregistration rendered")
    return ExitCode.OK


def _key_context(ctx: Context):
    """(manifest, prescreen doc, design doc) or an exit code when something upstream is missing."""
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    manifest, doc, design = _load_manifest(ctx), _load_prescreen(ctx), pk.load_design(ctx.root)
    if manifest is None or doc is None:
        _out("key: FAIL manifest or pre-screen missing")
        return ExitCode.FAIL
    if design is None:
        _out("key: FAIL the design is not frozen; run freeze first")
        return ExitCode.FAIL
    return manifest, doc, design


def _key_packets(ctx: Context, manifest: dict, doc: dict, design: dict) -> int:
    try:
        result = pk.write_packets(ctx.root, manifest, doc, design["design"], probe=ctx.probe)
    except pk.OrderRefused as exc:
        _out(f"key packets: FAIL {exc}")
        return ExitCode.FAIL
    if result.reverted:
        pk.revert_to_private(ctx.root, manifest, doc, result.reverted)
    _out(f"key packets: written={len(result.written)} unreadable={len(result.unreadable)} reverted_to_private={len(result.reverted)}")
    for row_id in sorted(result.reverted):
        _out(f"key packets: row {row_id} " + ",".join(result.reverted[row_id]))
    return ExitCode.WARN if result.reverted else ExitCode.OK


def _read_record_file(path: str):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _key_truth(ctx: Context, manifest: dict, doc: dict, *, blind: bool) -> int:
    a = ctx.args
    label = "key blind" if blind else "key truth"
    rows = {r["row_id"]: r for r in pf.key_rows(manifest)}
    if a.row not in rows:
        _out(f"{label}: FAIL row {a.row} is not a key row")
        return ExitCode.FAIL
    if blind and a.row not in pk.read_json(ctx.root / BLIND_FILE, []):
        _out(f"{label}: FAIL row {a.row} is not a blind pick")
        return ExitCode.FAIL
    raw = _read_record_file(a.file)
    if raw is None:
        _out(f"{label}: FAIL row {a.row} the record file is unreadable")
        return ExitCode.FAIL
    record, errors = pk.validate_truth(
        raw, row=rows[a.row], decision=doc["rows"].get(a.row, {}), taxonomy=ctx.taxonomy,
        by="joe" if blind else a.by, min_year=metadata._MIN_PLAUSIBLE_YEAR, max_year=metadata._MAX_PLAUSIBLE_YEAR,
    )
    if errors:
        _out(f"{label}: row {a.row} rejected " + ",".join(errors))
        return ExitCode.FAIL
    try:
        outcome = "stored" if blind else pk.store_truth(ctx.root, record, reason=a.reason)
        if blind:
            pk.store_blind(ctx.root, record)
    except pk.OrderRefused as exc:
        _out(f"{label}: FAIL {exc}")
        return ExitCode.FAIL
    _out(f"{label}: row {a.row} {outcome}")
    return ExitCode.OK


def _key_seal(ctx: Context, manifest: dict, doc: dict, design: dict) -> int:
    try:
        result = pk.seal(ctx.root, manifest, doc, design["design"], ctx.taxonomy, report_dir=ctx.report_dir)
    except pk.IncompleteKey as exc:
        _out(f"key seal: FAIL {exc} count={len(exc.row_ids)}")
        for row_id in exc.row_ids:
            _out(f"key seal: row {row_id}")
        return ExitCode.FAIL
    except pk.OrderRefused as exc:
        _out(f"key seal: FAIL {exc}")
        return ExitCode.FAIL
    _out(f"key seal: sealed digest={result.digest[:12]} rows={result.rows}")
    _out(f"key seal: blind agree={result.blind_agree} of {result.blind_n} overridden={result.blind_overridden} "
         f"key_check={'passed' if result.key_check_passed else 'FAILED'}")
    return ExitCode.OK if result.key_check_passed else ExitCode.WARN


def cmd_key(ctx: Context) -> int:
    sub = ctx.args.key_command
    if sub == "purge":
        failed = _preflight_or_report(ctx)
        if failed is not None:
            return failed
        try:
            removed = pk.purge(ctx.root, target_root=Path(ctx.args.root) if ctx.args.root else None)
        except pk.PurgeRefused as exc:
            _out(f"key purge: FAIL {exc}")
            return ExitCode.FAIL
        _out(f"key purge: removed={len(removed)}")
        return ExitCode.OK
    upstream = _key_context(ctx)
    if isinstance(upstream, int):
        return upstream
    manifest, doc, design = upstream
    if sub == "packets":
        return _key_packets(ctx, manifest, doc, design)
    if sub in ("truth", "blind"):
        return _key_truth(ctx, manifest, doc, blind=sub == "blind")
    return _key_seal(ctx, manifest, doc, design)


# =========================================================================== trial, run, repeat-check
def _limits_for(ctx: Context, design: dict | None) -> Limits:
    return pk.limits_from_design(design["design"]) if design is not None else Limits()


def _make_client(ctx: Context):
    return ctx.client_factory(ctx.intake)


def _print_counts(prefix: str, counts) -> None:
    _out(f"{prefix}: " + " ".join(f"{state}={counts.get(state, 0)}" for state in pr.RUN_STATES))


def _stop_message(prefix: str, report: pr.RunReport) -> None:
    if report.stopped == "unanswered":
        _out(f"{prefix}: STOPPED no answer for {pr.UNANSWERED_STOP} rows in a row (last: row {report.stop_row}) while the "
             "server still identifies itself; the run is not void; run it again later and it asks only the rows with no answer")
        return
    if report.stopped == "unreadable_record":
        _out(f"{prefix}: STOPPED the stored record for row {report.stop_row} cannot be read; nothing was asked for that row; "
             "the record needs a look before the run goes on")
        return
    if report.stopped == "unreachable":
        _out(f"{prefix}: STOPPED the model could not be reached or identified after row {report.stop_row}; "
             "the run is not void; run it again when the server is back and it asks only the rows with no answer")
        return
    _out(f"{prefix}: STOPPED the served build changed ({report.stopped}) on row {report.stop_row}; that answer was not stored")


def _spark_gate(ctx: Context, prefix: str, *, asking: bool = True) -> dict | int:
    """For commands that ask the model. On the Blackwell: ``{}`` (and a refusal if an attestation was given, since
    nothing would record it). On the Spark: the quiet-window attestation, or an exit code. The Spark shows no
    running-request count, so a person must attest that nothing else is using it; it is recorded with a time."""
    given = (getattr(ctx.args, "quiet_attested_by", "") or "").strip()
    if ctx.machine != pr.MACHINE_SPARK:
        if given:
            _out(f"{prefix}: FAIL --quiet-attested-by belongs to --machine spark")
            return ExitCode.FAIL
        return {}
    if not asking:
        return {}
    if not given:
        _out(f"{prefix}: FAIL --machine spark needs --quiet-attested-by NAME: the Spark shows no running-request count, "
             "so someone must attest that no other job is using it; nothing was asked")
        return ExitCode.FAIL
    return {"by": given, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ctx.now()))}


def _spark_summary_extra(ctx: Context, withheld: list, gate: dict, prior: dict | None, stopped: str | None) -> dict:
    """The run-summary fields a Spark run adds. Sessions of one run (a resumed run) are merged."""
    prior = prior or {}
    attestations = list(prior.get("quiet_attestations") or [])
    if gate:
        attestations.append(gate)
    extra = {
        "machine": pr.MACHINE_SPARK,
        "population": pr.POPULATION_PRIVATE_WITHHELD,
        "withheld_rows": sorted(r.row_id for r in withheld),
        "spark_identity": sm.merge_snapshots(prior.get("spark_identity"), ctx.spark_snapshot()),
        "quiet_attestations": attestations,
    }
    if stopped in ("weights", "headers"):
        extra["stop_reason"] = "identity_changed"
    return extra


def _trial_limits(ctx: Context, design: dict | None) -> Limits | None:
    if ctx.args.limit:
        try:
            return _limits_from_args(ctx.args.limit)
        except ValueError:
            return None
    return _limits_for(ctx, design)


def cmd_trial(ctx: Context) -> int:
    failed = _preflight_or_report(ctx, need_identity=True)
    if failed is not None:
        return failed
    a = ctx.args
    spark = ctx.machine == pr.MACHINE_SPARK
    if spark and a.control:
        _out("trial: FAIL a control file has not been through the pre-screen, so the Spark trial takes canaries "
             "and cleared development rows only")
        return ExitCode.FAIL
    design = pk.load_design(ctx.root)
    limits = _trial_limits(ctx, design)
    if limits is None:
        _out("trial: FAIL a limit is invalid")
        return ExitCode.FAIL
    dev_rows: list[dict] = []
    if a.dev_row or a.all_dev:
        manifest, doc = _load_manifest(ctx), _load_prescreen(ctx)
        if manifest is None or doc is None:
            _out("trial: FAIL development rows need the manifest and the pre-screen")
            return ExitCode.FAIL
        cleared = {rid for rid, d in doc["rows"].items() if d["decision"] == pf.DECISION_CLEARED}
        dev = {r["row_id"]: r for r in manifest["rows"] if r["role"] == pf.ROLE_DEV}
        wanted = sorted(set(a.dev_row))
        for rid in wanted:
            if rid not in dev or rid not in cleared:
                _out(f"trial: FAIL row {rid if pf._ROW_ID_SHAPE.fullmatch(rid) else '(unknown)'} is not a cleared development row")
                return ExitCode.FAIL
        if a.all_dev:
            wanted = sorted(set(wanted) | (cleared & set(dev)))
        dev_rows = [dev[rid] for rid in wanted]
    controls = []
    drawn = _load_manifest(ctx)  # once a draw exists, compare by content (a copy under another name is caught)
    sampled_hashes = {r["content_hash"] for r in drawn["rows"] if r["role"] != pf.ROLE_DEV} if drawn else set()
    for raw in a.control:
        path = Path(raw)
        if not path.is_file() or path.suffix.lower() not in (".pdf", ".epub"):
            _out("trial: FAIL a control file is missing or not a pdf or epub")
            return ExitCode.FAIL
        item = pr.control_input(path)
        if item["content_hash"] in sampled_hashes:
            _out("trial: FAIL a control file has the content of a sampled row; no sampled row may have model output "
                 "before the seal (only a development row may be a control)")
            return ExitCode.FAIL
        controls.append(item)

    trial_root = ctx.root / pk.TRIAL_DIR
    error_log = ctx.root / pk.READER_LOG
    # canaries are rebuilt with new tokens on every trial, so they are always asked afresh
    canaries = pr.build_canaries(trial_root / "canaries", a.canaries, token_fn=ctx.token_fn) if a.canaries else []
    if canaries:  # the first canary goes down the cleared path: it gets a packet for the second reader
        first = ctx.probe(Path(canaries[0]["path"]), limits, error_log=error_log)
        packet = trial_root / "packets" / f"{canaries[0]['id']}.txt"
        packet.parent.mkdir(parents=True, exist_ok=True)
        packet.write_text(pk.make_packet({"row_id": canaries[0]["id"], "format": "epub"}, first), encoding="utf-8", newline="\n")
    inputs = canaries + controls
    inputs += [{"id": r["row_id"], "kind": "dev", "path": r["path"], "content_hash": r["content_hash"]} for r in dev_rows]
    ledger = pk.read_json(trial_root / pk.TRIAL_INPUTS_FILE, {})
    ledger.update({i["id"]: {"kind": i["kind"], "content_hash": i["content_hash"]} for i in inputs})
    pk.write_json(trial_root / pk.TRIAL_INPUTS_FILE, ledger)

    store, state_dir = pr.trial_space(ctx.root, ctx.taxonomy, limits, ctx.identity, ignore_check=ctx.ignore_check,
                                      forbidden_roots=ctx.forbidden_roots())
    asked = inputs
    if spark:  # a private canary stands for a private row: the Spark is never sent it, and the trial says so
        asked = [i for i in inputs if not i.get("private")]
        pk.write_json(state_dir / "withheld.json", {"machine": pr.MACHINE_SPARK, "population": pr.POPULATION_PRIVATE_WITHHELD,
                                                    "withheld": sorted(i["id"] for i in inputs if i.get("private"))})
    report = pr.process_rows(
        pr.trial_rows(asked), store=store, client=_make_client(ctx), ident=ctx.identity, taxonomy=ctx.taxonomy,
        taxonomy_version=ctx.taxonomy.version, limits=limits, state_dir=state_dir, error_log=error_log, probe=ctx.probe,
    )
    _out(f"trial: inputs={len(inputs)} canaries={len(canaries)} controls={len(controls)} dev={len(dev_rows)}")
    if spark:
        withheld_ids = sorted(i["id"] for i in inputs if i.get("private"))
        _out(f"trial: machine=spark population={pr.POPULATION_PRIVATE_WITHHELD} withheld={len(withheld_ids)}"
             + (" " + " ".join(withheld_ids) if withheld_ids else ""))
    if canaries:  # only the cleared canary's token is printed: the Unit 9 check needs a private token to stay unseen
        shown = [c["token"] for c in canaries if not c["private"]]
        _out(f"trial: canary_tokens={','.join(shown)} private_canaries={len(canaries) - len(shown)}")
    _print_counts("trial", report.counts)
    _out(f"trial: asked={report.asked} cached={report.cached} finished_before={report.skipped_finished}")
    echoed, assessed = pr.canary_echo(store, state_dir, inputs)
    if assessed:
        _out(f"trial: canary_token_in_title={echoed} of {assessed}")
    if dev_rows:
        counts = pr.pattern_trip_counts(dev_rows, limits, error_log=error_log, probe=ctx.probe)
        _out(f"trial: pattern_trips over {len(dev_rows)} cleared development rows " + " ".join(f"{k}={v}" for k, v in counts.items()))
    if report.stopped:
        _stop_message("trial", report)
        return ExitCode.FAIL
    return ExitCode.WARN if report.incomplete else ExitCode.OK


def cmd_trial_truth(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    a = ctx.args
    ledger = pk.read_json(ctx.root / pk.TRIAL_DIR / pk.TRIAL_INPUTS_FILE, {})
    if a.row not in ledger or ledger[a.row]["kind"] == "canary":
        _out("trial-truth: FAIL not a control or development input of the trial")
        return ExitCode.FAIL
    raw = _read_record_file(a.file)
    if raw is None:
        _out("trial-truth: FAIL the record file is unreadable")
        return ExitCode.FAIL
    record, errors = pk.validate_truth(
        raw, row={"row_id": a.row, "name_class": ""}, decision={}, taxonomy=ctx.taxonomy, by=a.by,
        min_year=metadata._MIN_PLAUSIBLE_YEAR, max_year=metadata._MAX_PLAUSIBLE_YEAR,
    )
    if errors:
        _out(f"trial-truth: row {a.row} rejected " + ",".join(errors))
        return ExitCode.FAIL
    pk.store_trial_truth(ctx.root, record)
    _out(f"trial-truth: row {a.row} stored")
    return ExitCode.OK


_FULL_DIGEST_HINT = "give the full digest that freeze printed (64 characters)"


def _design_gate(ctx: Context, manifest: dict, design: dict, prefix: str) -> int | None:
    """The design rebuilt from the code, the taxonomy file and the manifest as they stand must be the
    frozen design. Only the names of the parts that differ are printed."""
    parts = pk.design_differences(design["design"], manifest, ctx.taxonomy, taxonomy_path=_taxonomy_path(ctx))
    if parts:
        _out(f"{prefix}: FAIL the code or inputs no longer match the freeze; differing parts: {','.join(parts)}")
        return ExitCode.FAIL
    return None


def _run_context(ctx: Context, *, need_model: bool, prefix: str):
    """(manifest, prescreen doc, design doc, sealed key) after both digests check out, or an exit code.
    ``prefix`` is the command's own name (run, replay, repeat-check): every refusal prints it."""
    failed = _preflight_or_report(ctx, need_identity=need_model)
    if failed is not None:
        return failed
    manifest, doc, design = _load_manifest(ctx), _load_prescreen(ctx), pk.load_design(ctx.root)
    if manifest is None or doc is None or design is None:
        _out(f"{prefix}: FAIL the manifest, pre-screen or design freeze is missing")
        return ExitCode.FAIL
    sealed = pk.load_sealed(ctx.root)
    if sealed is None:
        _out(f"{prefix}: FAIL the key is not sealed")
        return ExitCode.FAIL
    if ctx.args.design_digest != design["digest"]:
        _out(f"{prefix}: FAIL the design digest given is not the frozen design; {_FULL_DIGEST_HINT}")
        return ExitCode.FAIL
    if sealed["design_digest"] != design["digest"] or design["design"]["manifest_digest"] != pf.manifest_digest(manifest):
        _out(f"{prefix}: FAIL the sealed key, the design and the manifest do not match")
        return ExitCode.FAIL
    gate = _design_gate(ctx, manifest, design, prefix)
    if gate is not None:
        return gate
    return manifest, doc, design, sealed


def _find_run_folder(ctx: Context, design_digest: str, prefix: str, fingerprint: str = "") -> Path | None:
    """The run folder of one build. With several, the build is named by its fingerprint and the refusal
    lists the fingerprints on hand."""
    base = ctx.root / pr.RUN_DIR
    found = sorted(base.glob(f"{design_digest[:12]}-*")) if base.exists() else []
    if fingerprint:
        found = [f for f in found if f.name.split("-", 1)[1].startswith(fingerprint[:12])]
    if len(found) == 1:
        return found[0]
    on_hand = ",".join(f.name.split("-", 1)[1] for f in sorted(base.glob(f"{design_digest[:12]}-*"))) if base.exists() else ""
    if not found:
        _out(f"{prefix}: FAIL no run folder for this design" + (f" and that fingerprint; fingerprints on hand: {on_hand}" if fingerprint else ""))
    else:
        _out(f"{prefix}: FAIL several builds have run folders for this design; name one with --fingerprint; on hand: {on_hand}")
    return None


def cmd_run(ctx: Context) -> int:
    replay_only = ctx.args.replay
    spark = ctx.machine == pr.MACHINE_SPARK
    gate = _spark_gate(ctx, "replay" if replay_only else "run", asking=not replay_only)
    if isinstance(gate, int):
        return gate
    upstream = _run_context(ctx, need_model=not replay_only, prefix="replay" if replay_only else "run")
    if isinstance(upstream, int):
        return upstream
    manifest, doc, design, sealed = upstream
    rows = pr.rows_for_run(manifest, doc["rows"])
    withheld: list[pr.RunRow] = []
    if spark:  # every private row stays out of the Spark's reach: it is dropped before anything is asked
        rows, withheld = pr.split_withheld(rows)
    limits = pk.limits_from_design(design["design"])
    store = CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())

    if replay_only:
        state_dir = _find_run_folder(ctx, design["digest"], "replay", ctx.args.fingerprint)
        if state_dir is None:
            return ExitCode.FAIL
        result = pr.replay(state_dir, store, rows, taxonomy=ctx.taxonomy, limits=limits,
                           error_log=ctx.root / pk.READER_LOG, probe=ctx.probe)
        _out(f"replay: identical={'yes' if result.identical else 'no'} rebuilt={result.rebuilt} "
             f"not_rebuildable={result.not_rebuildable} differing_records={len(result.differing_records)}")
        for rid in result.text_changed:
            _out(f"replay: text digest changed for row {rid}")
        for rid in result.rebuilt_differs:
            _out(f"replay: rebuilt card differs for row {rid}")
        return ExitCode.OK if result.identical else ExitCode.FAIL

    _out(f"run: build fingerprint={ctx.identity.fingerprint[:12]}")
    state_dir = pr.run_folder(ctx.root, design["digest"], ctx.identity)
    summary_path = state_dir / "run_summary.json"
    prior_summary = pk.read_json(summary_path, {})
    if prior_summary.get("void"):
        _out("run: FAIL this run is void; its records are kept and nothing here sets them aside")
        return ExitCode.FAIL
    if spark:
        _out(f"run: machine=spark population={pr.POPULATION_PRIVATE_WITHHELD} withheld={len(withheld)} asked_population={len(rows)}")
    report = pr.run_after_opening(
        rows, opening_root=ctx.root, store=store, client=_make_client(ctx), ident=ctx.identity, taxonomy=ctx.taxonomy,
        limits=limits, state_dir=state_dir, error_log=ctx.root / pk.READER_LOG, probe=ctx.probe, token_fn=ctx.token_fn,
        ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots(),
        announce=lambda o: _out(f"run: opening canary: ok token_in_title={'yes' if o['token_in_title'] else 'no'}"),
    )
    if report is None:
        _out("run: FAIL the opening canary did not come back as a valid card with a grounded title; no row was asked")
        return ExitCode.FAIL
    if not report.stopped and not report.loud:
        report.loud = pr.loud_failure(state_dir, store, rows)
    pr.write_summary(state_dir, store, design_digest=design["digest"], ident=ctx.identity, report=report,
                     extra=_spark_summary_extra(ctx, withheld, gate, prior_summary, report.stopped) if spark else None)
    states = pr.all_states(state_dir)
    _out(f"run: rows={len(rows)} recorded={len(states)} asked={report.asked} cached={report.cached} "
         f"finished_before={report.skipped_finished}")
    _print_counts("run", Counter(s["state"] for s in states.values()))
    if report.stopped:
        if spark and report.stopped in ("weights", "headers"):
            _out(f"run: STOPPED identity_changed on row {report.stop_row}; the Spark's served build changed; that answer was not stored")
        else:
            _stop_message("run", report)
        return ExitCode.FAIL
    if report.loud:
        _out(f"run: FAIL {report.loud}; the run is void")
        return ExitCode.FAIL
    return ExitCode.WARN if report.incomplete else ExitCode.OK


def cmd_repeat_check(ctx: Context) -> int:
    spark = ctx.machine == pr.MACHINE_SPARK
    gate = _spark_gate(ctx, "repeat-check")
    if isinstance(gate, int):
        return gate
    upstream = _run_context(ctx, need_model=True, prefix="repeat-check")
    if isinstance(upstream, int):
        return upstream
    manifest, doc, design, sealed = upstream
    state_dir = pr.run_folder(ctx.root, design["digest"], ctx.identity)
    if not (state_dir / "run_summary.json").exists():
        _out("repeat-check: could not assess; no finished run exists for the served build")
        return ExitCode.FAIL
    if pk.read_json(state_dir / "run_summary.json", {}).get("void"):
        _out("repeat-check: FAIL this run is void and is never re-checked")
        return ExitCode.FAIL
    rows = pr.rows_for_run(manifest, doc["rows"])
    store = CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    key_ids = [r["row_id"] for r in pf.key_rows(manifest)]
    if spark:
        rows, withheld = pr.split_withheld(rows)
        kept = {r.row_id for r in rows}
        _out(f"repeat-check: machine=spark; the {pr.REPEAT_ROWS} rows are drawn from non-withheld key rows only "
             f"({sum(1 for i in key_ids if i in kept)} of {len(key_ids)} key rows; {len(withheld)} withheld)")
        key_ids = [i for i in key_ids if i in kept]
    result = pr.repeat_check(
        state_dir, store, rows, key_ids, client=_make_client(ctx), ident=ctx.identity, taxonomy=ctx.taxonomy,
        limits=pk.limits_from_design(design["design"]), seed=manifest["seed"], error_log=ctx.root / pk.READER_LOG,
        probe=ctx.probe,
    )
    if spark:  # the repeat check wrote its own file; this adds where it was drawn from and what served it
        record = pk.read_json(state_dir / "repeat_check.json", {})
        record.update({"machine": pr.MACHINE_SPARK, "population": pr.POPULATION_PRIVATE_WITHHELD,
                       "drawn_from": "non_withheld_key_rows", "spark_identity": ctx.spark_snapshot(),
                       "quiet_attestations": [gate]})
        pk.write_json(state_dir / "repeat_check.json", record)
    if not result.assessed:
        _out(f"repeat-check: could not assess ({result.reason})")
        return ExitCode.FAIL
    _out(f"repeat-check: rows={result.rows} differing={len(result.differing)}")
    for rid, fields in sorted(result.differing.items()):
        _out(f"repeat-check: row {rid} " + ",".join(fields))
    return ExitCode.WARN if result.differing else ExitCode.OK


# =========================================================================== score
def _card_of(store: CardStore, state: dict) -> dict | None:
    if not state.get("key"):
        return None
    record = pr._record_by_id(store, state["key"])  # noqa: SLF001 - same package
    return record["card"] if record else None


def _shelved_truth(m: dict) -> dict:
    shelf = " | ".join(m["shelf"]) if m.get("shelf") else ""
    return {"kind": "book", "title": "", "authors": [], "acceptable_years": [], "acceptable_shelves": [shelf] if shelf else [],
            "best_shelf": shelf, "name_quality": "well_formed" if m["name_class"] == pf.NAME_NAMED else "opaque"}


def _score_input(manifest: dict, decisions: dict, key_rows: dict, state_dir: Path, store: CardStore) -> list[dict]:
    """One dict per run row: where it came from, what the run did, what the card says, what the key says."""
    states = pr.all_states(state_dir)
    by_id = {r["row_id"]: r for r in manifest["rows"]}
    out = []
    for rr in pr.rows_for_run(manifest, decisions):
        m = by_id[rr.row_id]
        state = states.get(rr.row_id, {"state": pr.ST_NOT_ASSESSED, "attempts": 0})
        shelved = m["role"] == pf.ROLE_SHELVED
        truth = _shelved_truth(m) if shelved else key_rows.get(rr.row_id)
        if truth is None:
            continue
        out.append({
            "row_id": rr.row_id, "source": m["source"], "format": m["format"], "content_hash": m["content_hash"],
            "state": state["state"], "attempts": state.get("attempts", 0), "card": _card_of(store, state),
            "truth": truth, "shelved": shelved,
        })
    return out


def _write_text(path: Path, text: str) -> None:
    _atomic_write(path, text)


def cmd_score(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    if ctx.args.trial:
        return _score_trial(ctx)
    manifest, doc, design = _load_manifest(ctx), _load_prescreen(ctx), pk.load_design(ctx.root)
    sealed = pk.load_sealed(ctx.root)
    if manifest is None or doc is None or design is None or sealed is None:
        _out("score: FAIL needs the manifest, the pre-screen, the frozen design and a sealed key")
        return ExitCode.FAIL
    if ctx.args.design_digest != design["digest"]:
        _out(f"score: FAIL the design digest given is not the frozen design; {_FULL_DIGEST_HINT}")
        return ExitCode.FAIL
    gate = _design_gate(ctx, manifest, design, "score")
    if gate is not None:
        return gate
    state_dir = _find_run_folder(ctx, design["digest"], "score", ctx.args.fingerprint)
    if state_dir is None:
        return ExitCode.FAIL
    if not (state_dir / "run_summary.json").exists():
        _out("score: FAIL that run did not finish (it has no run summary), so its last checks never ran; "
             "run must be started again first")
        return ExitCode.FAIL
    run_summary = pk.read_json(state_dir / "run_summary.json", {})
    if run_summary.get("void"):
        _out("score: FAIL this run is void and is never scored")
        return ExitCode.FAIL
    machine = pr.summary_machine(run_summary)
    if machine != ctx.machine:  # a Spark run scored as the Blackwell would overwrite the Blackwell's summary.md
        _out(f"score: FAIL that run was made on the {machine}; score it with --machine {machine}")
        return ExitCode.FAIL
    spark = machine == pr.MACHINE_SPARK
    out_dir = Path(ctx.args.report_dir) if ctx.args.report_dir else ctx.report_dir
    summary_file = out_dir / (f"summary-spark-{state_dir.name.split('-', 1)[1]}.md" if spark else "summary.md")
    if spark and summary_file.exists():  # checked before anything is written: a refusal leaves everything as it was
        _out("score: FAIL that Spark build already has a summary file; it is never overwritten")
        return ExitCode.FAIL
    rules = design["design"]["rules"]  # thresholds come from the freeze, never from code defaults
    store = CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    passed = bool(sealed["blind"]["key_check_passed"])
    seed = manifest["seed"]
    result = ps.score_rows(_score_input(manifest, doc["rows"], sealed["rows"], state_dir, store), rules, seed=seed,
                           key_check_passed=passed)
    amended = None
    if pk.amendments(ctx.root):
        amended = ps.score_rows(_score_input(manifest, doc["rows"], pk.effective_key(ctx.root, amended=True), state_dir, store),
                                rules, seed=seed, key_check_passed=passed)
    blind = {"n": len(sealed["blind"]["picked"]), "agree": sealed["blind"]["agree"], "overridden": sealed["blind"]["overridden"]}
    repeat = pk.read_json(state_dir / "repeat_check.json")

    names = {r["row_id"]: Path(r["path"]).name for r in manifest["rows"]}
    full = ps.render_full(result, names, amended=amended)
    summary = ps.render_summary(result, rules=rules, design_digest=design["digest"], key_digest=sealed["digest"], blind=blind,
                                amended=amended, repeat=repeat)
    if spark:  # the scorer ran as it is; this says what was asked of the Spark, so the figures are not misread
        summary += (f"\nSpark build, scored by the unchanged scorer. Population: {pr.summary_population(run_summary)}; "
                    f"{len(run_summary.get('withheld_rows') or [])} private rows were withheld and count as unassessed, "
                    "so this result is provisional by the frozen rule and its non-library figures are withheld. "
                    "The gate is the paired comparison (compare), not this summary.\n")
    _write_text(state_dir / "report.md", full)
    pk.write_json(state_dir / "report.json", {"result": result, "amended_upper_bound": amended, "repeat_check": repeat})
    sheet = [s for b in result["sources"].values() for s in b["shelved"]["adjudication_sheet"]]
    keymap = {k: v for b in result["sources"].values() for k, v in b["shelved"]["adjudication_key"].items()}
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator=chr(10))
    writer.writerow(["item", "shelf_a", "shelf_b", "joe_choice"])
    writer.writerows([s["item"], s["shelf_a"], s["shelf_b"], ""] for s in sheet)
    _write_text(state_dir / "adjudication_sheet.csv", buf.getvalue())
    pk.write_json(state_dir / "adjudication_key.json", keymap)
    _write_text(summary_file, summary)

    _out(f"score: sampled={result['sampled']} provisional={'yes' if result['provisional'] else 'no'} "
         f"key_check={'passed' if passed else 'FAILED'}")
    _out(f"score: repeat-check {ps.repeat_text(repeat)}")
    for source, block in result["sources"].items():
        v = block["verdicts"]
        _out(f"score: {source} " + " ".join(f"{k}={n}" for k, n in v.items() if n))
        _out(f"score: {source} right_as_shown={ps.fmt(block['right_as_shown'])} name_fields_not_checked={block['name_fields_not_checked']}")
        gone = block["left_out"]
        if any(gone.values()):  # left out of every rate; never makes the report provisional
            _out(f"score: {source} left_out " + " ".join(f"{k}={n}" for k, n in gone.items()))
        d = result["decisions"].get(source)
        if d:
            _out(f"score: {source} decision={d['show']} further_draw={'yes' if d['further_draw_allowed'] else 'no'} skim={d['skim']}")
    return ExitCode.WARN if (result["provisional"] or not passed) else ExitCode.OK


def _score_trial(ctx: Context) -> int:
    trial_root = ctx.root / pk.TRIAL_DIR
    truth = pk.load_trial_truth(ctx.root)
    ledger = pk.read_json(trial_root / pk.TRIAL_INPUTS_FILE, {})
    design = pk.load_design(ctx.root)
    limits = _trial_limits(ctx, design)
    if limits is None:
        _out("score: FAIL a limit is invalid")
        return ExitCode.FAIL
    sets = pr.trial_sets_for(ctx.root, ctx.taxonomy, limits)  # the sets for the prompt and limits as they stand
    if ctx.args.fingerprint:
        sets = [d for d in sets if d.name.split("-", 1)[1].startswith(ctx.args.fingerprint[:12])]
    if len(sets) != 1 or not truth:
        on_hand = ",".join(d.name.split("-", 1)[1] for d in pr.trial_sets_for(ctx.root, ctx.taxonomy, limits))
        _out("score: FAIL the trial needs one set for the current prompt and limits, and at least one truth record; "
             f"fingerprints on hand: {on_hand or 'none'}")
        return ExitCode.FAIL
    states = pr.all_states(sets[0] / "state")
    store = CardStore(sets[0], ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    rows = []
    for rid, record in sorted(truth.items()):
        state = states.get(rid, {"state": pr.ST_NOT_ASSESSED, "attempts": 0})
        rows.append({"row_id": rid, "source": "trial", "format": "", "content_hash": ledger.get(rid, {}).get("content_hash", rid),
                     "state": state["state"], "attempts": state.get("attempts", 0), "card": _card_of(store, state),
                     "truth": record, "shelved": False})
    result = ps.score_rows(rows, None, seed=DEFAULT_SEED, sources=("trial",))
    _write_text(trial_root / "trial_report.md", ps.render_full(result, {}, amended=None))
    block = result["sources"]["trial"]
    _out(f"score: trial sampled={result['sampled']} " + " ".join(f"{k}={n}" for k, n in block["verdicts"].items() if n))
    return ExitCode.WARN if result["provisional"] else ExitCode.OK


# =========================================================================== compare (EB-406, R2)
def _repeat_view(repeat: dict | None) -> dict:
    return {"text": ps.repeat_text(repeat), "rows": int((repeat or {}).get("rows", 0) or 0),
            "differing": len((repeat or {}).get("differing") or {}), "assessed": bool((repeat or {}).get("assessed"))}


def _build_folder(ctx: Context, design: dict, fingerprint: str, machine: str):
    """(state_dir, run summary) of one build for compare, or an error code string."""
    state_dir = _find_run_folder(ctx, design["digest"], "compare", fingerprint)
    if state_dir is None:
        return "no_folder"
    summary = pk.read_json(state_dir / "run_summary.json", {})
    if not summary:
        _out(f"compare: FAIL the {machine} run did not finish (it has no run summary)")
        return "no_summary"
    if summary.get("void"):
        _out(f"compare: FAIL the {machine} run is void")
        return "void"
    if pr.summary_machine(summary) != machine:
        _out(f"compare: FAIL the run for fingerprint {fingerprint[:12]} was made on the {pr.summary_machine(summary)}, not the {machine}")
        return "wrong_machine"
    return state_dir, summary


def cmd_compare(ctx: Context) -> int:
    """R2: the Spark against the Blackwell on the rows both were asked, by the margin frozen in spark_measurement."""
    failed = _preflight_or_report(ctx)
    if failed is not None:
        return failed
    a = ctx.args
    manifest, doc, design = _load_manifest(ctx), _load_prescreen(ctx), pk.load_design(ctx.root)
    sealed = pk.load_sealed(ctx.root)
    if manifest is None or doc is None or design is None or sealed is None:
        _out("compare: FAIL needs the manifest, the pre-screen, the frozen design and a sealed key")
        return ExitCode.FAIL
    if a.design_digest and a.design_digest != design["digest"]:
        _out(f"compare: FAIL the design digest given is not the frozen design; {_FULL_DIGEST_HINT}")
        return ExitCode.FAIL
    gate_fail = _design_gate(ctx, manifest, design, "compare")
    if gate_fail is not None:
        return gate_fail
    found = {}
    for machine, fp in ((pr.MACHINE_BLACKWELL, a.blackwell), (pr.MACHINE_SPARK, a.spark)):
        got = _build_folder(ctx, design, fp, machine)
        if isinstance(got, str):
            return ExitCode.FAIL
        found[machine] = got
    (b_dir, b_sum), (s_dir, s_sum) = found[pr.MACHINE_BLACKWELL], found[pr.MACHINE_SPARK]
    if pr.summary_population(b_sum) != pr.POPULATION_FULL or pr.summary_population(s_sum) != pr.POPULATION_PRIVATE_WITHHELD:
        _out("compare: FAIL the Blackwell run must be a full-population run and the Spark run a private-withheld one")
        return ExitCode.FAIL

    store = CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    key = sealed["rows"]
    b_rows = _score_input(manifest, doc["rows"], key, b_dir, store)
    s_rows = _score_input(manifest, doc["rows"], key, s_dir, store)
    withheld = set(s_sum.get("withheld_rows") or [])
    result = sm.compare_builds(b_rows, s_rows, asked_blackwell=set(pr.all_states(b_dir)), asked_spark=set(pr.all_states(s_dir)),
                               withheld=withheld)

    # the Spark build's own status under the frozen rule: withheld rows are unassessed, so it is provisional
    rules = design["design"]["rules"]
    spark_score = ps.score_rows(s_rows, rules, seed=manifest["seed"], key_check_passed=bool(sealed["blind"]["key_check_passed"]))
    status = sm.PROVISIONAL_TEXT if spark_score["provisional"] else "not provisional"
    snap = s_sum.get("spark_identity") or {}
    attestations = s_sum.get("quiet_attestations") or []
    reasons: list[str] = []
    could_not = []
    if s_sum.get("stopped") or b_sum.get("stopped"):
        could_not.append("a run stopped before it finished")
    if len(snap.get("identity_shas_seen") or []) > 1 or s_sum.get("stop_reason") == "identity_changed":
        could_not.append("the Spark's served build changed during the run")
    if result["gate"] == sm.GATE_COULD_NOT_ASSESS:
        could_not += result["could_not_assess_reasons"] or ["no row was paired"]
    gate = sm.GATE_COULD_NOT_ASSESS if could_not else result["gate"]
    if gate == sm.GATE_COULD_NOT_ASSESS:
        reasons += could_not
    else:
        reasons += [f"{s}: right as shown {v['spark']['right_as_shown']} against {v['blackwell']['right_as_shown']} (Spark may be at most "
                    f"{sm.R2_RIGHT_MARGIN} below)" for s, v in result["sources"].items() if v["tested"] and not v["right_clause_ok"]]
        if not result["total"]["non_library_clause_ok"]:
            reasons.append(f"non-library shown as library {result['total']['spark_non_library_shown_as_library']} against "
                           f"{result['total']['blackwell_non_library_shown_as_library']} (Spark may be at most {sm.R2_NONLIB_MARGIN} above)")
    cov = result["non_library_coverage"]
    non_total = sum(c["non_library_key_rows"] for c in cov.values())
    non_kept = sum(c["non_library_compared"] for c in cov.values())
    b_repeat = pk.read_json(b_dir / "repeat_check.json")
    s_repeat = pk.read_json(s_dir / "repeat_check.json")
    manifest_prov = manifest.get("provenance") or {}
    b_ident = ({k: manifest_prov[k] for k in ("weights_file", "quantisation", "n_ctx", "build", "tier") if k in manifest_prov}
               if manifest_prov.get("identity_fingerprint") == b_sum.get("identity_fingerprint") else {})
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(ctx.now()))
    record = {
        "schema": sm.COMPARE_SCHEMA, "ticket": "EB-406", "stamp": stamp,
        "design_digest": design["digest"], "key_digest": sealed["digest"],
        "margin": {"right_as_shown_per_source_max_below": sm.R2_RIGHT_MARGIN, "non_library_shown_total_max_above": sm.R2_NONLIB_MARGIN,
                   "text": sm.MARGIN_TEXT},
        "gate": gate, "reasons": reasons,
        "departure": sm.departure_line(len(withheld), result["paired"], non_kept, non_total),
        "blackwell": {"fingerprint": b_sum.get("identity_fingerprint", ""), "identity": b_ident,
                      "population": pr.summary_population(b_sum), "repeat_check": ps.repeat_text(b_repeat),
                      "repeat_check_detail": _repeat_view(b_repeat)},
        "spark": {"fingerprint": s_sum.get("identity_fingerprint", ""), "identity": snap, "population": pr.summary_population(s_sum),
                  "withheld_rows": len(withheld), "frozen_rule_status": status, "repeat_check": ps.repeat_text(s_repeat),
                  "repeat_check_detail": _repeat_view(s_repeat), "repeat_check_run_ids": (s_repeat or {}).get("spark_identity", {}).get("run_ids", []),
                  "quiet_attested": bool(attestations), "quiet_attested_at": attestations[-1]["at"] if attestations else ""},
        "run_id_change": {"during_run": bool(snap.get("run_id_changed")), "run_ids": snap.get("run_ids", []),
                          "during_repeat_check": bool(((s_repeat or {}).get("spark_identity") or {}).get("run_id_changed"))},
        "population": {"universe": result["universe"], "paired": result["paired"], "excluded": result["excluded"]},
        "sources": result["sources"], "total": result["total"], "non_library_coverage": cov,
    }
    out_dir = ctx.spark_report_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path, json_path = out_dir / f"r2-compare-{stamp}.md", out_dir / f"r2-compare-{stamp}.json"
    if md_path.exists() or json_path.exists():
        _out("compare: FAIL a comparison with this stamp already exists; it is never overwritten")
        return ExitCode.FAIL
    _atomic_write(json_path, _dump(record))
    _atomic_write(md_path, sm.render_markdown(record))

    _out(f"compare: gate={gate} paired={result['paired']} of {result['universe']} withheld={result['excluded']['withheld']} "
         f"left_out={result['excluded']['left_out']} not_asked={result['excluded']['not_asked']}")
    for source, v in result["sources"].items():
        clause = "not_tested" if not v["tested"] else ("ok" if v["right_clause_ok"] else "FAILED")
        _out(f"compare: {source} paired_key_rows={v['blackwell']['paired_key_rows']} right_as_shown blackwell={v['blackwell']['right_as_shown']} "
             f"spark={v['spark']['right_as_shown']} delta={v['right_as_shown_delta']:+d} clause={clause}")
    t = result["total"]
    _out(f"compare: non_library_shown_as_library blackwell={t['blackwell_non_library_shown_as_library']} "
         f"spark={t['spark_non_library_shown_as_library']} delta={t['delta']:+d} clause={'ok' if t['non_library_clause_ok'] else 'FAILED'}")
    _out(f"compare: spark build is {status}; repeat check blackwell: {ps.repeat_text(b_repeat)}; spark: {ps.repeat_text(s_repeat)}")
    run_ids = snap.get("run_ids") or []
    _out(f"compare: spark run_id {'CHANGED' if snap.get('run_id_changed') else 'unchanged'} ({len(run_ids)} seen)")
    for reason in reasons:
        _out(f"compare: {gate}: {reason}")
    _out(f"compare: written r2-compare-{stamp}.md and .json")
    if gate == sm.GATE_PASS:
        return ExitCode.WARN if (snap.get("run_id_changed") or record["run_id_change"]["during_repeat_check"]) else ExitCode.OK
    return ExitCode.FAIL


# =========================================================================== entry point
COMMANDS: dict[str, Callable[[Context], int]] = {
    "preflight": cmd_preflight,
    "draw": cmd_draw,
    "prescreen": cmd_prescreen,
    "status": cmd_status,
    "freeze": cmd_freeze,
    "key": cmd_key,
    "trial": cmd_trial,
    "trial-truth": cmd_trial_truth,
    "run": cmd_run,
    "repeat-check": cmd_repeat_check,
    "score": cmd_score,
    "compare": cmd_compare,
}


def _sample_size(text: str) -> int:
    """A Downloads sample size, checked while the command line is read: a bad value must not cost a full listing."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = _ExitCodeParser(prog="book_intake_pilot", description="EB-366 Stage 0 intake pilot harness (read-only).")
    parser.add_argument("--settings", help="path to a settings.json (default: config/settings.json)")
    parser.add_argument("--taxonomy", help="path to a books-taxonomy.json (default: config/books-taxonomy.json)")
    parser.add_argument("--spark-report-dir", help="where Spark probe records are read and r2-compare-* is written "
                                                    "(default: data/batch_reports/eb403-spark)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_ExitCodeParser)

    def machine_flag(p: argparse.ArgumentParser) -> None:
        p.add_argument("--machine", choices=(pr.MACHINE_BLACKWELL, pr.MACHINE_SPARK), default=pr.MACHINE_BLACKWELL,
                       help="blackwell (default, the pilot as it was) or spark (EB-406: private rows withheld)")

    def quiet_flag(p: argparse.ArgumentParser) -> None:
        p.add_argument("--quiet-attested-by", default="", metavar="NAME",
                       help="with --machine spark (required): who attests no other job is using the Spark; recorded with a time")

    machine_flag(sub.add_parser("preflight", help="check the working root, the model URL and the served identity"))
    draw = sub.add_parser("draw", help="list the sources, set every file's frame state, draw the sample")
    draw.add_argument("--seed", type=int, default=DEFAULT_SEED)
    draw.add_argument("--pilot-size", type=int, default=pf.DEFAULT_PILOT_SIZE)
    draw.add_argument("--dev-size", type=int, default=pf.DEFAULT_DEV_SIZE)
    draw.add_argument("--settle-s", type=int, default=pf.DEFAULT_SETTLE_S, help="Downloads settle window in seconds")
    draw.add_argument(
        "--downloads-depth", choices=pf.DOWNLOADS_DEPTHS, default=pf.DEPTH_TOP,
        help="Downloads: 'top' reads the files directly in the folder; 'all' also reads every folder below it",
    )
    draw.add_argument(
        "--downloads-sample", type=_sample_size, default=None, metavar="N",
        help="Downloads: key rows are a seeded sample of N in-frame rows (default: every in-frame row is a key row)",
    )
    pre = sub.add_parser("prescreen", help="import the pre-screen sheet (cleared or private, row by row)")
    pre.add_argument("--sheet", help="sheet to import (default: the one draw wrote)")
    sub.add_parser("status", help="counts of the records that exist")

    frz = sub.add_parser("freeze", help="fix the design (prompts, limits, rules, thresholds) and render the preregistration")
    frz.add_argument("--tolerable-misfile-rate", type=float, required=True, help="the misfile rate Joe would tolerate (0 to 1)")
    frz.add_argument("--show-share", type=float, default=0.70)
    frz.add_argument("--show-lb", type=float, default=0.55)
    frz.add_argument("--nonlib-shown-max", type=float, default=0.15)
    frz.add_argument("--shelved-miss-max", type=float, default=0.20)
    frz.add_argument("--skim-min-rows", type=int, default=30)
    frz.add_argument("--skim-lb", type=float, default=0.85)
    frz.add_argument("--limit", action="append", default=[], metavar="NAME=INT", help="override a reader limit")
    frz.add_argument("--report-dir", help="where preregistration.md is rendered (default: the tracked report folder)")

    key = sub.add_parser("key", help="the answer key: packets, truth entry, blind labels, seal, purge")
    ksub = key.add_subparsers(dest="key_command", required=True, parser_class=_ExitCodeParser)
    ksub.add_parser("packets", help="write one packet per cleared key row (after the freeze)")
    truth = ksub.add_parser("truth", help="enter one row's truth from a JSON record file")
    truth.add_argument("--row", required=True)
    truth.add_argument("--by", choices=pk.WRITERS, required=True)
    truth.add_argument("--file", required=True)
    truth.add_argument("--reason", help="required for an edit after the seal (it becomes an amendment)")
    blind = ksub.add_parser("blind", help="enter one of Joe's blind labels from a JSON record file")
    blind.add_argument("--row", required=True)
    blind.add_argument("--file", required=True)
    seal = ksub.add_parser("seal", help="seal the key (refused while any key row lacks truth)")
    seal.add_argument("--report-dir")
    purge = ksub.add_parser("purge", help="remove packets, trial output and the reader error log (after the seal)")
    purge.add_argument("--root", help="folder to purge; must be inside the working root")

    trial = sub.add_parser("trial", help="try the model on canaries, control files and cleared development rows (no freeze or seal)")
    trial.add_argument("--canaries", type=int, default=3, help="canary documents to build and ask about")
    trial.add_argument("--control", action="append", default=[], metavar="PATH", help="a control file (pdf or epub), by path")
    trial.add_argument("--dev-row", action="append", default=[], metavar="ROW_ID", help="a cleared development row")
    trial.add_argument("--all-dev", action="store_true", help="every cleared development row")
    trial.add_argument("--limit", action="append", default=[], metavar="NAME=INT", help="override a reader limit, as freeze does")
    machine_flag(trial)
    tt = sub.add_parser("trial-truth", help="enter the truth for a trial input (a control file) into the trial space")
    tt.add_argument("--row", required=True)
    tt.add_argument("--by", choices=pk.WRITERS, required=True)
    tt.add_argument("--file", required=True)
    run = sub.add_parser("run", help="ask for the card of every sampled row (needs the frozen design and a sealed key)")
    run.add_argument("--design-digest", required=True, help="the design-freeze digest this run is bound to")
    run.add_argument("--replay", action="store_true", help="rebuild from the stored answers and compare; no model call")
    run.add_argument("--fingerprint", default="", help="with --replay: the build whose run folder to replay")
    machine_flag(run)
    quiet_flag(run)
    rep = sub.add_parser("repeat-check", help="ask again, uncached, for 20 key rows and compare with the cards of record")
    rep.add_argument("--design-digest", required=True)
    machine_flag(rep)
    quiet_flag(rep)
    score = sub.add_parser("score", help="score the cards against the sealed key and render the reports")
    score.add_argument("--design-digest", default="", help="the design-freeze digest (not needed with --trial)")
    score.add_argument("--trial", action="store_true", help="score the trial space (control files with truth)")
    score.add_argument("--fingerprint", default="", help="the build to score when more than one has run folders")
    score.add_argument("--limit", action="append", default=[], metavar="NAME=INT", help="with --trial: the limit overrides used")
    score.add_argument("--report-dir", help="where the tracked summary is written (default: the tracked report folder)")
    machine_flag(score)
    cmp_ = sub.add_parser("compare", help="R2: judge a Spark build against a Blackwell build on the rows both were asked (counts only)")
    cmp_.add_argument("--blackwell", required=True, help="fingerprint (12 characters or more) of the Blackwell run folder")
    cmp_.add_argument("--spark", required=True, help="fingerprint (12 characters or more) of the Spark run folder")
    cmp_.add_argument("--design-digest", default="", help="optional: the full design-freeze digest, checked against the frozen design")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client_factory=None,
    ignore_check=None,
    now: Callable[[], float] | None = None,
    pages_fn: Callable[[Path], int] | None = None,
    probe=None,
    token_fn=None,
    spark_client_factory=None,
) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else ExitCode.ERROR

    def command() -> int:
        ctx = Context(args, client_factory=client_factory, ignore_check=ignore_check, now=now, pages_fn=pages_fn,
                      probe=probe, token_fn=token_fn, spark_client_factory=spark_client_factory)
        if ctx.machine != pr.MACHINE_SPARK:
            return COMMANDS[args.command](ctx)
        # Every model call a --machine spark command makes is a measurement call in the EB-403 call log.
        # Set (never deleted) and restored afterwards, so an in-process caller's environment is unchanged.
        saved = os.environ.get(ENV_JOB_KIND)
        os.environ[ENV_JOB_KIND] = "measurement"
        try:
            return COMMANDS[args.command](ctx)
        finally:
            if saved is None:
                os.environ.pop(ENV_JOB_KIND, None)
            else:
                os.environ[ENV_JOB_KIND] = saved

    return run_guarded(command)


if __name__ == "__main__":
    sys.exit(main())
