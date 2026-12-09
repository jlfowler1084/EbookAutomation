"""EB-366 Stage 0 intake pilot: harness CLI (thin; the logic lives in tools/book_filer/pilot_*.py).

Subcommands (this unit): preflight, draw, prescreen, status.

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

from book_filer import pilot_frame as pf  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.config import IntakeConfig, load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import Identity, LocalModelClient  # noqa: E402
from book_filer.taxonomy import Taxonomy, load_taxonomy  # noqa: E402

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
class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory, ignore_check, now, pages_fn) -> None:
        self.args = args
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
def run_preflight(ctx: Context) -> tuple[bool, list[str]]:
    """The working root is git-ignored and outside the library and downloads, the model URL is
    loopback (checked again here), and the served build's identity is known."""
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
    identity = ctx.client_factory(ctx.intake).probe_identity()
    if not identity.known:
        failures.append("identity")
    ctx.identity = identity
    return (not failures), failures


def _preflight_or_report(ctx: Context) -> int | None:
    ok, failures = run_preflight(ctx)
    if ok:
        return None
    _out("preflight: FAIL " + ",".join(failures))
    return ExitCode.FAIL


def cmd_preflight(ctx: Context) -> int:
    ok, failures = run_preflight(ctx)
    if not ok:
        _out("preflight: FAIL " + ",".join(failures))
        return ExitCode.FAIL
    ident = ctx.identity
    _out(f"preflight: ok tier={ident.tier} n_ctx={ident.n_ctx} fingerprint={ident.fingerprint[:12]}")
    return ExitCode.OK


# =========================================================================== draw
def cmd_draw(ctx: Context) -> int:
    failed = _preflight_or_report(ctx)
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
        for row_id, code in result.errors:
            _out(f"prescreen: row {row_id or '(blank)'} {code}")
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
    answers = ctx.root / "answers"
    _out(f"status: answers records={sum(1 for _ in answers.glob('*/*.json')) if answers.exists() else 0}")
    return ExitCode.OK


# =========================================================================== entry point
COMMANDS: dict[str, Callable[[Context], int]] = {
    "preflight": cmd_preflight,
    "draw": cmd_draw,
    "prescreen": cmd_prescreen,
    "status": cmd_status,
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
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client_factory=None,
    ignore_check=None,
    now: Callable[[], float] | None = None,
    pages_fn: Callable[[Path], int] | None = None,
) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else ExitCode.ERROR
    try:
        ctx = Context(args, client_factory=client_factory, ignore_check=ignore_check, now=now, pages_fn=pages_fn)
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
