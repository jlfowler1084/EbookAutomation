"""The published-cover lookup: our match rule, its outcomes, and a rehearsal that measures it (EB-496).

``cover_lookup_ask.py`` asks the two book sites; everything that is ours is here. Open Library lists a
book as a work with its editions: the author is the work's, and the title, the language and the year
are each edition's.

**The match errs towards "none".** An edition is the book's when:

* every family name of the book's authors is the family name of one of its work's authors;
* the title has the same words after folding case, accents and punctuation. A subtitle may be missing
  on one side; where both sides have one, the two agree: the same, or one begins with the other's
  three words or more, a leading article not counted. A title written together with its subtitle
  matches only the same words. An edition is not the book when its subtitle makes it a guide to the
  book, notes on it or a summary of it (``_ABOUT_THE_BOOK``) and the book's own title says no such
  thing;
* its languages, where the site gives any, have the book's among them;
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

The search is asked for the first six words of the main title. When it lists no work it is asked
again with half of them, down to two: a title written without its colon has its subtitle's words in
it, and the site then knows no work for them.

The editions of at most two works are listed for a book, and at most three editions are tried, in the
order the site gave them, those with an ISBN first (Google's cover goes by it), then those with a
cover id. Of the covers that pass, the largest is taken, and the trying ends with the first of
``ENOUGH_LONG_SIDE`` px or more. Open Library's large size is its original made smaller, so it is
asked for only where the original is no cover.

**The rehearsal** (``rehearse``, then ``verdict``) runs a tracked set of invented queries against the
real sites before any real title is sent. The set and its pass marks are committed before the first
run; a run from an uncommitted set is refused.

* ``rehearse`` writes the run's record, ``rehearsal-N.json``, into the tracked records folder: codes,
  counts, sizes and hosts. Its pictures stay in the work folder, under ``rehearsal\\run-N\\``
  (``%LOCALAPPDATA%\\EbookAutomation\\cover-change\\``): ``pictures\\<tile>.jpg`` for each picture that
  came, and ``pages\\page-NN.png``, contact pages of them all. A tile is a query's id, the number of
  the edition tried and the route's letter (``r07.1G``); a found query's ``chosen`` names its tile.
* The session looks at the chosen tiles on the pages and writes ``rehearsal-N-judged.json`` beside
  the record: ``{"schema": "cover-lookup-rehearsal-judged/1", "run": N, "judged": {"<id>":
  {"right_book": true, "actual_cover": false}, ...}}``, one entry for each query that ended ``found``.
* ``verdict --run N`` holds the run against the set's pass marks and writes ``rehearsal-N.md``. It
  judges a run only with the code that made it: after a change to this file, to
  ``cover_lookup_ask.py`` or to ``cover_picture.py`` the answer is ``changed:code``, and the tables
  written before stand.

Stdout is one JSON line of counts, ids and fixed codes. Nothing printed or logged holds a title or an
author.

Exit codes: 0 done (``verdict``: pass); 1 look (``rehearse``: a query could not be asked; ``verdict``:
fail); 2 refused or could not assess (``set_not_committed``, ``unknown_id``, ``no_run``,
``not_a_full_run``, ``changed:set``, ``changed:code``; ``verdict``: could not assess); 3 usage,
config or infrastructure (``usage``, ``no_set``, ``bad_set``, ``no_git``, ``bad_run``,
``bad_judgments``, ``work_dir_refused``, ``pages_failed``, ``interrupted``, ``error``). A run that
stopped (``interrupted``, ``error``, ``pages_failed``) has written its record, and its line says
which ``run`` it was.
"""
from __future__ import annotations

import argparse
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
MIN_QUESTION_WORDS = 2
"""A search that listed no work is asked again with half its title words, down to this many."""
ENOUGH_LONG_SIDE = 1_000
"""A cover that passes and is this long on its long side ends the trying: no edition after it is asked."""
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

TOOLS = ("cover_lookup.py", "cover_lookup_ask.py", "cover_picture.py")
"""The files whose digests a run records: what asks, what matches, and what judges a picture."""

