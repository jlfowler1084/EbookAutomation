"""The requests of the published-cover lookup, and nothing else (EB-496, stage 2; R4, R5, R19).

Three questions go out, all to book sites, all asked directly (Joe, 2026-12-24):

* :meth:`Asker.works`: the works Open Library finds for a title's words and an author's family name.
* :meth:`Asker.editions_of`: the editions Open Library lists for one work, each with its own title,
  year, languages, ISBNs and cover ids. They come a hundred to a page, and at most
  ``MAX_EDITION_PAGES`` pages of a work are asked for.
* :meth:`Asker.cover`: the cover of one edition by one route: Google Books by the edition's ISBN (its
  Dynamic Links answer names the volume, whose front cover is then asked for), or Open Library by the
  edition's cover id (the original, or the large size).

Google Books' own list of editions is not asked. Without a key its API answers every request
"quota exceeded" (a daily quota of 0 for requests without one; found 2026-12-24), and this lookup
sends no key.

Every request ends in exactly one status: ``answered``, a clean ``none`` (an empty list; a 404 for a
cover; an ISBN Google does not know; Google's own "no image" picture), or a failure code
(``FAILURES``). A failure is never reported as "none": a throttled lookup would otherwise look like
a book that no site knows. Only a whole answer is a "none": one without its list, with a list of
which nothing can be read, with something else in place of what was asked, or one that stopped
before the length it announced, is a failure.

* Only ``https``, only a host on the list (:func:`allowed_host`), no key, no contact address, and a
  client name that says nothing of this project or its user.
* Redirects are followed here, one step at a time, and only to a host on the list. Every host that
  was contacted is written down (``Asker.hosts``), and every address that was pointed to and not
  followed (``Asker.hosts_refused``).
* An answer is read up to its byte limit and no further. Nothing is asked twice in a run, but for a
  request that a book's time limit stopped: the next book may ask it.
* The pace is one request in 1.1 s, whatever the host: Open Library asks clients that do not give a
  contact address for no more than one request a second.

The function that sends is handed in. The tests hand in a stand-in, so none of them opens a
connection; the real services are covered by the rehearsal alone (``cover_lookup.py rehearse``).

Nothing here prints or logs, and no exception's text is passed on: it could hold an address.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass

CLIENT_NAME = "cover-lookup/1.0"
"""Sent as the client's name. It names no project, no person and no address."""

LIST_HOST = "openlibrary.org"
OPEN_LIBRARY_COVER_HOST = "covers.openlibrary.org"
GOOGLE_HOST = "books.google.com"
ARCHIVE_HOST = "archive.org"
"""The Internet Archive, whose storage hosts (``ia600000.us.archive.org`` and the like) Open Library
hands a cover request on to."""

MAX_WORKS_LISTED = 5                # works asked for in one search
MAX_EDITIONS_LISTED = 100           # editions asked for on one page of a work's list
MAX_EDITION_PAGES = 5               # pages asked for of one work: each is a request
LIST_BYTES = 8 * 1024 * 1024
COVER_BYTES = 25 * 1024 * 1024
REQUEST_TIMEOUT_S = 20.0
PACE_S = 1.1                        # Open Library: one request a second for a client without a contact address
MAX_REDIRECTS = 4
MAX_QUESTION_WORDS = 6
MAX_TEXT = 500                      # letters kept of a title or a name a site gives

ANSWERED = "answered"
NONE = "none"
FAILURES = ("timeout", "no_connection", "refused", "throttled", "server", "unreadable", "host", "too_large")

GOOGLE = "google"
OPEN_LIBRARY_ORIGINAL = "openlibrary_original"
OPEN_LIBRARY_LARGE = "openlibrary_large"
ROUTES = (GOOGLE, OPEN_LIBRARY_ORIGINAL, OPEN_LIBRARY_LARGE)
"""In the order they are tried: the largest pictures first. Open Library's large size is its original
made smaller (500 px at most), so it comes last."""

NO_IMAGE_DIGESTS = frozenset({"0de4383ebad0adad5eeb8975cd796657", "a64fa89d7ebc97075c1d363fc5fea71f"})
"""MD5 of the pictures Google Books sends in place of a cover it does not have ("image not
available"), as Calibre's Google plugin knows them. A fingerprint, not a safeguard."""

