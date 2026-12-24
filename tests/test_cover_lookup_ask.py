"""EB-496 stage 2, Unit 9: the requests of the cover lookup (``tools/cover_lookup_ask.py``).

No test here opens a connection: the sending function is a stand-in that answers from a table, and a
socket that tried to connect would fail the test. The real services are covered by the rehearsal
alone (``cover_lookup.py rehearse``). Every title, name and number is invented.
"""
from __future__ import annotations

import hashlib
import json
import socket
import sys
import urllib.parse
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_lookup_ask as ask  # noqa: E402
from cover_lookup_ask import Answer, AskFailed, Asker, Edition, Reply, allowed_host, year_of  # noqa: E402

LIST = "https://www.googleapis.com/books/v1/volumes"
OL = "https://covers.openlibrary.org/b/isbn/"
STORE = "https://ia800100.us.archive.org/view/covers/9780000000019.jpg"
ISBN = "9780000000019"
BOOK = Edition(id="AbCdEf123_-x", title="Main Title", isbns=(ISBN, "0000000019"))
PICTURE = b"\xff\xd8\xff" + b"invented picture bytes" * 40


@pytest.fixture(autouse=True)
def no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


class Site:
    """Stands in for the network: answers by address (or by its start), and keeps what was asked."""

    def __init__(self, answers: dict[str, object] | None = None) -> None:
        self.answers = dict(answers or {})
        self.asked: list[str] = []
        self.timeouts: list[float] = []
        self.limits: list[int] = []

    def __call__(self, address: str, timeout: float, max_bytes: int) -> Reply:
        self.asked.append(address)
        self.timeouts.append(timeout)
        self.limits.append(max_bytes)
        for start, answer in self.answers.items():
            if address == start or address.startswith(start):
                if isinstance(answer, Exception):
                    raise answer
                return answer  # type: ignore[return-value]
        return Reply(404)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def asker(site: Site, clock: Clock | None = None) -> Asker:
    clock = clock or Clock()
    return Asker(site, clock=clock, sleep=clock.sleep)


def listed(*items: dict, total: int | None = None) -> Reply:
    body = {"totalItems": len(items) if total is None else total, "items": list(items)}
    return Reply(200, body=json.dumps(body).encode("utf-8"))


def item(volume: str = "AbCdEf123_-x", **info: object) -> dict:
    info.setdefault("title", "Main Title")
    return {"id": volume, "volumeInfo": info}


# --- the question -----------------------------------------------------------------------------------

def test_the_question_holds_the_titles_words_and_the_family_name_and_nothing_else() -> None:
    site = Site({LIST: listed()})
    asker(site).editions(["quelmire's", "brass", "lanterns"], ["vornackle-prewitt"])
    (address,) = site.asked
    parts = urllib.parse.urlsplit(address)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "www.googleapis.com", "/books/v1/volumes")
    query = urllib.parse.parse_qs(parts.query)
    assert query["q"] == ["intitle:quelmire's intitle:brass intitle:lanterns inauthor:vornackle-prewitt"]
    assert set(query) == {"q", "maxResults", "printType", "fields"}
    assert query["maxResults"] == ["40"] and query["printType"] == ["books"]
    assert "key" not in address.lower() and "@" not in address


def test_a_word_that_could_be_an_instruction_to_the_site_is_left_out() -> None:
    site = Site({LIST: listed()})
    asker(site).editions(["brass", 'inauthor:"x"', "a b", "", "lanterns"], ["prewitt", "isbn:1"])
    question = urllib.parse.parse_qs(urllib.parse.urlsplit(site.asked[0]).query)["q"][0]
    assert question == "intitle:brass intitle:lanterns inauthor:prewitt"


def test_at_most_six_words_of_a_title_are_asked() -> None:
    site = Site({LIST: listed()})
    asker(site).editions(["w1", "w2", "w3", "w4", "w5", "w6", "w7", "w8"], ["prewitt"])
    question = urllib.parse.parse_qs(urllib.parse.urlsplit(site.asked[0]).query)["q"][0]
    assert question.count("intitle:") == 6 and "w7" not in question


@pytest.mark.parametrize(("title", "family"), [([], ["prewitt"]), (["brass"], []), (["a b"], ["prewitt"])])
def test_a_question_without_a_title_or_a_family_name_is_not_asked(title: list[str], family: list[str]) -> None:
    site = Site({LIST: listed()})
    with pytest.raises(ValueError):
        asker(site).editions(title, family)
    assert site.asked == []


