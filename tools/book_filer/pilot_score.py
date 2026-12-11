"""EB-366 Unit 8: scoring and the two reports.

``score_rows`` is pure: it takes one dict per sampled row (the run state, the card of record, the key's
truth) and the frozen rules, and returns every number the report needs. Decisions read the thresholds
from the design freeze, never from code defaults, and read the sealed key; a key amended after the
seal is scored a second time and shown beside the first as an upper bound only.

Two renderings: a full local report (it carries file-derived strings, escaped for a spreadsheet and for
markdown) and a tracked summary rendered from numbers only.
"""
from __future__ import annotations

import math
import random
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence

LIBRARY_KINDS = ("book", "paper_or_article", "periodical")
NON_LIBRARY = "non_library_document"
SOURCES = ("downloads", "review", "shelf")
FURTHER_DRAW_SOURCE = "review"
ADJUDICATION_ROWS = 20
Z = 1.959964

# verdicts: every sampled row lands in exactly one
V_DUP = "duplicate_content"
V_RIGHT = "shown_right"
V_WRONG = "shown_wrong"
V_NOT_SHOWN = "true_library_not_shown"
V_NO_CARD = "true_library_no_card"
V_NL_SHOWN = "non_library_shown"
V_NL_OK = "non_library_not_shown"
V_NL_NO_CARD = "non_library_no_card"
V_SH_AGREE = "shelved_agrees"
V_SH_DISAGREE = "shelved_other_shelf"
V_SH_MISS = "shelved_miss"
V_SH_NO_CARD = "shelved_no_card"
V_LEFT_OUT = "left_out_source_gone"
VERDICTS = (V_DUP, V_LEFT_OUT, V_RIGHT, V_WRONG, V_NOT_SHOWN, V_NO_CARD, V_NL_SHOWN, V_NL_OK, V_NL_NO_CARD,
            V_SH_AGREE, V_SH_DISAGREE, V_SH_MISS, V_SH_NO_CARD)

# "not assessed": no answer came back, and a later session can always ask the row again. Only these make a report
# provisional. A source that is missing or changed is left out of every rate, as a duplicate is, and counted per source:
# the file is gone for a reason that has nothing to do with the model, and waiting will not bring it back.
_UNASSESSED = ("not_assessed",)
_LEFT_OUT = ("source_missing", "source_changed")


# =========================================================================== small maths and formatting
def wilson(k: int, n: int, z: float = Z) -> tuple[float, float] | None:
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - half) / denom), min(1.0, (centre + half) / denom)


def rate(k: int, n: int) -> dict:
    """A count with its interval. A zero denominator is ``n/a``; it is never 100%."""
    ci = wilson(k, n)
    return {"k": k, "n": n, "share": (k / n) if n else None, "lo": ci[0] if ci else None, "hi": ci[1] if ci else None}


def fmt(r: dict | None) -> str:
    if not r or not r["n"]:
        return "n/a"
    return f"{r['k']}/{r['n']} ({r['share'] * 100:.1f}%, {r['lo'] * 100:.1f}-{r['hi'] * 100:.1f}%)"


_ESCAPE_LEAD = ("=", "+", "-", "@")


def md_cell(value: object) -> str:
    """A file-derived string made safe for a markdown table and a spreadsheet."""
    text = " ".join(str(value).split())
    bs = chr(92)
    text = text.replace(bs, bs + bs).replace("|", bs + "|").replace("`", bs + "`")
    if text.startswith(_ESCAPE_LEAD):
        text = "'" + text
    return text


# =========================================================================== field comparison
def _fold(text: str) -> str:
    base = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in base if not unicodedata.combining(ch)).casefold()


_TITLE_SPLIT = re.compile(r"\s*[:–—]\s*|\s+-\s+|\s*--\s*")


def _compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", _fold(text))


_LEAD_ARTICLE = re.compile(r"^\s*(?:the|an|a)\s+")  # a whole leading word; an article standing alone is kept


def _without_article(text: str) -> str:
    return _compact(_LEAD_ARTICLE.sub("", _fold(text), count=1))


def _main_title(title: str) -> str:
    return _without_article(_TITLE_SPLIT.split(title or "", maxsplit=1)[0])


