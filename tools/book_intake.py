"""EB-402: the Stage 1 command line for the library's unsorted files (thin; the logic lives in
tools/book_filer/intake_*.py).

Subcommands: status, assess, sheet, register-build, decide, approve.
`decide` and `approve` record Joe's decisions, at a console, and move nothing.

Privacy rules the whole CLI follows:
* Console output is counts and row ids only. File names, titles, quotes and error text never reach
  the console, because a run started from a Claude session puts console output in a cloud
  transcript.
* Nothing is written inside the library or the documents folder; working files live under the
  git-ignored working root, which every command verifies.

Exit codes: 0 ok, 1 warning, 2 a guardrail failed, 3 infrastructure or usage error.
"""
from __future__ import annotations

import argparse
import logging
import secrets
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import (  # noqa: E402
    intake_assess, intake_decide, intake_dest, intake_registry, intake_rows, intake_sheet, intake_sources,
)
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.cli_common import ExitCode, ExitCodeParser, has_console, out, run_guarded  # noqa: E402
from book_filer.config import load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import Identity, LocalModelClient  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402
from llm_calllog import recorder as call_recorder  # noqa: E402
from book_filer.textprobe import Limits, probe_text  # noqa: E402

PROG = "book_intake"
REGISTRY_PATH = Path(__file__).resolve().parent.parent / "config" / "book-intake-measured.json"


class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory: Callable | None,
                 ignore_check: Callable[[Path], bool] | None, console: Callable[[], bool] | None,
                 now: Callable[[], float] | None, probe: Callable | None = None,
                 token_fn: Callable[[], str] | None = None, ask: Callable[[str], str] | None = None) -> None:
        self.args = args
        self.ask = ask or input
        self.probe = probe or probe_text
        self.token_fn = token_fn or (lambda: secrets.token_hex(4))
        settings = Path(args.settings) if args.settings else None
        self.library = load_library_config(settings)
        self.intake = load_intake_config(settings)
        self.taxonomy_path = Path(args.taxonomy) if args.taxonomy else None
        self.taxonomy = load_taxonomy(self.taxonomy_path)
        self.client_factory = client_factory or (lambda cfg: LocalModelClient(cfg, call_recorder=call_recorder("intake")))
        self.registry_path = Path(args.registry) if args.registry else REGISTRY_PATH
        self.ignore_check = ignore_check
        self.console = console or has_console  # commands that need a person receive the test from here
        self.now = now or time.time
        self.root = self.intake.working_root

    def forbidden_roots(self) -> list[Path]:
        return [self.library.library_root, self.library.documents_root]

    def surface(self) -> dict:
        """The design surface from the values in use."""
        return pk.build_surface(self.taxonomy, taxonomy_path=self.taxonomy_path, limits=Limits())

    def identity(self) -> Identity:
        try:
            return self.client_factory(self.intake).probe_identity()
        except Exception:  # noqa: BLE001 - a gateway that is down is an answer, not a crash
            return Identity.unknown("probe failed")

    def rows(self, layout: intake_sources.Layout | None = None) -> intake_rows.RowSet:
        """The row list, rebuilt from disk."""
        return intake_rows.build_rows(layout or self.layout(), library=self.library, taxonomy=self.taxonomy,
                                      review_dir=self.intake.review_dir, now=self.now())

    def layout(self) -> intake_sources.Layout:
        return intake_sources.find_sources(self.library, self.taxonomy, self.intake.legacy_folders)

    def roots(self) -> intake_dest.Roots:
        return intake_dest.Roots(self.library.library_root,
                                 self.library.documents_root / self.intake.documents_subfolder,
                                 self.library.max_path_length)

    def sheet_inputs(self) -> dict:
        """What the sheet is built from, as keyword arguments of ``intake_sheet.build``."""
        return dict(taxonomy=self.taxonomy, review_dir=self.intake.review_dir, roots=self.roots(),
                    entries=intake_registry.load_registry(self.registry_path), ignore_check=self.ignore_check,
                    forbidden_roots=self.forbidden_roots())