_WORK_FIELDS = "key,title,subtitle,author_name,edition_count"
_REDIRECTS = (301, 302, 303, 307, 308)
_WORD = re.compile(r"\w[\w'\-]*")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.\-]*[a-z0-9])?")
_YEAR = re.compile(r"(?<!\d)(1[4-9]\d\d|20\d\d)(?!\d)")
_WORK_ID = re.compile(r"OL\d{1,12}W")
_WORK_KEY = re.compile(r"/works/(OL\d{1,12}W)")
_EDITION_KEY = re.compile(r"/books/(OL\d{1,12}M)")
_LANGUAGE_KEY = re.compile(r"/languages/([a-z]{2,3})")
_GOOGLE_ID = re.compile(r"[A-Za-z0-9_\-]{1,40}")
_ISBN = {"isbn_13": re.compile(r"97[89]\d{10}"), "isbn_10": re.compile(r"\d{9}[\dX]")}


class AskFailed(Exception):
    """What a sending function raises when no answer came: ``timeout`` or ``no_connection``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _OutOfTime(Exception):
    """A book's time ran out before a request, or cut it short. Not an answer to keep for the next book."""


@dataclass(frozen=True)
class Reply:
    """One answer of a server to one GET, as it came: nothing followed, nothing judged."""

    status: int
    location: str | None = None
    body: bytes = b""
    cut_off: bool = False           # there was more than the byte limit


@dataclass(frozen=True)
class Answer:
    """How one question ended: ``answered`` with its bytes, a clean ``none``, or a failure code."""

    status: str
    body: bytes = b""

    @property
    def clean(self) -> bool:
        """Whether the service answered: with something, or with "there is none"."""
        return self.status in (ANSWERED, NONE)


@dataclass(frozen=True)
class Work:
    """One work as Open Library's search lists it: a book in all its editions."""

    id: str                         # OL123W
    title: str
    subtitle: str | None = None
    authors: tuple[str, ...] = ()
    editions: int | None = None     # how many editions Open Library counts


@dataclass(frozen=True)
class Works:
    """The works for one title and author. ``full``: the site found more than it listed."""

    status: str
    works: tuple[Work, ...] = ()
    total: int | None = None
    full: bool = False


@dataclass(frozen=True)
class Edition:
    """One edition as Open Library lists it. Its authors are its work's."""

    id: str | None                  # OL123M
    title: str
    subtitle: str | None = None
    authors: tuple[str, ...] = ()
    year: int | None = None
    languages: tuple[str, ...] = ()     # as the site writes them ("eng"), each once and in order
    isbns: tuple[str, ...] = ()     # ISBN-13 first
    covers: tuple[int, ...] = ()    # Open Library's cover ids


@dataclass(frozen=True)
class Listing:
    """The editions of one work. ``full``: the work has more than were seen on the pages asked for."""

    status: str
    editions: tuple[Edition, ...] = ()
    total: int | None = None
    full: bool = False


Send = Callable[[str, float, int], Reply]


def allowed_host(host: str) -> bool:
    """Whether a host is on the list: Open Library's two, Google Books, the Internet Archive."""
    host = host.lower().rstrip(".")
    return bool(_HOST.fullmatch(host)) and (
        host in (LIST_HOST, OPEN_LIBRARY_COVER_HOST, GOOGLE_HOST, ARCHIVE_HOST) or host.endswith("." + ARCHIVE_HOST))


def askable(word: str) -> bool:
    """Whether a word may go into a question as it is: letters and figures, with ' and - inside."""
    return bool(_WORD.fullmatch(word))


def year_of(date: object) -> int | None:
    """The year a date names: "1997", "March 1997", "Mar 01, 1997", "1997-03-01", "c1997".

    A date that names no year, or two different ones ("1997-1998"), gives none.
    """
    years = set(_YEAR.findall(date)) if isinstance(date, str) else set()
    return int(years.pop()) if len(years) == 1 else None