def titles_match(model: str, truth: str) -> bool:
    """The main titles agree, or the whole titles do. A leading article is not compared, and neither is the
    mark between title and subtitle: "X: Y" and "X Y" are the same words."""
    a, b = _main_title(model), _main_title(truth)
    if a and a == b:
        return True
    whole_a, whole_b = _without_article(model or ""), _without_article(truth or "")
    return bool(whole_a) and whole_a == whole_b


def _name_tokens(name: str) -> set[str]:
    return {t for t in re.findall(r"[^\W\d_]+", _fold(name)) if len(t) > 1}  # initials name nobody


def authors_match(model: list[str], truth: list[str], other_names: Sequence[str] = ()) -> bool:
    """The first name the model gave is one of the key's authors, and every further name is one of the
    key's authors or one of the other names the key lets stand beside them (a translator, an editor).

    The first name is the one a suggested file name is built from, so it has to be an author. With no
    other names this is the older rule: every name is one of the key's authors, in any order."""
    author_sets = [_name_tokens(t) for t in truth]
    allowed_sets = author_sets + [_name_tokens(t) for t in other_names]

    def among(name: str, sets: list[set[str]]) -> bool:
        tokens = _name_tokens(name)
        return bool(tokens) and any(tokens <= s for s in sets)

    if not model or not among(model[0], author_sets):
        return False
    return all(among(m, allowed_sets) for m in model[1:])


def _authors_right(names: list[str], truth: dict) -> bool:
    return authors_match(names, truth["authors"], truth.get("other_names") or ())


def year_right(year, acceptable: list[int]) -> bool:
    try:
        return int(year) in acceptable
    except (TypeError, ValueError):
        return False


# =========================================================================== row classification
def _truth_shelves(truth: dict) -> list[str]:
    return list(truth.get("acceptable_shelves") or [])


def _card_shelf(card: dict) -> str:
    shelf = card.get("shelf")
    return " | ".join(shelf) if shelf else "no fit"


def is_shown(card: dict | None) -> bool:
    """A suggestion would be shown: a valid card of library kind with a real shelf."""
    return bool(card and card.get("valid") and card.get("kind") in LIBRARY_KINDS and card.get("shelf"))


def _name_fields_ok(card: dict, truth: dict) -> bool:
    """Every filled name field the key can judge is right. A blank field never fails here."""
    if truth.get("title") and card.get("title") and not titles_match(card["title"], truth["title"]):
        return False
    if truth.get("authors") and card.get("authors") and not _authors_right(card["authors"], truth):
        return False
    if truth.get("acceptable_years") and card.get("year") is not None and not year_right(card["year"], truth["acceptable_years"]):
        return False
    return True


def _right_as_shown(card: dict, truth: dict) -> bool:
    return (
        card["kind"] in LIBRARY_KINDS
        and _card_shelf(card) in _truth_shelves(truth)
        and _name_fields_ok(card, truth)
    )


def dedup(rows: list[dict]) -> list[dict]:
    """The same content is scored once: a copy that is still there first, then key rows, then by row id."""
    seen: set[str] = set()
    out = []
    for r in sorted(rows, key=lambda r: (r["state"] in _LEFT_OUT, bool(r.get("shelved")), r["row_id"])):
        dup = r["content_hash"] in seen
        seen.add(r["content_hash"])
        out.append({**r, "dup": dup})
    return sorted(out, key=lambda r: r["row_id"])


def verdict(row: dict) -> str:
    if row["dup"]:
        return V_DUP
    if row["state"] in _LEFT_OUT:
        return V_LEFT_OUT
    card, truth = row.get("card"), row.get("truth")
    has_card = row["state"] in ("assessed",) and bool(card and card.get("valid"))
    if row.get("shelved"):
        if not has_card:
            return V_SH_NO_CARD if row["state"] in _UNASSESSED else V_SH_MISS
        if not is_shown(card):
            return V_SH_MISS  # judged non-library or "no fit"
        return V_SH_AGREE if _card_shelf(card) in _truth_shelves(truth) else V_SH_DISAGREE
    if truth["kind"] in LIBRARY_KINDS:
        if not has_card:
            return V_NO_CARD
        if not is_shown(card):
            return V_NOT_SHOWN
        return V_RIGHT if _right_as_shown(card, truth) else V_WRONG
    if not has_card:
        return V_NL_NO_CARD
    return V_NL_SHOWN if is_shown(card) else V_NL_OK