def preflight(ctx: Context) -> int | None:
    """The working root, and the review folder that will hold file names, must be git-ignored and outside
    the library and the documents folder."""
    for name, folder in (("working_root", ctx.root), ("review_dir", ctx.intake.review_dir)):
        try:
            CardStore(folder, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
        except RootRefused:
            out(f"preflight: FAIL {name}")
            return ExitCode.FAIL
    return None


# =========================================================================== status
def cmd_status(ctx: Context) -> int:
    entries = intake_registry.load_registry(ctx.registry_path)
    layout = ctx.layout()
    c = layout.counts
    out("status: sources " + " ".join(f"{r}={c[r]}" for r in intake_sources.SOURCE_ROLES))
    out(f"status: top_level section={c['section']} operational={c['operational']} excluded={c['excluded']} "
        f"other={c['other']}")
    listed = ctx.rows(layout)
    out(f"status: rows={len(listed.rows)} " + " ".join(
        f"{role}={sum(1 for r in listed.rows if r.source == role)}" for role in intake_sources.SOURCE_ROLES))
    out("status: flags " + " ".join(
        f"{flag.replace(' ', '_')}={sum(1 for r in listed.rows if flag in r.flags)}" for flag in intake_rows.FILE_FLAGS))
    out(f"status: not_rows other_format={listed.other_format} skipped={listed.skipped} "
        f"missing={sum(1 for r in listed.rows if r.state != intake_rows.STATE_LISTED)}")
    print_set(ctx, entries, "status")
    return ExitCode.OK


def print_set(ctx: Context, entries: list[intake_registry.Entry], prefix: str) -> None:
    """Say which set a card made now would belong to, and what differs when it was not measured."""
    ident = ctx.identity()
    if not ident.known:
        out(f"{prefix}: set=unknown (the served build cannot be identified)")
        return
    print_standing(ctx, entries, ident, prefix)


def print_standing(ctx: Context, entries: list[intake_registry.Entry], ident: Identity,
                   prefix: str) -> intake_registry.Standing:
    standing = intake_registry.set_standing(entries, ctx.surface(), ident.fingerprint)
    out(f"{prefix}: build={ident.fingerprint[:12]}")
    out(f"{prefix}: set={standing.status}" + (f" differs={','.join(standing.differs)}" if standing.differs else ""))
    return standing


# =========================================================================== assess
def cmd_assess(ctx: Context) -> int:
    entries = intake_registry.load_registry(ctx.registry_path)
    ident = ctx.identity()
    if not ident.known:
        out("assess: FAIL the served build cannot be identified; nothing was asked")
        return ExitCode.FAIL
    surface = ctx.surface()
    standing = print_standing(ctx, entries, ident, "assess")
    if standing.status == intake_registry.DO_NOT_SHOW:
        out("assess: this set is registered do not show; nothing was asked")
        return ExitCode.WARN
    if standing.status == intake_registry.NOT_MEASURED and not ctx.args.ask_unmeasured:
        out("assess: nothing was asked. --ask-unmeasured goes on; those cards are shown flagged and each needs "
            "its own decision")
        return ExitCode.WARN
    listed = ctx.rows()
    result = intake_assess.assess(
        listed.rows, review_dir=ctx.intake.review_dir, entries=entries, surface=surface, ident=ident,
        client=ctx.client_factory(ctx.intake), taxonomy=ctx.taxonomy, limits=Limits(), probe=ctx.probe,
        token_fn=ctx.token_fn, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots(),
    )
    report = result.report
    if report is None:
        out("assess: FAIL the opening check did not come back as a valid card with a grounded title; no row was asked")
        return ExitCode.FAIL
    out(f"assess: rows={len(listed.rows)} to_ask={result.to_ask} asked={report.asked} cached={report.cached} "
        f"finished_before={result.finished_before + report.skipped_finished}")
    out("assess: " + " ".join(f"{state}={report.counts.get(state, 0)}" for state in pr.RUN_STATES))
    if report.stopped or report.loud:
        if report.stopped == "unreadable_record":  # running again would stop at the same row
            out(f"assess: STOPPED unreadable_record on row {report.stop_row}; its stored card must be removed first")
        else:
            out(f"assess: STOPPED {report.stopped or report.loud}; run it again and it asks only the rows with no answer")
        return ExitCode.FAIL
    return ExitCode.WARN if report.incomplete else ExitCode.OK


# =========================================================================== sheet
def cmd_sheet(ctx: Context) -> int:
    review_dir = ctx.intake.review_dir
    built = intake_sheet.build(ctx.rows(), **ctx.sheet_inputs())
    try:
        typed = intake_sheet.unimported_rows(review_dir, built)
        if typed and not ctx.args.discard_typed_cells:
            out(f"sheet: FAIL the sheet holds {len(typed)} rows with cells of yours that are not recorded: "
                f"{' '.join(typed)}")
            out("sheet: nothing was written. --discard-typed-cells, at a console, throws them away")
            return ExitCode.FAIL
        if typed:
            if not ctx.console():
                out("sheet: FAIL discarding typed cells needs a console")
                return ExitCode.FAIL
            if ctx.ask(f"sheet: discard the typed cells of {len(typed)} rows? type yes: ").strip().lower() != "yes":
                out("sheet: nothing was written")
                return ExitCode.FAIL
        intake_sheet.write(review_dir, built, ctx.taxonomy)
    except intake_sheet.SheetError as exc:
        out(f"sheet: FAIL {exc.reason}")
        return ExitCode.FAIL
    groups = intake_sheet.counts(built)
    for group in (*ctx.taxonomy.sections, *dict.fromkeys(g for g in groups if g not in ctx.taxonomy.sections)):
        if groups[group]:
            out(f"sheet: group {group}={groups[group]}")
    out(f"sheet: rows={len(built.lines)} needs_own_decision="
        f"{sum(1 for x in built.lines if x['needs_its_own_decision'] == 'yes')} moved={len(built.moved)}")
    out(f"sheet: cards withheld={built.withheld} not_measured={built.not_measured}")
    if built.withheld or built.not_measured:
        out("sheet: next step: score the served build against the sealed key, then register-build")
    return ExitCode.OK


# =========================================================================== decide, approve
def rebuild_sheet(ctx: Context) -> str:
    """Write the sheet again after decisions were recorded. A fixed reason, never an exception's text, when
    it cannot be: a cell of yours is still unrecorded (a rejected line), or the sheet is open elsewhere."""
    built = intake_sheet.build(ctx.rows(), **ctx.sheet_inputs())
    try:
        if intake_sheet.unimported_rows(ctx.intake.review_dir, built):
            return intake_decide.OUT_OF_DATE
        intake_sheet.write(ctx.intake.review_dir, built, ctx.taxonomy)
    except (intake_sheet.SheetError, PermissionError):
        return intake_decide.OUT_OF_DATE
    return ""


def snapshot_for(ctx: Context) -> intake_decide.Snapshot:
    return intake_decide.take_snapshot(ctx.rows(), **ctx.sheet_inputs())


def cmd_decide(ctx: Context) -> int:
    return intake_decide.run_decide(
        snapshot=lambda: snapshot_for(ctx), review_dir=ctx.intake.review_dir, console=ctx.console, ask=ctx.ask,
        now=ctx.now, rebuild=lambda: rebuild_sheet(ctx), out=out)


def cmd_approve(ctx: Context) -> int:
    return intake_decide.run_approve(
        snapshot=lambda: snapshot_for(ctx), review_dir=ctx.intake.review_dir, group=ctx.args.group,
        leave_out=list(ctx.args.leave_out or []), console=ctx.console, ask=ctx.ask, now=ctx.now,
        rebuild=lambda: rebuild_sheet(ctx), out=out)


# =========================================================================== register-build
def cmd_register_build(ctx: Context) -> int:
    # EB-406: a run made on another machine than the Blackwell (the Spark measurement) is never a registered set
    summary = pk.read_json(Path(ctx.args.run) / "run_summary.json", {})
    if isinstance(summary, dict) and pr.summary_machine(summary) != pr.MACHINE_BLACKWELL:
        out("register-build: FAIL that run was made on another machine than the Blackwell; only a Blackwell run is registered")
        return ExitCode.FAIL
    try:
        entry = intake_registry.propose_entry(
            Path(ctx.args.design), Path(ctx.args.run), date=time.strftime("%Y-%m-%d", time.localtime(ctx.now())))
    except intake_registry.RegistryError as exc:
        out(f"register-build: FAIL {exc}")
        return ExitCode.FAIL
    path = ctx.intake.review_dir / intake_registry.PROPOSED_FILE
    pk.write_json(path, {"schema": 1, "sets": [entry]})
    differs = intake_registry.surface_differences(entry["surface"], ctx.surface())
    out(f"register-build: proposed surface={entry['surface_digest'][:12]} build={entry['fingerprint'][:12]} "
        + " ".join(f"{k}={v.replace(' ', '_')}" for k, v in sorted(entry["decisions"].items())))
    out("register-build: matches current code=" + ("yes" if not differs else "no differs=" + ",".join(differs)))
    out(f"register-build: written to the working folder as {intake_registry.PROPOSED_FILE}; "
        "it reaches the tracked registry through a branch and a pull request")
    return ExitCode.OK


# =========================================================================== entry point
COMMANDS: dict[str, Callable[[Context], int]] = {
    "status": cmd_status,
    "assess": cmd_assess,
    "sheet": cmd_sheet,
    "register-build": cmd_register_build,
    "decide": cmd_decide,
    "approve": cmd_approve,
}


def build_parser() -> argparse.ArgumentParser:
    parser = ExitCodeParser(prog=PROG, description="EB-402: review the library's unsorted files. Only decide "
                                                   "and approve record anything, and neither moves a file.")
    parser.add_argument("--settings", help="path to a settings.json (default: config/settings.json)")
    parser.add_argument("--taxonomy", help="path to a books-taxonomy.json (default: config/books-taxonomy.json)")
    parser.add_argument("--registry", help="path to the measured sets (default: config/book-intake-measured.json)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=ExitCodeParser)
    sub.add_parser("status", help="counts of sources, files and records")
    ass = sub.add_parser("assess", help="ask the local model for a card for every named, readable row")
    ass.add_argument("--ask-unmeasured", action="store_true",
                     help="go on although this set was not measured; its cards are flagged")
    sheet = sub.add_parser("sheet", help="write the review sheet, its legend and the list of moved rows")
    sheet.add_argument("--discard-typed-cells", action="store_true",
                       help="at a console: throw away typed cells that are not recorded")
    reg = sub.add_parser("register-build", help="propose a registry entry from a scored pilot run")
    reg.add_argument("--design", required=True, help="the frozen design file (design_freeze.json)")
    reg.add_argument("--run", required=True, help="the scored run folder")
    dec = sub.add_parser("decide", help="at a console: record the cells you typed into the sheet's lines")
    dec.set_defaults(group=None, leave_out=None)
    app = sub.add_parser("approve", help="at a console: approve a group of rows by its code from the legend")
    app.add_argument("group", nargs="?", help="the group's name (default: walk the groups, asking for each code)")
    app.add_argument("--leave-out", nargs="+", metavar="ROW_ID", help="rows of the group to leave undecided")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client_factory: Callable | None = None,
    ignore_check: Callable[[Path], bool] | None = None,
    console: Callable[[], bool] | None = None,
    now: Callable[[], float] | None = None,
    probe: Callable | None = None,
    token_fn: Callable[[], str] | None = None,
    ask: Callable[[str], str] | None = None,
) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else ExitCode.ERROR

    def command() -> int:
        ctx = Context(args, client_factory=client_factory, ignore_check=ignore_check, console=console, now=now,
                      probe=probe, token_fn=token_fn, ask=ask)
        failed = preflight(ctx)
        if failed is not None:
            return failed
        try:
            return COMMANDS[args.command](ctx)
        except intake_registry.RegistryError as exc:
            out(f"{args.command}: FAIL registry: {exc}")
            return ExitCode.FAIL

    return run_guarded(command, source_exit=ExitCode.FAIL)


if __name__ == "__main__":
    sys.exit(main())
