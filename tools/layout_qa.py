"""EB-411: check the layout of a converted page from its image, with a local vision model.

The page-image half of the two-machine quality check (the text half is ``text_qa.py``). The work is split: the
model only describes the page, block by block (how a block is printed, what its words are, the space above it,
whether its lines are cut off or overprinted), and ``judge_blocks`` decides which descriptions are defects. A
model asked for a verdict straight away tends to call the page fine; one that must first describe each block
notices more, and the rules here can be read and tested without a model.

As in ``text_qa``, a failed check is not a clean page: a truncated, malformed or empty answer gives
``status="failed"`` with a class, never "no defects" (EB-410). When the page's text is given, a defect counts
only if the block's first words really stand on the page, so an invented block cannot reach a report.

The module writes nothing. A claim holds a few words from the book, so callers decide where it may go.
"""
from __future__ import annotations

import base64
import json
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from text_qa import classify_failure, collapse

PROMPT_PATH = Path(__file__).resolve().parent.parent / "agents" / "layout-qa" / "system-prompt.md"
SHOWS = ("text", "picture", "empty_box")
SIZES = ("ordinary", "larger", "smaller")
READS_AS = ("title", "text", "caption", "none")
SPACES = ("normal", "huge")
KINDS = ("title_as_text", "text_as_title", "small_type", "empty_box", "gap", "broken_paragraph", "cut_off",
         "overprinted")
MAX_BLOCKS = 60
MAX_TOKENS = 4096

BLOCK_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "shows": {"type": "string", "enum": list(SHOWS)},
        "starts": {"type": "string"},
        "size": {"type": "string", "enum": list(SIZES)},
        "all_bold": {"type": "boolean"},
        "reads_as": {"type": "string", "enum": list(READS_AS)},
        "space_above": {"type": "string", "enum": list(SPACES)},
        "continues_sentence": {"type": "boolean"},
        "cut_off": {"type": "boolean"},
        "overprinted": {"type": "boolean"},
    },
}
BLOCK_SCHEMA["required"] = list(BLOCK_SCHEMA["properties"])
# One "pages" entry per image is what LocalVisionProvider.call requires of every answer.
ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["pages"],
    "properties": {"pages": {"type": "array", "minItems": 1, "maxItems": 1, "items": {
        "type": "object", "additionalProperties": False, "required": ["type_sizes", "blocks"],
        "properties": {
            # Asked first and used for nothing: naming the odd paragraph here makes the block list notice it too.
            "type_sizes": {"type": "string"},
            "blocks": {"type": "array", "minItems": 1, "maxItems": MAX_BLOCKS, "items": BLOCK_SCHEMA},
        },
    }}},
}


@dataclass(frozen=True)
class Claim:
    kind: str
    starts: str  # the block's first words
    block: int  # its place on the page, from 1


@dataclass
class PageCheck:
    status: str  # "ok" or "failed"
    failure_class: str | None = None
    claims: list[Claim] = field(default_factory=list)
    rejected: dict[str, int] = field(default_factory=dict)
    blocks: int = 0


class InvalidAnswer(ValueError):
    """The model answered, but not with the agreed JSON shape."""


def letters(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def load_prompt(path: Path = PROMPT_PATH) -> str:
    return path.read_text(encoding="utf-8")


def build_request(png: bytes, model: str, prompt: str, max_tokens: int = MAX_TOKENS) -> dict:
    image = base64.b64encode(png).decode("ascii")
    return {
        "model": model, "temperature": 0, "seed": 42, "max_tokens": max_tokens,
        "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "page_layout", "strict": True, "schema": ANSWER_SCHEMA}},
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
                {"type": "text", "text": "Describe every block of this page, from top to bottom, as JSON."},
            ]},
        ],
    }


def parse_answer(raw: str) -> list[dict]:
    """The block list, or ``InvalidAnswer``. A page with no blocks is not an answer: no page sent here is blank.

    Every field is checked here, because a server may not enforce the schema and ``judge_blocks`` would read an
    unexpected value as "nothing wrong"."""
    try:
        blocks = json.loads(raw)["pages"][0]["blocks"]
    except (TypeError, ValueError, KeyError, IndexError):
        raise InvalidAnswer("not_json") from None
    if not isinstance(blocks, list) or not blocks:
        raise InvalidAnswer("no_blocks")
    for b in blocks:
        if not isinstance(b, dict) or set(b) != set(BLOCK_SCHEMA["required"]):
            raise InvalidAnswer("bad_block")
        for name, rule in BLOCK_SCHEMA["properties"].items():
            if type(b[name]) is not (bool if rule["type"] == "boolean" else str) \
                    or ("enum" in rule and b[name] not in rule["enum"]):
                raise InvalidAnswer("bad_block")
    return blocks


def judge_blocks(blocks: list[dict]) -> list[Claim]:
    """Which descriptions are defects. One block can give several claims.

    A block that goes on with the sentence above is a broken paragraph only if it starts with a small letter: a
    list is often introduced in mid-sentence, and its items start with a capital or a number. The price is that a
    paragraph broken just before a name is missed."""
    claims = []
    for n, b in enumerate(blocks, 1):
        starts = collapse(b["starts"])

        def claim(kind: str) -> None:
            claims.append(Claim(kind, starts, n))

        if b["shows"] == "empty_box":
            claim("empty_box")
        if b["space_above"] == "huge" and n > 1:
            claim("gap")
        if b["shows"] != "text":
            continue
        if b["reads_as"] == "title" and b["size"] != "larger" and not b["all_bold"]:
            claim("title_as_text")
        if b["reads_as"] == "text" and b["size"] == "larger":
            claim("text_as_title")
        if b["reads_as"] == "text" and b["size"] == "smaller":
            claim("small_type")
        if b["continues_sentence"] and n > 1 and starts[:1].islower():
            claim("broken_paragraph")
        if b["cut_off"]:
            claim("cut_off")
        if b["overprinted"]:
            claim("overprinted")
    return claims


def verify_claims(claims: list[Claim], page_text: str | None) -> tuple[list[Claim], dict[str, int]]:
    """Drop a claim whose first words are not on the page. An empty box has no words to check.

    Letters and digits only are compared: the model read these words from an image, where one quotation mark
    looks much like another."""
    if page_text is None:
        return claims, {}
    page = letters(page_text)
    kept, rejected = [], Counter()
    for c in claims:
        if c.kind == "empty_box" or (letters(c.starts) and letters(c.starts) in page):
            kept.append(c)
        else:
            rejected["words_not_on_page"] += 1
    return kept, dict(rejected)


def check_page(png: bytes, *, call: Callable[[dict], Any], model: str, page_text: str | None = None,
               prompt: str | None = None) -> PageCheck:
    """Check one page image. ``call`` sends a request and returns an object with ``raw_text``
    (``LocalVisionProvider.call``)."""
    try:
        blocks = parse_answer(call(build_request(png, model, prompt or load_prompt())).raw_text)
        claims, rejected = verify_claims(judge_blocks(blocks), page_text)
    except Exception as exc:  # noqa: BLE001 - one page's failure is recorded, by class, and the run goes on
        invalid = isinstance(exc, InvalidAnswer)
        truncated = type(exc).__name__ == "OutputTruncatedError"
        return PageCheck("failed", "invalid_answer" if invalid else "truncated" if truncated else classify_failure(exc))
    return PageCheck("ok", None, claims, rejected, len(blocks))
