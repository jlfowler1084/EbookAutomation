"""EB-407: is this input file inside an intake source root? (the R13 data rule for ``-OcrTarget spark``).

    python tools/intake_input_check.py --path FILE [--settings PATH]

Prints exactly one JSON line on stdout. Exit codes: 0 the input is not under an intake source root, 2 refused
(under a root, or the layout could not be read: an unknown pile is never read as an empty one), 3 usage error.

This lives beside ``book_intake.py`` rather than in ``tools/llm_targets/`` because that package must not import
``book_filer``. The decision itself is ``llm_targets.resolve.check_input``; this file only supplies the real
source layout. It reads folder names only and never opens a file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_targets import resolve as rs  # noqa: E402


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:  # noqa: ARG002 - the text is not echoed
        raise _Usage()


def default_find_sources(settings_path: str | None) -> Iterable[Any]:
    from book_filer import intake_sources
    from book_filer.config import load_intake_config, load_library_config
    from book_filer.taxonomy import load_taxonomy

    path = Path(settings_path) if settings_path else None
    library = load_library_config(path)
    intake = load_intake_config(path)
    return intake_sources.find_sources(library, load_taxonomy(None), intake.legacy_folders).sources


def main(
    argv: list[str] | None = None,
    *,
    find_sources: Callable[[], Iterable[Any]] | None = None,
    stdout: TextIO | None = None,
) -> int:
    stdout = stdout or sys.stdout
    parser = _Parser(prog="intake_input_check")
    parser.add_argument("--path", required=True)
    parser.add_argument("--settings")
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except _Usage:
        stdout.write(json.dumps({"ok": False, "refusal": "error", "reason": "usage"}) + "\n")
        return 3
    finder = find_sources or (lambda: default_find_sources(args.settings))
    res = rs.check_input(args.path, find_sources=finder)
    stdout.write(json.dumps(res.to_json(), sort_keys=True) + "\n")
    stdout.flush()
    return 0 if res.ok else 2


if __name__ == "__main__":
    sys.exit(main())