def test_the_request_names_no_project_and_no_person() -> None:
    request = ask.build_request(LIST + "?q=x")
    assert request.get_method() == "GET"
    assert dict(request.header_items()) == {"User-agent": ask.CLIENT_NAME, "Accept": "*/*"}
    name = ask.CLIENT_NAME.lower()
    assert not any(word in name for word in ("ebook", "automation", "joe", "fowler", "kindle", "claude", "@", "http"))


# --- the list ---------------------------------------------------------------------------------------

def test_each_edition_comes_with_its_own_year_language_and_isbns() -> None:
    site = Site({LIST: listed(
        item("id-one", title="Main Title", subtitle="A Long Subtitle", authors=["First Author", "Second Author"],
             publishedDate="1997-03-01", language="EN",
             industryIdentifiers=[{"type": "ISBN_10", "identifier": "000000001X"},
                                  {"type": "ISBN_13", "identifier": "978-0-00-000001-9"},
                                  {"type": "OTHER", "identifier": "OCLC:12345"}]),
        item("id-two", title="Main Title", publishedDate="1997"),
    )})
    listing = asker(site).editions(["main", "title"], ["author"])
    assert listing.status == "answered" and listing.total == 2 and not listing.full
    first, second = listing.editions
    assert first == Edition(id="id-one", title="Main Title", subtitle="A Long Subtitle",
                            authors=("First Author", "Second Author"), year=1997, language="en",
                            isbns=("9780000000019", "000000001X"))
    assert second == Edition(id="id-two", title="Main Title", year=1997)


@pytest.mark.parametrize(("date", "year"), [("1997", 1997), ("1997-03", 1997), ("1997-03-01", 1997), (" 1997 ", 1997),
                                            ("", None), (None, None), ("199?", None), ("19970301", None),
                                            ("c1997", None), ("1997*", None), (1997, None), ("97", None)])
def test_the_year_of_a_date(date: object, year: int | None) -> None:
    assert year_of(date) == year


def test_an_item_that_is_no_edition_is_passed_over() -> None:
    site = Site({LIST: listed({"id": "x"}, "text", item(title="  "), item(title=7), None,
                              item("a real one", title="Main Title", authors="not a list",
                                   industryIdentifiers=[{"type": "ISBN_13", "identifier": "12345"}, "junk"]))})
    listing = asker(site).editions(["main"], ["author"])
    assert listing.editions == (Edition(id=None, title="Main Title"),)       # an id with a space is no id


def test_a_full_list_says_so() -> None:
    forty = [item(f"id{number}") for number in range(40)]
    assert asker(Site({LIST: listed(*forty)})).editions(["main"], ["author"]).full
    assert asker(Site({LIST: listed(item(), total=73)})).editions(["main"], ["author"]).full
    assert not asker(Site({LIST: listed(item(), total=1)})).editions(["main"], ["author"]).full


@pytest.mark.parametrize("reply", [Reply(200, body=b'{"totalItems": 0}'), listed(),
                                   Reply(200, body=b'{"kind": "books#volumes"}')])
def test_an_empty_list_is_a_clean_none(reply: Reply) -> None:
    listing = asker(Site({LIST: reply})).editions(["main"], ["author"])
    assert listing.status == "none" and listing.editions == ()


@pytest.mark.parametrize(("reply", "code"), [
    (Reply(403), "refused"), (Reply(401), "refused"), (Reply(400), "refused"), (Reply(404), "refused"),
    (Reply(429), "throttled"), (Reply(500), "server"), (Reply(503), "server"), (Reply(204), "unreadable"),
    (Reply(200, body=b"<html>not what was asked for</html>"), "unreadable"),
    (Reply(200, body=b"[1, 2]"), "unreadable"), (Reply(200, body=b'{"items": "text"}'), "unreadable"),
    (Reply(200, body=b"\xff\xfe\x00"), "unreadable"), (Reply(200, body=b"{}", cut_off=True), "too_large"),
    (AskFailed("timeout"), "timeout"), (AskFailed("no_connection"), "no_connection"),
    (AskFailed("something new"), "no_connection"), (RuntimeError("an address inside"), "no_connection"),
])
def test_a_list_that_did_not_come_is_never_an_empty_list(reply: object, code: str) -> None:
    listing = asker(Site({LIST: reply})).editions(["main"], ["author"])
    assert listing.status == code and listing.status in ask.FAILURES and listing.editions == ()


# --- a cover ----------------------------------------------------------------------------------------

