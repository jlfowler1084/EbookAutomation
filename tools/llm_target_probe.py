"""EB-403 Unit 2: the request-shape probe (R1).

Learns, before any real content is sent, whether each EbookAutomation request shape works on a named
local model server, and times prefill and decode. Synthetic content only: every request body is built
in code from fixed strings, so a run is repeatable and no book text, file path or file name is sent.

Shapes (VQA is not one of them; VQA stays closed):

* ``intake_json_schema``  the EB-366 ``LocalModelClient`` body, byte for byte (strict json_schema,
  seed 366, temperature 0, thinking off). Judged by ``card.make_card``.
* ``text_json_object``    ``text_provider.request_text``'s local payload (json_object, no seed).
* ``ocr_page``            ``local_vlm_ocr``'s page payload at the production output budget, with
  ``extra_body`` flattened to the top level (that is where the OpenAI SDK puts it on the wire).
* ``ocr_page_budget_8192`` the same payload with an 8,192-token budget.
* ``intake_json_schema_large`` / ``text_json_object_large``: one realistic-size prompt each, to time
  prefill (about 24,000 characters, about 9,000 words).

Before the run the target's identity is read; if it is not available the probe refuses (nothing is
written). After EVERY request the identity is read again; if it is not the same serving build the probe
stops and marks the record ``could_not_assess`` (still written, with what ran).

The tracked record never holds the model's answer: only its sha256 and length. Errors are an HTTP code
or an exception class name, never server text.

Exit codes: 0 every shape passed; 1 at least one shape failed; 2 could not assess (unavailable before,
or the identity changed); 3 configuration or argument error.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import math
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from book_filer import card as _card  # noqa: E402
from book_filer import local_model as _local_model  # noqa: E402
from book_filer.config import IntakeConfig  # noqa: E402
from book_filer.taxonomy import Taxonomy, load_taxonomy  # noqa: E402
from gemini_ocr import _GEMINI_TRANSCRIPTION_PROMPT  # noqa: E402
from llm_targets.identity import (  # noqa: E402
    TARGET_NAMES,
    TargetConfig,
    TargetConfigError,
    TargetIdentity,
    _connect_url,
    load_targets_from_file,
    make_session,
    read_identity,
    same_build,
)

logger = logging.getLogger("llm_target_probe")

SCHEMA_VERSION = "eb403-probe-v1"
JOB_KIND = "measurement"
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb403-spark"
DEFAULT_SETTINGS = Path("config") / "settings.json"
DEFAULT_REPEATS = 2

MARGIN_TEXT = (
    "R1 margin: for each shape, both repeats must return HTTP 200, a parseable and valid answer, "
    "finish_reason stop, and no thinking output. Whether the two repeats are identical is recorded, "
    "not gated."
)

EXIT_PASS, EXIT_FAIL, EXIT_COULD_NOT_ASSESS, EXIT_CONFIG = 0, 1, 2, 3

CONNECT_TIMEOUT_S = 5
TEXT_MAX_TOKENS = 4096  # Send-ToTextLLM's answer budget (plan: "Send-ToTextLLM's 4,096-token answer")
OCR_FALLBACK_BUDGET = 4096
OCR_BIG_BUDGET = 8192
OCR_RECALL_MIN = 0.8
LARGE_INTAKE_CHARS = 24_000
LARGE_TEXT_WORDS = 9_000

SHAPE_INTAKE = "intake_json_schema"
SHAPE_INTAKE_LARGE = "intake_json_schema_large"
SHAPE_TEXT = "text_json_object"
SHAPE_TEXT_LARGE = "text_json_object_large"
SHAPE_OCR = "ocr_page"
SHAPE_OCR_8192 = "ocr_page_budget_8192"

_TEXT_SHAPES = (SHAPE_INTAKE, SHAPE_TEXT, SHAPE_INTAKE_LARGE, SHAPE_TEXT_LARGE)
_OCR_SHAPES = (SHAPE_OCR, SHAPE_OCR_8192)
TARGET_SHAPES: dict[str, tuple[str, ...]] = {
    "blackwell": _TEXT_SHAPES,
    "r9700": _OCR_SHAPES,
    "spark": _TEXT_SHAPES + _OCR_SHAPES,
}
_TOKEN_RE = re.compile(r"[a-z_]{1,30}")
_HEADER_RE = re.compile(r"[A-Za-z0-9._:/@+-]{1,200}")
_HEADER_FIELDS = (("tier", "X-SB-Tier", True), ("selection_id", "X-SB-Selection-Id", False),
                  ("backend_model", "X-SB-Backend-Model", False))


# =========================================================================== synthetic content
_FRONT_MATTER = (
    "THE LANTERN OF HARROW MERE\n"
    "A Novel of the Salt Marshes\n"
    "\n"
    "by Ottoline Prewitt\n"
    "\n"
    "Published by Harrow and Vale Press, Fenwick\n"
    "\n"
    "First edition 1987\n"
    "Copyright 1987 Ottoline Prewitt. All rights reserved.\n"
    "Printed in Fenwick on acid-free paper.\n"
    "\n"
    "Contents\n"
    "Chapter One: The Causeway\n"
    "Chapter Two: A Light at Low Tide\n"
    "Chapter Three: The Keeper's Ledger\n"
    "Chapter Four: Returning Water\n"
)

_FILLER_LINES = (
    "Acknowledgements are due to the Fenwick Reading Circle for patient early readings.",
    "Dedicated to the lamplighters of every small harbour town.",
    "Reviewers of the first edition praised the quiet pacing and the weather.",
    "Series note: this volume stands alone and needs no earlier reading.",
    "Preface to the second printing: the marsh maps have been redrawn.",
    "Epigraph: the tide keeps its own counsel and its own calendar.",
    "Editorial remark: spelling follows the first edition throughout.",
    "A note on the text: every place name in this book is invented.",
)

_PROSE_WORDS = (
    "river", "lantern", "harbour", "morning", "carried", "slowly", "across", "the", "salt", "marsh",
    "while", "gulls", "turned", "above", "a", "quiet", "village", "where", "nets", "dried",
    "beside", "painted", "doors", "and", "children", "counted", "boats", "as", "they", "returned",
    "with", "silver", "catches", "of", "herring", "under", "pale", "winter", "light", "weather",
    "kept", "its", "promises", "to", "no", "one", "yet", "everyone", "trusted", "tide",
)

_PARAGRAPH_WORDS = 90

# Forty distinct, common words for the OCR page. Recall is judged against this set.
OCR_WORDS = (
    "harbour", "lantern", "meadow", "copper", "window", "orchard", "bridge", "candle", "forest", "silver",
    "garden", "pillow", "market", "thunder", "ribbon", "island", "anchor", "basket", "valley", "feather",
    "marble", "saddle", "kitchen", "puzzle", "violin", "wagon", "blanket", "castle", "dragon", "engine",
    "fabric", "glacier", "hammer", "ivory", "jungle", "kettle", "ladder", "mirror", "needle", "oyster",
)

OCR_PAGE_PX = (1275, 1650)  # letter paper at 150 DPI, as the production renderer produces
OCR_FONT_PX = 44


def synthetic_front_matter(target_chars: int = 0) -> str:
    """A made-up title page and contents. With ``target_chars`` the text is padded to about that length
    with fixed front-matter filler lines, cycled in a fixed order (so the result is deterministic)."""
    if target_chars <= len(_FRONT_MATTER):
        return _FRONT_MATTER
    lines = [_FRONT_MATTER]
    total = len(_FRONT_MATTER)
    i = 0
    while total < target_chars:
        line = f"{_FILLER_LINES[i % len(_FILLER_LINES)]} (note {i + 1})\n"
        lines.append(line)
        total += len(line)
        i += 1
    return "".join(lines)[:target_chars].rstrip("\n") + "\n"


def synthetic_paragraphs(words: int = 0) -> str:
    """A short numbered paragraph list, or about ``words`` words of cycled prose in paragraphs."""
    count = words or 4 * _PARAGRAPH_WORDS // 3
    out: list[str] = []
    i = 0
    n = 1
    while i < count:
        chunk = [_PROSE_WORDS[(i + k) % len(_PROSE_WORDS)] for k in range(min(_PARAGRAPH_WORDS, count - i))]
        out.append(f"Paragraph {n}: " + " ".join(chunk))
        i += len(chunk)
        n += 1
    return "\n\n".join(out) + "\n"


def synthetic_ocr_png() -> bytes:
    """A white page with the forty known words in black, eight lines of five. Pillow only; the font is
    Pillow's built-in one, so no system font path is involved."""
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.load_default(size=OCR_FONT_PX)
    except TypeError:  # Pillow before 10.1: fixed-size bitmap font
        font = ImageFont.load_default()
    img = Image.new("RGB", OCR_PAGE_PX, "white")
    draw = ImageDraw.Draw(img)
    y = 140
    for row in range(0, len(OCR_WORDS), 5):
        draw.text((120, y), "  ".join(OCR_WORDS[row:row + 5]), fill="black", font=font)
        y += 120
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# =========================================================================== request bodies
INTAKE_MODE = "text_only"  # the intake prompt mode with no file facts, so no file name is sent


