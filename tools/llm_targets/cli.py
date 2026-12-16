"""EB-407: the command line PowerShell uses to ask the resolver. It is the only thing ``Convert-ToKindle``
runs: PowerShell never computes an identity hash and never reads ``/tier-status``.

    python tools/llm_targets/cli.py resolve --task ocr --target spark [--settings PATH]
    python tools/llm_targets/cli.py check --target spark --pin-sha HASH --pin-run-id RUN [--settings PATH]

Every command prints exactly one JSON line on stdout and nothing else there. Diagnostics, if any, go to stderr
and never include a stack trace. Exit codes: 0 allowed, 2 refused (the JSON line carries ``refusal`` and a
fixed ``reason`` code), 3 usage, configuration or internal error.

Read-only: nothing here starts, stops or repairs a tunnel or parks a machine.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

_TOOLS_DIR = Path(__file__).resolve().parents[1]
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from llm_targets import resolve as rs  # noqa: E402
from llm_targets.identity import TARGET_NAMES, TargetConfigError  # noqa: E402

EXIT_OK, EXIT_REFUSED, EXIT_ERROR = 0, 2, 3
DEFAULT_SETTINGS = Path(__file__).resolve().parents[2] / "config" / "settings.json"


class _Usage(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    """argparse's own exit code for a usage error is 2, which this tool reserves for a refusal."""

    def error(self, message: str) -> "Any":  # noqa: ARG002 - the text is not echoed
        raise _Usage()


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="llm_targets", add_help=True)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    p = sub.add_parser("resolve")
    p.add_argument("--task", required=True, choices=rs.KNOWN_TASKS)
    p.add_argument("--target", required=True, choices=TARGET_NAMES)
    p.add_argument("--settings")
    p = sub.add_parser("check")
    p.add_argument("--target", required=True, choices=TARGET_NAMES)
    p.add_argument("--pin-sha", required=True)
    p.add_argument("--pin-run-id", required=True)
    p.add_argument("--settings")
    return parser


def _emit(stdout: TextIO, payload: dict) -> None:
    stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    stdout.flush()


def _error(stdout: TextIO, reason: str) -> int:
    _emit(stdout, {"ok": False, "refusal": "error", "reason": reason})
    return EXIT_ERROR


def _load_settings(path: str | None) -> Any:
    try:
        return json.loads(Path(path or DEFAULT_SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise TargetConfigError("settings file: unreadable or not valid JSON") from None


def main(
    argv: list[str] | None = None,
    *,
    reader: rs.Reader | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    env: dict | None = None,
) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        args = _build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    except _Usage:
        return _error(stdout, "usage")
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    try:
        settings = _load_settings(args.settings)
        if args.command == "resolve":
            res = rs.resolve(args.task, args.target, settings=settings,
                             env=os.environ if env is None else env, reader=reader)
        else:
            res = rs.check(args.target, {"identity_sha": args.pin_sha, "run_id": args.pin_run_id},
                           settings=settings, reader=reader)
    except TargetConfigError:
        return _error(stdout, "config_error")
    except rs.ResolveUsageError:
        return _error(stdout, "usage")
    except Exception as exc:  # noqa: BLE001 - never a stack trace; the class name is a safe code
        stderr.write(f"llm_targets: internal error ({type(exc).__name__})\n")
        return _error(stdout, "internal_error")
    _emit(stdout, res.to_json())
    return EXIT_OK if res.ok else EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