def test_open_library_hands_on_to_the_archive_and_both_hosts_are_written_down() -> None:
    site = Site({OL + ISBN + "-L.jpg": Reply(302, location=STORE), STORE: Reply(200, body=PICTURE)})
    one = asker(site)
    answer = one.cover(BOOK, ask.OPEN_LIBRARY_LARGE)
    assert answer == Answer("answered", PICTURE) and answer.clean
    assert site.asked == [OL + ISBN + "-L.jpg?default=false", STORE]
    assert one.hosts == ["covers.openlibrary.org", "ia800100.us.archive.org"] and one.requests == 2
    assert one.hosts_refused == []


def test_the_three_routes_ask_three_addresses() -> None:
    site = Site()
    one = asker(site)
    for route in ask.ROUTES:
        assert one.cover(BOOK, route) == Answer("none")
    assert site.asked == [OL + ISBN + "-L.jpg?default=false", OL + ISBN + ".jpg?default=false",
                          "https://books.google.com/books?id=AbCdEf123_-x&printsec=frontcover&img=1&zoom=0"]
    assert set(site.limits) == {ask.COVER_BYTES}


def test_a_missing_cover_is_a_clean_none() -> None:
    answer = asker(Site({OL: Reply(404)})).cover(BOOK, ask.OPEN_LIBRARY_LARGE)
    assert answer == Answer("none") and answer.clean


def test_an_edition_without_the_routes_identifier_is_not_asked_about() -> None:
    site = Site()
    one = asker(site)
    assert one.cover(Edition(id="AbC", title="T"), ask.OPEN_LIBRARY_LARGE) == Answer("none")
    assert one.cover(Edition(id=None, title="T", isbns=(ISBN,)), ask.GOOGLE) == Answer("none")
    assert site.asked == [] and one.requests == 0
    with pytest.raises(ValueError):
        one.cover(BOOK, "another route")


def test_googles_no_image_picture_is_a_clean_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert {"0de4383ebad0adad5eeb8975cd796657", "a64fa89d7ebc97075c1d363fc5fea71f"} <= ask.NO_IMAGE_DIGESTS
    placeholder = b"the picture a site sends when it has none"
    monkeypatch.setattr(ask, "NO_IMAGE_DIGESTS", frozenset({hashlib.md5(placeholder).hexdigest()}))
    site = Site({"https://books.google.com/books": Reply(200, body=placeholder)})
    assert asker(site).cover(BOOK, ask.GOOGLE) == Answer("none")
    assert asker(Site({"https://books.google.com/books": Reply(200, body=PICTURE)})).cover(BOOK, ask.GOOGLE) \
        == Answer("answered", PICTURE)
    assert asker(Site({"https://books.google.com/books": Reply(200)})).cover(BOOK, ask.GOOGLE) == Answer("none")


@pytest.mark.parametrize(("reply", "code"), [
    (Reply(403), "refused"), (Reply(429), "throttled"), (Reply(502), "server"), (Reply(302), "unreadable"),
    (Reply(200, body=PICTURE, cut_off=True), "too_large"), (AskFailed("timeout"), "timeout"),
    (AskFailed("no_connection"), "no_connection"),
])
def test_a_cover_request_that_failed_is_not_a_missing_cover(reply: object, code: str) -> None:
    answer = asker(Site({OL: reply})).cover(BOOK, ask.OPEN_LIBRARY_LARGE)
    assert answer == Answer(code) and not answer.clean


# --- where a request may go -------------------------------------------------------------------------

@pytest.mark.parametrize(("host", "allowed"), [
    ("www.googleapis.com", True), ("books.google.com", True), ("covers.openlibrary.org", True),
    ("archive.org", True), ("ia800100.us.archive.org", True), ("IA800100.US.ARCHIVE.ORG", True),
    ("covers.openlibrary.org.", True),
    ("openlibrary.org", False), ("google.com", False), ("books.googleusercontent.com", False),
    ("notarchive.org", False), ("archive.org.example.com", False), ("covers.openlibrary.org.example.com", False),
    ("example.com", False), ("", False), ("localhost", False), ("10.10.50.3", False),
])
def test_the_hosts_on_the_list(host: str, allowed: bool) -> None:
    assert allowed_host(host) is allowed