# =========================================================================== one source
def _field_table(rows: list[dict]) -> dict:
    """Title, author and year: coverage and precision, before and after grounding."""
    out = {}
    for name in ("title", "authors", "year"):
        judged = filled_after = right_after = filled_before = right_before = caught = removed = 0
        for r in rows:
            card, truth = r["card"], r["truth"]
            if not (card and card.get("valid")) or not truth:
                continue
            key = {"title": "title", "authors": "authors", "year": "acceptable_years"}[name]
            if not truth.get(key):
                continue  # the key cannot judge this field for this row
            raw = card.get("raw") or {}
            judged += 1

            def right(value, _name=name, _truth=truth):
                if _name == "title":
                    return titles_match(value, _truth["title"])
                if _name == "authors":
                    return _authors_right(value, _truth)
                return year_right(value, _truth["acceptable_years"])

            after = card.get(name)
            before = raw.get(name)
            a_filled = bool(after) if name != "year" else after is not None
            b_filled = bool(before)
            filled_after += a_filled
            filled_before += b_filled
            a_right = a_filled and right(after)
            b_right = b_filled and right(before)
            right_after += a_right
            right_before += b_right
            if b_filled and not a_filled:
                caught += not b_right
                removed += b_right
        out[name] = {
            "judged": judged,
            "coverage_after": rate(filled_after, judged), "precision_after": rate(right_after, filled_after),
            "coverage_before": rate(filled_before, judged), "precision_before": rate(right_before, filled_before),
            "grounding_caught_wrong": caught, "grounding_wrongly_removed": removed,
        }
    return out


def _shelved_block(rows: list[dict], seed: int) -> dict:
    shelved = [r for r in rows if r.get("shelved") and not r["dup"]]
    scorable = [r for r in shelved if verdict(r) != V_SH_NO_CARD]
    misses = [r for r in scorable if verdict(r) == V_SH_MISS]
    disagree = [r for r in scorable if verdict(r) == V_SH_DISAGREE]
    pairs = [{"row_id": r["row_id"], "library_shelf": _truth_shelves(r["truth"])[0], "model_shelf": _card_shelf(r["card"])} for r in disagree]
    rng = random.Random(f"{seed}|adjudication")
    picked = rng.sample(pairs, min(ADJUDICATION_ROWS, len(pairs)))
    sheet, answer_key = [], {}
    for i, p in enumerate(sorted(picked, key=lambda p: p["row_id"]), start=1):
        order = [p["library_shelf"], p["model_shelf"]]
        rng.shuffle(order)
        sheet.append({"item": i, "shelf_a": order[0], "shelf_b": order[1]})
        answer_key[i] = {"row_id": p["row_id"], "model_is": "a" if order[0] == p["model_shelf"] else "b"}
    return {
        "n": len(shelved), "scorable": len(scorable), "misses": len(misses), "miss_rate": rate(len(misses), len(scorable)),
        "disagreements": pairs, "adjudication_sheet": sheet, "adjudication_key": answer_key,
        "unassessed": len(shelved) - len(scorable),
    }


