"""The published-cover lookup: our match rule, its outcomes, and a rehearsal that measures it (EB-496).

``cover_lookup_ask.py`` asks the two book sites; everything that is ours is here. Open Library lists a
book as a work with its editions: the author is the work's, and the title, the language and the year
are each edition's.

**The match errs towards "none".** An edition is the book's when:

* every family name of the book's authors is the family name of one of its work's authors;
* the title has the same words after folding case, accents and punctuation. A subtitle may be missing
  on one side; where both sides have one, the two agree (the same, or one begins with the other's
  three words or more). A title written together with its subtitle matches only the same words;
* its language, where the site gives one, is the book's;
* its year is the book's year (Joe's rule, 2026-12-24: a match by title and author needs the year).

**Every lookup ends in one code** (``OUTCOMES`` and ``COULD_NOT_ASK``):

* ``found``: a cover of an edition in the book's year that passes the picture rule;
* ``too_small``: the largest sound cover lay under the floor;
* ``no_cover``: an edition matched, and no site has a cover of it;
* ``year_differs``: the title and author matched, in another year;
* ``none_found``: the site answered, and no edition matched;
* ``could_not_ask:<code>``: a request did not come back. For the list that is its code; for a cover
  it is ``partial``, and a picture file that cannot be read is ``picture``. Never "none": only a
  whole answer counts as one;
* ``no_year`` and ``details_missing``: the book cannot be asked about, and nothing is sent.

The editions of at most two works are listed for a book, and at most three editions are tried, in the
order the site gave them, those with an ISBN first (Google's cover goes by it), then those with a
cover id.

**The rehearsal** (``rehearse``, then ``verdict``) runs a tracked set of invented queries against the
real sites before any real title is sent. The set and its pass marks are committed before the first
run; a run from an uncommitted set is refused. Its pictures stay in the work folder
(``%LOCALAPPDATA%\\EbookAutomation\\cover-change\\rehearsal\\``); the tracked record holds codes,
counts, sizes and hosts.

Stdout is one JSON line of counts, ids and fixed codes. Nothing printed or logged holds a title or an
author.

Exit codes: 0 done (``verdict``: pass); 1 look (``rehearse``: a query could not be asked; ``verdict``:
fail); 2 refused or could not assess (``set_not_committed``, ``unknown_id``, ``no_run``,
``not_a_full_run``, ``changed:set``); 3 usage, config or infrastructure (``usage``, ``no_set``,
``bad_set``, ``bad_judgments``, ``work_dir_refused``, ``interrupted``, ``error``).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import cover_lookup_ask as ask  # noqa: E402
import cover_picture  # noqa: E402
import cover_sheet_page  # noqa: E402
import llm_calllog  # noqa: E402
from book_filer.cli_common import ExitCodeParser  # noqa: E402
from cover_lookup_ask import Asker, Edition, Work  # noqa: E402
from cover_picture import Checked  # noqa: E402

logger = logging.getLogger("cover_lookup")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXIT_OK, EXIT_LOOK, EXIT_REFUSED, EXIT_ERROR = 0, 1, 2, 3

OUTCOMES = ("found", "too_small", "no_cover", "year_differs", "none_found", "no_year", "details_missing")
COULD_NOT_ASK = tuple(f"could_not_ask:{code}" for code in (*ask.FAILURES, "partial", "picture"))
KIND = "title_author_year"
MAX_WORKS_ASKED = 2
MAX_EDITIONS_TRIED = 3
BOOK_DEADLINE_S = 180.0

ENV_DIR = "EBOOK_COVER_CHANGE_DIR"
RECORDS = PROJECT_ROOT / "data" / "batch_reports" / "eb496-cover-lookup"
SET_NAME = "rehearsal-set.json"
SET_SCHEMA = "cover-lookup-rehearsal-set/1"
RECORD_SCHEMA = "cover-lookup-rehearsal/1"
JUDGED_SCHEMA = "cover-lookup-rehearsal-judged/1"
KINDS = ("recent", "old", "trap", "variant", "nonsense")
MARKS = ("recent_found_right_and_actual_at_least", "wrong_accepts_at_most", "hosts_off_the_list_at_most")
ROUTE_LETTER = {ask.OPEN_LIBRARY_LARGE: "L", ask.OPEN_LIBRARY_ORIGINAL: "O", ask.GOOGLE: "G"}

_ARTICLES = ("the", "a", "an")
_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md"})
_APOSTROPHES = "'\u2019\u2018\u02bc`"
_TITLE_BREAK = re.compile(r"\s*[:;]\s+|\s+[-\u2013\u2014]\s+")
_AUTHOR_BREAK = re.compile(r"\s*(?:&|;|\band\b)\s*", re.IGNORECASE)
_LETTERS = re.compile(r"[^\W_]+")
_NOT_IN_A_WORD = re.compile(r"[^\w'\-]|_")
_QUERY_ID = re.compile(r"[a-z]\d{2}")
_RUN_FILE = re.compile(r"rehearsal-(\d+)\.json")
_THREE_LETTERS = {"eng": "en", "deu": "de", "ger": "de", "fra": "fr", "fre": "fr", "spa": "es", "ita": "it",
                  "lat": "la", "nld": "nl", "dut": "nl", "por": "pt", "rus": "ru", "ell": "el", "gre": "el",
                  "heb": "he", "ara": "ar", "zho": "zh", "chi": "zh", "jpn": "ja", "pol": "pl", "swe": "sv",
                  "dan": "da", "nor": "no", "ces": "cs", "cze": "cs", "hun": "hu", "tur": "tr"}
_NO_LANGUAGE = frozenset({"", "und", "zxx", "mul"})


class Refused(Exception):
    """The command stops. ``reason`` is a fixed code."""

    def __init__(self, reason: str, code: int = EXIT_ERROR) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code


@dataclass(frozen=True)
class Book:
    """What a lookup knows of a book: the details its Kindle file holds, or the ones Joe gave."""

    title: str
    author: str
    year: int | None
    language: str | None = None


@dataclass(frozen=True)
class Try:
    """One cover request: which edition tried (from 1), by which route, and how it ended."""

    edition: int
    route: str
    status: str                             # answered, none, or a failure code
    picture: str | None = None              # the picture rule's code, when a picture came
    size: tuple[int, int] | None = None
    body: bytes = b""                       # what came, kept only when measuring


@dataclass(frozen=True)
class Outcome:
    """How a lookup ended. ``code`` is one of ``OUTCOMES`` or ``COULD_NOT_ASK``."""

    code: str
    kind: str | None = None
    edition: Edition | None = None
    route: str | None = None
    cover: Checked | None = None
    year_distance: int | None = None
    year_band: str | None = None
    small: tuple[int, int] | None = None
    works: int = 0                          # works the search listed
    listed: int = 0                         # editions listed of the works by the book's author
    total: int | None = None
    list_full: bool = False
    matched: int = 0
    passed_by: dict[str, int] = field(default_factory=dict)
    tries: tuple[Try, ...] = ()


# ============================================================================== the match
def fold(text: str) -> tuple[str, ...]:
    """The words of a text without case, accents or punctuation; "&" is "and"."""
    plain = "".join(sign for sign in unicodedata.normalize("NFKD", text) if not unicodedata.combining(sign))
    plain = plain.casefold().replace("&", " and ")
    for sign in _APOSTROPHES:
        plain = plain.replace(sign, "")
    return tuple(_LETTERS.findall(plain))


def _without_article(words: tuple[str, ...]) -> tuple[str, ...]:
    return words[1:] if len(words) > 1 and words[0] in _ARTICLES else words


def _title_parts(title: str, subtitle: str | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The words of the main title, without a leading article, and those of the subtitle."""
    pieces = _TITLE_BREAK.split(title.strip(), maxsplit=1)
    after = fold(pieces[1]) if len(pieces) > 1 else ()
    return _without_article(fold(pieces[0])), after + (fold(subtitle) if subtitle else ())


