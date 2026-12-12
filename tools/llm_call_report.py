"""EB-405 Unit 3: report on the EA call log (R5).

Reads the JSONL written by ``tools/llm_calllog.py`` and by ``Write-EbookLlmCall`` (PowerShell), checks
every line against the fixed schema, skips (and counts) torn or invalid lines, and prints:

* calls and outcomes by day, task, target and job kind;
* total and 95th-percentile seconds;
* an hour-of-day (UTC) histogram of ``waited`` and ``skipped`` events.

Production and measurement calls are reported separately. Endpoints are mapped to target names from
``llm.targets.<name>.base_url`` in the config when that block exists; any other endpoint is shown as
``host:port``. The log holds counts only, so the report does too.

Exit codes: 0 report printed (including an empty or missing log), 3 usage or config error.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import llm_calllog as cl  # noqa: E402

logger = logging.getLogger("llm_call_report")

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "settings.json"


# ------------------------------------------------------------------ reading
def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_line(raw: str) -> dict | None:
    """The parsed record when ``raw`` is exactly one schema-1 line, otherwise None."""
    try:
        rec = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(rec, dict) or set(rec) != set(cl.KEYS):
        return None
    if rec["schema"] != cl.SCHEMA_VERSION or isinstance(rec["schema"], bool):
        return None
    ts = rec["ts"]
    if not isinstance(ts, str) or not cl.TS_RE.fullmatch(ts):
        return None
    try:
        datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    if not (isinstance(rec["task"], str) and cl.TASK_RE.fullmatch(rec["task"])):
        return None
    if not (isinstance(rec["endpoint"], str) and cl.ENDPOINT_RE.fullmatch(rec["endpoint"])):
        return None
    if rec["outcome"] not in cl.OUTCOMES or rec["job_kind"] not in cl.JOB_KINDS:
        return None
    seconds = rec["seconds"]
    if not _is_number(seconds) or not math.isfinite(seconds) or seconds < 0:
        return None
    for key in ("prompt_tokens", "completion_tokens"):
        if rec[key] is not None and not _is_count(rec[key]):
            return None
    status = rec["status"]
    if status is not None and not (
        isinstance(status, str) and (cl.STATUS_HTTP_RE.fullmatch(status) or cl.STATUS_CLASS_RE.fullmatch(status))
    ):
        return None
    return rec


def read_log(path: Path, since: date | None = None) -> tuple[list[dict], int]:
    """Valid records on or after ``since`` and the number of lines skipped as invalid."""
    records: list[dict] = []
    skipped = 0
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except FileNotFoundError:
        return records, skipped
    for raw in text.splitlines():
        if not raw.strip():
            continue
        rec = validate_line(raw.strip())
        if rec is None:
            skipped += 1
            continue
        if since is not None and rec["ts"][:10] < since.isoformat():
            continue
        records.append(rec)
    return records, skipped


# ------------------------------------------------------------------ targets
def _norm_endpoint(endpoint: str) -> str:
    host, _, port = endpoint.rpartition(":")
    host = host.lower()
    return f"{'127.0.0.1' if host == 'localhost' else host}:{port}"


def load_targets(config_path: Path | None) -> dict[str, str]:
    """``{normalised host:port: target name}`` from ``llm.targets.<name>.base_url``; ``{}`` when absent."""
    if config_path is None:
        return {}
    try:
        settings = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    targets = settings.get("llm", {}).get("targets", {}) if isinstance(settings, dict) else {}
    mapping: dict[str, str] = {}
    if isinstance(targets, dict):
        for name, block in targets.items():
            url = block.get("base_url") if isinstance(block, dict) else None
            endpoint = cl.endpoint_of(url) if isinstance(url, str) else None
            if endpoint and isinstance(name, str):
                mapping.setdefault(_norm_endpoint(endpoint), name)
    return mapping


def target_name(endpoint: str, targets: dict[str, str]) -> str:
    return targets.get(_norm_endpoint(endpoint), endpoint)


# ------------------------------------------------------------------ summary
def percentile95(values: list[float]) -> float:
    """Nearest-rank 95th percentile; 0.0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def _outcomes(records) -> dict[str, int]:
    counts = Counter(r["outcome"] for r in records)
    return {outcome: counts.get(outcome, 0) for outcome in cl.OUTCOMES}


def _group(records, key) -> dict[str, dict]:
    groups: dict[str, list] = defaultdict(list)
    for rec in records:
        groups[key(rec)].append(rec)
    return {name: {"calls": len(items), "outcomes": _outcomes(items)} for name, items in sorted(groups.items())}