def build_intake_body(alias: str, text: str, taxonomy: Taxonomy) -> dict:
    """The production intake body, produced by ``LocalModelClient._body`` itself."""
    config = IntakeConfig(
        model_base_url="http://127.0.0.1:1/v1",  # never used: the client is built only to make the body
        model_alias=alias,
        props_url="http://127.0.0.1:1/props",
        download_source=None,
        working_root=Path("."),
    )
    client = _local_model.LocalModelClient(config)
    pair = _card.prompt_for_row(INTAKE_MODE, text, taxonomy)
    return client._body(pair.system, pair.user, _card.build_schema(taxonomy), _local_model.MAX_TOKENS)


TEXT_SYSTEM = (
    "You are a careful reading assistant. Reply with one small JSON object and nothing else."
)


def text_user_message(paragraphs: str) -> str:
    return (
        "Below is a list of paragraphs from a made-up novel.\n\n"
        f"{paragraphs}\n"
        'Return a JSON object with exactly two keys: "title_guess" (a short string) and '
        '"paragraph_count" (an integer, the number of paragraphs above).'
    )


TEXT_EXPECTED_KEYS = ("title_guess", "paragraph_count")


def build_text_body(model: str, system: str, user: str, max_tokens: int = TEXT_MAX_TOKENS) -> dict:
    """``text_provider.request_text``'s local payload (no seed)."""
    return {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object"},
    }