def _subtitles_agree(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    shorter, longer = sorted((one, other), key=len)
    start, whole = _without_article(shorter), _without_article(longer)
    return start == whole or (len(shorter) >= 3 and whole[:len(start)] == start)


def same_title(book_title: str, edition: Edition) -> bool:
    """Whether an edition has the book's title."""
    main, sub = _title_parts(book_title)
    its_main, its_sub = _title_parts(edition.title, edition.subtitle)
    if not main or not its_main:
        return False
    if main == its_main:
        return not sub or not its_sub or _subtitles_agree(sub, its_sub)
    return main + sub == its_main + its_sub          # the same words, the break elsewhere or missing


def _name_words(name: str) -> tuple[str, ...]:
    """A person's name as words with the family name last, whichever way round it was written."""
    before, comma, after = name.partition(",")
    if comma and not set(fold(after)) <= _SUFFIXES:
        words = [*fold(after), *fold(before)]
    else:
        words = list(fold(before))
    while words and words[-1] in _SUFFIXES:
        words.pop()
    return tuple(words)


def _family(name: str) -> tuple[str, ...]:
    """The family name of one author: the last word, or all that stands before a comma."""
    before, comma, after = name.partition(",")
    if comma and not set(fold(after)) <= _SUFFIXES:
        words = list(fold(before))
        while words and words[-1] in _SUFFIXES:
            words.pop()
        return tuple(words)
    return _name_words(name)[-1:]


def _authors(field_text: str) -> list[str]:
    return [name for name in _AUTHOR_BREAK.split(field_text) if fold(name)]


def same_author(book_author: str, listed: Work | Edition) -> bool:
    """Whether every family name of the book's authors is that of one of the listed work's authors."""
    families = [family for family in map(_family, _authors(book_author)) if family]
    theirs = [_name_words(name) for name in listed.authors]
    return bool(families) and all(any(words[-len(family):] == family for words in theirs) for family in families)


def _language(code: object) -> str | None:
    if not isinstance(code, str):
        return None
    primary = code.strip().casefold().replace("_", "-").split("-")[0]
    return None if primary in _NO_LANGUAGE else _THREE_LETTERS.get(primary, primary)


def same_language(book_language: str | None, edition: Edition) -> bool:
    """False only when both languages are known and differ."""
    ours, theirs = _language(book_language), _language(edition.language)
    return ours is None or theirs is None or ours == theirs


def year_band(distance: int | None) -> str:
    """How far the nearest edition's year lay: 1, 2 to 5, more; or no edition had a date."""
    if distance is None:
        return "no_date"
    return "1" if distance <= 1 else "2_to_5" if distance <= 5 else "more"


def _question_words(text: str) -> list[str]:
    words = []
    for token in text.split():
        for sign in _APOSTROPHES:
            token = token.replace(sign, "'")
        word = _NOT_IN_A_WORD.sub("", token).strip("'-").casefold()
        if word:
            words.append(word)
    return words


def question_of(book: Book) -> tuple[list[str], list[str]]:
    """What is asked: the words of the main title, and the first author's family name."""
    title = _question_words(_TITLE_BREAK.split(book.title.strip(), maxsplit=1)[0])
    if len(title) > 1 and title[0] in _ARTICLES:
        title = title[1:]
    family: list[str] = []
    for name in _authors(book.author):
        before, comma, after = name.partition(",")
        words = _question_words(before)
        if not (comma and not set(fold(after)) <= _SUFFIXES):
            while words and fold(words[-1]) and fold(words[-1])[0] in _SUFFIXES:
                words.pop()
            words = words[-1:]
        if words:
            family = words
            break
    return title, family


# ============================================================================== the lookup
def look_up(book: Book, asker: Asker, *, measure: bool = False, clock: Callable[[], float] = time.monotonic,
            deadline_s: float = BOOK_DEADLINE_S) -> Outcome:
    """Ask the sites about one book. With ``measure``, every route of every edition tried is asked."""
    title_words, family = question_of(book)
    if not title_words or not family:
        return Outcome("details_missing")
    if not isinstance(book.year, int) or isinstance(book.year, bool):
        return Outcome("no_year")
    asker.deadline = clock() + deadline_s
    found = asker.works(title_words, family)
    if found.status not in (ask.ANSWERED, ask.NONE):
        return Outcome(f"could_not_ask:{found.status}")

    passed_by = {"title": 0, "author": 0, "language": 0, "year": 0}
    by_author = [work for work in found.works if same_author(book.author, work)]
    passed_by["author"] = len(found.works) - len(by_author)         # works; the other three count editions
    listed: list[Edition] = []
    total = 0
    full = found.full or len(by_author) > MAX_WORKS_ASKED
    for work in by_author[:MAX_WORKS_ASKED]:
        listing = asker.editions_of(work)
        if listing.status not in (ask.ANSWERED, ask.NONE):           # a list that did not come is never empty
            return Outcome(f"could_not_ask:{listing.status}", works=len(found.works))
        listed.extend(listing.editions)
        total += len(listing.editions) if listing.total is None else listing.total
        full = full or listing.full
    matched: list[Edition] = []
    for edition in listed:
        if not same_title(book.title, edition):
            passed_by["title"] += 1
        elif not same_language(book.language, edition):
            passed_by["language"] += 1
        else:
            matched.append(edition)
    in_year = sorted((edition for edition in matched if edition.year == book.year),
                     key=lambda edition: (not edition.isbns, not edition.covers))
    passed_by["year"] = len(matched) - len(in_year)
    counts: dict[str, Any] = {"works": len(found.works), "listed": len(listed), "total": total, "list_full": full,
                              "matched": len(matched), "passed_by": passed_by}
    if not matched:
        return Outcome("none_found", **counts)
    if not in_year:
        distances = [abs(edition.year - book.year) for edition in matched if edition.year is not None]
        distance = min(distances) if distances else None
        return Outcome("year_differs", year_distance=distance, year_band=year_band(distance), **counts)

    tries: list[Try] = []
    chosen: tuple[Edition, str, Checked] | None = None
    failed = broken = False
    small: tuple[int, int] | None = None
    for number, edition in enumerate(in_year[:MAX_EDITIONS_TRIED], start=1):
        for route in ask.ROUTES:
            answer = asker.cover(edition, route)
            if answer.status != ask.ANSWERED:
                failed = failed or answer.status != ask.NONE
                tries.append(Try(number, route, answer.status))
                continue
            checked = cover_picture.check(answer.body)
            tries.append(Try(number, route, answer.status, checked.code, checked.source_size,
                             answer.body if measure else b""))
            if checked.ok:
                chosen = chosen or (edition, route, checked)
            elif checked.code == cover_picture.TOO_SMALL:
                size = checked.source_size or (0, 0)
                small = max(small or size, size, key=lambda pair: (max(pair), pair[0] * pair[1]))
            elif checked.code not in (cover_picture.LANDSCAPE, cover_picture.BLANK):
                broken = True               # not a picture, cut off, several frames, too large
            if chosen and not measure:
                break
        if chosen and not measure:
            break
    counts["tries"] = tuple(tries)
    if chosen:
        return Outcome("found", kind=KIND, edition=chosen[0], route=chosen[1], cover=chosen[2], **counts)
    if failed:
        return Outcome("could_not_ask:partial", **counts)
    if broken:
        return Outcome("could_not_ask:picture", **counts)
    if small:
        return Outcome("too_small", small=small, **counts)
    return Outcome("no_cover", **counts)


# ============================================================================== the rehearsal
def work_folder(cli: str | None) -> Path:
    override = cli or (os.environ.get(ENV_DIR) or "").strip()
    return Path(override) if override else llm_calllog.default_path().parent / "cover-change"


def _check_work_folder(work: Path) -> None:
    """Refuse a place where a fetched picture could be committed."""
    if any((folder / ".git").exists() for folder in (work, *work.parents)):
        raise Refused("work_dir_refused")


def load_set(path: Path) -> dict:
    """The rehearsal's queries and pass marks, checked strictly."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise Refused("no_set") from None
    except ValueError:
        raise Refused("bad_set") from None
    marks = data.get("pass_marks") if isinstance(data, dict) else None
    queries = data.get("queries") if isinstance(data, dict) else None
    sound = (isinstance(data, dict) and data.get("schema") == SET_SCHEMA and isinstance(marks, dict)
             and all(isinstance(marks.get(mark), int) and not isinstance(marks.get(mark), bool) for mark in MARKS)
             and marks.get("nonsense_must_end") == "none_found" and isinstance(queries, list) and queries)
    if not sound:
        raise Refused("bad_set")
    for query in queries:
        if not (isinstance(query, dict) and isinstance(query.get("id"), str) and _QUERY_ID.fullmatch(query["id"])
                and query.get("kind") in KINDS and all(isinstance(query.get(key), str) and query[key].strip()
                                                       for key in ("title", "author", "language"))
                and isinstance(query.get("year"), int) and not isinstance(query.get("year"), bool)):
            raise Refused("bad_set")
    ids = [query["id"] for query in queries]
    kinds = Counter(query["kind"] for query in queries)
    if len(set(ids)) != len(ids) or kinds["nonsense"] != 1 or not kinds["recent"]:
        raise Refused("bad_set")
    return data


def committed(path: Path) -> str | None:
    """The commit that holds this file exactly as it is on disk; None when there is none."""
    def git(*arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(path.parent), *arguments], capture_output=True, text=True,
                              timeout=60, check=False)

    try:
        if git("ls-files", "--error-unmatch", "--", path.name).returncode != 0:
            return None
        changed = git("status", "--porcelain", "--", path.name)
        if changed.returncode != 0 or changed.stdout.strip():
            return None
        commit = git("log", "-1", "--format=%H", "--", path.name).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return commit if re.fullmatch(r"[0-9a-f]{40,64}", commit) else None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, data: bytes) -> None:
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    part.replace(path)


def _next_run(records: Path) -> int:
    numbers = [int(match.group(1)) for match in map(_RUN_FILE.fullmatch, (p.name for p in records.glob("*.json")))
               if match]
    return max(numbers, default=0) + 1


def _query_record(query: Mapping, outcome: Outcome) -> dict[str, Any]:
    tiles = [f"{query['id']}.{one.edition}{ROUTE_LETTER[one.route]}" for one in outcome.tries]
    chosen = next((tile for tile, one in zip(tiles, outcome.tries) if one.picture == cover_picture.OK), None)
    return {
        "id": query["id"], "kind": query["kind"], "code": outcome.code, "year_band": outcome.year_band,
        "year_distance": outcome.year_distance, "works": outcome.works, "listed": outcome.listed,
        "total": outcome.total,
        "list_full": outcome.list_full, "matched": outcome.matched, "passed_by": outcome.passed_by,
        "chosen": chosen if outcome.code == "found" else None,
        "chosen_isbn": outcome.edition.isbns[0] if outcome.edition and outcome.edition.isbns else None,
        "chosen_year": outcome.edition.year if outcome.edition else None,
        "chosen_size": list(outcome.cover.size) if outcome.cover and outcome.cover.size else None,
        "small": list(outcome.small) if outcome.small else None,
        "tries": [{"tile": tile, "route": one.route, "status": one.status, "picture": one.picture,
                   "size": list(one.size) if one.size else None} for tile, one in zip(tiles, outcome.tries)],
    }


def rehearse(*, set_path: Path, records: Path, work_dir: Path, only: Sequence[str] = (),
             asker: Asker | None = None, is_committed: Callable[[Path], str | None] = committed,
             now: Callable[[], str] = _now) -> dict[str, Any]:
    """Run the set's queries against the sites, save what came, and write the run's record."""
    data = load_set(set_path)
    commit = is_committed(set_path)
    if commit is None:
        raise Refused("set_not_committed", EXIT_REFUSED)
    known = {query["id"] for query in data["queries"]}
    if any(one not in known for one in only) or len(set(only)) != len(only):
        raise Refused("unknown_id", EXIT_REFUSED)
    _check_work_folder(work_dir)
    queries = [query for query in data["queries"] if not only or query["id"] in only]
    records.mkdir(parents=True, exist_ok=True)
    run = _next_run(records)
    folder = work_dir / "rehearsal" / f"run-{run}"
    (folder / "pictures").mkdir(parents=True, exist_ok=False)
    asker = asker or Asker()
    tools = Path(__file__).resolve().parent
    record: dict[str, Any] = {
        "schema": RECORD_SCHEMA, "run": run, "partial": bool(only), "complete": False, "started": now(),
        "finished": None, "set_sha256": _sha256(set_path), "set_commit": commit,
        "code_sha256": {name: _sha256(tools / name) for name in
                        ("cover_lookup.py", "cover_lookup_ask.py", "cover_picture.py")},
        "client": ask.CLIENT_NAME, "floor": cover_picture.MIN_LONG_SIDE, "pace_s": ask.PACE_S, "queries": [],
    }
    rows: list[dict] = []
    try:
        for query in queries:
            outcome = look_up(Book(query["title"], query["author"], query["year"], query["language"]), asker,
                              measure=True)
            entry = _query_record(query, outcome)
            for one, tried in zip(entry["tries"], outcome.tries):
                shown = cover_picture.plain(tried.body) if tried.body else None
                if shown is not None:
                    _write(folder / "pictures" / f"{one['tile']}.jpg", shown)
                    rows.append({"id": one["tile"], "cover": f"pictures/{one['tile']}.jpg", "own": False})
            record["queries"].append(entry)
            logger.info("cover lookup rehearsal: %s ended %s", query["id"], outcome.code)
        record["complete"] = True
    finally:
        pages = cover_sheet_page.render_proofs(rows, folder, stem="pages/page") if rows else []
        record.update(finished=now(), requests=asker.requests, hosts=list(asker.hosts),
                      hosts_refused=list(asker.hosts_refused), pictures=len(rows), pages=len(pages))
        _write(records / f"rehearsal-{run}.json", (json.dumps(record, indent=1) + "\n").encode("utf-8"))
    codes = Counter(entry["code"] for entry in record["queries"])
    could_not = sum(count for code, count in codes.items() if code.startswith("could_not_ask"))
    return {"event": "cover_lookup_rehearsed", "run": run, "partial": bool(only), "queries": len(queries),
            "codes": dict(sorted(codes.items())), "requests": asker.requests, "hosts": list(asker.hosts),
            "hosts_refused": len(asker.hosts_refused), "pictures": len(rows), "pages": len(pages),
            "exit_code": EXIT_LOOK if could_not else EXIT_OK}


# ============================================================================== the verdict
def _read_json(path: Path, missing: str, bad: str, code: int) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        raise Refused(missing, EXIT_REFUSED) from None
    except ValueError:
        raise Refused(bad, code) from None
    if not isinstance(data, dict):
        raise Refused(bad, code)
    return data


def _is_yes_no(value: object) -> bool:
    return isinstance(value, Mapping) and all(isinstance(value.get(key), bool) for key in ("right_book", "actual_cover"))


def judge_run(record: Mapping, judged: Mapping[str, Mapping], marks: Mapping) -> dict[str, Any]:
    """Hold a full run against the pass marks: pass, fail, or could not assess."""
    queries = record["queries"]
    found = [query for query in queries if query["code"] == "found"]
    not_judged = sorted(query["id"] for query in found if not _is_yes_no(judged.get(query["id"])))
    wrong = sorted(query["id"] for query in found
                   if _is_yes_no(judged.get(query["id"])) and not judged[query["id"]]["right_book"])
    recent = [query for query in queries if query["kind"] == "recent"]
    good = [query["id"] for query in recent if query["code"] == "found" and _is_yes_no(judged.get(query["id"]))
            and judged[query["id"]]["right_book"] and judged[query["id"]]["actual_cover"]]
    recent_unasked = [query["id"] for query in recent if query["code"].startswith("could_not_ask")]
    nonsense = next(query for query in queries if query["kind"] == "nonsense")
    off_the_list = sorted(host for host in record.get("hosts", []) if not ask.allowed_host(host))
    under = len(good) < marks["recent_found_right_and_actual_at_least"]

    fails = []
    if len(wrong) > marks["wrong_accepts_at_most"]:
        fails.append("wrong_accept")
    if nonsense["code"] != "none_found" and not nonsense["code"].startswith("could_not_ask"):
        fails.append("nonsense_matched")
    if len(off_the_list) > marks["hosts_off_the_list_at_most"]:
        fails.append("host_off_the_list")
    if under and not recent_unasked and not not_judged:
        fails.append("under_the_mark")
    open_ends = []
    if not_judged:
        open_ends.append("not_judged")
    if nonsense["code"].startswith("could_not_ask"):
        open_ends.append("nonsense_not_asked")
    if under and recent_unasked:
        open_ends.append("recent_not_asked")
    verdict = "fail" if fails else "could_not_assess" if open_ends else "pass"
    return {"verdict": verdict, "reasons": fails + open_ends,
            "recent": {"queries": len(recent), "found": sum(query["code"] == "found" for query in recent),
                       "right_and_actual": len(good), "could_not_ask": len(recent_unasked)},
            "wrong_accepts": wrong, "not_judged": not_judged, "hosts_off_the_list": off_the_list}


def _tables(record: Mapping, judged: Mapping[str, Mapping], result: Mapping) -> str:
    """The run as two tables: what each kind of title ended in, and what each route gave."""
    columns = ("found", "too_small", "no_cover", "year_differs", "none_found")
    lines = [f"# Cover lookup rehearsal, run {record['run']}", "",
             f"Verdict: **{result['verdict']}**" + (f" ({', '.join(result['reasons'])})" if result["reasons"] else ""),
             "", f"Requests: {record.get('requests')}. Hosts contacted: {', '.join(record.get('hosts', [])) or 'none'}.",
             f"Addresses pointed to and not followed: {len(record.get('hosts_refused', []))}. "
             f"Floor: {record.get('floor')} px.", "",
             "| Kind | Queries | " + " | ".join(columns) + " | could not ask | found: right book | found: actual cover |",
             "|---|---|" + "---|" * (len(columns) + 3)]
    for kind in KINDS:
        mine = [query for query in record["queries"] if query["kind"] == kind]
        if not mine:
            continue
        codes = Counter(query["code"] for query in mine)
        looked = [judged[query["id"]] for query in mine if query["code"] == "found" and _is_yes_no(judged.get(query["id"]))]
        lines.append(f"| {kind} | {len(mine)} | " + " | ".join(str(codes[column]) for column in columns)
                     + f" | {sum(count for code, count in codes.items() if code.startswith('could_not_ask'))}"
                     + f" | {sum(one['right_book'] for one in looked)} | {sum(one['actual_cover'] for one in looked)} |")
    lines += ["", "| Route | Asked | A picture came | Passed the rule | Under the floor | No cover | Failed "
              "| Median long side | Largest long side |", "|---|---|---|---|---|---|---|---|---|"]
    tries = [one for query in record["queries"] for one in query["tries"]]
    for route in ask.ROUTES:
        mine = [one for one in tries if one["route"] == route]
        sides = [max(one["size"]) for one in mine if one["size"]]
        lines.append(
            f"| {route} | {len(mine)} | {sum(one['status'] == ask.ANSWERED for one in mine)} "
            f"| {sum(one['picture'] == cover_picture.OK for one in mine)} "
            f"| {sum(one['picture'] == cover_picture.TOO_SMALL for one in mine)} "
            f"| {sum(one['status'] == ask.NONE for one in mine)} "
            f"| {sum(one['status'] not in (ask.ANSWERED, ask.NONE) for one in mine)} "
            f"| {round(statistics.median(sides)) if sides else '-'} | {max(sides) if sides else '-'} |")
    return "\n".join(lines) + "\n"


def give_verdict(*, run: int, records: Path, set_path: Path) -> dict[str, Any]:
    """Read a run's record and the session's judgments, and say whether the pass marks hold."""
    record = _read_json(records / f"rehearsal-{run}.json", "no_run", "no_run", EXIT_REFUSED)
    if record.get("schema") != RECORD_SCHEMA or record.get("partial") or not record.get("complete"):
        raise Refused("not_a_full_run", EXIT_REFUSED)
    data = load_set(set_path)
    if _sha256(set_path) != record.get("set_sha256"):
        raise Refused("changed:set", EXIT_REFUSED)
    path = records / f"rehearsal-{run}-judged.json"
    judged: Mapping[str, Mapping] = {}
    if path.exists():
        answers = _read_json(path, "bad_judgments", "bad_judgments", EXIT_ERROR)
        judged = answers.get("judged")  # type: ignore[assignment]
        if answers.get("schema") != JUDGED_SCHEMA or answers.get("run") != run or not isinstance(judged, dict) \
                or not all(_is_yes_no(value) for value in judged.values()):
            raise Refused("bad_judgments")
    result = judge_run(record, judged, data["pass_marks"])
    _write(records / f"rehearsal-{run}.md", _tables(record, judged, result).encode("utf-8"))
    code = {"pass": EXIT_OK, "fail": EXIT_LOOK, "could_not_assess": EXIT_REFUSED}[result["verdict"]]
    return {"event": "cover_lookup_verdict", "run": run, **result, "exit_code": code}


# ============================================================================== the command
class _Parser(ExitCodeParser):
    def error(self, message: str) -> None:
        raise Refused("usage")              # argparse's message repeats the argument


def build_parser() -> _Parser:
    parser = _Parser(prog="cover_lookup.py", allow_abbrev=False,
                     description="Rehearse the published-cover lookup on invented queries (EB-496).")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    rehearsal = commands.add_parser("rehearse", allow_abbrev=False, help="run the set against the two book sites")
    rehearsal.add_argument("--only", nargs="+", default=[], metavar="ID",
                           help="a trial of these queries alone; such a run is never judged")
    rehearsal.add_argument("--work-dir", help=f"where the pictures go (default: {ENV_DIR}, else LOCALAPPDATA)")
    verdict = commands.add_parser("verdict", allow_abbrev=False, help="hold a full run against the pass marks")
    verdict.add_argument("--run", type=int, required=True)
    for command in (rehearsal, verdict):
        command.add_argument("--records", help="the tracked folder of the set and the records")
        command.add_argument("--set", dest="set_path", help=f"the set file (default: {SET_NAME} in the records folder)")
    return parser


def _emit(line: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()
    return line["exit_code"]


def _refuse(reason: str, code: int) -> int:
    return _emit({"event": "cover_lookup_refused", "reason": reason, "exit_code": code})


def main(argv: list[str] | None = None, *, asker: Asker | None = None,
         is_committed: Callable[[Path], str | None] = committed) -> int:
    try:
        args = build_parser().parse_args(argv)
        records = Path(args.records).resolve() if args.records else RECORDS
        set_path = Path(args.set_path).resolve() if args.set_path else records / SET_NAME
        if args.command == "verdict":
            return _emit(give_verdict(run=args.run, records=records, set_path=set_path))
        work = work_folder(args.work_dir).resolve()
        return _emit(rehearse(set_path=set_path, records=records, work_dir=work, only=args.only, asker=asker,
                              is_committed=is_committed))
    except Refused as exc:
        return _refuse(exc.reason, exc.code)
    except KeyboardInterrupt:               # stopped by hand: still one line, and no traceback
        logger.error("cover lookup stopped: interrupted")
        return _refuse("interrupted", EXIT_ERROR)
    except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a title or an address
        logger.error("cover lookup stopped: %s", type(exc).__name__)
        return _refuse("error", EXIT_ERROR)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    sys.exit(main())