@pytest.mark.parametrize(("target", "why", "host"), [
    ("https://example.com/cover.jpg", "off_the_list", "example.com"),
    ("https://books.googleusercontent.com/content?id=x", "off_the_list", "books.googleusercontent.com"),
    ("http://ia800100.us.archive.org/cover.jpg", "not_https", "ia800100.us.archive.org"),
    ("https://covers.openlibrary.org@example.com/x.jpg", "not_https", "example.com"),
    ("https://ia800100.us.archive.org:8443/x.jpg", "not_https", "ia800100.us.archive.org"),
    ("ftp://archive.org/x.jpg", "not_https", "archive.org"),
    ("//example.com/x.jpg", "off_the_list", "example.com"),
])
def test_an_answer_that_points_elsewhere_is_not_followed(target: str, why: str, host: str) -> None:
    site = Site({OL: Reply(302, location=target), target: Reply(200, body=PICTURE)})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("host")
    assert site.asked == [OL + ISBN + "-L.jpg?default=false"], "the other host was not contacted"
    assert one.hosts == ["covers.openlibrary.org"]
    assert one.hosts_refused == [{"host": host, "why": why}]


@pytest.mark.parametrize("address", ["https:///x.jpg", "https://", "", "x.jpg", "https://[bad/x.jpg",
                                     "https://archive.org:port/x.jpg"])
def test_an_address_without_a_host_is_not_asked(address: str) -> None:
    assert ask._https_host(address) == ("", "bad_address")


def test_a_relative_redirect_stays_on_its_host() -> None:
    site = Site({OL + ISBN + "-L.jpg": Reply(301, location="/b/id/12345-L.jpg"),
                 "https://covers.openlibrary.org/b/id/12345-L.jpg": Reply(200, body=PICTURE)})
    assert asker(site).cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("answered", PICTURE)


def test_an_answer_that_hands_on_without_end_is_given_up() -> None:
    site = Site({OL: Reply(302, location=OL + ISBN + "-L.jpg?default=false&again=1")})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("unreadable")
    assert len(site.asked) == ask.MAX_REDIRECTS + 1


# --- once, at a pace, within the time ---------------------------------------------------------------

def test_nothing_is_asked_twice_in_a_run() -> None:
    site = Site({OL: AskFailed("timeout"), LIST: listed(item())})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("timeout")
    first = one.editions(["main"], ["author"])
    assert one.editions(["main"], ["author"]) == first
    assert len(site.asked) == 2 and one.requests == 2


def test_open_librarys_cover_host_is_asked_more_slowly_than_the_others() -> None:
    clock = Clock()
    site = Site({OL: Reply(302, location=STORE), STORE: Reply(200, body=PICTURE), LIST: listed(item())})
    one = asker(site, clock)
    start = clock.now
    one.editions(["main"], ["author"])                          # at once
    assert clock.now == start
    one.cover(BOOK, ask.OPEN_LIBRARY_LARGE)                     # a second later, then its store a second on
    assert clock.now == pytest.approx(start + 2.0)
    one.cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL)                  # 3.2 s after the first request to that host
    assert clock.now == pytest.approx(start + 1.0 + ask.OPEN_LIBRARY_PACE_S + 1.0)
    one.cover(BOOK, ask.GOOGLE)
    assert clock.now == pytest.approx(start + 1.0 + ask.OPEN_LIBRARY_PACE_S + 2.0)
    assert ask.OPEN_LIBRARY_PACE_S >= 3.0, "about 100 requests by ISBN in five minutes"


def test_past_the_books_deadline_nothing_more_is_asked() -> None:
    clock = Clock()
    site = Site({OL: Reply(200, body=PICTURE), LIST: listed(item())})
    one = asker(site, clock)
    one.deadline = clock.now + 0.5
    assert one.editions(["main"], ["author"]).status == "answered"
    assert site.timeouts == [0.5], "a request may take no longer than the book has left"
    assert one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("timeout")      # its turn comes after the deadline
    assert len(site.asked) == 1 and clock.slept == []


# --- the real sender, without a network -------------------------------------------------------------

@pytest.mark.parametrize(("error", "code"), [(ConnectionRefusedError("refused"), "no_connection"),
                                             (OSError("no route"), "no_connection"),
                                             (TimeoutError("timed out"), "timeout")])
def test_the_real_sender_turns_a_failed_connection_into_a_code(monkeypatch: pytest.MonkeyPatch,
                                                               error: Exception, code: str) -> None:
    def fail(*_: object, **__: object) -> None:
        raise error

    monkeypatch.setattr(socket, "create_connection", fail)
    with pytest.raises(AskFailed) as failure:
        ask.send_once("https://www.googleapis.com/books/v1/volumes?q=x", 2.0, 1000)
    assert failure.value.code == code
    assert "googleapis" not in str(failure.value)
