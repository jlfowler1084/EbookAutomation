"""EB-366 Stage 0 intake pilot: harness CLI (thin; the logic lives in tools/book_filer/pilot_*.py).

Subcommands: preflight, draw, prescreen, status, freeze, key {packets,truth,blind,seal,purge}.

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
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import metadata  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.config import IntakeConfig, load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import Identity, LocalModelClient  # noqa: E402
from book_filer.taxonomy import Taxonomy, load_taxonomy  # noqa: E402
from book_filer.textprobe import Limits, probe_text  # noqa: E402

log = logging.getLogger("book_intake_pilot")

MANIFEST_FILE = "manifest.json"
SHEET_FILE = "prescreen_sheet.csv"
PRESCREEN_FILE = "prescreen.json"
CLEARED_FILE = "cleared_rows.json"
BLIND_FILE = "blind_labels.json"
DEFAULT_SEED = 366


class ExitCode:
    OK = 0
    WARN = 1
    FAIL = 2
    ERROR = 3


class _ExitCodeParser(argparse.ArgumentParser):
    """A usage error exits 3 (infrastructure/usage), not argparse's default 2, which is reserved
    for a failed guardrail."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        self.exit(ExitCode.ERROR, f"{self.prog}: error: {message}\n")


class RowFault(RuntimeError):
    """Wraps a failure with the row id it happened on. Only the cause's class name is ever printed."""

    def __init__(self, row_id: str, cause: BaseException) -> None:
        super().__init__(row_id)
        self.row_id = row_id
        self.cause = cause


def _out(line: str) -> None:
    sys.stdout.write(line + "\n")


def _err(line: str) -> None:
    sys.stderr.write(line + "\n")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _dump(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1) + "\n"


# =========================================================================== context
REPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "batch_reports" / "eb366-intake-pilot"


class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory, ignore_check, now, pages_fn, probe=None) -> None:
        self.args = args
        self.probe = probe or probe_text
        report = getattr(args, "report_dir", None)
        self.report_dir = Path(report) if report else REPORT_DIR
        settings = Path(args.settings) if args.settings else None
        self.library = load_library_config(settings)
        self.intake: IntakeConfig = load_intake_config(settings)
        self.taxonomy: Taxonomy = load_taxonomy(Path(args.taxonomy) if args.taxonomy else None)
        self.client_factory: Callable[[IntakeConfig], object] = client_factory or (lambda cfg: LocalModelClient(cfg))
        self.ignore_check = ignore_check
        self.now = now or time.time
        self.pages_fn = pages_fn or default_pages
        self.root = self.intake.working_root
        self.identity: Identity | None = None

    def forbidden_roots(self) -> list[Path]:
        return [self.library.library_root, self.intake.resolve_download_source()]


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


def cmd_preflight(ctx: Context) -> int:
    ok, failures = run_preflight(ctx, need_identity=True)
    if not ok:
        _out("preflight: FAIL " + ",".join(failures))
        return ExitCode.FAIL
    ident = ctx.identity
    _out(f"preflight: ok tier={ident.tier} n_ctx={ident.n_ctx} fingerprint={ident.fingerprint[:12]}")
    return ExitCode.OK


# =========================================================================== draw
def cmd_draw(ctx: Context) -> int:
    failed = _preflight_or_report(ctx, need_identity=True)
    if failed is not None:
        return failed
    manifest_path = ctx.root / MANIFEST_FILE
    if manifest_path.exists():
        _out("draw: FAIL manifest exists; the draw is recorded and is not redone")
        return ExitCode.FAIL

    entries = pf.list_sources(ctx.library.library_root, ctx.intake.resolve_download_source(), ctx.taxonomy)
    pf.classify_entries(entries, now=ctx.now(), settle_s=ctx.args.settle_s)
    ident = ctx.identity
    manifest = pf.build_manifest(
        entries,
        seed=ctx.args.seed,
        pilot_size=ctx.args.pilot_size,
        dev_size=ctx.args.dev_size,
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
    _out("status: design " + ("absent" if design is None else f"frozen digest={design['digest'][:12]}"))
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
    _out(f"freeze: design digest={result['digest'][:12]} manifest digest={result['design']['manifest_digest'][:12]}")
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


# =========================================================================== entry point
COMMANDS: dict[str, Callable[[Context], int]] = {
    "preflight": cmd_preflight,
    "draw": cmd_draw,
    "prescreen": cmd_prescreen,
    "status": cmd_status,
    "freeze": cmd_freeze,
    "key": cmd_key,
}


def build_parser() -> argparse.ArgumentParser:
    parser = _ExitCodeParser(prog="book_intake_pilot", description="EB-366 Stage 0 intake pilot harness (read-only).")
    parser.add_argument("--settings", help="path to a settings.json (default: config/settings.json)")
    parser.add_argument("--taxonomy", help="path to a books-taxonomy.json (default: config/books-taxonomy.json)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_ExitCodeParser)
    sub.add_parser("preflight", help="check the working root, the model URL and the served identity")
    draw = sub.add_parser("draw", help="list the sources, set every file's frame state, draw the sample")
    draw.add_argument("--seed", type=int, default=DEFAULT_SEED)
    draw.add_argument("--pilot-size", type=int, default=pf.DEFAULT_PILOT_SIZE)
    draw.add_argument("--dev-size", type=int, default=pf.DEFAULT_DEV_SIZE)
    draw.add_argument("--settle-s", type=int, default=pf.DEFAULT_SETTLE_S, help="Downloads settle window in seconds")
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
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client_factory=None,
    ignore_check=None,
    now: Callable[[], float] | None = None,
    pages_fn: Callable[[Path], int] | None = None,
    probe=None,
) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else ExitCode.ERROR
    try:
        ctx = Context(args, client_factory=client_factory, ignore_check=ignore_check, now=now, pages_fn=pages_fn, probe=probe)
        return COMMANDS[args.command](ctx)
    except pf.SourceError as exc:
        _err(f"error: source {exc.source}: {exc.reason}")
        return ExitCode.ERROR
    except RowFault as exc:
        _err(f"error: {type(exc.cause).__name__} on row {exc.row_id}")
        return ExitCode.ERROR
    except Exception as exc:  # noqa: BLE001 - the handler must never print file-derived text
        _err(f"error: {type(exc).__name__}")
        return ExitCode.ERROR


if __name__ == "__main__":
    sys.exit(main())
