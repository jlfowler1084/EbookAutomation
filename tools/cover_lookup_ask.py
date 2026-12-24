"""The requests of the published-cover lookup, and nothing else (EB-496, stage 2; R4, R5, R19).

Two questions go out, both to book sites, both asked directly (Joe, 2026-12-24):

* :meth:`Asker.editions`: the editions Google Books lists for a title's words and an author's family
  name, each with its own year, language, ISBNs and Google's id.
* :meth:`Asker.cover`: the cover of one edition by one route: Open Library by the edition's ISBN (its
  large size, or its original), or Google Books by the edition's id.

Every request ends in exactly one status: ``answered``, a clean ``none`` (an empty list; Open
Library's 404; Google's own "no image" picture), or a failure code (``FAILURES``). A failure is never
reported as "none": a throttled lookup would otherwise look like a book that no site knows.

* Only ``https``, only a host on the list (:func:`allowed_host`), no key, no contact address, and a
  client name that says nothing of this project or its user.
* Redirects are followed here, one step at a time, and only to a host on the list. Every host that
  was contacted is written down (``Asker.hosts``), and every address that was pointed to and not
  followed (``Asker.hosts_refused``).
* An answer is read up to its byte limit and no further. Nothing is asked twice in a run.
* The pace is one request a second, and Open Library's cover host more slowly, inside the limit it
  states for cover requests by ISBN.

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

LIST_HOST = "www.googleapis.com"
GOOGLE_COVER_HOST = "books.google.com"
OPEN_LIBRARY_HOST = "covers.openlibrary.org"
ARCHIVE_HOST = "archive.org"
"""The Internet Archive, whose storage hosts (``ia600000.us.archive.org`` and the like) Open Library
hands a cover request on to."""

MAX_EDITIONS_LISTED = 40            # the most Google Books lists for one request
LIST_BYTES = 2 * 1024 * 1024
COVER_BYTES = 25 * 1024 * 1024
REQUEST_TIMEOUT_S = 20.0
PACE_S = 1.0
OPEN_LIBRARY_PACE_S = 3.2           # its cover host allows about 100 requests by ISBN in five minutes
MAX_REDIRECTS = 4
MAX_QUESTION_WORDS = 6

ANSWERED = "answered"
NONE = "none"
FAILURES = ("timeout", "no_connection", "refused", "throttled", "server", "unreadable", "host", "too_large")

OPEN_LIBRARY_LARGE = "openlibrary_large"
OPEN_LIBRARY_ORIGINAL = "openlibrary_original"
GOOGLE = "google"
ROUTES = (OPEN_LIBRARY_LARGE, OPEN_LIBRARY_ORIGINAL, GOOGLE)

NO_IMAGE_DIGESTS = frozenset({"0de4383ebad0adad5eeb8975cd796657", "a64fa89d7ebc97075c1d363fc5fea71f"})
"""MD5 of the pictures Google Books sends in place of a cover it does not have ("image not
available"), as Calibre's Google plugin knows them. A fingerprint, not a safeguard."""

_LIST_FIELDS = ("totalItems,items(id,volumeInfo(title,subtitle,authors,publishedDate,language,"
                "industryIdentifiers))")
_REDIRECTS = (301, 302, 303, 307, 308)
_WORD = re.compile(r"[\w'\-]+")
_DATE = re.compile(r"(\d{4})(?:-\d{2}){0,2}")
_GOOGLE_ID = re.compile(r"[A-Za-z0-9_\-]{1,40}")
_ISBN = {"ISBN_13": re.compile(r"97[89]\d{10}"), "ISBN_10": re.compile(r"\d{9}[\dXx]")}


class AskFailed(Exception):
    """What a sending function raises when no answer came: ``timeout`` or ``no_connection``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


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
class Edition:
    """One edition as Google Books lists it."""

    id: str | None
    title: str
    subtitle: str | None = None
    authors: tuple[str, ...] = ()
    year: int | None = None
    language: str | None = None
    isbns: tuple[str, ...] = ()     # ISBN-13 first


@dataclass(frozen=True)
class Listing:
    """The editions for one title and author. ``full``: the site knows more than it listed."""

    status: str
    editions: tuple[Edition, ...] = ()
    total: int | None = None
    full: bool = False


Send = Callable[[str, float, int], Reply]


def allowed_host(host: str) -> bool:
    """Whether a host is on the list: Google Books' two, Open Library's covers, the Internet Archive."""
    host = host.lower().rstrip(".")
    return (host in (LIST_HOST, GOOGLE_COVER_HOST, OPEN_LIBRARY_HOST, ARCHIVE_HOST)
            or host.endswith("." + ARCHIVE_HOST))


def year_of(date: object) -> int | None:
    """The year of "1997", "1997-03" or "1997-03-01". Any other shape gives none."""
    match = _DATE.fullmatch(date.strip()) if isinstance(date, str) else None
    return int(match.group(1)) if match else None


class Asker:
    """Asks, at a pace, and remembers what it asked and whom."""

    def __init__(self, send: Send | None = None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, timeout: float = REQUEST_TIMEOUT_S,
                 pace: float = PACE_S, open_library_pace: float = OPEN_LIBRARY_PACE_S) -> None:
        self._send = send or send_once
        self._clock = clock
        self._sleep = sleep
        self._timeout = timeout
        self._pace_s = pace
        self._open_library_pace = open_library_pace
        self._asked: dict[str, Answer] = {}
        self._last: dict[str, float] = {}
        self._last_any: float | None = None
        self.deadline: float | None = None      # on this asker's clock; set for each book
        self.requests = 0
        self.hosts: list[str] = []
        self.hosts_refused: list[dict[str, str]] = []

    # ----------------------------------------------------------------------------------- questions
    def editions(self, title_words: Sequence[str], family_name: Sequence[str]) -> Listing:
        """What Google Books lists for these words of a title and this family name."""
        title = [word for word in title_words if _WORD.fullmatch(word)][:MAX_QUESTION_WORDS]
        family = [word for word in family_name if _WORD.fullmatch(word)]
        if not title or not family:
            raise ValueError("a question needs title words and a family name")
        question = " ".join([*(f"intitle:{word}" for word in title), *(f"inauthor:{word}" for word in family)])
        query = urllib.parse.urlencode({"q": question, "maxResults": MAX_EDITIONS_LISTED, "printType": "books",
                                        "fields": _LIST_FIELDS})
        answer = self._get(f"https://{LIST_HOST}/books/v1/volumes?{query}", LIST_BYTES, not_found="refused")
        if answer.status != ANSWERED:
            return Listing(answer.status)
        try:
            data = json.loads(answer.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return Listing("unreadable")
        if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
            return Listing("unreadable")
        editions = tuple(edition for edition in map(_edition, data.get("items", [])) if edition is not None)
        total = data.get("totalItems")
        total = total if isinstance(total, int) and not isinstance(total, bool) else None
        listed = len(data.get("items", []))
        full = listed >= MAX_EDITIONS_LISTED or (total is not None and total > listed)
        return Listing(ANSWERED if editions else NONE, editions, total, full)

    def cover(self, edition: Edition, route: str) -> Answer:
        """One edition's cover by one route. An edition without that route's identifier has none."""
        address = _cover_address(edition, route)
        if address is None:
            return Answer(NONE)
        answer = self._get(address, COVER_BYTES, not_found=NONE)
        if answer.status == ANSWERED and (
                not answer.body
                or hashlib.md5(answer.body, usedforsecurity=False).hexdigest() in NO_IMAGE_DIGESTS):
            return Answer(NONE)
        return answer

    # ------------------------------------------------------------------------------------ requests
    def _get(self, address: str, max_bytes: int, *, not_found: str) -> Answer:
        if address not in self._asked:
            self._asked[address] = self._follow(address, max_bytes, not_found)
        return self._asked[address]

    def _follow(self, address: str, max_bytes: int, not_found: str) -> Answer:
        for _ in range(MAX_REDIRECTS + 1):
            host, why = _https_host(address)
            if why:
                self.hosts_refused.append({"host": host, "why": why})
                return Answer("host")
            timeout = self._wait_for(host)
            if timeout is None:
                return Answer("timeout")
            if host not in self.hosts:
                self.hosts.append(host)
            self.requests += 1
            try:
                reply = self._send(address, timeout, max_bytes)
            except AskFailed as failure:
                return Answer(failure.code if failure.code in FAILURES else "no_connection")
            except Exception:  # noqa: BLE001 - whatever a sending function raises is "no answer"
                return Answer("no_connection")
            if reply.status in _REDIRECTS:
                if not reply.location:
                    return Answer("unreadable")
                address = urllib.parse.urljoin(address, reply.location)
                continue
            if reply.status == 200:
                return Answer("too_large") if reply.cut_off else Answer(ANSWERED, reply.body)
            if reply.status == 404:
                return Answer(not_found)
            if reply.status == 429:
                return Answer("throttled")
            if 500 <= reply.status < 600:
                return Answer("server")
            return Answer("refused" if 400 <= reply.status < 500 else "unreadable")
        return Answer("unreadable")         # handed on and on

    def _wait_for(self, host: str) -> float | None:
        """Wait until this host may be asked; the seconds the request may take, or None when out of time."""
        now = self._clock()
        gap = self._open_library_pace if host == OPEN_LIBRARY_HOST else self._pace_s
        ready = max(now, -1e18 if self._last_any is None else self._last_any + self._pace_s,
                    self._last.get(host, -1e18) + gap)
        if self.deadline is not None and ready >= self.deadline:
            return None
        if ready > now:
            self._sleep(ready - now)
        self._last_any = self._last[host] = ready
        return self._timeout if self.deadline is None else min(self._timeout, self.deadline - ready)


def _https_host(address: str) -> tuple[str, str]:
    """The host of an address and why it may not be asked ("" when it may)."""
    try:
        parts = urllib.parse.urlsplit(address)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError:
        return "", "bad_address"
    if not host:
        return "", "bad_address"
    if parts.scheme != "https" or port not in (None, 443) or parts.username is not None:
        return host, "not_https"
    return host, "" if allowed_host(host) else "off_the_list"


def _cover_address(edition: Edition, route: str) -> str | None:
    if route == GOOGLE:
        if not edition.id:
            return None
        return f"https://{GOOGLE_COVER_HOST}/books?id={edition.id}&printsec=frontcover&img=1&zoom=0"
    if route not in (OPEN_LIBRARY_LARGE, OPEN_LIBRARY_ORIGINAL):
        raise ValueError("an unknown route")
    if not edition.isbns:
        return None
    size = "-L" if route == OPEN_LIBRARY_LARGE else ""
    return f"https://{OPEN_LIBRARY_HOST}/b/isbn/{edition.isbns[0]}{size}.jpg?default=false"


def _edition(item: object) -> Edition | None:
    """One listed item as an edition; None for an item that is not one."""
    if not isinstance(item, dict) or not isinstance(item.get("volumeInfo"), dict):
        return None
    info = item["volumeInfo"]
    title = info.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    subtitle = info.get("subtitle")
    authors = info.get("authors")
    language = info.get("language")
    found: dict[str, str] = {}
    for entry in info.get("industryIdentifiers") or []:
        if isinstance(entry, dict) and isinstance(entry.get("identifier"), str):
            kind, number = entry.get("type"), entry["identifier"].replace("-", "").strip()
            if kind in _ISBN and _ISBN[kind].fullmatch(number):
                found.setdefault(kind, number.upper())
    volume = item.get("id")
    return Edition(
        id=volume if isinstance(volume, str) and _GOOGLE_ID.fullmatch(volume) else None,
        title=title.strip(),
        subtitle=subtitle.strip() if isinstance(subtitle, str) and subtitle.strip() else None,
        authors=tuple(name.strip() for name in authors if isinstance(name, str) and name.strip())
        if isinstance(authors, list) else (),
        year=year_of(info.get("publishedDate")),
        language=language.strip().lower() if isinstance(language, str) and language.strip() else None,
        isbns=tuple(found[kind] for kind in ("ISBN_13", "ISBN_10") if kind in found),
    )


# ------------------------------------------------------------------------------- the real sender
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: object, **__: object) -> None:      # a redirect is an answer here
        return None


def build_request(address: str) -> urllib.request.Request:
    """The request as it goes out: a GET with the client's name, and nothing about its sender."""
    return urllib.request.Request(address, headers={"User-Agent": CLIENT_NAME, "Accept": "*/*"}, method="GET")


def send_once(address: str, timeout: float, max_bytes: int) -> Reply:
    """One GET, nothing followed. Raises :class:`AskFailed` when no answer came."""
    opener = urllib.request.build_opener(_NoRedirect)
    started = time.monotonic()
    try:
        with opener.open(build_request(address), timeout=timeout) as response:
            pieces: list[bytes] = []
            held = 0
            while held <= max_bytes:
                if time.monotonic() - started > timeout:
                    raise AskFailed("timeout")
                piece = response.read(min(65536, max_bytes + 1 - held))
                if not piece:
                    break
                pieces.append(piece)
                held += len(piece)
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