def score_source(source: str, rows: list[dict], rules: dict | None, *, seed: int, withhold_nonlibrary: bool) -> dict:
    n_sampled = len(rows)
    all_rows = rows
    left_out = Counter(r["state"] for r in all_rows if not r["dup"] and r["state"] in _LEFT_OUT)
    # From here every rate reads ``rows``: duplicates and rows whose source is gone are out of every denominator.
    rows = [r for r in all_rows if r["dup"] or r["state"] not in _LEFT_OUT]
    verdicts = Counter(verdict(r) for r in all_rows)  # but every sampled row is in one bucket of each table
    states = Counter(("duplicate" if r["dup"] else r["state"]) for r in all_rows)
    scored = sum(1 for r in rows if not r["dup"])
    kind_table: Counter = Counter()
    for r in all_rows:
        if r["dup"]:
            kind_table[("duplicate", "duplicate")] += 1
            continue
        truth_kind = r["truth"]["kind"] if r.get("truth") and not r.get("shelved") else ("shelved_library_book" if r.get("shelved") else "no_truth")
        card = r.get("card")
        got = card["kind"] if r["state"] == "assessed" and card and card.get("valid") else f"no_card:{r['state']}"
        kind_table[(truth_kind, got)] += 1

    key_rows = [r for r in rows if not r["dup"] and not r.get("shelved") and r.get("truth")]
    true_lib = [r for r in key_rows if r["truth"]["kind"] in LIBRARY_KINDS]
    true_non = [r for r in key_rows if r["truth"]["kind"] not in LIBRARY_KINDS]
    shown = verdicts[V_RIGHT] + verdicts[V_WRONG] + verdicts[V_NL_SHOWN]
    right_shown = rate(verdicts[V_RIGHT], shown)
    right_all_lib = rate(verdicts[V_RIGHT], len(true_lib))
    unchecked = sum(1 for r in true_lib if not r["truth"].get("title"))

    shelf_rows = [r for r in true_lib if verdict(r) in (V_RIGHT, V_WRONG, V_NOT_SHOWN)]
    section_ok = subcat_ok = 0
    for r in shelf_rows:
        card = r["card"]
        if not is_shown(card):
            continue
        acceptable = _truth_shelves(r["truth"])
        subcat_ok += _card_shelf(card) in acceptable
        section_ok += card["shelf"][0] in {a.split(" | ")[0] for a in acceptable}
    no_fit_true = [r for r in true_lib if _truth_shelves(r["truth"]) == ["no fit"] and r["state"] == "assessed"]
    no_fit_card = [r for r in true_lib if r["state"] == "assessed" and r["card"] and r["card"].get("valid")
                   and r["card"]["kind"] in LIBRARY_KINDS and not r["card"].get("shelf")]
    no_fit_right = sum(1 for r in no_fit_card if _truth_shelves(r["truth"]) == ["no fit"])
    no_fit_missed = sum(1 for r in no_fit_true if r not in no_fit_card)

    quoted = [r for r in rows if r["state"] == "assessed" and not r["dup"] and r["card"] and r["card"]["valid"]
              and (r["card"].get("quote_grounded") or "quote_ungrounded" in (r["card"].get("flags") or []))]
    unreadable = [r for r in rows if not r["dup"] and r["state"].startswith("unreadable")]

    def split(key):
        out = {}
        for value in sorted({key(r) for r in true_lib}):
            group = [r for r in true_lib if key(r) == value]
            out[value] = rate(sum(1 for r in group if verdict(r) == V_RIGHT), len(group))
        return out

    opaque_scorable = sum(1 for r in true_lib if r["truth"].get("name_quality") == "opaque")
    opaque_min = (rules or {}).get("opaque_min_rows", 10)
    skim_rows = [r for r in rows if verdict(r) in (V_RIGHT, V_WRONG) and r["card"]["kind"] == "book"
                 and r["card"].get("title") and r["card"].get("authors")]
    skim = rate(sum(1 for r in skim_rows if verdict(r) == V_RIGHT), len(skim_rows))

    block = {
        "source": source, "sampled": n_sampled, "duplicates": verdicts[V_DUP], "scored": scored,
        "left_out": {s: left_out[s] for s in _LEFT_OUT},
        "verdicts": {v: verdicts[v] for v in VERDICTS}, "states": dict(states),
        "kind_table": {f"{a} -> {b}": c for (a, b), c in sorted(kind_table.items())},
        "book_or_not": {
            "true_library": len(true_lib), "true_non_library": len(true_non),
            "library_judged_non_library": sum(1 for r in true_lib if verdict(r) == V_NOT_SHOWN),
            "non_library_shown_as_library": None if withhold_nonlibrary else verdicts[V_NL_SHOWN],
        },
        "right_as_shown": right_shown, "right_over_true_library": right_all_lib, "name_fields_not_checked": unchecked,
        "section_right": rate(section_ok, len(shelf_rows)), "subcategory_right": rate(subcat_ok, len(shelf_rows)),
        "no_fit": {"right": no_fit_right, "missed": no_fit_missed, "true_no_fit_rows": len(no_fit_true)},
        "fields": _field_table(true_lib),
        "quote_grounding": rate(sum(1 for r in quoted if r["card"].get("quote_grounded")), len(quoted)),
        "unreadable": {"share": rate(len(unreadable), scored),
                       "true_kinds": dict(Counter((r["truth"]["kind"] if r.get("truth") else "shelved") for r in unreadable))},
        "second_or_later_attempt": sum(1 for r in rows if not r["dup"] and r["state"] == "assessed" and r.get("attempts", 0) > 1),
        "by_name_quality": split(lambda r: r["truth"].get("name_quality", "")),
        "by_format": split(lambda r: r.get("format", "")),
        "opaque_scorable": opaque_scorable,
        "opaque_caveat": opaque_scorable < opaque_min,
        "skim": {"rows": len(skim_rows), "right": rate(skim["k"], skim["n"])},
        "shelved": _shelved_block(rows, seed),
        "nonlibrary_shown_rate": None if withhold_nonlibrary else rate(verdicts[V_NL_SHOWN], len(true_non)),
    }
    return block