_ARTICLES = ("the", "a", "an")
_ABOUT_THE_BOOK = frozenset({"guide", "guides", "guidebook", "notes", "summary", "summaries", "analysis", "analyses",
                             "companion", "workbook", "solutions", "instructor", "instructors", "teachers",
                             "sparknotes", "cliffsnotes", "maxnotes", "supersummary"})
"""A subtitle with one of these words makes an edition a book about the book: a study guide, notes, a
summary, a solutions manual. Whole words only. It costs the book whose own subtitle has such a word
("A Field Guide") and whose Kindle file gives the main title alone: the match errs towards "none".
"Commentary" is not among them: that is a kind of book of its own."""
_VOLUME = re.compile(r"(?:^| )vol(?:ume)? (?:\d+|[ivxl]+|one|two|three|four|five|six|seven|eight|nine|ten)(?: |$)")
_SIGNED = re.compile(r"\b([^\W\d_])(\+\+|#)")         # C++, C#: the sign is part of the word
_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md"})
_SUFFIX_PAIRS = frozenset({("ph", "d"), ("m", "d")})    # "Ph.D." and "M.D.", as their words come out
_APOSTROPHES = "'\u2019\u2018\u02bc`"
_TITLE_BREAK = re.compile(r"\s*[:;]\s+|\s+[-\u2013\u2014]\s+")
_AUTHOR_BREAK = re.compile(r"\s*(?:&|;|\band\b)\s*", re.IGNORECASE)
_LETTERS = re.compile(r"[^\W_]+")
_BETWEEN_WORDS = re.compile(r"[^\w'\-]|_")
_QUERY_ID = re.compile(r"[a-z]\d{2}")
_RUN_FILE = re.compile(r"rehearsal-(\d+)\.json")
_RUN_FOLDER = re.compile(r"run-(\d+)")
_THREE_LETTERS = {"eng": "en", "deu": "de", "ger": "de", "fra": "fr", "fre": "fr", "spa": "es", "ita": "it",
                  "lat": "la", "nld": "nl", "dut": "nl", "por": "pt", "rus": "ru", "ell": "el", "gre": "el",
                  "heb": "he", "ara": "ar", "zho": "zh", "chi": "zh", "jpn": "ja", "pol": "pl", "swe": "sv",
                  "dan": "da", "nor": "no", "ces": "cs", "cze": "cs", "hun": "hu", "tur": "tr", "kor": "ko",
                  "fin": "fi", "ukr": "uk", "cat": "ca", "ron": "ro", "rum": "ro", "bul": "bg", "hrv": "hr",
                  "srp": "sr", "slk": "sk", "slo": "sk", "slv": "sl", "lit": "lt", "lav": "lv", "est": "et",
                  "isl": "is", "ice": "is", "gle": "ga", "cym": "cy", "wel": "cy", "eus": "eu", "baq": "eu",
                  "glg": "gl", "afr": "af", "yid": "yi", "hye": "hy", "arm": "hy", "kat": "ka", "geo": "ka",
                  "fas": "fa", "per": "fa", "hin": "hi", "ben": "bn", "tam": "ta", "urd": "ur", "tha": "th",
                  "vie": "vi", "ind": "id", "msa": "ms", "may": "ms", "swa": "sw", "san": "sa"}
"""The three-letter codes Open Library writes, as the two letters a book's own language has."""
_NO_LANGUAGE = frozenset({"", "und", "zxx", "mul"})