class Asker:
    """Asks, at a pace, and remembers what it asked and whom."""

    def __init__(self, send: Send | None = None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = REQUEST_TIMEOUT_S,
                 pace: float = PACE_S) -> None:
        self._send = send or send_once
        self._clock = clock
        self._sleep = sleep
        self._timeout = timeout
        self._pace_s = pace
        self._asked: dict[str, Answer] = {}
        self._last: float | None = None
        self.deadline: float | None = None      # on this asker's clock; set for each book
        self.requests = 0
        self.hosts: list[str] = []
        self.hosts_refused: list[dict[str, str]] = []

    # ----------------------------------------------------------------------------------- questions
    def works(self, title_words: Sequence[str], family_name: Sequence[str]) -> Works:
        """What Open Library finds for these words of a title and this family name."""
        title = [word.lower() for word in title_words if _WORD.fullmatch(word)][:MAX_QUESTION_WORDS]
        family = [word.lower() for word in family_name if _WORD.fullmatch(word)]
        if not title or not family:
            raise ValueError("a question needs title words and a family name")
        query = urllib.parse.urlencode({"title": " ".join(title), "author": " ".join(family),
                                        "limit": MAX_WORKS_LISTED, "fields": _WORK_FIELDS})
        answer = self._get(f"https://{LIST_HOST}/search.json?{query}", LIST_BYTES, not_found="refused")
        if answer.status != ANSWERED:
            return Works(answer.status)
        data = _json(answer.body)
        docs = data.get("docs") if isinstance(data, dict) else None
        if not isinstance(docs, list) or data.get("error"):
            return Works("unreadable")          # no list at all, or an error beside it
        works = tuple(work for work in map(_work, docs) if work is not None)
        if docs and not works:
            return Works("unreadable")          # results, and not one of them as this lookup reads them
        total = _count(data.get("numFound"))
        if not docs and total:
            return Works("unreadable")          # it counts works and hands out none: that is no "none"
        return Works(ANSWERED if works else NONE, works, total, total is not None and total > len(docs))

    def editions_of(self, work: Work) -> Listing:
        """The editions Open Library lists for one work, each with the work's authors.

        A list comes a page at a time. A page that did not come makes the whole list a failure: a
        shorter list would pass for the work's whole list. The asking ends with a page that is not
        full, with the last entry the site counts, with a page that brings no edition not seen
        before, and after ``MAX_EDITION_PAGES`` pages. An empty page of a list that counts more did
        not come either.
        """
        if not _WORK_ID.fullmatch(work.id):
            raise ValueError("not a work's id")
        editions: list[Edition] = []
        known: set[str] = set()
        size: int | None = None
        seen = 0                                # entries the site handed out, editions or not, each once
        more = False                            # the last page asked for was a full one
        for page in range(MAX_EDITION_PAGES):
            offset = f"&offset={page * MAX_EDITIONS_LISTED}" if page else ""
            answer = self._get(f"https://{LIST_HOST}/works/{work.id}/editions.json?limit={MAX_EDITIONS_LISTED}"
                               f"{offset}", LIST_BYTES, not_found="refused")
            if answer.status != ANSWERED:
                return Listing(answer.status)
            data = _json(answer.body)
            entries = data.get("entries") if isinstance(data, dict) else None
            if not isinstance(entries, list) or data.get("error"):
                return Listing("unreadable")
            size = _count(data.get("size")) if size is None else size
            if not entries and size is not None and size > seen:
                return Listing("unreadable")
            read = [one for one in (_edition(entry, work.authors) for entry in entries) if one is not None]
            if entries and not read:
                return Listing("unreadable")
            new = [one for one in read if one.id is None or one.id not in known]
            if read and not new:
                break                           # the editions of an earlier page again: this page was not handed out
            known.update(one.id for one in new if one.id is not None)
            editions.extend(new)
            seen += len(entries) - (len(read) - len(new))       # one that came twice hides one that did not come
            more = len(entries) >= MAX_EDITIONS_LISTED
            if not more or (size is not None and seen >= size):
                break
        full = more if size is None else size > seen
        return Listing(ANSWERED if editions else NONE, tuple(editions), size, full)

    def cover(self, edition: Edition, route: str) -> Answer:
        """One edition's cover by one route. An edition without that route's identifier has none."""
        if route == GOOGLE:
            return self._google_cover(edition)
        if route not in (OPEN_LIBRARY_ORIGINAL, OPEN_LIBRARY_LARGE):
            raise ValueError("an unknown route")
        if not edition.covers:
            return Answer(NONE)
        size = "-L" if route == OPEN_LIBRARY_LARGE else ""
        return _picture(self._get(f"https://{OPEN_LIBRARY_COVER_HOST}/b/id/{edition.covers[0]}{size}.jpg"
                                  "?default=false", COVER_BYTES, not_found=NONE))

    def _google_cover(self, edition: Edition) -> Answer:
        """Google's front cover of the volume it names for the edition's ISBN."""
        if not edition.isbns:
            return Answer(NONE)
        keys = [f"ISBN:{isbn}" for isbn in edition.isbns[:2]]
        # An ISBN it does not know gets an empty answer, not "not found": that would be another fault.
        named = self._get(f"https://{GOOGLE_HOST}/books?jscmd=viewapi&bibkeys={','.join(keys)}", LIST_BYTES,
                          not_found="refused")
        if named.status != ANSWERED:
            return Answer(named.status)
        volume = _google_volume(named.body, keys)
        if volume is None:
            return Answer("unreadable")
        if not volume:
            return Answer(NONE)
        return _picture(self._get(f"https://{GOOGLE_HOST}/books?id={volume}&printsec=frontcover&img=1&zoom=0",
                                  COVER_BYTES, not_found=NONE))

    # ------------------------------------------------------------------------------------ requests
    def _get(self, address: str, max_bytes: int, *, not_found: str) -> Answer:
        if address not in self._asked:
            try:
                self._asked[address] = self._follow(address, max_bytes, not_found)
            except _OutOfTime:
                return Answer("timeout")        # this book's time ran out: not kept, the next book may ask
        return self._asked[address]

    def _follow(self, address: str, max_bytes: int, not_found: str) -> Answer:
        for _ in range(MAX_REDIRECTS + 1):
            host, why = _https_host(address)
            if why:
                self.hosts_refused.append({"host": host, "why": why})
                return Answer("host")
            timeout = self._wait_for()
            if timeout is None:
                raise _OutOfTime
            if host not in self.hosts:
                self.hosts.append(host)
            self.requests += 1
            try:
                reply = self._send(address, timeout, max_bytes)
            except AskFailed as failure:
                if failure.code == "timeout" and timeout < self._timeout:
                    raise _OutOfTime from None      # it was given less than a request's time
                return Answer(failure.code if failure.code in FAILURES else "no_connection")
            except Exception:  # noqa: BLE001 - whatever a sending function raises is "no answer"
                return Answer("no_connection")
            if reply.status in _REDIRECTS:
                if not reply.location:
                    return Answer("unreadable")
                try:
                    address = urllib.parse.urljoin(address, reply.location)
                except ValueError:                  # "https://[": the join reads the address, and refuses it
                    self.hosts_refused.append({"host": "", "why": "bad_address"})
                    return Answer("host")
                continue
            if reply.status == 200:
                return Answer("too_large") if reply.cut_off else Answer(ANSWERED, reply.body)
            if reply.status == 404:
                return Answer(not_found)
            if reply.status == 429 or (reply.status == 403 and host == OPEN_LIBRARY_COVER_HOST):
                return Answer("throttled")      # the cover host says "403 Forbidden" past its limit
            if 500 <= reply.status < 600:
                return Answer("server")
            return Answer("refused" if 400 <= reply.status < 500 else "unreadable")
        return Answer("unreadable")         # handed on and on

    def _wait_for(self) -> float | None:
        """Wait until the next request may go; the seconds it may take, or None when out of time."""
        now = self._clock()
        ready = now if self._last is None else max(now, self._last + self._pace_s)
        if self.deadline is not None and ready >= self.deadline:
            return None
        if ready > now:
            self._sleep(ready - now)
        self._last = ready
        return self._timeout if self.deadline is None else min(self._timeout, self.deadline - ready)