# =========================================================================== decisions
def decide(block: dict, rules: dict, shelved_miss: dict, *, provisional: bool, key_check_passed: bool) -> dict:
    """The show decision and the skim decision for one source, from the frozen rules.

    A clause with no row to judge does not pass: with no scorable shelved row every answer is "inconclusive" (read as
    do not show). A source with no true non-library row has that clause reported as "not tested"; it does not block.
    The skim answer is "yes" only when the key check passed and the report is not provisional; otherwise it carries
    the same qualifier text as the show answer."""
    share = block["right_as_shown"]
    share_ok = share["n"] > 0 and share["share"] >= rules["show_share_min"]
    lb_ok = share["n"] > 0 and share["lo"] >= rules["show_lb_min"]
    nl = block["nonlibrary_shown_rate"]
    nl_tested = nl is not None and nl["n"] > 0
    nl_ok = True if not nl_tested else nl["share"] <= rules["nonlib_shown_max"]
    sh_tested = shelved_miss["n"] > 0
    sh_ok = sh_tested and shelved_miss["share"] <= rules["shelved_miss_max"]
    skim = block["skim"]
    if skim["rows"] < rules["skim_min_rows"]:
        skim_text = "no, too few rows"
    elif skim["right"]["lo"] >= rules["skim_lb_min"]:
        skim_text = "yes"
    else:
        skim_text = "no"
    qualifier = None
    if not key_check_passed:
        qualifier = "inconclusive: the answer key failed its blind check"
    elif provisional:
        qualifier = "provisional"
    if qualifier:
        text, skim_text = qualifier, qualifier
    elif not sh_tested:
        text = "inconclusive: no shelved row could be scored"
    else:
        text = "show" if (share_ok and lb_ok and nl_ok and sh_ok) else "do not show"
    further = (block["source"] == FURTHER_DRAW_SOURCE and share_ok and not lb_ok and not provisional and key_check_passed
               and sh_tested)
    return {
        "show": text, "clauses": {"share": share_ok, "lower_bound": lb_ok, "non_library": nl_ok, "shelved_miss": sh_ok},
        "not_tested": ["non_library"] if (nl is not None and not nl_tested) else [],
        "further_draw_allowed": further, "skim": skim_text,
    }


def score_rows(
    rows: list[dict],
    rules: dict | None,
    *,
    seed: int,
    key_check_passed: bool = True,
    sources: tuple[str, ...] = SOURCES,
) -> dict:
    """Score every source. ``rules`` is None for a trial (no decisions)."""
    rows = dedup(rows)
    unassessed = sum(1 for r in rows if not r["dup"] and r["state"] in _UNASSESSED)
    provisional = bool(unassessed)
    by_source = {s: [r for r in rows if r["source"] == s] for s in sources}
    blocks = {s: score_source(s, by_source[s], rules, seed=seed, withhold_nonlibrary=provisional) for s in sources if by_source[s]}
    shelved_rows = [r for r in rows if r.get("shelved") and r["state"] not in _LEFT_OUT]
    shelved_all = _shelved_block(shelved_rows, seed)["miss_rate"]
    decisions = {}
    if rules is not None:
        decisions = {s: decide(b, rules, shelved_all, provisional=provisional, key_check_passed=key_check_passed)
                     for s, b in blocks.items() if s != "shelf"}
    return {
        "provisional": provisional, "unassessed": unassessed,
        "left_out": sum(1 for r in rows if not r["dup"] and r["state"] in _LEFT_OUT),
        "key_check_passed": key_check_passed, "sampled": len(rows), "sources": blocks, "decisions": decisions,
        "shelved_miss_rate": shelved_all,
    }


# =========================================================================== reports
_REPEAT_REASONS = ("identity_changed", "text_changed", "not_assessed", "record_missing", "no_card_of_record")


