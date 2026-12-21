"""EB-406 Unit 7 (R4): where does the Spark's conversion text analysis differ from the Blackwell's?

For each book in ``tests/expected_baselines.json`` the tool runs four times, in the order Blackwell,
Spark, Blackwell, Spark. A run is:

* the extraction stage (``tools/extract_tts_text.py``, the same arguments as
  ``test_pipeline.run_extraction``), which makes the AI sub-heading, rejoin and quality-pass calls; and
* ``Get-ChapterStructure`` on the extracted text, through a ``pwsh -NoProfile`` child, which makes the
  chapter-structure call.

Together these are every text-model call a conversion makes. Each child's environment comes from
``llm_targets.pins.pinned_env`` with the arm's ``LOCAL_LLM_TEXT_*`` values, ``""`` for every other routing
variable and cloud key, and ``EBOOK_LLM_JOB_KIND=measurement``. The arm's identity is read before and
after each run; a changed hash or ``run_id``, an unavailable target, or a failed run makes that book "could
not assess" and the other books continue.

A run also fails on its model calls (EB-418): the call-log lines written during the run, for that arm's
endpoint and job kind ``measurement``, are counted. Any failed or skipped call, a null chapter list, or a
chapter list with no answered call makes the book "could not assess" (``model_call_failed:<machine>:<n>``,
``chapters_null:<machine>``, ``no_model_call:<machine>``). A model that failed must never look like a
difference, or, when both machines fail the same way, like agreement. The run refuses to start when the call
log is disabled.

R4 flag (frozen before the first run): a book is flagged when a Spark run differs from BOTH Blackwell runs
on something the two Blackwell runs agree on: the heading sequence (text or level), the TOC entry count,
the ``Get-ChapterStructure`` chapter list, or an AI pass's applied count off by more than max(2, 20%) of
the Blackwell value. A difference present between the two Blackwell runs is noise, not a cross-machine
difference.

Outputs:

* local, under ``%LOCALAPPDATA%\\EbookAutomation\\eb403\\side-by-side\\<stamp>\\``: every run's extraction
  output and log, its signals, and ``detail-report.md`` with the differing heading and chapter TEXTS (both
  sides) for Joe's reading;
* tracked, ``data/batch_reports/eb403-spark/side-by-side-<stamp>.md`` and ``.json``: metrics, counts, flags,
  reasons by category, heading positions and levels, identities. NO heading or chapter text.

``clean`` deletes the local folder once Joe has recorded the verdict. Real runs happen from the main working
tree only (``archive/`` exists only there; never junction it into a worktree).

Standard library only (``pypdf`` is already a dependency). Nothing here reads ``.env``.
"""
from __future__ import annotations

import argparse
import difflib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:  # tools/ on sys.path (running the script, or pytest after its sys.path insert)
    import llm_calllog
    from llm_targets import identity as _identity
    from llm_targets.pins import pinned_env
except ImportError:  # pragma: no cover - repo root on sys.path
    from tools import llm_calllog
    from tools.llm_targets import identity as _identity
    from tools.llm_targets.pins import pinned_env

logger = logging.getLogger("conversion_side_by_side")

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
DEFAULT_BASELINES = REPO_ROOT / "tests" / "expected_baselines.json"
DEFAULT_SETTINGS = REPO_ROOT / "config" / "settings.json"
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb403-spark"
MODULE_MANIFEST = REPO_ROOT / "module" / "EbookAutomation.psd1"

EXIT_OK, EXIT_CLOSED, EXIT_INCOMPLETE, EXIT_CONFIG = 0, 1, 2, 3

# Blackwell, Spark, Blackwell, Spark.
ARM_ORDER: tuple[tuple[str, int], ...] = (("blackwell", 1), ("spark", 1), ("blackwell", 2), ("spark", 2))
MACHINES = ("blackwell", "spark")
SPARK_TEXT_TIMEOUT_S = 300  # used when llm.targets.spark.timeouts.text is absent

CHAPTER_TIMEOUT_S = 1200
EPUB_SKIP_H1_MIN = 5  # Convert-ToKindle skips EPUB chapter detection at this many non-back-matter h1
BACK_MATTER = ("Notes", "Bibliography", "Index", "Appendix", "Glossary", "References",
               "Further Reading", "Works Cited")
COMBINE_MARKER = "\n\n--- CLEANED BODY TEXT FOLLOWS ---\n\n"
RAW_PDF_PAGES = 30

MAX_FLAGGED = 3

HEADING_FEATURE = "heading_sequence"
TOC_FEATURE = "toc_entries"
CHAPTER_FEATURE = "chapter_list"
COUNT_FEATURES = ("ai_subheadings", "ai_rejoin", "ai_quality_issues", "ai_sample_fixes")
FEATURES = (HEADING_FEATURE, TOC_FEATURE, CHAPTER_FEATURE, *COUNT_FEATURES)

MARGIN_TEXT = (
    "Frozen R4 criterion (amended before the first run): a book is flagged when a Spark run differs from BOTH "
    "Blackwell runs on the heading sequence (text or level), the TOC entry count, the chapter list from "
    "Get-ChapterStructure, or an AI pass's applied count (off by more than max(2, 20%) of the Blackwell "
    "value). Where the two Blackwell runs agree on a feature, any such difference flags. Where they disagree, "
    "the Spark run must also be farther from each Blackwell run than the Blackwell runs are from each other "
    "(items that differ, for the heading and chapter lists; the absolute difference, for counts); a "
    "difference within the Blackwell's own run-to-run difference is noise."
)
CLEARING_RULE = (
    "Clearing conversion_text needs every flagged book read by Joe and judged no worse, and at most 3 flagged "
    "books of 10. More than 3 flagged books close conversion text for that build."
)
CONFOUND_TEXT = (
    "Confound: the two machines serve different models and builds (see the identities), and the Spark arm "
    "runs with a longer text timeout, so a difference cannot be split between the machine and the model. "
    "Only the pair is measured. The noise floor is each machine's run 1 against its run 2."
)

STAMP_RE = re.compile(r"^\d{8}T\d{6}Z$")
_CODE_CHARS = re.compile(r"[^a-z0-9_:.\-]")

# --------------------------------------------------------------------------- signal parsing
HEADING_RE = re.compile(r"<(h[123])(?:\s[^>]*)?>(.+?)</\1>")  # the regex of test_pipeline.extract_baseline_from_html
_TAG_RE = re.compile(r"<[^>]+>")
_PARA_RE = re.compile(r"<p(?=[\s>/])")
_SUBHEADINGS_RE = re.compile(r"AI Sub-headings:\s*(\d+)/(\d+) headings promoted to h3")
_REJOIN_RE = re.compile(r"AI Rejoin:\s*(\d+)/(\d+) fragments rejoined")
_QUALITY_RE = re.compile(r"AI Quality Pass: original score (\d+)/100, (\d+) issue\(s\)")
_FIXES_RE = re.compile(r"Phase 2 sample fixes: (\d+) applied")
_H1_RE = re.compile(r"(?s)<h1[^>]*>(.+?)</h1>")


