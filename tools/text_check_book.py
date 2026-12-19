"""EB-411: the text check of a whole converted book, on the local text machine (the Blackwell).

Every page of the book goes through ``text_qa.check_page``, rendered the way the check was measured
(``qa_bench``): Calibre turns the book into a PDF and each page's text layer is one request. The check
only reports. It never changes, withdraws or blocks a book.

Book text stays on this machine. A claim quotes the page, so the reports go to
``%LOCALAPPDATA%\\EbookAutomation\\text-check\\`` (``EBOOK_TEXT_CHECK_DIR`` or ``--out-dir`` moves them) and are
never tracked. Stdout is one JSON line (``text_check_finished``) with counts, page numbers and fixed codes only.

Only a local text target is used. With a paid one (``EBOOK_TEXT_PROVIDER=claude`` or ``llm.text.provider``)
the check refuses rather than send a whole book to it. ``visual_qa`` is imported before the provider is read,
because it loads ``.env``, and the check must see the same provider ``request_text`` would.

Exit codes:
  0  every page with text was answered, and nothing was claimed
  1  something to look at: claims, or pages the machine did not answer
  2  could not assess: text machine unavailable, paid provider, stopped after failed pages, or nothing answered
  3  config or infra error: no book, no Calibre, the render failed, or an unexpected error
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import llm_calllog  # noqa: E402
import text_qa  # noqa: E402
import visual_qa  # noqa: E402  (loads .env; must come before the provider is read)
from llm_providers.text_provider import probe_text_endpoint, resolve_text_target  # noqa: E402

logger = logging.getLogger("text_check_book")

SCHEMA = "eb411-text-check-v1"
EXIT_OK, EXIT_FOUND, EXIT_COULD_NOT_ASSESS, EXIT_CONFIG = 0, 1, 2, 3
ENV_DIR = "EBOOK_TEXT_CHECK_DIR"
# A server that has gone away would otherwise cost one full timeout per page, for every page left.
FAILURES_IN_A_ROW = 5
LIST_CAP = 100  # page lists in the summary; the report's pages hold everything


@dataclass
class PageResult:
    page: int
    status: str  # "ok", "failed", "empty" (no text to check) or "not_checked" (the run stopped first)
    failure_class: str | None = None
    claims: list[text_qa.Claim] = field(default_factory=list)
    rejected: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class BookCheck:
    pages: list[PageResult]
    stopped: str | None = None


# =========================================================================== checking the pages
def check_pages(texts: list[str], *, check: Callable[..., text_qa.PageCheck], prompt: str,
                failures_in_a_row: int = FAILURES_IN_A_ROW,
                progress: Callable[[int, int], None] | None = None) -> BookCheck:
    """Check each page in order. A page without text is not sent. After ``failures_in_a_row`` failed pages in
    a row the run stops and the rest are ``not_checked``; an empty page neither ends nor extends the run."""
    pages: list[PageResult] = []
    failed_run = 0
    stopped: str | None = None
    for number, text in enumerate(texts, 1):
        if stopped:
            pages.append(PageResult(number, "not_checked"))
            continue
        if not text_qa.collapse(text):
            pages.append(PageResult(number, "empty"))
            continue
        started = time.monotonic()
        try:
            result = check(text, prompt=prompt)
        except Exception as exc:  # noqa: BLE001 - one page's failure is recorded by class, and the run goes on
            result = text_qa.PageCheck("failed", text_qa.classify_failure(exc))
        seconds = round(time.monotonic() - started, 2)
        if result.status == "ok":
            failed_run = 0
            pages.append(PageResult(number, "ok", None, list(result.claims), dict(result.rejected), seconds))
        elif result.failure_class == "skipped_empty":
            pages.append(PageResult(number, "empty", seconds=seconds))
        else:
            failed_run += 1
            pages.append(PageResult(number, "failed", result.failure_class, [], dict(result.rejected), seconds))
            if failed_run >= failures_in_a_row:
                stopped = "failures_in_a_row"
        if progress:
            progress(number, len(texts))
    return BookCheck(pages, stopped)


def summarize(book: BookCheck) -> dict[str, Any]:
    """Counts, page numbers and fixed codes only: nothing here quotes the book."""
    by_status = Counter(p.status for p in book.pages)
    failed = [p for p in book.pages if p.status == "failed"]
    claims = [c for p in book.pages for c in p.claims]
    return {
        "pages": len(book.pages),
        "pages_checked": by_status["ok"],
        "pages_empty": by_status["empty"],
        "pages_failed": by_status["failed"],
        "pages_not_checked": by_status["not_checked"],
        "failed_pages": [p.page for p in failed][:LIST_CAP],
        "empty_pages": [p.page for p in book.pages if p.status == "empty"][:LIST_CAP],
        "failure_classes": dict(Counter(p.failure_class for p in failed)),
        "claims": len(claims),
        "claims_major": sum(1 for c in claims if c.severity == "major"),
        "claims_by_kind": dict(Counter(c.kind for c in claims)),
        "claim_pages": [p.page for p in book.pages if p.claims][:LIST_CAP],
        "claims_dropped": sum(sum(p.rejected.values()) for p in book.pages),
        "stopped": book.stopped,
    }


def verdict(summary: dict[str, Any]) -> tuple[int, str | None]:
    if summary["stopped"]:
        return EXIT_COULD_NOT_ASSESS, summary["stopped"]
    if summary["pages_checked"] == 0:
        return EXIT_COULD_NOT_ASSESS, "no_page_answered" if summary["pages_failed"] else "no_text"
    if summary["claims"] or summary["pages_failed"]:
        return EXIT_FOUND, None
    return EXIT_OK, None


# =========================================================================== rendering
def render_page_texts(book: Path, calibre: str) -> list[str]:
    """Each page's text, from Calibre's PDF of the book. The book is copied to a short name first: a very
    long file name can break the render on Windows."""
    import fitz

    with tempfile.TemporaryDirectory(prefix="text_check_") as tmp:
        copy = Path(tmp) / ("book" + book.suffix.lower())
        shutil.copyfile(book, copy)
        pdf = visual_qa.convert_to_pdf(str(copy), calibre, tmp)
        with fitz.open(pdf) as doc:
            return [page.get_text() for page in doc]


# =========================================================================== reports (book text: local only)
def report_dir(cli: str | None) -> Path:
    if cli:
        return Path(cli)
    override = (os.environ.get(ENV_DIR) or "").strip()
    return Path(override) if override else llm_calllog.default_path().parent / "text-check"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50].strip("-") or "book"


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "\\|").replace("`", "'").strip()


def write_reports(out_dir: Path, book: Path, target: dict, result: BookCheck, summary: dict,
                  code: int, reason: str | None, started_at: datetime) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / f"{_slug(book.stem)}-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    json_path, md_path = base.with_suffix(".text-check.json"), base.with_suffix(".text-check.md")
    pages = [{"page": p.page, "status": p.status, "failure_class": p.failure_class, "seconds": p.seconds,
              "claims": [{"quote": c.quote, "kind": c.kind, "severity": c.severity, "why": c.why} for c in p.claims],
              "rejected": p.rejected} for p in result.pages]
    record = {"schema": SCHEMA, "input": str(book), "started": started_at.isoformat(),
              "finished": datetime.now(timezone.utc).isoformat(),
              "target": {k: target[k] for k in ("provider", "base_url", "model")},
              "exit_code": code, "reason": reason, "summary": summary, "pages": pages}
    json_path.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")

    lines = [
        f"# Text check: {book.name}", "",
        f"- Checked {started_at.strftime('%Y-%m-%d %H:%M')} UTC with `{target['model']}` at {target['base_url']}",
        f"- Pages: {summary['pages']}; answered {summary['pages_checked']}; without text {summary['pages_empty']}; "
        f"not answered {summary['pages_failed']}; not checked {summary['pages_not_checked']}",
        f"- Claims: {summary['claims']} ({summary['claims_major']} major); claims dropped for want of a quote on the "
        f"page: {summary['claims_dropped']}",
        f"- Result: exit {code}{f' ({reason})' if reason else ''}", "",
        "Advisory only. Each claim quotes the page it names; look at the book before changing anything. Page "
        "numbers are pages of Calibre's PDF of the converted book, not pages of the source scan.", "",
        "## Claims", "",
    ]
    claimed = [(p.page, c) for p in result.pages for c in p.claims]
    if claimed:
        lines += ["| Page | Kind | Severity | Quote | Why |", "|---|---|---|---|---|"]
        lines += [f"| {page} | {c.kind} | {c.severity} | `{_cell(c.quote)}` | {_cell(c.why)} |" for page, c in claimed]
    else:
        lines.append("None.")
    failed = [p for p in result.pages if p.status == "failed"]
    if failed:
        lines += ["", "## Pages the machine did not answer (look at these)", "",
                  ", ".join(f"{p.page} ({p.failure_class})" for p in failed)]
    if summary["pages_not_checked"]:
        lines += ["", f"## Not checked", "",
                  f"The run stopped after {FAILURES_IN_A_ROW} failed pages in a row; "
                  f"{summary['pages_not_checked']} pages were not checked."]
    empty = [p.page for p in result.pages if p.status == "empty"]
    if empty:
        lines += ["", "## Pages without text", "", ", ".join(str(n) for n in empty)]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


# =========================================================================== the run
def _emit(code: int, reason: str | None, started: float, **extra: Any) -> int:
    line = {"event": "text_check_finished", "exit_code": code, "reason": reason,
            "seconds": round(time.monotonic() - started, 1), **extra}
    sys.stdout.write(json.dumps(line, sort_keys=True) + "\n")
    sys.stdout.flush()
    return code


def run(args: argparse.Namespace, *, render: Callable, check: Callable, resolve: Callable, probe: Callable,
        find_calibre: Callable, started: float) -> int:
    book = Path(args.input)
    if not book.is_file():
        return _emit(EXIT_CONFIG, "input_missing", started)
    try:
        target = resolve()
    except ValueError:
        return _emit(EXIT_CONFIG, "config_error", started)
    if target["provider"] != "local":
        return _emit(EXIT_COULD_NOT_ASSESS, "paid_provider", started)
    shown = {"base_url": target["base_url"], "model": target["model"]}
    if not probe(target["base_url"], target["model"]).get("probe_ok"):
        return _emit(EXIT_COULD_NOT_ASSESS, "unavailable", started, target=shown)
    calibre = find_calibre(args.calibre)
    if not calibre:
        return _emit(EXIT_CONFIG, "calibre_missing", started, target=shown)
    started_at = datetime.now(timezone.utc)
    try:
        texts = render(book, calibre)
    except subprocess.TimeoutExpired:
        return _emit(EXIT_CONFIG, "render_timeout", started, target=shown)
    except (RuntimeError, OSError):
        return _emit(EXIT_CONFIG, "render_failed", started, target=shown)
    logger.info("checking %d pages with %s", len(texts), target["model"])
    result = check_pages(texts, check=check, prompt=text_qa.load_prompt(),
                         progress=lambda n, total: n % 25 == 0 and logger.info("page %d of %d", n, total))
    summary = summarize(result)
    code, reason = verdict(summary)
    json_path, md_path = write_reports(report_dir(args.out_dir), book, target, result, summary, code, reason,
                                       started_at)
    return _emit(code, reason, started, target=shown, report=str(md_path), report_json=str(json_path), **summary)


class _UsageError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # exit 3, not argparse's 2: 2 means "could not assess" here
        raise _UsageError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(description="EB-411: check the text of every page of a converted book on the local text "
                                 "machine. Advisory; reports stay on this machine.")
    parser.add_argument("--input", required=True, help="the converted book (KFX, AZW3 or EPUB)")
    parser.add_argument("--calibre", help="ebook-convert to render it with (default: found on this machine)")
    parser.add_argument("--out-dir", help=f"report folder (default: {ENV_DIR}, else "
                                          "%%LOCALAPPDATA%%\\EbookAutomation\\text-check)")
    return parser


def main(argv: list[str] | None = None, *, render: Callable | None = None, check: Callable | None = None,
         resolve: Callable | None = None, probe: Callable | None = None,
         find_calibre: Callable | None = None) -> int:
    started = time.monotonic()
    try:
        args = build_parser().parse_args(argv)
    except _UsageError:
        return _emit(EXIT_CONFIG, "usage", started)
    try:
        return run(args, render=render or render_page_texts, check=check or text_qa.check_page,
                   resolve=resolve or resolve_text_target, probe=probe or probe_text_endpoint,
                   find_calibre=find_calibre or visual_qa.find_calibre, started=started)
    except Exception as exc:  # noqa: BLE001 - an unexpected error is exit 3, never a verdict
        logger.error("text check stopped: %s", type(exc).__name__)
        return _emit(EXIT_CONFIG, "unexpected", started)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