def repeat_text(repeat: dict | None) -> str:
    """The repeat check's result in words: none on hand, could not assess (with the reason), or N of M rows differing.
    Built from counts and a fixed set of reason codes, so it carries no file-derived text."""
    if not repeat:
        return "none on hand"
    if not repeat.get("assessed"):
        reason = repeat.get("reason")
        return f"could not assess ({reason if reason in _REPEAT_REASONS else 'unknown'})"
    return f"{len(repeat.get('differing') or {})} of {int(repeat.get('rows', 0))} rows differing"

def _verdict_lines(block: dict) -> list[str]:
    return [f"| {v} | {block['verdicts'][v]} |" for v in VERDICTS]


def render_summary(result: dict, *, rules: dict, design_digest: str, key_digest: str, blind: dict, amended: dict | None,
                   repeat: dict | None = None) -> str:
    """Tracked summary: numbers only. No file name, title, quote or row id."""
    lines = [
        "# EB-366 intake pilot: summary",
        "",
        f"Design freeze `{design_digest}`; sealed key `{key_digest}`. Numbers only.",
        "",
    ]
    if result["provisional"]:
        lines += [f"**PROVISIONAL.** {result['unassessed']} rows unassessed. "
                  "Non-library error rates are withheld.", ""]
    lines += [f"Blind labels: {blind['agree']} of {blind['n']} agree; overridden {blind['overridden']}; "
              f"key check {'passed' if result['key_check_passed'] else 'FAILED'}.", "",
              f"Repeat check: {repeat_text(repeat)}.", ""]
    for source, block in result["sources"].items():
        lines += [f"## {source}", "", f"- sampled {block['sampled']} (duplicates {block['duplicates']}, scored {block['scored']})",
                  f"- right as shown: {fmt(block['right_as_shown'])}; name fields not checked: {block['name_fields_not_checked']}",
                  f"- right over all true library rows: {fmt(block['right_over_true_library'])}",
                  f"- unreadable share: {fmt(block['unreadable']['share'])}",
                  f"- left out (source missing {block['left_out']['source_missing']}, "
                  f"source changed {block['left_out']['source_changed']}): in no rate above, not counted as unassessed"]
        if block["opaque_caveat"]:
            lines.append(f"- caveat: fewer than {rules['opaque_min_rows']} scorable opaque-named rows; this result does not cover opaque-named files")
        decision = result["decisions"].get(source)
        if decision:
            lines += [f"- decision: **{decision['show']}**; further draw allowed: {'yes' if decision['further_draw_allowed'] else 'no'}",
                      f"- class safe to skim: {decision['skim']} ({block['skim']['rows']} rows)"]
            if decision["not_tested"]:
                lines.append("- clauses not tested: " + ", ".join(decision["not_tested"]) + " (no row to judge; not blocking)")
        lines.append("")
    lines += [f"Shelved-book miss rate: {fmt(result['shelved_miss_rate'])}.", ""]
    if amended is not None:
        lines += [f"Against the amended key (an upper bound, not a decision): right as shown "
                  f"{', '.join(f'{s} {fmt(b['right_as_shown'])}' for s, b in amended['sources'].items())}.", ""]
    return "\n".join(lines)


def render_full(result: dict, names: dict[str, str], *, amended: dict | None) -> str:
    """Local report. File names appear here, escaped."""
    lines = ["# EB-366 intake pilot: full local report", "", "Local only. Contains file names; do not commit.", ""]
    if result["provisional"]:
        lines += ["**PROVISIONAL**", ""]
    for source, block in result["sources"].items():
        lines += [f"## {source}", "", "| verdict | rows |", "|---|---|", *_verdict_lines(block), "",
                  "| kind table | rows |", "|---|---|"]
        lines += [f"| {md_cell(k)} | {v} |" for k, v in block["kind_table"].items()]
        lines += ["", f"- right as shown: {fmt(block['right_as_shown'])}; name fields not checked: {block['name_fields_not_checked']}",
                  f"- left out of every rate (source missing {block['left_out']['source_missing']}, "
                  f"source changed {block['left_out']['source_changed']})", ""]
        for d in block["shelved"]["disagreements"]:
            lines.append(f"- {md_cell(names.get(d['row_id'], d['row_id']))}: library `{md_cell(d['library_shelf'])}` vs model `{md_cell(d['model_shelf'])}`")
        lines.append("")
    if amended is not None:
        lines += ["## Against the amended key (upper bound)", ""]
        lines += [f"- {s}: {fmt(b['right_as_shown'])}" for s, b in amended["sources"].items()]
    return "\n".join(lines) + "\n"