def _https_host(address: str) -> tuple[str, str]:
    """The host of an address and why it may not be asked ("" when it may)."""
    try:
        parts = urllib.parse.urlsplit(address)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return "", "bad_address"
    if not host or not _HOST.fullmatch(host):
        return "", "bad_address"            # also a host with escapes in it: not written down as it came
    if parts.scheme != "https" or port not in (None, 443) or parts.username is not None:
        return host, "not_https"
    return host, "" if allowed_host(host) else "off_the_list"


def _picture(answer: Answer) -> Answer:
    """A cover answer; an empty one, or Google's "no image" picture, is a clean "none"."""
    if answer.status == ANSWERED and (
            not answer.body or hashlib.md5(answer.body, usedforsecurity=False).hexdigest() in NO_IMAGE_DIGESTS):
        return Answer(NONE)
    return answer


def _json(body: bytes) -> object:
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):        # not JSON, not UTF-8, or nested without end
        return None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value: object) -> str | None:
    """A title or a name as one line of single spaces, and no longer than ``MAX_TEXT``; None for none."""
    if not isinstance(value, str):
        return None
    return " ".join(value.split())[:MAX_TEXT].strip() or None


def _work(doc: object) -> Work | None:
    """One search result as a work; None for one that is not."""
    if not isinstance(doc, dict):
        return None
    key = _WORK_KEY.fullmatch(doc["key"]) if isinstance(doc.get("key"), str) else None
    title = _text(doc.get("title"))
    if key is None or title is None:
        return None
    names = doc.get("author_name")
    return Work(id=key.group(1), title=title, subtitle=_text(doc.get("subtitle")),
                authors=tuple(name for name in map(_text, names) if name) if isinstance(names, list) else (),
                editions=_count(doc.get("edition_count")))