def build_ocr_body(model: str, max_tokens: int, png: bytes, page_number: int = 1) -> dict:
    """``local_vlm_ocr._local_pages``'s payload with ``extra_body`` flattened to the top level."""
    import base64

    image_data = base64.b64encode(png).decode("ascii")
    return {
        "model": model,
        "temperature": 0,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": _GEMINI_TRANSCRIPTION_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": f"--- Page {page_number} ---"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_data}"}},
                {"type": "text", "text": (
                    f"Transcribe only this page. Begin with <<PAGE:{page_number}>>. "
                    "Return that marker alone if the page has no text."
                )},
            ]},
        ],
    }


def ocr_production_budget(n_ctx: int | None) -> tuple[int, str]:
    """The output budget ``local_vlm_ocr`` would use for one page, computed offline from ``n_ctx``.

    Returns ``(max_tokens, budget_source)``. Falls back to 4,096 when the window is unknown or the
    provider's budget math cannot be loaded.
    """
    if not isinstance(n_ctx, int) or isinstance(n_ctx, bool) or n_ctx <= 0:
        return OCR_FALLBACK_BUDGET, "default_4096_n_ctx_unknown"
    try:
        from llm_providers.local_provider import LocalVisionProvider

        provider = LocalVisionProvider.__new__(LocalVisionProvider)  # budget math only: no probe, no network
        budget = min(OCR_BIG_BUDGET, provider.output_budget_for(1, n_ctx=n_ctx))
    except Exception as exc:  # noqa: BLE001 - the budget is advisory; fall back and say so
        logger.warning("ocr budget math unavailable (%s); using %d", type(exc).__name__, OCR_FALLBACK_BUDGET)
        return OCR_FALLBACK_BUDGET, "default_4096_budget_math_unavailable"
    return int(budget), "output_budget_for_n_ctx_from_identity"


# =========================================================================== validity
Check = Callable[[Any], "tuple[bool, bool]"]  # content -> (parsed, valid)


def _json_object(content: Any) -> dict | None:
    if not isinstance(content, str):
        return None
    try:
        data = json.loads(content)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def make_intake_check(source_text: str, taxonomy: Taxonomy) -> Check:
    def check(content: Any) -> tuple[bool, bool]:
        if _json_object(content) is None:
            return False, False
        try:
            return True, bool(_card.make_card(content, source_text, taxonomy, original_name="synthetic").valid)
        except Exception:  # noqa: BLE001 - a validator fault is an invalid answer
            return True, False
    return check


def text_check(content: Any) -> tuple[bool, bool]:
    data = _json_object(content)
    if data is None:
        return False, False
    return True, all(k in data for k in TEXT_EXPECTED_KEYS)


def ocr_recall(content: str) -> float:
    tokens = set(re.findall(r"[a-z]+", content.casefold()))
    return sum(1 for w in OCR_WORDS if w in tokens) / len(OCR_WORDS)


def ocr_check(content: Any) -> tuple[bool, bool]:
    if not isinstance(content, str) or not content.strip():
        return False, False
    text = content.strip()
    return True, text.startswith("<<PAGE:1>>") and ocr_recall(text) >= OCR_RECALL_MIN


# =========================================================================== shapes
@dataclass
class Prepared:
    shape: str
    body: dict
    timeout_s: float
    check: Check
    repeats: int
    max_tokens: int
    extra: dict = field(default_factory=dict)