def _collapse(text: str) -> str:
    return " ".join(text.split())


def parse_headings(html: str) -> list[list]:
    """``[[level, text], ...]`` for every h1-h3, in document order. Inner tags stripped, whitespace collapsed."""
    return [[int(tag[1]), _collapse(_TAG_RE.sub("", text))] for tag, text in HEADING_RE.findall(html)]


def _last(regex: re.Pattern, log: str) -> tuple[str, ...] | None:
    found = regex.findall(log)
    if not found:
        return None
    last = found[-1]
    return last if isinstance(last, tuple) else (last,)


def parse_ai_counts(log: str) -> dict[str, Any]:
    """The AI passes' applied counts from an extraction log. A pass that did not log its line is ``None``
    (absent), never 0."""
    sub = _last(_SUBHEADINGS_RE, log)
    rejoin = _last(_REJOIN_RE, log)
    quality = _last(_QUALITY_RE, log)
    fixes = _last(_FIXES_RE, log)
    return {
        "ai_subheadings": int(sub[0]) if sub else None,
        "ai_subheadings_candidates": int(sub[1]) if sub else None,
        "ai_rejoin": int(rejoin[0]) if rejoin else None,
        "ai_rejoin_candidates": int(rejoin[1]) if rejoin else None,
        "ai_quality_issues": int(quality[1]) if quality else None,
        "ai_quality_score": int(quality[0]) if quality else None,  # recorded, not compared
        "ai_sample_fixes": int(fixes[0]) if fixes else None,
    }


def build_signals(html: str, log: str, chapters: dict | None) -> dict[str, Any]:
    """Everything a run is compared on. ``chapters`` is ``{"status": returned|null|skipped, "items": [...]}``."""
    headings = parse_headings(html)
    out: dict[str, Any] = {
        "headings": headings,
        "toc_entries": len(headings),
        "paragraphs": len(_PARA_RE.findall(html)),
        "chapters": chapters if chapters is not None else {"status": "skipped", "items": []},
    }
    out.update(parse_ai_counts(log))
    return out


def feature_value(signals: Mapping, feature: str) -> Any:
    if feature == HEADING_FEATURE:
        return [list(h) for h in signals.get("headings", [])]
    if feature == TOC_FEATURE:
        return signals.get("toc_entries")
    if feature == CHAPTER_FEATURE:
        chapters = signals.get("chapters") or {}
        # A skipped or null answer is "no list"; it equals another "no list".
        return [list(c) for c in chapters.get("items", [])] if chapters.get("status") == "returned" else None
    return signals.get(feature)


# --------------------------------------------------------------------------- comparison
def counts_differ(value: int | None, base: int | None) -> bool:
    """AI-pass counts differ when off by more than max(2, 20%) of ``base`` (the Blackwell value).

    Integer arithmetic: ``diff > max(2, base / 5)`` is ``5 * diff > max(10, base)``. A pass present on one
    side and absent on the other always differs.
    """
    if value is None or base is None:
        return value is not base
    return abs(value - base) * 5 > max(10, base)


def feature_differs(feature: str, value: Any, base: Any) -> bool:
    if feature in COUNT_FEATURES:
        return counts_differ(value, base)
    return value != base


def features_agree(feature: str, a: Any, b: Any) -> bool:
    if feature in COUNT_FEATURES:
        return not counts_differ(a, b) and not counts_differ(b, a)
    return a == b


def sequence_diff(blackwell: list[list], spark: list[list]) -> list[dict]:
    """Item-level differences between two ``[level, text]`` sequences.

    ``changed`` pairs positions in a replaced block (``what`` = text, level or both); leftovers are
    ``only_blackwell`` or ``only_spark``. Positions are 1-based.
    """
    a = [tuple(x) for x in blackwell]
    b = [tuple(x) for x in spark]
    out: list[dict] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        left, right = a[i1:i2], b[j1:j2]
        for k in range(max(len(left), len(right))):
            if k < len(left) and k < len(right):
                lv_same = left[k][0] == right[k][0]
                tx_same = left[k][1] == right[k][1]
                out.append({
                    "kind": "changed", "what": "text" if lv_same else ("level" if tx_same else "both"),
                    "blackwell_pos": i1 + k + 1, "spark_pos": j1 + k + 1,
                    "blackwell": list(left[k]), "spark": list(right[k]),
                })
            elif k < len(left):
                out.append({"kind": "only_blackwell", "what": "item", "blackwell_pos": i1 + k + 1,
                            "spark_pos": None, "blackwell": list(left[k]), "spark": None})
            else:
                out.append({"kind": "only_spark", "what": "item", "blackwell_pos": None,
                            "spark_pos": j1 + k + 1, "blackwell": None, "spark": list(right[k])})
    return out


def feature_distance(feature: str, a: Any, b: Any) -> float:
    """How far apart two values of one feature are: the number of differing items for the heading and
    chapter lists, the absolute difference for counts. A value on one side only (an absent chapter list or
    AI pass) is infinitely far; two absent values are equal."""
    if a is None or b is None:
        return 0.0 if a is b else math.inf
    if feature in (HEADING_FEATURE, CHAPTER_FEATURE):
        return float(len(sequence_diff(a, b)))
    return float(abs(a - b))


def noise_floor(first: Mapping, second: Mapping) -> list[str]:
    """Features on which a machine's run 2 differs from its run 1 (run 1 is the base)."""
    return [f for f in FEATURES if feature_differs(f, feature_value(second, f), feature_value(first, f))]


def compare_book(runs: Mapping[str, Mapping]) -> dict[str, Any]:
    """The R4 comparison for one book. ``runs`` maps ``blackwell-1`` ... ``spark-2`` to their signals."""
    b1, b2 = runs["blackwell-1"], runs["blackwell-2"]
    s_runs = {1: runs["spark-1"], 2: runs["spark-2"]}
    noise = {"blackwell": noise_floor(b1, b2), "spark": noise_floor(runs["spark-1"], runs["spark-2"])}
    flagged: list[dict] = []
    within_noise: list[str] = []
    for f in FEATURES:
        v1, v2 = feature_value(b1, f), feature_value(b2, f)
        agree = features_agree(f, v1, v2)
        floor = 0.0 if agree else feature_distance(f, v1, v2)  # the Blackwell's own run-to-run distance
        differing = []
        for n, s in s_runs.items():
            sv = feature_value(s, f)
            if not (feature_differs(f, sv, v1) and feature_differs(f, sv, v2)):
                continue
            if agree or min(feature_distance(f, sv, v1), feature_distance(f, sv, v2)) > floor:
                differing.append(n)
        if differing:
            flagged.append({"feature": f, "spark_runs": differing, "blackwell_runs_agree": agree})
        elif not agree:
            within_noise.append(f)  # the Blackwell runs disagree and the Spark stays within that
    result: dict[str, Any] = {
        "noise_floor": noise, "within_blackwell_noise": within_noise,
        "flagged": bool(flagged), "flag_reasons": [x["feature"] for x in flagged],
        "cross_machine": {}, "heading_differences": [], "chapter_differences": [], "count_differences": {},
    }
    for item in flagged:
        f, n = item["feature"], item["spark_runs"][0]
        s = s_runs[n]
        result["cross_machine"][f] = {"spark_runs": item["spark_runs"],
                                      "blackwell_runs_agree": item["blackwell_runs_agree"]}
        if f == HEADING_FEATURE:
            result["heading_differences"] = sequence_diff(feature_value(b1, f), feature_value(s, f))
        elif f == CHAPTER_FEATURE:
            base, other = feature_value(b1, f), feature_value(s, f)
            result["chapter_differences"] = sequence_diff(base or [], other or [])
            result["cross_machine"][f]["list_present"] = {"blackwell": base is not None, "spark": other is not None}
        elif f in COUNT_FEATURES:
            result["count_differences"][f] = {
                "blackwell": [feature_value(b1, f), feature_value(b2, f)],
                "spark": [feature_value(r, f) for r in (s_runs[1], s_runs[2])],
            }
        else:
            result["cross_machine"][f]["blackwell"] = v1
            result["cross_machine"][f]["spark"] = [feature_value(r, f) for r in (s_runs[1], s_runs[2])]
    return result