def summarize(records: list[dict], targets: dict[str, str]) -> dict:
    kinds = {}
    for kind in cl.JOB_KINDS:
        items = [r for r in records if r["job_kind"] == kind]
        seconds = [float(r["seconds"]) for r in items]
        hours = [0] * 24
        for r in items:
            if r["outcome"] in ("waited", "skipped"):
                hours[int(r["ts"][11:13])] += 1
        kinds[kind] = {
            "calls": len(items),
            "outcomes": _outcomes(items),
            "seconds_total": round(sum(seconds), 3),
            "seconds_p95": round(percentile95(seconds), 3),
            "by_day": _group(items, lambda r: r["ts"][:10]),
            "by_task": _group(items, lambda r: r["task"]),
            "by_target": _group(items, lambda r: target_name(r["endpoint"], targets)),
            "wait_skip_by_hour_utc": hours,
        }
    return kinds


def render(summary: dict, log_path: Path, read: int, skipped: int, since: date | None) -> str:
    out = [
        f"EA call log: {log_path}",
        f"Valid lines: {read}; skipped as invalid: {skipped}" + (f"; since {since.isoformat()}" if since else ""),
    ]
    for kind, block in summary.items():
        out.append("")
        out.append(f"== {kind} ==")
        if not block["calls"]:
            out.append("  no calls")
            continue
        o = block["outcomes"]
        out.append(f"  calls {block['calls']}: " + ", ".join(f"{k} {o[k]}" for k in cl.OUTCOMES))
        out.append(f"  seconds: total {block['seconds_total']:.3f}, p95 {block['seconds_p95']:.3f}")
        for title, key in (("by day", "by_day"), ("by task", "by_task"), ("by target", "by_target")):
            out.append(f"  {title}:")
            for name, group in block[key].items():
                go = group["outcomes"]
                out.append(f"    {name}: {group['calls']} (" + ", ".join(f"{k} {go[k]}" for k in cl.OUTCOMES) + ")")
        out.append("  waited + skipped by hour (UTC):")
        peak = max(block["wait_skip_by_hour_utc"]) or 1
        for hour, count in enumerate(block["wait_skip_by_hour_utc"]):
            if count:
                out.append(f"    {hour:02d}  {'#' * max(1, round(20 * count / peak))} {count}")
        if not any(block["wait_skip_by_hour_utc"]):
            out.append("    none")
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ command line
class _Parser(argparse.ArgumentParser):
    def error(self, message):  # exit 3 for usage errors, as the other EA tools do
        self.print_usage(sys.stderr)
        self.exit(3, f"{self.prog}: error: {message}\n")


def _since(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from None


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = _Parser(prog="llm_call_report", description="Report on the EA model call log.")
    parser.add_argument("--log", type=Path, default=None, help="call log (default: the writer's resolved path)")
    parser.add_argument("--since", type=_since, default=None, help="only calls on or after this date (YYYY-MM-DD; compared against the UTC date of each call)")
    parser.add_argument("--config", type=Path, default=None,
                        help="settings file holding llm.targets (default: config/settings.json)")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    args = parser.parse_args(argv)

    log_path = args.log if args.log is not None else cl.resolve_path()
    if args.log is not None and not Path(log_path).exists():
        sys.stderr.write(f"llm_call_report: error: log file not found: {log_path}\n")
        return 3
    try:
        records, skipped = read_log(log_path, args.since)
    except OSError as exc:
        sys.stderr.write(f"llm_call_report: error: cannot read log ({type(exc).__name__}): {log_path}\n")
        return 3
    if args.config is not None:
        try:
            json.loads(Path(args.config).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            sys.stderr.write(f"llm_call_report: error: cannot read config ({type(exc).__name__}): {args.config}\n")
            return 3
    config_path = args.config if args.config is not None else DEFAULT_CONFIG
    summary = summarize(records, load_targets(config_path))
    if args.json:
        payload = {"schema": 1, "log": str(log_path), "log_exists": Path(log_path).exists(), "lines_valid": len(records), "lines_skipped": skipped,
                   "since": args.since.isoformat() if args.since else None, "job_kinds": summary}
        sys.stdout.write(json.dumps(payload, sort_keys=True, indent=2) + "\n")
    else:
        sys.stdout.write(render(summary, log_path, len(records), skipped, args.since))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(main())