def _timeout_for(cfg: TargetConfig, kind: str) -> float:
    value = cfg.timeouts.get(kind)
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    present = [v for v in cfg.timeouts.values() if isinstance(v, (int, float)) and v > 0]
    return float(max(present)) if present else 120.0


def prepare_shape(
    shape: str, cfg: TargetConfig, taxonomy: Taxonomy, repeats: int, n_ctx: int | None
) -> Prepared:
    if shape in (SHAPE_INTAKE, SHAPE_INTAKE_LARGE):
        text = synthetic_front_matter(LARGE_INTAKE_CHARS if shape == SHAPE_INTAKE_LARGE else 0)
        body = build_intake_body(cfg.model, text, taxonomy)
        return Prepared(shape, body, _timeout_for(cfg, "intake"), make_intake_check(text, taxonomy),
                        1 if shape == SHAPE_INTAKE_LARGE else repeats, body["max_tokens"],
                        {"prompt_chars": len(text)})
    if shape in (SHAPE_TEXT, SHAPE_TEXT_LARGE):
        large = shape == SHAPE_TEXT_LARGE
        user = text_user_message(synthetic_paragraphs(LARGE_TEXT_WORDS if large else 0))
        body = build_text_body(cfg.model, TEXT_SYSTEM, user)
        return Prepared(shape, body, _timeout_for(cfg, "text"), text_check, 1 if large else repeats,
                        body["max_tokens"], {"prompt_chars": len(user)})
    if shape in _OCR_SHAPES:
        png = synthetic_ocr_png()
        if shape == SHAPE_OCR:
            budget, source = ocr_production_budget(n_ctx)
        else:
            budget, source = OCR_BIG_BUDGET, "fixed_8192"
        body = build_ocr_body(cfg.model, budget, png)
        return Prepared(shape, body, _timeout_for(cfg, "vision"), ocr_check, repeats, budget,
                        {"budget_source": source, "image_bytes": len(png)})
    raise ValueError(f"unknown shape: {shape}")


# =========================================================================== wire
def _num(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):  # NaN / Infinity are not valid JSON
        return None
    return value


def _header_value(resp: requests.Response, name: str, lower: bool = False) -> str:
    """A response header kept only if it is a plain identifier: "" when absent or empty, else the value
    or the literal "unrecognized". Nothing else is ever copied from the server."""
    raw = resp.headers.get(name)
    if raw is None:
        return ""
    text = str(raw).strip()
    if lower:
        text = text.lower()
    if not text:
        return ""
    return text if _HEADER_RE.fullmatch(text) else "unrecognized"


def _token(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) and _TOKEN_RE.fullmatch(value) else "other"


def _timings(data: dict) -> dict | None:
    t = data.get("timings")
    if not isinstance(t, dict):
        return None
    out = {k: _num(t.get(k)) for k in ("prompt_n", "prompt_ms", "predicted_n", "predicted_ms")}
    return out if any(v is not None for v in out.values()) else None