# --------------------------------------------------------------------------- environment and commands
def arm_env(machine: str, cfg: _identity.TargetConfig, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The child environment for one arm: the arm's text target, ``""`` for everything else pinned."""
    overrides = {"LOCAL_LLM_TEXT_BASE_URL": cfg.base_url, "LOCAL_LLM_TEXT_MODEL": cfg.model}
    if machine == "spark":
        raw = (cfg.timeouts or {}).get("text", SPARK_TEXT_TIMEOUT_S)
        overrides["LOCAL_LLM_TEXT_TIMEOUT_S"] = str(int(raw) if float(raw) == int(raw) else raw)
    return pinned_env(os.environ if base is None else base, overrides=overrides, job_kind="measurement")


def extraction_timeout(source: Path) -> int:
    """The same scaling as ``test_pipeline.run_extraction``: 900 s, plus 15 s per MB over 20 MB."""
    size_mb = os.path.getsize(source) / (1024 * 1024)
    return max(900, 900 + int((size_mb - 20) * 15)) if size_mb > 20 else 900


def build_extraction_cmd(source: Path | str, out_dir: Path | str, suffix: str = "_sbs.txt") -> list[str]:
    """The ``test_pipeline.run_extraction`` command, with this run's own output directory, plus ``--no-cache``.

    ``--no-cache`` matters twice. The extraction cache is keyed on the source file and pipeline version only,
    so without it every arm after the first is served the cached HTML and its AI passes never reach the arm's
    text target (the comparison would pass with nothing compared). And a cache miss would store a Spark arm's
    output in the production cache. With it, every arm extracts fresh and nothing is stored.
    """
    is_epub = Path(source).suffix.lower() == ".epub"
    cmd = [sys.executable, str(TOOLS_DIR / "extract_tts_text.py"), "--input", str(source),
           "--mode", "kindle", "--output-dir", str(out_dir), "--suffix", suffix]
    if not is_epub:
        cmd.append("--html-extraction")
    else:
        cmd.append("--epub-html")
    cmd.append("--no-cache")
    return cmd


CHAPTER_SCRIPT = """\
param(
    [Parameter(Mandatory)] [string]$ModulePath,
    [Parameter(Mandatory)] [string]$TextFile,
    [Parameter(Mandatory)] [string]$InputFile,
    [Parameter(Mandatory)] [string]$OutFile
)
$ErrorActionPreference = 'Stop'
Import-Module -Name $ModulePath -Force
$text = Get-Content -LiteralPath $TextFile -Raw -Encoding UTF8
$chapters = Get-ChapterStructure -TextContent $text -InputFile $InputFile
$items = @()
if ($chapters) {
    foreach ($c in @($chapters)) {
        $level = $null
        if ($null -ne $c.level) { $level = [int]$c.level }
        $items += [pscustomobject]@{ title = [string]$c.title; level = $level }
    }
}
$result = [pscustomobject]@{ returned = [bool]$chapters; chapters = $items }
ConvertTo-Json -InputObject $result -Depth 5 | Set-Content -LiteralPath $OutFile -Encoding UTF8
"""


def build_chapter_cmd(pwsh: str, script: Path, module: Path, text_file: Path, source: Path, out_file: Path) -> list[str]:
    """An argument list, never a command string: no book path is interpolated into script text."""
    return [pwsh, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script),
            "-ModulePath", str(module), "-TextFile", str(text_file), "-InputFile", str(source),
            "-OutFile", str(out_file)]


def epub_needs_chapter_detection(html: str) -> bool:
    """Mirror ``Convert-ToKindle``: EPUB chapter detection is skipped with 5+ non-back-matter h1 headings."""
    back = re.compile(r"^(?:%s)$" % "|".join(re.escape(k) for k in BACK_MATTER), re.IGNORECASE)
    others = [m for m in _H1_RE.findall(html) if not back.match(m)]
    return len(others) < EPUB_SKIP_H1_MIN


def chapter_input(is_pdf: bool, cleaned: str, raw_text: str | None) -> str:
    """Pass 2's ``-TextContent``: raw first-30-pages text + marker + cleaned text (PDF), else the cleaned text."""
    if is_pdf and raw_text is not None:
        return raw_text + COMBINE_MARKER + cleaned
    return cleaned


def raw_pdf_text(path: Path | str, pages: int = RAW_PDF_PAGES) -> str:
    """Raw text of the first ``pages`` PDF pages via pypdf, as ``Convert-ToKindle`` pass 2 extracts it."""
    from pypdf import PdfReader  # noqa: PLC0415 - heavy import, only on a real run

    reader = PdfReader(str(path))
    n = min(pages, len(reader.pages))
    return "\n".join((p.extract_text() or "") for p in reader.pages[:n])


# --------------------------------------------------------------------------- dependencies
IdentityReader = Callable[[str], "_identity.TargetIdentity"]
ChildRunner = Callable[[list, float, dict], "subprocess.CompletedProcess"]


def default_call_log(env: Mapping[str, str]) -> Path | None:
    """The call log an arm's children write to (their ``EBOOK_LLM_CALL_LOG``, else the config's path), or
    None when ``llm.call_log.enabled`` is false: then no arm's calls can be checked."""
    config = llm_calllog.load_config()
    return llm_calllog.resolve_path(env=env, config=config) if llm_calllog.is_enabled(config) else None


@dataclass
class Deps:
    """Everything that touches a server, a child process or the archive. Tests replace all of it."""
    read_identity: IdentityReader
    run_child: ChildRunner
    raw_pdf_text: Callable[[Path], str]
    find_source: Callable[[dict], Path | None]
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    pwsh: Callable[[], str | None] = lambda: shutil.which("pwsh")
    base_env: Mapping[str, str] | None = None
    call_log: Callable[[Mapping[str, str]], Path | None] = default_call_log


