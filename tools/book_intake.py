"""EB-402: the Stage 1 command line for the library's unsorted files (thin; the logic lives in
tools/book_filer/intake_*.py).

Subcommands: status.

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

from book_filer import intake_sources  # noqa: E402
from book_filer.cardstore import CardStore, RootRefused  # noqa: E402
from book_filer.cli_common import ExitCode, ExitCodeParser, has_console, out, run_guarded  # noqa: E402
from book_filer.config import load_intake_config, load_library_config  # noqa: E402
from book_filer.local_model import LocalModelClient  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402

PROG = "book_intake"


class Context:
    def __init__(self, args: argparse.Namespace, *, client_factory, ignore_check, console, now) -> None:
        self.args = args
        settings = Path(args.settings) if args.settings else None
        self.library = load_library_config(settings)
        self.intake = load_intake_config(settings)
        self.taxonomy_path = Path(args.taxonomy) if args.taxonomy else None
        self.taxonomy = load_taxonomy(self.taxonomy_path)
        self.client_factory = client_factory or (lambda cfg: LocalModelClient(cfg))
        self.ignore_check = ignore_check
        self.console = console or has_console  # commands that need a person receive the test from here
        self.now = now or time.time
        self.root = self.intake.working_root

    def forbidden_roots(self) -> list[Path]:
        return [self.library.library_root, self.library.documents_root]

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
    layout = ctx.layout()
    c = layout.counts
    out("status: sources " + " ".join(f"{r}={c[r]}" for r in intake_sources.SOURCE_ROLES))
    out(f"status: top_level section={c['section']} operational={c['operational']} excluded={c['excluded']} "
        f"other={c['other']}")
    listings = [intake_sources.list_source(s) for s in layout.sources]
    out(f"status: files recognised={sum(len(x.files) for x in listings)} "
        f"other_format={sum(x.other for x in listings)} skipped={sum(x.skipped for x in listings)}")
    return ExitCode.OK


# =========================================================================== entry point
COMMANDS: dict[str, Callable[[Context], int]] = {
    "status": cmd_status,
}


def build_parser() -> argparse.ArgumentParser:
    parser = ExitCodeParser(prog=PROG, description="EB-402: review the library's unsorted files (read-only).")
    parser.add_argument("--settings", help="path to a settings.json (default: config/settings.json)")
    parser.add_argument("--taxonomy", help="path to a books-taxonomy.json (default: config/books-taxonomy.json)")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=ExitCodeParser)
    sub.add_parser("status", help="counts of sources, files and records")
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
        return failed if failed is not None else COMMANDS[args.command](ctx)

    return run_guarded(command, source_exit=ExitCode.FAIL)


if __name__ == "__main__":
    sys.exit(main())