def send_request(session: requests.Session, url: str, prep: Prepared, repeat: int) -> dict:
    """One POST. Returns a record row holding counts, flags and digests, never answer or server text."""
    row: dict = {
        "shape": prep.shape, "repeat": repeat, "max_tokens": prep.max_tokens,
        "http_status": None, "error": None, "parsed": False, "valid": False, "finish_reason": "",
        "thinking_leak": False, "latency_s": None, "prompt_tokens": None, "completion_tokens": None,
        "timings": None, "answer_sha256": None, "answer_chars": None,
        "sb_tier": "", "sb_selection_id": "", "sb_backend_model": "",
    }
    started = time.monotonic()
    try:
        resp = session.post(url, json=prep.body, timeout=(CONNECT_TIMEOUT_S, prep.timeout_s),
                            allow_redirects=False)
    except requests.exceptions.Timeout as exc:
        row["latency_s"] = round(time.monotonic() - started, 3)
        row["error"] = type(exc).__name__
        row["timed_out"] = True
        return row
    except requests.exceptions.RequestException as exc:  # record the class name only
        row["latency_s"] = round(time.monotonic() - started, 3)
        row["error"] = type(exc).__name__
        return row
    row["latency_s"] = round(time.monotonic() - started, 3)
    row["http_status"] = resp.status_code
    row["sb_tier"] = _header_value(resp, "X-SB-Tier", lower=True)
    row["sb_selection_id"] = _header_value(resp, "X-SB-Selection-Id")
    row["sb_backend_model"] = _header_value(resp, "X-SB-Backend-Model")
    # The raw values, compared in memory by run_probe exactly as LocalModelClient._headers_match does, then
    # dropped before the row is stored: only the sanitised copies above ever reach the record.
    raw: dict[str, str] = {}
    for name, header, lower in _HEADER_FIELDS:
        text = str(resp.headers.get(header) or "").strip()
        raw[name] = text.lower() if lower else text
    row["_raw_headers"] = raw
    if resp.status_code != 200:
        return row
    try:
        data = resp.json()
        choice = data["choices"][0]
        message = choice["message"]
        content = message.get("content")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return row
    if not isinstance(data, dict):
        return row
    row["finish_reason"] = _token(choice.get("finish_reason"))
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    row["thinking_leak"] = bool(
        (isinstance(content, str) and "<think>" in content)
        or (isinstance(reasoning, str) and reasoning.strip())
        or (reasoning and not isinstance(reasoning, str))
    )
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    row["prompt_tokens"] = _num(usage.get("prompt_tokens"))
    row["completion_tokens"] = _num(usage.get("completion_tokens"))
    row["timings"] = _timings(data)
    if isinstance(content, str):
        row["answer_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
        row["answer_chars"] = len(content)
    row["parsed"], row["valid"] = prep.check(content)
    return row


def fail_reason(row: dict) -> str:
    """"" when the request met the R1 margin, else the first failure, in a fixed order."""
    if row.get("error"):
        return "timeout" if row.get("timed_out") else str(row["error"])
    status = row.get("http_status")
    if status != 200:
        return f"http_{status}"
    if row.get("finish_reason") == "length":
        return "truncated"
    if row.get("thinking_leak"):
        return "thinking_leak"
    if not row.get("parsed"):
        return "not_parsed"
    if not row.get("valid"):
        return "invalid"
    if row.get("finish_reason") != "stop":
        return "bad_finish"
    return ""


# =========================================================================== identity helpers
def _safe_fields(fields: dict) -> dict:
    """The identity fields for a tracked record. ``model_path`` is reduced to its last component."""
    out = dict(fields)
    path = out.get("model_path")
    if isinstance(path, str):
        out["model_path"] = re.split(r"[\\/]", path)[-1]
    return out


def identity_view(ident: TargetIdentity) -> dict:
    return {
        "machine": ident.machine, "available": ident.available, "reason": ident.reason,
        "identity_sha": ident.identity_sha or None, "run_id": ident.run_id, "age_s": ident.age_s,
        "fields": _safe_fields(ident.fields),
    }


def header_mismatches(expected: TargetIdentity, row: dict) -> list[str]:
    """Names of the identity fields whose response header differs from the identity read just before the
    request (the same rule as ``LocalModelClient._headers_match``). Only for an HTTP 200 answer, as there:
    a gateway error page may carry no routing headers, and that must stay a shape failure, not a mismatch."""
    if row.get("http_status") != 200:
        return []
    raw = row.get("_raw_headers") or {}
    out = []
    for name, _header, _lower in _HEADER_FIELDS:
        want = expected.fields.get(name)
        got = raw.get(name, row.get(f"sb_{name}", ""))
        if isinstance(want, str) and want and got != want:
            out.append(name)
    return out


def changed_field(before: TargetIdentity, after: TargetIdentity) -> tuple[str, list[str]]:
    """Which part of the identity moved. Returns ``(field, differing_field_names)``; names only."""
    if not after.available:
        return f"unavailable:{after.reason}", []
    if before.identity_sha != after.identity_sha:
        names = sorted(k for k in set(before.fields) | set(after.fields) if before.fields.get(k) != after.fields.get(k))
        return "identity_sha", names
    if before.machine == "spark" and before.run_id != after.run_id:
        return "run_id", []
    if before.machine == "blackwell":
        for key in ("tier", "backend_model"):
            if before.fields.get(key) != after.fields.get(key):
                return key, [key]
    return "identity", []


# =========================================================================== summaries
def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def shape_verdict(shape: str, rows: list[dict]) -> dict:
    reasons: list[str] = []
    for row in rows:
        reason = fail_reason(row)
        if reason and reason not in reasons:
            reasons.append(reason)
    shas = [r["answer_sha256"] for r in rows if r.get("answer_sha256")]
    identical = (len(set(shas)) == 1) if len(shas) >= 2 else None
    return {
        "shape": shape, "verdict": "fail" if reasons else "pass", "reasons": reasons,
        "requests": len(rows), "repeat_identical": identical,
    }


def timing_summary(rows: list[dict]) -> dict:
    ok = [r for r in rows if r.get("http_status") == 200 and r.get("latency_s") is not None]
    if not ok:
        return {"requests_timed": 0}
    lat = [r["latency_s"] for r in ok]
    timings = [r["timings"] for r in ok if r.get("timings")]

    def rate(count_key: str, ms_key: str) -> list[float]:
        out = []
        for t in timings:
            n, ms = t.get(count_key), t.get(ms_key)
            if n and ms:
                out.append(n / (ms / 1000.0))
        return out

    prefill, decode = rate("prompt_n", "prompt_ms"), rate("predicted_n", "predicted_ms")
    pms = [t["prompt_ms"] for t in timings if t.get("prompt_ms") is not None]
    dms = [t["predicted_ms"] for t in timings if t.get("predicted_ms") is not None]
    prompts = [r["prompt_tokens"] for r in ok if r.get("prompt_tokens") is not None]
    comps = [r["completion_tokens"] for r in ok if r.get("completion_tokens") is not None]
    return {
        "requests_timed": len(ok),
        "latency_s_min": _round(min(lat), 3), "latency_s_mean": _round(sum(lat) / len(lat), 3),
        "latency_s_max": _round(max(lat), 3),
        "prompt_tokens_max": max(prompts) if prompts else None,
        "completion_tokens_max": max(comps) if comps else None,
        "server_timings": bool(timings),
        "prefill_ms_max": _round(max(pms), 1) if pms else None,
        "decode_ms_max": _round(max(dms), 1) if dms else None,
        "prefill_tokens_per_s_mean": _round(sum(prefill) / len(prefill), 1) if prefill else None,
        "decode_tokens_per_s_mean": _round(sum(decode) / len(decode), 1) if decode else None,
    }


# =========================================================================== the run
@dataclass
class ProbeResult:
    exit_code: int
    record: dict | None = None
    json_path: Path | None = None
    md_path: Path | None = None
    reason: str = ""


def _stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def run_probe(
    target: str,
    targets: dict[str, TargetConfig],
    *,
    shapes: list[str] | None = None,
    repeats: int = DEFAULT_REPEATS,
    out_dir: Path,
    session: requests.Session | None = None,
    identity_reader: Callable[[], TargetIdentity] | None = None,
    taxonomy: Taxonomy | None = None,
    now: Callable[[], datetime] | None = None,
) -> ProbeResult:
    cfg = targets[target]
    session = session or make_session()
    read = identity_reader or (lambda: read_identity(target, targets, session=session))
    clock = now or (lambda: datetime.now(timezone.utc))
    chosen = list(shapes) if shapes else list(TARGET_SHAPES[target])
    started_at = clock()

    before = read()
    if not before.available:
        logger.error("target %s is unavailable (%s); nothing was sent and nothing was written",
                     target, before.reason)
        return ProbeResult(EXIT_COULD_NOT_ASSESS, reason=before.reason)

    try:
        taxonomy = taxonomy or load_taxonomy()
    except Exception as exc:  # noqa: BLE001 - the class name only
        logger.error("taxonomy could not be loaded (%s); nothing was sent", type(exc).__name__)
        return ProbeResult(EXIT_CONFIG, reason=f"taxonomy_error:{type(exc).__name__}")
    n_ctx = before.fields.get("n_ctx") or before.fields.get("context")
    url = _connect_url(cfg.base_url.rstrip("/")) + "/chat/completions"
    stamp = _stamp(started_at)
    probe_id = f"probe-{target}-{stamp}"

    rows: list[dict] = []
    verdicts: list[dict] = []
    prepared_meta: dict[str, dict] = {}
    ages: list[float] = [before.age_s] if before.age_s is not None else []
    last = before
    could_not_assess: dict | None = None
    prep_errors = 0

    for position, shape in enumerate(chosen):
        try:
            prep = prepare_shape(shape, cfg, taxonomy, repeats, n_ctx)
        except Exception as exc:  # noqa: BLE001 - the class name only
            logger.error("shape %s could not be prepared (%s); skipping it", shape, type(exc).__name__)
            verdicts.append({"shape": shape, "verdict": "not_run", "reasons": [f"prep_error:{type(exc).__name__}"],
                             "requests": 0, "repeat_identical": None})
            prep_errors += 1
            continue
        prepared_meta[shape] = {"max_tokens": prep.max_tokens, "timeout_s": prep.timeout_s,
                                "repeats": prep.repeats, **prep.extra}
        shape_rows: list[dict] = []
        for repeat in range(1, prep.repeats + 1):
            row = send_request(session, url, prep, repeat)
            after = read()
            row.update({
                "identity_sha_before": last.identity_sha or None, "identity_sha_after": after.identity_sha or None,
                "run_id_before": last.run_id, "run_id_after": after.run_id,
                "age_s_before": last.age_s, "age_s_after": after.age_s,
                "probe_id": probe_id,
            })
            rows.append(row)
            shape_rows.append(row)
            if after.age_s is not None:
                ages.append(after.age_s)
            mismatched = header_mismatches(last, row)
            row.pop("_raw_headers", None)  # raw server text never reaches the record
            if not same_build(last, after) or mismatched:
                if not same_build(last, after):
                    field_name, names = changed_field(last, after)
                else:
                    field_name, names = f"response_header:{mismatched[0]}", mismatched
                could_not_assess = {"field": field_name, "fields_changed": names,
                                    "after_shape": shape, "after_repeat": repeat}
                logger.error("identity changed during the probe (%s); stopping", field_name)
                break
            last = after
        if could_not_assess:
            verdicts.append({"shape": shape, "verdict": "could_not_assess", "reasons": [],
                             "requests": len(shape_rows), "repeat_identical": None})
            verdicts.extend({"shape": s, "verdict": "not_run", "reasons": [], "requests": 0,
                             "repeat_identical": None} for s in chosen[position + 1:])
            break
        verdict = shape_verdict(shape, shape_rows)
        verdicts.append(verdict)
        logger.info("shape=%s verdict=%s reasons=%s repeat_identical=%s", shape, verdict["verdict"],
                    ",".join(verdict["reasons"]) or "-", verdict["repeat_identical"])

    if could_not_assess:
        overall, code = "could_not_assess", EXIT_COULD_NOT_ASSESS
    elif prep_errors:
        overall, code = "error", EXIT_CONFIG
    elif any(v["verdict"] == "fail" for v in verdicts):
        overall, code = "fail", EXIT_FAIL
    else:
        overall, code = "pass", EXIT_PASS

    finished_at = clock()
    record = {
        "schema": SCHEMA_VERSION,
        "probe_id": probe_id,
        "target": target,
        "job_kind": JOB_KIND,
        "started_utc": started_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finished_utc": finished_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "margin": MARGIN_TEXT,
        "repeats": repeats,
        "shapes_requested": chosen,
        "shape_settings": prepared_meta,
        "identity_before": identity_view(before),
        "identity_last": identity_view(last),
        "observed_max_age_s": max(ages) if ages else None,
        "requests": rows,
        "verdicts": verdicts,
        "timing_summary": {s: timing_summary([r for r in rows if r["shape"] == s]) for s in chosen
                           if any(r["shape"] == s for r in rows)},
        "overall": overall,
        "could_not_assess": could_not_assess,
        "exit_code": code,
    }
    out_dir = Path(out_dir)
    json_path = out_dir / f"{probe_id}.json"
    md_path = out_dir / f"{probe_id}.md"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        md_path.write_text(render_markdown(record), encoding="utf-8")
    except OSError as exc:
        logger.error("the record could not be written (%s)", type(exc).__name__)
        return ProbeResult(EXIT_CONFIG, record, None, None, reason="record_write_failed")
    logger.info("probe %s: %s", probe_id, overall)
    return ProbeResult(code, record, json_path, md_path)


def render_markdown(record: dict) -> str:
    ident = record["identity_before"]
    lines = [
        f"# R1 request-shape probe: {record['target']}",
        "",
        f"- probe: {record['probe_id']}",
        f"- job kind: {record['job_kind']}",
        f"- started: {record['started_utc']}, finished: {record['finished_utc']}",
        f"- identity hash: {ident['identity_sha']}",
        f"- serving run id: {ident['run_id']}",
        f"- observed max status age (s): {record['observed_max_age_s']}",
        f"- overall: {record['overall']}",
        "",
        MARGIN_TEXT,
        "",
        "| shape | verdict | reasons | repeat identical | requests | latency max (s) | prefill ms max | decode ms max |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for v in record["verdicts"]:
        t = record["timing_summary"].get(v["shape"], {})
        lines.append(
            f"| {v['shape']} | {v['verdict']} | {', '.join(v['reasons']) or '-'} | {v['repeat_identical']} "
            f"| {v['requests']} | {t.get('latency_s_max')} | {t.get('prefill_ms_max')} | {t.get('decode_ms_max')} |"
        )
    cna = record.get("could_not_assess")
    if cna:
        lines += ["", f"Could not assess: {cna['field']} changed after {cna['after_shape']} repeat "
                      f"{cna['after_repeat']}."]
    lines += ["", "Answers are not stored: only a digest and a length per request, in the JSON record."]
    return "\n".join(lines) + "\n"


# =========================================================================== cli
class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # exit 3, not argparse's 2 (2 means "could not assess" here)
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(EXIT_CONFIG)


def _epilog() -> str:
    shapes = "\n".join(f"    {name}: {', '.join(TARGET_SHAPES[name])}" for name in TARGET_NAMES)
    return (
        "exit codes:\n"
        "  0  every shape passed\n"
        "  1  at least one shape failed\n"
        "  2  could not assess (target unavailable, or its identity changed during the run)\n"
        "  3  configuration, argument or record-writing error\n"
        "\n"
        "valid shapes per target:\n"
        f"{shapes}\n"
        "\n"
        "stdout: exactly one JSON line when the run ends, "
        '{"event": "probe_finished", "target", "probe_id", "overall", "exit_code", "reason", '
        '"json_path", "md_path"}; with --identity-only, {"event": "identity", "target", "available", '
        '"reason", "identity"} (a settings-file error gives the probe_finished line with overall '
        '"config_error" in either mode). Logging goes to stderr.\n'
        "\n"
        "example:\n"
        "  python tools/llm_target_probe.py --target blackwell --shapes text_json_object --repeats 1\n"
    )


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(description="EB-403 R1: probe which EbookAutomation request shapes a local model server "
                            "answers correctly, with synthetic content only.",
                epilog=_epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--target", required=True, choices=TARGET_NAMES, help="named machine to probe")
    p.add_argument("--shapes", nargs="+", help="subset of shapes (space or comma separated)")
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS, help="times each shape is sent (default 2)")
    p.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR),
                   help="record folder (default data/batch_reports/eb403-spark/, relative to the repo root)")
    p.add_argument("--settings", default=str(DEFAULT_SETTINGS),
                   help="settings file holding llm.targets (default config/settings.json)")
    p.add_argument("--identity-only", action="store_true",
                   help="read the target's identity once (no request is sent, no record is written) and exit "
                        "0 if it is available, 2 if not")
    return p


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else REPO_ROOT / path


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    sys.stdout.flush()