def default_deps(targets: dict[str, _identity.TargetConfig]) -> Deps:
    import test_pipeline as tp  # noqa: PLC0415 - reconfigures stdout at import; only for a real run

    def read(name: str) -> _identity.TargetIdentity:
        return _identity.read_identity(name, targets, session=_identity.make_session())

    def find(entry: dict) -> Path | None:
        found = tp.find_pdf(entry["pdf_pattern"], exclude=entry.get("pdf_exclude"))
        return Path(found) if found else None

    return Deps(read_identity=read, run_child=lambda cmd, timeout, env: tp.run_captured(cmd, timeout, env=env),
                raw_pdf_text=raw_pdf_text, find_source=find)


# --------------------------------------------------------------------------- local layout
def local_root() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "EbookAutomation" / "eb403" / "side-by-side"


def stamp_of(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def book_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (slug or "book")[:40]


def arm_label(machine: str, n: int) -> str:
    return f"{machine}-{n}"


def latest_stamp(root: Path) -> str | None:
    stamps = sorted(p.name for p in root.iterdir() if p.is_dir() and STAMP_RE.match(p.name)) if root.is_dir() else []
    return stamps[-1] if stamps else None


def _code(text: str) -> str:
    return _CODE_CHARS.sub("_", text.lower())[:80]


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def worktree_refusal(root: Path = REPO_ROOT) -> str | None:
    """A real run needs the main tree: ``archive/`` is gitignored data that exists only there."""
    if ".worktrees" in root.resolve().parts:
        return "this is a worktree; run from the main working tree (F:\\Projects\\EbookAutomation)"
    archive = Path(os.environ.get("ARCHIVE_DIR") or (root / "archive"))
    if not archive.is_dir():
        return f"archive directory not found ({archive}); run from the main working tree"
    return None


# --------------------------------------------------------------------------- one run
CACHE_HIT_MARKER = "EXTRACTION CACHE HIT"  # extract_tts_text.py's log line when it serves cached HTML


class RunFailed(Exception):
    """A stage did not produce a usable result. ``code`` is a fixed reason code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _run_extraction(source: Path, run_dir: Path, env: dict, deps: Deps) -> tuple[Path, str]:
    cmd = build_extraction_cmd(source, run_dir)
    try:
        result = deps.run_child(cmd, extraction_timeout(source), env)
    except subprocess.TimeoutExpired:
        raise RunFailed("extraction_timeout") from None
    except Exception as exc:  # noqa: BLE001 - a fixed code, never the message
        raise RunFailed(_code(f"extraction_error:{type(exc).__name__}")) from None
    log = (result.stdout or "") + ("\n" if result.stdout else "") + (result.stderr or "")
    (run_dir / "extraction.log").write_text(log, encoding="utf-8")
    if result.returncode != 0:
        raise RunFailed("extraction_exit_nonzero")
    if CACHE_HIT_MARKER in log:  # belt and braces: a cached extraction never asked this arm's target
        raise RunFailed("extraction_cache_hit")
    html_path: Path | None = None
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and data.get("html_path"):
                html_path = Path(data["html_path"])
                break
    if html_path is None or not html_path.is_file():
        found = sorted(run_dir.glob("*.html"), key=lambda p: p.stat().st_mtime)
        html_path = found[-1] if found else None
    if html_path is None:
        raise RunFailed("extraction_no_html")
    return html_path, log


def _run_chapters(source: Path, html: str, run_dir: Path, env: dict, deps: Deps) -> dict:
    is_pdf = source.suffix.lower() == ".pdf"
    if not is_pdf and not epub_needs_chapter_detection(html):
        return {"status": "skipped", "items": []}
    raw: str | None = None
    if is_pdf:
        try:
            raw = deps.raw_pdf_text(source)
        except Exception as exc:  # noqa: BLE001 - pass 2 falls back to the cleaned text alone
            logger.warning("raw PDF text unavailable (%s); using the cleaned text alone", type(exc).__name__)
    text_file = run_dir / "chapter-input.txt"
    text_file.write_text(chapter_input(is_pdf, html, raw), encoding="utf-8")
    script = run_dir / "chapter-structure.ps1"
    script.write_text(CHAPTER_SCRIPT, encoding="utf-8")
    out_file = run_dir / "chapters.json"
    pwsh = deps.pwsh()
    if not pwsh:
        raise RunFailed("chapters_pwsh_missing")
    cmd = build_chapter_cmd(pwsh, script, MODULE_MANIFEST, text_file, source, out_file)
    try:
        result = deps.run_child(cmd, CHAPTER_TIMEOUT_S, env)
    except subprocess.TimeoutExpired:
        raise RunFailed("chapters_timeout") from None
    except Exception as exc:  # noqa: BLE001
        raise RunFailed(_code(f"chapters_error:{type(exc).__name__}")) from None
    (run_dir / "chapters.log").write_text((result.stdout or "") + (result.stderr or ""), encoding="utf-8")
    if result.returncode != 0:
        raise RunFailed("chapters_exit_nonzero")
    if not out_file.is_file():
        raise RunFailed("chapters_no_output")
    try:
        data = _read_json(out_file)
        raw_items = data.get("chapters") or []
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        items = [[c.get("level") if isinstance(c.get("level"), int) else None, _collapse(str(c.get("title", "")))]
                 for c in raw_items]
        returned = bool(data.get("returned"))
    except (ValueError, AttributeError, TypeError):
        raise RunFailed("chapters_unreadable") from None
    return {"status": "returned" if returned else "null", "items": items if returned else []}


def execute_run(source: Path, run_dir: Path, env: dict, deps: Deps) -> dict:
    """Extraction then ``Get-ChapterStructure``. Returns the run's signals; raises :class:`RunFailed`."""
    run_dir.mkdir(parents=True, exist_ok=True)
    html_path, log = _run_extraction(source, run_dir, env, deps)
    html = html_path.read_text(encoding="utf-8", errors="replace")
    chapters = _run_chapters(source, html, run_dir, env, deps)
    signals = build_signals(html, log, chapters)
    _write_json(run_dir / "signals.json", signals)
    return signals


# --------------------------------------------------------------------------- the arm's model calls (EB-418)
def call_log_mark(path: Path) -> int:
    """Where the call log ends now: the arm's calls are the lines written after this byte."""
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def arm_calls(path: Path, start: int, endpoint: str | None, job_kind: str = "measurement") -> dict[str, int]:
    """Outcome counts of the ``job_kind`` calls to ``endpoint`` (``host:port``) logged after byte ``start``.

    A line of another kind (a conversion running alongside) or a call to another machine is not this arm's. A log
    smaller than ``start`` was rotated or cleared and is read from its start. Unreadable lines are skipped.
    ``job_kind`` is ``measurement`` here; the EB-420 bench counts its ``bench`` lines with the same window.
    """
    counts = dict.fromkeys(llm_calllog.OUTCOMES, 0)
    try:
        with open(path, "rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            fh.seek(start if 0 <= start <= size else 0)
            data = fh.read()
    except OSError:
        return counts
    want = (endpoint or "").lower()
    for raw in data.splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(line, dict) or line.get("job_kind") != job_kind:
            continue
        if not want or str(line.get("endpoint", "")).lower() != want:
            continue
        if line.get("outcome") in counts:
            counts[line["outcome"]] += 1
    return counts


def call_problem(machine: str, signals: Mapping, calls: Mapping[str, int] | None) -> str | None:
    """Why an arm that ran cannot count, as ``code:machine[:count]``, or None.

    A wait for a busy server is not a failure; a skipped call (the wait ran out) or a failed one is. A null
    chapter list compares equal to another null list, so it is never evidence of agreement. A list with no
    answered call on the arm's own endpoint did not come from that machine (``Get-ChapterStructure`` returns a
    list only after the model answers).
    """
    if calls is None:
        return f"call_log_disabled:{machine}"
    bad = calls.get("failed", 0) + calls.get("skipped", 0)
    if bad:
        return f"model_call_failed:{machine}:{bad}"
    status = (signals.get("chapters") or {}).get("status")
    if status == "null":
        return f"chapters_null:{machine}"
    if status == "returned" and not calls.get("ok"):
        return f"no_model_call:{machine}"
    return None


# --------------------------------------------------------------------------- identity views
_FIELD_CAP = 200


def identity_view(ident: _identity.TargetIdentity) -> dict:
    fields = {}
    for key, value in (ident.fields or {}).items():
        if key == "model_path" and isinstance(value, str):
            value = re.split(r"[\\/]", value)[-1]
        fields[key] = value if not isinstance(value, str) else value[:_FIELD_CAP]
    return {"machine": ident.machine, "available": bool(ident.available), "reason": ident.reason,
            "identity_sha": ident.identity_sha or None, "run_id": ident.run_id, "fields": fields}


# --------------------------------------------------------------------------- one book
def process_book(
    name: str, entry: dict, targets: Mapping[str, _identity.TargetConfig], run_root: Path, deps: Deps,
) -> dict:
    """Four runs for one book. Writes ``book-result.json``; returns it. Never raises on a run's failure."""
    slug = book_slug(name)
    book_dir = run_root / slug
    result: dict[str, Any] = {"name": name, "slug": slug, "status": "could_not_assess", "reasons": [],
                              "readings": [], "runs": {}}

    def finish(reason: str | None = None) -> dict:
        if reason:
            result["reasons"].append(_code(reason))
        _write_json(book_dir / "book-result.json", result)
        return result

    source = None
    try:
        source = deps.find_source(entry)
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s: source lookup failed (%s)", slug, type(exc).__name__)
    if source is None or not Path(source).is_file():
        return finish("source_missing")
    source = Path(source)
    first_reading: dict[str, _identity.TargetIdentity] = {}
    signals: dict[str, dict] = {}

    def read(machine: str, label: str, phase: str) -> _identity.TargetIdentity:
        ident = deps.read_identity(machine)
        result["readings"].append({"label": label, "phase": phase, "identity": identity_view(ident)})
        return ident

    for machine, n in ARM_ORDER:
        label = arm_label(machine, n)
        before = read(machine, label, "before")
        if not before.available:
            result["runs"][label] = {"ok": False, "reason": _code(f"target_unavailable:{before.reason}")}
            return finish(f"target_unavailable:{machine}:{before.reason}")
        base = first_reading.setdefault(machine, before)
        if not _identity.same_build(base, before):
            result["runs"][label] = {"ok": False, "reason": "identity_changed"}
            return finish(f"identity_changed:{machine}")
        env = arm_env(machine, targets[machine], deps.base_env)
        log_path = deps.call_log(env)
        start = call_log_mark(log_path) if log_path else 0
        try:
            signals[label] = execute_run(source, book_dir / label, env, deps)
        except RunFailed as exc:
            result["runs"][label] = {"ok": False, "reason": exc.code}
            return finish(f"run_failed:{label}:{exc.code}")
        except Exception as exc:  # noqa: BLE001 - the class name only
            code = _code(f"error:{type(exc).__name__}")
            result["runs"][label] = {"ok": False, "reason": code}
            return finish(f"run_failed:{label}:{code}")
        after = read(machine, label, "after")
        if not _identity.same_build(base, after):
            result["runs"][label] = {"ok": False, "reason": "identity_changed"}
            return finish(f"identity_changed:{machine}" if after.available
                          else f"target_unavailable:{machine}:{after.reason}")
        calls = arm_calls(log_path, start, llm_calllog.endpoint_of(targets[machine].base_url)) if log_path else None
        problem = call_problem(machine, signals[label], calls)
        if problem:  # counts only: the logged status never reaches the record
            result["runs"][label] = {"ok": False, "reason": problem.split(":", 1)[0], "calls": calls}
            return finish(problem)
        result["runs"][label] = {"ok": True, "reason": "", "calls": calls}
    result["status"] = "assessed"
    return finish()


# --------------------------------------------------------------------------- report
def _summary(signals: Mapping) -> dict:
    chapters = signals.get("chapters") or {}
    return {
        "headings": len(signals.get("headings", [])), "toc_entries": signals.get("toc_entries"),
        "paragraphs": signals.get("paragraphs"),
        "chapters": len(chapters.get("items", [])) if chapters.get("status") == "returned" else None,
        "chapter_status": chapters.get("status"),
        **{k: signals.get(k) for k in (*COUNT_FEATURES, "ai_quality_score")},
    }


def _strip_texts(items: list[dict]) -> list[dict]:
    """Tracked form of a sequence diff: positions, levels and kinds only. NO text."""
    out = []
    for d in items:
        out.append({
            "kind": d["kind"], "what": d["what"],
            "blackwell_pos": d["blackwell_pos"], "spark_pos": d["spark_pos"],
            "blackwell_level": d["blackwell"][0] if d.get("blackwell") else None,
            "spark_level": d["spark"][0] if d.get("spark") else None,
        })
    return out


def load_run(stamp_dir: Path) -> tuple[dict, list[dict]]:
    meta = _read_json(stamp_dir / "run-meta.json")
    books = []
    for b in meta.get("books", []):
        book_dir = stamp_dir / b["slug"]
        try:
            res = _read_json(book_dir / "book-result.json")
        except (OSError, ValueError):
            res = {"name": b["name"], "slug": b["slug"], "status": "could_not_assess",
                   "reasons": ["not_run"], "readings": [], "runs": {}}
        runs: dict[str, dict] = {}
        if res.get("status") == "assessed":
            try:
                for machine, n in ARM_ORDER:
                    label = arm_label(machine, n)
                    runs[label] = _read_json(book_dir / label / "signals.json")
            except (OSError, ValueError):
                res = {**res, "status": "could_not_assess", "reasons": [*res.get("reasons", []), "signals_missing"]}
                runs = {}
        books.append({"result": res, "signals": runs})
    return meta, books


def _machine_identities(readings: list[dict]) -> dict[str, dict | None]:
    out: dict[str, dict | None] = {m: None for m in MACHINES}
    for r in readings:
        ident = r["identity"]
        if out.get(ident["machine"]) is None:
            out[ident["machine"]] = ident
    return out


def _same_build_view(a: Mapping, b: Mapping) -> bool:
    """``identity.same_build`` on two recorded identity views (the ``readings`` of a book result)."""
    if not (a.get("available") and b.get("available")) or a.get("machine") != b.get("machine"):
        return False
    if not a.get("identity_sha") or a.get("identity_sha") != b.get("identity_sha"):
        return False
    if a["machine"] == "spark":
        return a.get("run_id") is not None and a.get("run_id") == b.get("run_id")
    if a["machine"] == "blackwell":
        fa, fb = a.get("fields") or {}, b.get("fields") or {}
        return all(fa.get(k) == fb.get(k) for k in ("tier", "backend_model"))
    return True


def _run_baselines(books: list[dict]) -> dict[str, dict]:
    """Each machine's first available reading in the run, in book order: the build every book must match."""
    base: dict[str, dict] = {}
    for b in books:
        for r in b["result"].get("readings", []):
            ident = r["identity"]
            if ident.get("available") and ident.get("machine") not in base:
                base[ident["machine"]] = ident
    return base


def build_report(meta: dict, books: list[dict]) -> tuple[dict, dict]:
    """``(tracked, detail)``. ``tracked`` has no heading or chapter text; ``detail`` is the local twin that does.

    A book is checked within itself (``process_book``) and here against the whole run: a book whose readings
    show a different build from the run's first reading of that machine could not be assessed, so one report
    never mixes two builds."""
    tracked_books: list[dict] = []
    detail_books: list[dict] = []
    flagged = assessed = 0
    run_base = _run_baselines(books)
    for b in books:
        res = b["result"]
        if res["status"] == "assessed":
            moved = sorted({r["identity"]["machine"] for r in res.get("readings", [])
                            if r["identity"].get("machine") in run_base
                            and not _same_build_view(run_base[r["identity"]["machine"]], r["identity"])})
            if moved:
                res = {**res, "status": "could_not_assess",
                       "reasons": [*res.get("reasons", []), *(f"identity_changed_between_books:{m}" for m in moved)]}
        entry: dict[str, Any] = {
            "book": res["name"], "status": res["status"], "reasons": list(res.get("reasons", [])),
            "identities": _machine_identities(res.get("readings", [])),
            "runs": res.get("runs", {}),
        }
        detail: dict[str, Any] = {"book": res["name"], "status": res["status"]}
        if res["status"] == "assessed":
            assessed += 1
            cmp = compare_book(b["signals"])
            if cmp["flagged"]:
                flagged += 1
            entry.update({
                "flagged": cmp["flagged"], "flag_reasons": cmp["flag_reasons"],
                "noise_floor": cmp["noise_floor"], "within_blackwell_noise": cmp["within_blackwell_noise"],
                "cross_machine": cmp["cross_machine"], "count_differences": cmp["count_differences"],
                "heading_differences": _strip_texts(cmp["heading_differences"]),
                "chapter_differences": _strip_texts(cmp["chapter_differences"]),
                "signals": {label: _summary(s) for label, s in b["signals"].items()},
            })
            detail.update({"flagged": cmp["flagged"], "flag_reasons": cmp["flag_reasons"],
                           "heading_differences": cmp["heading_differences"],
                           "chapter_differences": cmp["chapter_differences"]})
        else:
            entry["flagged"] = None
            entry["flag_reasons"] = []
        tracked_books.append(entry)
        detail_books.append(detail)
    total = len(books)
    could_not = total - assessed
    corpus = meta.get("corpus_books") or total
    if flagged > MAX_FLAGGED:
        clearing = "closed: more than 3 books flagged, conversion text is closed for this build"
    elif could_not:
        clearing = f"incomplete: {could_not} book(s) could not be assessed; re-run them before any decision"
    elif total < corpus:
        clearing = (f"incomplete: {total} of {corpus} books were run (a --book subset); clearing needs the "
                    "whole corpus")
    else:
        clearing = "open: Joe must read each flagged book and judge it no worse (record who read them)"
    tracked = {
        "schema": 1, "tool": "conversion_side_by_side", "stamp": meta["stamp"], "job_kind": "measurement",
        "started_utc": meta.get("started_utc"), "finished_utc": meta.get("finished_utc"),
        "arms": meta.get("arms"), "order": [arm_label(m, n) for m, n in ARM_ORDER],
        "quiet_attested_by": meta.get("quiet_attested_by"), "quiet_attested_at": meta.get("quiet_attested_at"),
        "margin": MARGIN_TEXT, "clearing_rule": CLEARING_RULE, "confound": CONFOUND_TEXT,
        "totals": {"books": total, "corpus_books": corpus, "assessed": assessed, "could_not_assess": could_not,
                   "flagged": flagged, "max_flagged": MAX_FLAGGED, "clearing": clearing},
        "books": tracked_books,
    }
    return tracked, {"stamp": meta["stamp"], "books": detail_books}


def _ident_line(ident: dict | None) -> str:
    if not ident:
        return "not read"
    if not ident.get("available"):
        return f"unavailable ({ident.get('reason') or 'unknown'})"
    run_id = f", run id {ident['run_id']}" if ident.get("run_id") else ""
    return f"hash {ident.get('identity_sha')}{run_id}"


def render_markdown(tracked: dict) -> str:
    t = tracked["totals"]
    lines = [
        f"# R4 conversion side-by-side: {tracked['stamp']}", "",
        f"- job kind: {tracked['job_kind']}",
        f"- started: {tracked['started_utc']}, finished: {tracked['finished_utc']}",
        f"- run order: {', '.join(tracked['order'])}",
        f"- quiet window attested by: {tracked['quiet_attested_by']} at {tracked['quiet_attested_at']}",
        f"- books: {t['books']}, assessed: {t['assessed']}, could not assess: {t['could_not_assess']}, "
        f"flagged: {t['flagged']}",
        f"- clearing: {t['clearing']}", "",
        MARGIN_TEXT, "", CLEARING_RULE, "", CONFOUND_TEXT, "",
        "Heading and chapter texts are NOT in this record. They are in the local detail report.", "",
        "| book | status | flagged | reasons |", "|---|---|---|---|",
    ]
    for b in tracked["books"]:
        flag = {True: "yes", False: "no", None: "n/a"}[b["flagged"]]
        why = ", ".join(b["flag_reasons"] if b["status"] == "assessed" else b["reasons"]) or "-"
        lines.append(f"| {b['book']} | {b['status']} | {flag} | {why} |")
    for b in tracked["books"]:
        lines += ["", f"## {b['book']}", "",
                  f"- status: {b['status']}",
                  f"- blackwell identity: {_ident_line(b['identities'].get('blackwell'))}",
                  f"- spark identity: {_ident_line(b['identities'].get('spark'))}"]
        if b["status"] != "assessed":
            lines.append(f"- could not assess: {', '.join(b['reasons']) or 'unknown'}")
            continue
        nf = b["noise_floor"]
        lines += [
            f"- flagged: {'yes' if b['flagged'] else 'no'}"
            + (f" ({', '.join(b['flag_reasons'])})" if b["flagged"] else ""),
            f"- noise floor, blackwell run 1 vs run 2: {', '.join(nf['blackwell']) or 'none'}",
            f"- noise floor, spark run 1 vs run 2: {', '.join(nf['spark']) or 'none'}",
            f"- differences inside the Blackwell noise (not reported cross-machine): "
            f"{', '.join(b['within_blackwell_noise']) or 'none'}",
        ]
        cross = b["cross_machine"]
        if cross:
            lines.append("- cross-machine differences beyond the noise floor:")
            for f, info in cross.items():
                lines.append(f"  - {f}: spark run(s) {', '.join(str(n) for n in info['spark_runs'])}")
        for d in b["heading_differences"]:
            lines.append(f"  - heading {d['kind']} ({d['what']}): blackwell position {d['blackwell_pos']} "
                         f"level {d['blackwell_level']}, spark position {d['spark_pos']} level {d['spark_level']}")
        for d in b["chapter_differences"]:
            lines.append(f"  - chapter {d['kind']} ({d['what']}): blackwell position {d['blackwell_pos']} "
                         f"level {d['blackwell_level']}, spark position {d['spark_pos']} level {d['spark_level']}")
        for f, d in b["count_differences"].items():
            lines.append(f"  - {f}: blackwell {d['blackwell']}, spark {d['spark']}")
        lines += ["", "| run | headings | TOC entries | paragraphs | chapters | subheadings | rejoin | quality issues "
                      "| sample fixes |", "|---|---|---|---|---|---|---|---|---|"]
        for label, s in b["signals"].items():
            lines.append(
                f"| {label} | {s['headings']} | {s['toc_entries']} | {s['paragraphs']} | "
                f"{s['chapters'] if s['chapters'] is not None else s['chapter_status']} | "
                + " | ".join("absent" if s[k] is None else str(s[k]) for k in COUNT_FEATURES) + " |")
    return "\n".join(lines) + "\n"


def render_detail(detail: dict, tracked: dict) -> str:
    lines = [f"# R4 side-by-side detail (LOCAL ONLY, contains book text): {detail['stamp']}", "",
             "Read each flagged book below. Left is the Blackwell (run 1), right is the Spark.", ""]
    for b in detail["books"]:
        lines += [f"## {b['book']} ({b['status']})"]
        if b["status"] != "assessed":
            lines += ["", "Could not assess; see the tracked report for the reason.", ""]
            continue
        lines += [f"- flagged: {'yes' if b['flagged'] else 'no'}"
                  + (f" ({', '.join(b['flag_reasons'])})" if b["flagged"] else ""), ""]
        for title, key in (("Heading differences", "heading_differences"), ("Chapter differences", "chapter_differences")):
            if not b[key]:
                continue
            lines += [f"### {title}", ""]
            for d in b[key]:
                bw = f"h{d['blackwell'][0]} {d['blackwell'][1]!r}" if d["blackwell"] else "(none)"
                sp = f"h{d['spark'][0]} {d['spark'][1]!r}" if d["spark"] else "(none)"
                lines.append(f"- {d['kind']} ({d['what']}), blackwell #{d['blackwell_pos']}: {bw} | "
                             f"spark #{d['spark_pos']}: {sp}")
            lines.append("")
    return "\n".join(lines) + "\n"


def write_reports(stamp_dir: Path, out_dir: Path) -> tuple[dict, Path, Path, Path]:
    meta, books = load_run(stamp_dir)
    tracked, detail = build_report(meta, books)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"side-by-side-{meta['stamp']}.json"
    md_path = out_dir / f"side-by-side-{meta['stamp']}.md"
    json_path.write_text(json.dumps(tracked, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(tracked), encoding="utf-8")
    detail_path = stamp_dir / "detail-report.md"
    detail_path.write_text(render_detail(detail, tracked), encoding="utf-8")
    return tracked, json_path, md_path, detail_path


# --------------------------------------------------------------------------- run
@dataclass
class RunResult:
    exit_code: int
    stamp: str | None = None
    tracked: dict | None = None
    json_path: Path | None = None
    md_path: Path | None = None
    detail_path: Path | None = None
    reason: str = ""


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    sys.stdout.flush()


def clean_attestation(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if not text or len(text) > 80 or any(ord(ch) < 32 for ch in text):
        return None
    return text


def select_books(baselines: dict, wanted: list[str] | None) -> tuple[list[tuple[str, dict]], list[str]]:
    """Every real book entry (keys not starting ``__``), or the ``--book`` subset. Returns (books, unknown)."""
    books = [(k, v) for k, v in baselines.items() if not k.startswith("__") and isinstance(v, dict)]
    if not wanted:
        return books, []
    names = {k.lower(): k for k, _ in books}
    unknown = [w for w in wanted if w.lower() not in names]
    chosen = {names[w.lower()] for w in wanted if w.lower() in names}
    return [(k, v) for k, v in books if k in chosen], unknown


def run_side_by_side(
    *, targets: dict[str, _identity.TargetConfig], baselines: dict, deps: Deps, out_dir: Path,
    root: Path | None = None, books: list[str] | None = None, quiet_attested_by: str | None = None,
    emit: Callable[[dict], None] = _emit,
) -> RunResult:
    attested = clean_attestation(quiet_attested_by)
    if attested is None:  # the Spark exposes no running-request count, so Joe's word is the quiet check
        logger.error("--quiet-attested-by NAME is required: the Spark arms need an attested quiet window")
        return RunResult(EXIT_CONFIG, reason="quiet_attestation_required")
    chosen, unknown = select_books(baselines, books)
    if unknown or not chosen:
        logger.error("unknown or no books: %s", ", ".join(unknown) or "(none selected)")
        return RunResult(EXIT_CONFIG, reason="unknown_book" if unknown else "no_books")
    for machine in MACHINES:
        if machine not in targets:
            return RunResult(EXIT_CONFIG, reason="target_missing")
    for machine in MACHINES:  # without the call log no arm's model calls can be checked (EB-418)
        if deps.call_log(arm_env(machine, targets[machine], deps.base_env)) is None:
            logger.error("the call log is disabled (llm.call_log.enabled); R4 needs it to see failed model calls")
            return RunResult(EXIT_CONFIG, reason="call_log_disabled")
    now = deps.now()
    stamp = stamp_of(now)
    root = root or local_root()
    stamp_dir = root / stamp
    stamp_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "schema": 1, "stamp": stamp, "started_utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "finished_utc": None, "job_kind": "measurement",
        "arms": {m: {"model": targets[m].model,
                     "text_timeout_s": arm_env(m, targets[m], deps.base_env).get("LOCAL_LLM_TEXT_TIMEOUT_S") or "config"}
                 for m in MACHINES},
        "quiet_attested_by": attested, "quiet_attested_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "books": [{"name": n, "slug": book_slug(n)} for n, _ in chosen],
        "corpus_books": len(select_books(baselines, None)[0]),
    }
    _write_json(stamp_dir / "run-meta.json", meta)
    emit({"event": "run_started", "stamp": stamp, "run_dir": str(stamp_dir), "books": len(chosen)})
    for name, entry in chosen:
        logger.info("book: %s", name)
        try:
            outcome = process_book(name, entry, targets, stamp_dir, deps)
        except Exception as exc:  # noqa: BLE001 - one book must never stop the others
            logger.error("%s: unexpected failure (%s)", name, type(exc).__name__)
            _write_json(stamp_dir / book_slug(name) / "book-result.json", {
                "name": name, "slug": book_slug(name), "status": "could_not_assess",
                "reasons": [_code(f"error:{type(exc).__name__}")], "readings": [], "runs": {}})
            outcome = {"status": "could_not_assess"}
        logger.info("  %s", outcome["status"])
    meta["finished_utc"] = deps.now().astimezone(timezone.utc).isoformat(timespec="seconds")
    _write_json(stamp_dir / "run-meta.json", meta)
    tracked, json_path, md_path, detail_path = write_reports(stamp_dir, out_dir)
    t = tracked["totals"]
    code = EXIT_OK
    if t["flagged"] > MAX_FLAGGED:
        code = EXIT_CLOSED
    elif t["could_not_assess"] or t["books"] < t["corpus_books"]:
        code = EXIT_INCOMPLETE  # a --book subset is never a clearing run
    emit({"event": "run_finished", "stamp": stamp, "exit_code": code,
          "status_counts": {"assessed": t["assessed"], "could_not_assess": t["could_not_assess"]},
          "flagged": t["flagged"], "json_path": str(json_path), "md_path": str(md_path),
          "detail_path": str(detail_path)})
    return RunResult(code, stamp, tracked, json_path, md_path, detail_path)


def clean_stamp(root: Path, stamp: str) -> tuple[bool, str]:
    """Delete the local folder of one stamp. Refuses anything that is not a plain stamp folder under ``root``."""
    if not STAMP_RE.match(stamp):
        return False, "bad_stamp"
    target = root / stamp
    if not target.is_dir():
        return False, "not_found"
    if os.path.islink(target) or (hasattr(os.path, "isjunction") and os.path.isjunction(target)):
        return False, "reparse_point"
    shutil.rmtree(target)
    return True, ""


# --------------------------------------------------------------------------- cli
class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # exit 3, not argparse's 2 (2 means "incomplete" here)
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(EXIT_CONFIG)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        description="EB-403 R4: run the corpus through the Blackwell and the Spark (two runs each) and report "
                    "where the Spark's conversion text analysis differs beyond each machine's own noise.",
        epilog=("exit codes (run):\n"
                "  0  every book of the corpus assessed, at most 3 flagged\n"
                "  1  more than 3 books flagged: conversion text is closed for this build\n"
                "  2  incomplete: a book could not be assessed (run failed, target unavailable, identity changed "
                "within or between books), or a --book subset was run\n"
                "  3  configuration, argument, refusal (worktree, missing attestation) or an unexpected error\n\n"
                "stdout: JSON lines. run: {\"event\": \"run_started\", ...} and {\"event\": \"run_finished\", ...}; "
                "report and clean: one {\"event\": \"report_finished\"|\"clean_finished\", \"exit_code\": ...} line. "
                "Launch `run` in the background and poll the local run folder's run-meta.json.\n"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    run = sub.add_parser("run", help="run the side-by-side (main working tree only)")
    run.add_argument("--book", action="append", help="a book name from expected_baselines.json (repeatable)")
    run.add_argument("--quiet-attested-by", help="who attests the Spark is otherwise idle (required)")
    run.add_argument("--settings", default=str(DEFAULT_SETTINGS))
    run.add_argument("--baselines", default=str(DEFAULT_BASELINES))
    run.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR),
                     help="tracked record folder (default data/batch_reports/eb403-spark/)")
    rep = sub.add_parser("report", help="rebuild the reports of a finished run from its local folder")
    rep.add_argument("--stamp", help="run stamp (default: the latest)")
    rep.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    cl = sub.add_parser("clean", help="delete a run's raw local outputs")
    cl.add_argument("--stamp", required=True)
    return p


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else REPO_ROOT / path


def main(argv: list[str] | None = None, *, deps: Deps | None = None, root: Path | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    args = build_parser().parse_args(argv)
    base = root or local_root()
    try:
        return _dispatch(args, base, deps)
    except Exception as exc:  # noqa: BLE001 - exit 3 with the class name, never 1 (1 is the "closed" verdict)
        logger.error("%s failed unexpectedly (%s)", args.command, type(exc).__name__)
        _emit({"event": f"{args.command}_finished", "exit_code": EXIT_CONFIG,
               "reason": _code(f"exception:{type(exc).__name__}")})
        return EXIT_CONFIG


def _dispatch(args: argparse.Namespace, base: Path, deps: Deps | None) -> int:
    if args.command == "clean":
        ok, why = clean_stamp(base, args.stamp)
        if not ok:
            logger.error("clean refused: %s", why)
            _emit({"event": "clean_finished", "exit_code": EXIT_CONFIG, "reason": why})
            return EXIT_CONFIG
        logger.info("deleted %s", base / args.stamp)
        _emit({"event": "clean_finished", "exit_code": EXIT_OK, "stamp": args.stamp})
        return EXIT_OK
    if args.command == "report":
        stamp = args.stamp or latest_stamp(base)
        if not stamp or not STAMP_RE.match(stamp) or not (base / stamp / "run-meta.json").is_file():
            logger.error("no such run to report on")
            _emit({"event": "report_finished", "exit_code": EXIT_CONFIG, "reason": "no_such_run"})
            return EXIT_CONFIG
        tracked, json_path, md_path, detail_path = write_reports(base / stamp, _resolve(args.out_dir))
        _emit({"event": "report_finished", "exit_code": EXIT_OK, "stamp": stamp,
               "flagged": tracked["totals"]["flagged"], "clearing": tracked["totals"]["clearing"],
               "json_path": str(json_path), "md_path": str(md_path), "detail_path": str(detail_path)})
        return EXIT_OK
    # run
    if deps is None:  # tests inject deps and a root; a real run is main-tree only
        refusal = worktree_refusal()
        if refusal:
            logger.error("refusing to run: %s", refusal)
            _emit({"event": "run_finished", "exit_code": EXIT_CONFIG, "reason": "worktree_refused"})
            return EXIT_CONFIG
    if clean_attestation(args.quiet_attested_by) is None:
        logger.error("--quiet-attested-by NAME is required: the Spark arms need an attested quiet window")
        _emit({"event": "run_finished", "exit_code": EXIT_CONFIG, "reason": "quiet_attestation_required"})
        return EXIT_CONFIG
    try:
        targets = _identity.load_targets_from_file(_resolve(args.settings))
        baselines = json.loads(_resolve(args.baselines).read_text(encoding="utf-8-sig"))
    except (_identity.TargetConfigError, OSError, ValueError):
        logger.error("settings or baselines unreadable")
        _emit({"event": "run_finished", "exit_code": EXIT_CONFIG, "reason": "config_invalid"})
        return EXIT_CONFIG
    result = run_side_by_side(
        targets=targets, baselines=baselines, deps=deps or default_deps(targets),
        out_dir=_resolve(args.out_dir), root=base, books=args.book, quiet_attested_by=args.quiet_attested_by)
    if result.stamp is None:
        _emit({"event": "run_finished", "exit_code": result.exit_code, "reason": result.reason})
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