class Refused(Exception):
    """The command stops. ``reason`` is a fixed code; ``fields`` go into its line (the run it was)."""

    def __init__(self, reason: str, code: int = EXIT_ERROR, **fields: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.fields = fields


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
    tried: int | None = None                # which of the editions tried it was (from 1)
    year_distance: int | None = None
    year_band: str | None = None
    small: tuple[int, int] | None = None
    searches: int = 0                       # how often the search was asked: more than once with fewer words
    works: int = 0                          # works the search listed
    listed: int = 0                         # editions listed of the works by the book's author
    total: int | None = None
    list_full: bool = False
    matched: int = 0
    passed_by: dict[str, int] = field(default_factory=dict)
    tries: tuple[Try, ...] = ()


# ============================================================================== the match
def _one_line(text: str) -> str:
    """A text as single spaces and no longer than a title is: the breaks below are then cheap to find."""
    return " ".join(text.split())[:ask.MAX_TEXT]


def fold(text: str) -> tuple[str, ...]:
    """The words of a text without case, accents or punctuation; "&" is "and", and C, C++ and C# are three words."""
    plain = "".join(sign for sign in unicodedata.normalize("NFKD", text) if not unicodedata.combining(sign))
    plain = plain.casefold().replace("&", " and ")
    plain = _SIGNED.sub(lambda found: found[1] + ("sharp" if found[2] == "#" else "plusplus"), plain)
    for sign in _APOSTROPHES:
        plain = plain.replace(sign, "")
    return tuple(_LETTERS.findall(plain))


def _without_article(words: tuple[str, ...]) -> tuple[str, ...]:
    return words[1:] if len(words) > 1 and words[0] in _ARTICLES else words


def _title_parts(title: str, subtitle: str | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The words of the main title, without a leading article, and those of the subtitle."""
    pieces = _TITLE_BREAK.split(_one_line(title), maxsplit=1)
    after = fold(pieces[1]) if len(pieces) > 1 else ()
    return _without_article(fold(pieces[0])), after + (fold(subtitle) if subtitle else ())


def _names_a_guide(words: Sequence[str]) -> bool:
    return not _ABOUT_THE_BOOK.isdisjoint(words)


def _names_a_volume(words: Sequence[str]) -> bool:
    return _VOLUME.search(" ".join(words)) is not None


def _subtitles_agree(one: tuple[str, ...], other: tuple[str, ...]) -> bool:
    """The same words, or one begins with the other's three words or more and goes on without a guide's word
    and without a volume's number.

    A leading article counts for nothing: "A Short History" is two words, and "A Short History Study
    Guide" does not begin with enough of them.
    """
    start, whole = sorted((_without_article(one), _without_article(other)), key=len)
    if start == whole:
        return True
    more = whole[len(start):]
    return len(start) >= 3 and whole[:len(start)] == start and not _names_a_guide(more) and not _names_a_volume(more)


def same_title(book_title: str, edition: Edition) -> bool:
    """Whether an edition has the book's title."""
    main, sub = _title_parts(book_title)
    its_main, its_sub = _title_parts(edition.title, edition.subtitle)
    if not main or not its_main:
        return False
    if main != its_main:
        return main + sub == its_main + its_sub      # the same words, the break elsewhere or missing
    if sub and its_sub:
        return _subtitles_agree(sub, its_sub)
    # A subtitle on one side only: not a guide to the book, and not one volume where the other side says of none.
    return not _names_a_guide(its_sub) and not _names_a_volume(sub or its_sub)


def _without_suffixes(words: Sequence[str]) -> list[str]:
    """A name's words without what stands behind the name: Jr, III, PhD, and "Ph.D." as two words."""
    kept = list(words)
    while kept:
        if kept[-1] in _SUFFIXES:
            kept.pop()
        elif tuple(kept[-2:]) in _SUFFIX_PAIRS:
            del kept[-2:]
        else:
            break
    return kept


def _family_first(name: str) -> tuple[str, str] | None:
    """The two sides of "Family, Given"; None for a name written the other way ("Given Family, Jr.")."""
    before, comma, after = name.partition(",")
    return (before, after) if comma and _without_suffixes(fold(after)) else None


def _name_words(name: str) -> tuple[str, ...]:
    """A person's name as words with the family name last, whichever way round it was written."""
    sides = _family_first(name)
    words = [*fold(sides[1]), *fold(sides[0])] if sides else fold(name.partition(",")[0])
    return tuple(_without_suffixes(words))


def _family(name: str) -> tuple[str, ...]:
    """The family name of one author: the last word, or all that stands before a comma."""
    sides = _family_first(name)
    return tuple(_without_suffixes(fold(sides[0]))) if sides else _name_words(name)[-1:]


def _authors(field_text: str) -> list[str]:
    return [name for name in _AUTHOR_BREAK.split(_one_line(field_text)) if fold(name)]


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
    """False only when the book's language is known and the edition names languages, none of them the book's."""
    ours = _language(book_language)
    theirs = {code for code in map(_language, edition.languages) if code is not None}
    return ours is None or not theirs or ours in theirs


def year_band(distance: int | None) -> str:
    """How far the nearest edition's year lay: 1, 2 to 5, more; or no edition had a date."""
    if distance is None:
        return "no_date"
    return "1" if distance <= 1 else "2_to_5" if distance <= 5 else "more"


def small_band(size: tuple[int, int]) -> str:
    """How long the largest cover under the floor was on its long side: under 300 px, or its hundred."""
    hundred = max(size) // 100 * 100
    return "under_300" if hundred < 300 else f"{hundred}_to_{hundred + 99}"


def _extent(cover: Checked) -> tuple[int, int]:
    """How large a cover that passed is: by its long side, then by its area."""
    width, height = cover.size or (0, 0)
    return max(width, height), width * height


def _question_words(text: str) -> list[str]:
    """The words of a text as they are asked: small letters, with ' and - inside, and nothing else.

    A point goes ("J.R.R." is one word); any other sign stands between two words ("Either/Or" is
    two). Only a word the asking module takes is kept, so what is counted here is what is sent.
    """
    for sign in _APOSTROPHES:
        text = text.replace(sign, "'")
    text = unicodedata.normalize("NFC", text.replace(".", "").casefold())
    text = "".join(sign for sign in text if not unicodedata.combining(sign))     # "İ" in small letters leaves one
    words = (word.strip("'-") for word in _BETWEEN_WORDS.sub(" ", text).split())
    return [word for word in words if ask.askable(word)]


def question_of(book: Book) -> tuple[list[str], list[str]]:
    """What is asked: the words of the main title, and the first author's family name."""
    title = _question_words(_TITLE_BREAK.split(_one_line(book.title), maxsplit=1)[0])
    if len(title) > 1 and title[0] in _ARTICLES:
        title = title[1:]
    for name in _authors(book.author):
        sides = _family_first(name)
        words = _without_suffixes(_question_words(sides[0] if sides else name.partition(",")[0]))
        family = words if sides else words[-1:]
        if family:
            return title, family
    return title, []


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
    words = title_words[:ask.MAX_QUESTION_WORDS]
    found = asker.works(words, family)
    searches = 1
    while found.status == ask.NONE and len(words) > MIN_QUESTION_WORDS:     # no work at all: fewer words
        words = words[:(len(words) + 1) // 2]
        found = asker.works(words, family)
        searches += 1
    if found.status not in (ask.ANSWERED, ask.NONE):
        return Outcome(f"could_not_ask:{found.status}", searches=searches)

    passed_by = {"title": 0, "author": 0, "language": 0, "year": 0}
    by_author = [work for work in found.works if same_author(book.author, work)]
    passed_by["author"] = len(found.works) - len(by_author)         # works; the other three count editions
    listed: list[Edition] = []
    total = 0
    full = found.full or len(by_author) > MAX_WORKS_ASKED
    for work in by_author[:MAX_WORKS_ASKED]:
        listing = asker.editions_of(work)
        if listing.status not in (ask.ANSWERED, ask.NONE):           # a list that did not come is never empty
            return Outcome(f"could_not_ask:{listing.status}", works=len(found.works), searches=searches)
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
    counts: dict[str, Any] = {"searches": searches, "works": len(found.works), "listed": len(listed), "total": total,
                              "list_full": full, "matched": len(matched), "passed_by": passed_by}
    if not matched:
        return Outcome("none_found", **counts)
    if not in_year:
        distances = [abs(edition.year - book.year) for edition in matched if edition.year is not None]
        distance = min(distances) if distances else None
        return Outcome("year_differs", year_distance=distance, year_band=year_band(distance), **counts)

    tries: list[Try] = []

    def ask_for(number: int, edition: Edition, route: str) -> tuple[str, Checked | None]:
        answer = asker.cover(edition, route)
        checked = cover_picture.check(answer.body) if answer.status == ask.ANSWERED else None
        tries.append(Try(number, route, answer.status, checked.code, checked.source_size, answer.body if measure else b"")
                     if checked else Try(number, route, answer.status))
        return answer.status, checked

    editions = list(enumerate(in_year[:MAX_EDITIONS_TRIED], start=1))
    chosen: tuple[int, Edition, str, Checked] | None = None
    enough = failed = broken = False
    small: tuple[int, int] | None = None
    for number, edition in editions:
        original_passed = False
        for route in ask.ROUTES:
            if route == ask.OPEN_LIBRARY_LARGE and original_passed:
                continue                    # it is the original, made smaller
            status, checked = ask_for(number, edition, route)
            if checked is None:
                failed = failed or status != ask.NONE
            elif checked.ok:
                original_passed = original_passed or route == ask.OPEN_LIBRARY_ORIGINAL
                if chosen is None or _extent(checked) > _extent(chosen[3]):
                    chosen = (number, edition, route, checked)
                enough = _extent(checked)[0] >= ENOUGH_LONG_SIDE
            elif checked.code == cover_picture.TOO_SMALL:
                size = checked.source_size or (0, 0)
                small = max(small or size, size, key=lambda pair: (max(pair), pair[0] * pair[1]))
            elif checked.code not in (cover_picture.LANDSCAPE, cover_picture.BLANK):
                broken = True               # not a picture, cut off, several frames, too large
            if enough:
                break
        if enough:
            break
    if measure:
        # The rest is asked once all is decided: it is written down, and it takes no time from the decision.
        asked = {(one.edition, one.route) for one in tries}
        for number, edition in editions:
            for route in ask.ROUTES:
                if (number, route) not in asked:
                    ask_for(number, edition, route)
        tries.sort(key=lambda one: (one.edition, ask.ROUTES.index(one.route)))
    counts["tries"] = tuple(tries)
    if chosen:
        return Outcome("found", kind=KIND, tried=chosen[0], edition=chosen[1], route=chosen[2], cover=chosen[3],
                       **counts)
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
        raise Refused("no_git") from None       # git did not run: whether the set is committed is not known
    return commit if re.fullmatch(r"[0-9a-f]{40,64}", commit) else None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, data: bytes) -> None:
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    part.replace(path)


def _code_digests() -> dict[str, str]:
    tools = Path(__file__).resolve().parent
    return {name: _sha256(tools / name) for name in TOOLS}


def _next_run(records: Path, work: Path) -> int:
    """One more than the last run that left a record or a folder. A run that was killed left only its folder."""
    names = [(_RUN_FILE, path.name) for path in records.glob("*.json")]
    if (work / "rehearsal").is_dir():
        names += [(_RUN_FOLDER, path.name) for path in (work / "rehearsal").iterdir()]
    numbers = [int(match.group(1)) for match in (shape.fullmatch(name) for shape, name in names) if match]
    return max(numbers, default=0) + 1


def _query_record(query: Mapping, outcome: Outcome) -> dict[str, Any]:
    tiles = [f"{query['id']}.{one.edition}{ROUTE_LETTER[one.route]}" for one in outcome.tries]
    chosen = (f"{query['id']}.{outcome.tried}{ROUTE_LETTER[outcome.route]}"
              if outcome.code == "found" and outcome.tried and outcome.route else None)
    return {
        "id": query["id"], "kind": query["kind"], "code": outcome.code, "year_band": outcome.year_band,
        "year_distance": outcome.year_distance, "searches": outcome.searches, "works": outcome.works,
        "listed": outcome.listed, "total": outcome.total,
        "list_full": outcome.list_full, "matched": outcome.matched, "passed_by": outcome.passed_by,
        "chosen": chosen,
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
    run = _next_run(records, work_dir)
    folder = work_dir / "rehearsal" / f"run-{run}"
    (folder / "pictures").mkdir(parents=True, exist_ok=False)
    asker = asker or Asker()
    record: dict[str, Any] = {
        "schema": RECORD_SCHEMA, "run": run, "partial": bool(only), "complete": False, "started": now(),
        "finished": None, "set_sha256": _sha256(set_path), "set_commit": commit, "code_sha256": _code_digests(),
        "client": ask.CLIENT_NAME, "floor": cover_picture.MIN_LONG_SIDE, "pace_s": ask.PACE_S, "queries": [],
    }
    rows: list[dict] = []
    stopped: str | None = None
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
    except KeyboardInterrupt:               # stopped by hand: what was asked is still written down
        logger.error("cover lookup rehearsal stopped: interrupted")
        stopped = "interrupted"
    except Exception as exc:  # noqa: BLE001 - the class only: a message can hold a title or an address
        logger.error("cover lookup rehearsal stopped: %s", type(exc).__name__)
        stopped = "error"
    pages: list[dict] = []
    try:
        pages = cover_sheet_page.render_proofs(rows, folder, stem="pages/page") if rows else []
    except Exception as exc:  # noqa: BLE001 - the record is written whatever became of its pages
        logger.error("cover lookup rehearsal: the pages were not written: %s", type(exc).__name__)
        stopped = stopped or "pages_failed"
    record.update(finished=now(), requests=asker.requests, hosts=list(asker.hosts),
                  hosts_refused=list(asker.hosts_refused), pictures=len(rows), pages=len(pages))
    _write(records / f"rehearsal-{run}.json", (json.dumps(record, indent=1) + "\n").encode("utf-8"))
    if stopped:
        raise Refused(stopped, EXIT_ERROR, run=run)
    codes = Counter(entry["code"] for entry in record["queries"])
    could_not = sum(count for code, count in codes.items() if code.startswith("could_not_ask"))
    return {"event": "cover_lookup_rehearsed", "run": run, "partial": bool(only), "queries": len(queries),
            "codes": dict(sorted(codes.items())), "requests": asker.requests, "hosts": list(asker.hosts),
            "hosts_refused": len(asker.hosts_refused), "pictures": len(rows), "pages": len(pages),
            "exit_code": EXIT_LOOK if could_not else EXIT_OK}


# ============================================================================== the verdict
def _read_json(path: Path, missing: Refused, bad: Refused) -> dict:
    """A JSON object from a file, with or without a byte order mark: ``missing`` or ``bad`` otherwise."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise missing from None
    except (OSError, ValueError, RecursionError):       # cannot be opened, is not UTF-8, is not JSON
        raise bad from None
    if not isinstance(data, dict):
        raise bad
    return data


def _is_a_record(record: Mapping) -> bool:
    """Whether a run's record holds what the verdict reads, in the shape it reads it."""
    def a_try(one: object) -> bool:
        return (isinstance(one, dict) and one.get("route") in ask.ROUTES and isinstance(one.get("status"), str)
                and isinstance(one.get("picture"), (str, type(None)))
                and (one.get("size") is None or (isinstance(one["size"], list) and len(one["size"]) == 2
                                                 and all(isinstance(side, int) for side in one["size"]))))

    queries = record.get("queries")
    return (record.get("schema") == RECORD_SCHEMA and isinstance(record.get("run"), int)
            and isinstance(queries, list)
            and all(isinstance(query, dict) and isinstance(query.get("id"), str) and query.get("kind") in KINDS
                    and isinstance(query.get("code"), str) and isinstance(query.get("tries"), list)
                    and all(map(a_try, query["tries"])) for query in queries)
            and all(isinstance(record.get(key, []), list) for key in ("hosts", "hosts_refused"))
            and all(isinstance(host, str) for host in record.get("hosts", [])))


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
    # A trap or a variant that could not be asked has not shown that it is given no wrong cover.
    unasked = {kind: sorted(query["id"] for query in queries
                            if query["kind"] == kind and query["code"].startswith("could_not_ask"))
               for kind in ("trap", "variant")}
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
    open_ends += [f"{kind}_not_asked" for kind, ids in unasked.items() if ids]
    verdict = "fail" if fails else "could_not_assess" if open_ends else "pass"
    return {"verdict": verdict, "reasons": fails + open_ends,
            "recent": {"queries": len(recent), "found": sum(query["code"] == "found" for query in recent),
                       "right_and_actual": len(good), "could_not_ask": len(recent_unasked)},
            "wrong_accepts": wrong, "not_judged": not_judged, "not_asked": sorted(unasked["trap"] + unasked["variant"]),
            "hosts_off_the_list": off_the_list}


def _tables(record: Mapping, judged: Mapping[str, Mapping], result: Mapping) -> str:
    """The run as two tables: what each kind of title ended in, and what each route gave."""
    columns = ("found", "too_small", "no_cover", "year_differs", "none_found")
    lines = [f"# Cover lookup rehearsal, run {record['run']}", "",
             f"Verdict: **{result['verdict']}**" + (f" ({', '.join(result['reasons'])})" if result["reasons"] else ""),
             "", f"Requests: {record.get('requests')}. Hosts contacted: {', '.join(record.get('hosts', [])) or 'none'}.",
             f"Addresses pointed to and not followed: {len(record.get('hosts_refused', []))}. "
             f"Floor: {record.get('floor')} px. Queries whose search was asked again with fewer words: "
             f"{sum(isinstance(query.get('searches'), int) and query['searches'] > 1 for query in record['queries'])}.",
             "",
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
    record = _read_json(records / f"rehearsal-{run}.json", Refused("no_run", EXIT_REFUSED), Refused("bad_run"))
    if not _is_a_record(record):
        raise Refused("bad_run")
    if record.get("partial") or not record.get("complete"):
        raise Refused("not_a_full_run", EXIT_REFUSED)
    if sum(query["kind"] == "nonsense" for query in record["queries"]) != 1:
        raise Refused("bad_run")            # a full run has asked the set's one nonsense title
    data = load_set(set_path)
    if _sha256(set_path) != record.get("set_sha256"):
        raise Refused("changed:set", EXIT_REFUSED)
    if _code_digests() != record.get("code_sha256"):
        raise Refused("changed:code", EXIT_REFUSED)         # judged only by the code that made the run
    path = records / f"rehearsal-{run}-judged.json"
    judged: Mapping[str, Mapping] = {}
    if path.exists():
        answers = _read_json(path, Refused("bad_judgments"), Refused("bad_judgments"))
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
    parser = _Parser(
        prog="cover_lookup.py", allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Rehearse the published-cover lookup on invented queries (EB-496).",
        epilog="rehearse writes rehearsal-N.json into the records folder, and into the work folder\n"
               "rehearsal\\run-N\\pictures\\<tile>.jpg and rehearsal\\run-N\\pages\\page-NN.png. A tile is\n"
               "the query's id, the edition tried and the route's letter (r07.1G); \"chosen\" in the record\n"
               "names the tile of a found query.\n\n"
               "Before verdict, write rehearsal-N-judged.json beside the record:\n"
               '  {"schema": "cover-lookup-rehearsal-judged/1", "run": N,\n'
               '   "judged": {"r07": {"right_book": true, "actual_cover": true}, ...}}\n'
               "with one entry for each query that ended found. verdict writes rehearsal-N.md.\n\n"
               "Stdout is one JSON line of counts, ids and fixed codes. Exit codes: 0 done (verdict: pass);\n"
               "1 look (a query could not be asked; verdict: fail); 2 refused or could not assess;\n"
               "3 usage, config or infrastructure. Every request of rehearse goes to the real book sites.")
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


def _refuse(reason: str, code: int, **fields: Any) -> int:
    return _emit({"event": "cover_lookup_refused", "reason": reason, **fields, "exit_code": code})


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
        return _refuse(exc.reason, exc.code, **exc.fields)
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
