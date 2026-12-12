"""EB-402: the Stage 1 command line for the library's unsorted files (thin; the logic lives in
tools/book_filer/intake_*.py).

Subcommands: status, register-build.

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
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import intake_registry, intake_rows, intake_sources  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.cli_common import ExitCode, ExitCodeParser, has_console, out, run_guarded  # noqa: E402
from book_filer.config import load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import Identity, LocalModelClient  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402
from book_filer.textprobe import Limits  # noqa: E402

PROG = "book_intake"
REGISTRY_PATH = Path(__file__).resolve().parent.parent / "config" / "book-intake-measured.json"


class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory, ignore_check, console, now) -> None:
        self.args = args
        settings = Path(args.settings) if args.settings else None
        self.library = load_library_config(settings)
        self.intake = load_intake_config(settings)
        self.taxonomy_path = Path(args.taxonomy) if args.taxonomy else None
        self.taxonomy = load_taxonomy(self.taxonomy_path)
        self.client_factory = client_factory or (lambda cfg: LocalModelClient(cfg))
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

    def rows(self) -> intake_rows.RowSet:
        """The row list, rebuilt from disk."""
        return intake_rows.build_rows(self.layout(), library=self.library, taxonomy=self.taxonomy,
                                      review_dir=self.intake.review_dir, now=self.now())

    def layout(self) -> intake_sources.Layout:
        return intake_sources.find_sources(self.library, self.taxonomy, self.intake.legacy_folders)


def preflight(ctx: Context) -> int | None:
    """The working root must be git-ignored and outside the library and the documents folder."""
    try:
        CardStore(ctx.root, ignore_check=ctx.ignore_check, forbidden_roots=ctx.forbidden_roots())
    except RootRefused:
        out("preflight: FAIL working_root")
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
    listed = intake_rows.build_rows(layout, library=ctx.library, taxonomy=ctx.taxonomy,
                                    review_dir=ctx.intake.review_dir, now=ctx.now())
    out(f"status: rows={len(listed.rows)} " + " ".join(
        f"{role}={sum(1 for r in listed.rows if r.source == role)}" for role in intake_sources.SOURCE_ROLES))
    out("status: flags " + " ".join(
        f"{flag.replace(' ', '_')}={sum(1 for r in listed.rows if flag in r.flags)}" for flag in intake_rows.FILE_FLAGS))
    out(f"status: not_rows other_format={listed.other_format} skipped={listed.skipped} "
        f"missing={sum(1 for r in listed.rows if r.state != intake_rows.STATE_LISTED)}")
    print_set(ctx, entries, "status")
    return ExitCode.OK


def print_set(ctx: Context, entries, prefix: str) -> intake_registry.Standing | None:
    """Say which set a card made now would belong to, and what differs when it was not measured."""
    ident = ctx.identity()
    if not ident.known:
        out(f"{prefix}: set=unknown (the served build cannot be identified)")
        return None
    standing = intake_registry.set_standing(entries, ctx.surface(), ident.fingerprint)
    out(f"{prefix}: build={ident.fingerprint[:12]}")
    out(f"{prefix}: set={standing.status}" + (f" differs={','.join(standing.differs)}" if standing.differs else ""))
    return standing


# =========================================================================== register-build
def cmd_register_build(ctx: Context) -> int:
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
    "register-build": cmd_register_build,
}


def build_parser() -> argparse.ArgumentParser:
    parser = ExitCodeParser(prog=PROG, description="EB-402: review the library's unsorted files (read-only).")
    parser.add_argument("--settings", help="path to a settings.json (default: config/settings.json)")
    parser.add_argument("--taxonomy", help="path to a books-taxonomy.json (default: config/books-taxonomy.json)")
    parser.add_argument("--registry", help="path to the measured sets (default: config/book-intake-measured.json)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=ExitCodeParser)
    sub.add_parser("status", help="counts of sources, files and records")
    reg = sub.add_parser("register-build", help="propose a registry entry from a scored pilot run")
    reg.add_argument("--design", required=True, help="the frozen design file (design_freeze.json)")
    reg.add_argument("--run", required=True, help="the scored run folder")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    client_factory=None,
    ignore_check=None,
    console: Callable[[], bool] | None = None,
    now: Callable[[], float] | None = None,
) -> int:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else ExitCode.ERROR

    def command() -> int:
        ctx = Context(args, client_factory=client_factory, ignore_check=ignore_check, console=console, now=now)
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
