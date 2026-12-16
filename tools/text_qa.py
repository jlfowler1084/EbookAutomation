"""EB-411: check the text of a converted page for conversion damage, with a local text model.

The text half of the two-machine quality check (the page-image half is ``visual_qa.py``). One page per
request, through ``llm_providers.text_provider.request_text``, so the configured local text target answers
(``sb-chat`` on the Blackwell by default) and every call reaches the call log.

Two rules make the answer usable:

* **Every claim must quote the page.** ``verify_claims`` drops any claim whose quote is not on the page, so
  an invented defect cannot reach a report. Dropped claims are counted by reason, not hidden.
* **A failed check is not a clean page.** A truncated, empty, malformed or failed answer gives
  ``status="failed"`` with a class. It never becomes "no issues" (EB-410).

The module writes nothing. A claim holds a short quote from the book, so callers decide where it may go.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

PROMPT_PATH = Path(__file__).resolve().parent.parent / "agents" / "text-qa" / "system-prompt.md"
KINDS = ("garbled", "missing_glyph", "stray_code", "split", "merged", "running_header", "duplicate",
         "missing_text")
SEVERITIES = ("major", "minor")
# A longer quote covers so much text that "verified" would mean little. A duplicate is the exception: the longer
# the passage that really stands on the page twice, the better the evidence.
MIN_QUOTE, MAX_QUOTE = 2, 160
REPEAT_CHARS = 40
MAX_ISSUES = 12
MAX_TOKENS = 3000

_WS_RE = re.compile(r"\s+")
# A model often copies a curly quotation mark as a straight one. One character for one, so places stay true.
_STRAIGHT = str.maketrans("\u2018\u2019\u201c\u201d", "''\"\"")

RequestFn = Callable[..., str]


@dataclass(frozen=True)
class Claim:
    """One verified claim. ``start``/``end`` locate the quote in ``collapse(page_text)``."""

    quote: str
    kind: str
    severity: str
    why: str
    start: int
    end: int


@dataclass
class PageCheck:
    status: str  # "ok" or "failed"
    failure_class: str | None = None
    claims: list[Claim] = field(default_factory=list)
    rejected: dict[str, int] = field(default_factory=dict)


class InvalidAnswer(ValueError):
    """The model answered, but not with the agreed JSON shape."""


def collapse(text: str) -> str:
    """Whitespace runs become one space (line breaks in a page's text layer are only layout), and quotation marks
    become straight."""
    return _WS_RE.sub(" ", text).strip().translate(_STRAIGHT)


def occurrences(page: str, quote: str) -> list[tuple[int, int]]:
    """Every place ``quote`` stands in the collapsed page.

    A renderer may break a line after a hyphen, bracket or symbol, which leaves a space the quote does not have
    ("non- linear", "(cid:5) (cid:9)"). That space is allowed. One between two letters is not: it is damage."""
    pattern = "".join(r"\s+" if c == " " else re.escape(c) + ("" if c.isalnum() else r"\s*") for c in quote)
    return [(m.start(), m.start() + len(m.group().rstrip())) for m in re.finditer(pattern, page)]


def repeated(page: str, quote: str) -> tuple[int, int] | None:
    """Where the second copy stands, if ``quote`` is evidence of a repeat.

    Either the whole quote is on the page twice, or the quote runs over both copies, so that its first or last
    ``REPEAT_CHARS`` characters are."""
    tries = [quote] + ([quote[:REPEAT_CHARS].strip(), quote[-REPEAT_CHARS:].strip()]
                       if len(quote) > REPEAT_CHARS else [])
    for piece in tries:
        places = occurrences(page, piece)
        if len(places) >= 2:
            return places[-1]
    return None


def load_prompt(path: Path = PROMPT_PATH) -> str:
    return path.read_text(encoding="utf-8")


def parse_answer(raw: str) -> list[dict]:
    """The issue list, or ``InvalidAnswer``. Malformed output is never read as an empty list, and neither is an
    issue in the wrong shape: the model was reporting something, so dropping it would make the page look clean."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise InvalidAnswer("not_json") from None
    issues = data.get("issues") if isinstance(data, dict) else None
    if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
        raise InvalidAnswer("no_issue_list")
    if not all(isinstance(i.get("quote"), str) and i.get("kind") in KINDS for i in issues):
        raise InvalidAnswer("bad_issue")
    return issues


def verify_claims(page_text: str, issues: list[dict]) -> tuple[list[Claim], dict[str, int]]:
    """Keep the claims that quote the page; count the rest by reason."""
    page = collapse(page_text)
    kept: list[Claim] = []
    rejected: Counter = Counter()
    seen: set[tuple[int, int]] = set()
    for issue in issues:
        quote = collapse(issue["quote"])
        if len(quote) < MIN_QUOTE:
            rejected["no_quote"] += 1
            continue
        if len(quote) > MAX_QUOTE and issue["kind"] != "duplicate":
            rejected["quote_too_long"] += 1
            continue
        places = occurrences(page, quote)
        if not places:
            rejected["quote_not_on_page"] += 1
            continue
        span = places[0]
        if issue["kind"] == "duplicate":  # placed at its second copy
            second = repeated(page, quote)
            if second is None:
                rejected["not_repeated"] += 1
                continue
            span = second
        if span in seen:
            rejected["repeated_claim"] += 1
            continue
        seen.add(span)
        severity = issue.get("severity")
        kept.append(Claim(quote, issue["kind"], severity if severity in SEVERITIES else "major",
                          str(issue.get("why") or "")[:200], *span))
    return kept, dict(rejected)


def classify_failure(exc: BaseException) -> str:
    """A short fixed token; never server text."""
    if isinstance(exc, InvalidAnswer):
        return "invalid_answer"
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(code, int) and 100 <= code <= 599:
        return f"http_{code}"
    name = type(exc).__name__
    if "Timeout" in name:
        return "timeout"
    if isinstance(exc, ValueError) and "truncated" in str(exc):
        return "truncated"
    if isinstance(exc, ValueError) and "no content" in str(exc):
        return "empty"
    return name


def check_page(page_text: str, *, request: RequestFn | None = None, prompt: str | None = None) -> PageCheck:
    """Check one page's text. A page with no text is ``skipped_empty``, which is not a clean result."""
    if not collapse(page_text):
        return PageCheck("failed", "skipped_empty")
    if request is None:
        from llm_providers.text_provider import request_text as request
    try:
        raw: Any = request(system_prompt=prompt or load_prompt(), user_message=page_text, max_tokens=MAX_TOKENS)
        issues = parse_answer(raw)
        claims, rejected = verify_claims(page_text, issues[:MAX_ISSUES])
        if len(issues) > MAX_ISSUES:
            rejected["over_limit"] = len(issues) - MAX_ISSUES
    except Exception as exc:  # noqa: BLE001 - one page's failure is recorded, by class, and the run goes on
        return PageCheck("failed", classify_failure(exc))
    return PageCheck("ok", None, claims, rejected)