def _edition(entry: object, authors: tuple[str, ...]) -> Edition | None:
    """One listed entry as an edition; None for an entry that is not one."""
    if not isinstance(entry, dict):
        return None
    title = _text(entry.get("title"))
    if title is None:
        return None
    key = _EDITION_KEY.fullmatch(entry["key"]) if isinstance(entry.get("key"), str) else None
    given = entry.get("languages") if isinstance(entry.get("languages"), list) else []
    languages = {match.group(1) for match in (
        _LANGUAGE_KEY.fullmatch(one["key"]) for one in given
        if isinstance(one, dict) and isinstance(one.get("key"), str)) if match}
    isbns = []
    for kind, shape in _ISBN.items():                # the first sound number of each kind, the ISBN-13 first
        numbers = entry.get(kind) if isinstance(entry.get(kind), list) else []
        cleaned = (number.replace("-", "").replace(" ", "").upper() for number in numbers if isinstance(number, str))
        isbns.extend([number for number in cleaned if shape.fullmatch(number)][:1])
    covers = entry.get("covers") if isinstance(entry.get("covers"), list) else []
    return Edition(
        id=key.group(1) if key else None, title=title, subtitle=_text(entry.get("subtitle")), authors=authors,
        year=year_of(entry.get("publish_date")), languages=tuple(sorted(languages)), isbns=tuple(isbns),
        covers=tuple(one for one in covers if isinstance(one, int) and not isinstance(one, bool) and one > 0))


def _google_volume(body: bytes, asked: Sequence[str]) -> str | None:
    """The volume Google names for a key that was asked: "" when it has no cover, None when unreadable.

    The answer is one line of script, ``var _GBSBookInfo = {...};``, with an entry for each key it
    knows and none at all for a book it does not know. An object that holds something else (an
    error's text) is not that answer.
    """
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start or "_GBSBookInfo" not in text[:start]:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    wanted = {key.casefold() for key in asked}
    entries = [entry for key, entry in data.items() if key.casefold() in wanted]
    if data and not entries:
        return None
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("thumbnail_url"), str):
            try:
                ids = urllib.parse.parse_qs(urllib.parse.urlsplit(entry["thumbnail_url"]).query).get("id", [])
            except ValueError:
                return None
            return ids[0] if ids and _GOOGLE_ID.fullmatch(ids[0]) else None
    return ""


# ------------------------------------------------------------------------------- the real sender
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: object, **__: object) -> None:      # a redirect is an answer here
        return None


def build_request(address: str) -> urllib.request.Request:
    """The request as it goes out: a GET with the client's name, and nothing about its sender."""
    return urllib.request.Request(address, headers={"User-Agent": CLIENT_NAME, "Accept": "*/*"}, method="GET")


def send_once(address: str, timeout: float, max_bytes: int, *,
              clock: Callable[[], float] = time.monotonic) -> Reply:
    """One GET, nothing followed. Raises :class:`AskFailed` when no answer came, or not the whole of it."""
    opener = urllib.request.build_opener(_NoRedirect)
    started = clock()
    try:
        with opener.open(build_request(address), timeout=timeout) as response:
            pieces: list[bytes] = []
            held = 0
            while held <= max_bytes:
                if clock() - started > timeout:
                    raise AskFailed("timeout")
                # read1 gives what has come. read() waits until the piece is full, however slowly it
                # comes, and so never gets back to the clock above.
                piece = response.read1(min(65536, max_bytes + 1 - held))
                if not piece:
                    break
                pieces.append(piece)
                held += len(piece)
            if held <= max_bytes and getattr(response, "length", None):
                raise AskFailed("no_connection")        # it ended before the length it announced
            body = b"".join(pieces)
            return Reply(response.status, response.headers.get("Location"), body[:max_bytes], held > max_bytes)
    except urllib.error.HTTPError as error:         # a redirect that was not followed, or a refusal
        with error:
            return Reply(error.code, error.headers.get("Location") if error.headers else None)
    except AskFailed:
        raise
    except TimeoutError:
        raise AskFailed("timeout") from None
    except urllib.error.URLError as error:
        raise AskFailed("timeout" if isinstance(error.reason, TimeoutError) else "no_connection") from None
    except (OSError, http.client.HTTPException, ValueError):
        raise AskFailed("no_connection") from None