def _finished(target: str, overall: str, code: int, reason: str = "", result: ProbeResult | None = None) -> int:
    record = result.record if result is not None else None
    _emit({
        "event": "probe_finished", "target": target,
        "probe_id": record.get("probe_id") if record else None,
        "overall": overall, "exit_code": code, "reason": reason,
        "json_path": str(result.json_path) if result is not None and result.json_path else None,
        "md_path": str(result.md_path) if result is not None and result.md_path else None,
    })
    return code


def _overall_of(result: ProbeResult) -> str:
    if result.exit_code == EXIT_CONFIG:
        return "error"
    if result.record is None:
        return "unavailable"
    return str(result.record.get("overall") or "error")


def _identity_only(target: str, targets: dict[str, TargetConfig]) -> int:
    try:
        ident = read_identity(target, targets, session=make_session())
    except Exception as exc:  # noqa: BLE001 - the class name only
        logger.error("identity read failed (%s)", type(exc).__name__)
        _emit({"event": "identity", "target": target, "available": False,
               "reason": f"exception:{type(exc).__name__}", "identity": None})
        return EXIT_CONFIG
    _emit({"event": "identity", "target": target, "available": bool(ident.available),
           "reason": ident.reason, "identity": identity_view(ident)})
    return EXIT_PASS if ident.available else EXIT_COULD_NOT_ASSESS


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    args = build_parser().parse_args(argv)
    target = args.target
    try:
        targets = load_targets_from_file(_resolve(args.settings))
    except TargetConfigError as exc:
        logger.error("configuration error: %s", exc)
        return _finished(target, "config_error", EXIT_CONFIG, "settings_invalid")
    if args.identity_only:
        return _identity_only(target, targets)
    if args.repeats < 1:
        logger.error("--repeats must be at least 1")
        return _finished(target, "config_error", EXIT_CONFIG, "bad_repeats")
    shapes = None
    if args.shapes:
        shapes = [s for chunk in args.shapes for s in chunk.split(",") if s]
        bad = [s for s in shapes if s not in TARGET_SHAPES[target]]
        if bad:
            logger.error("shape(s) not valid for %s: %s (valid: %s)", target, ", ".join(bad),
                         ", ".join(TARGET_SHAPES[target]))
            return _finished(target, "config_error", EXIT_CONFIG, "bad_shapes")
    try:
        result = run_probe(target, targets, shapes=shapes, repeats=args.repeats, out_dir=_resolve(args.out_dir))
    except Exception as exc:  # noqa: BLE001 - CLI boundary: the class name only
        logger.error("probe failed (%s)", type(exc).__name__)
        return _finished(target, "error", EXIT_CONFIG, f"exception:{type(exc).__name__}")
    return _finished(target, _overall_of(result), result.exit_code, result.reason, result)


if __name__ == "__main__":
    sys.exit(main())
