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
from cover_lookup_ask import Answer, AskFailed, Asker, Edition, Reply, Work, allowed_host, year_of  # noqa: E402

SEARCH = "https://openlibrary.org/search.json"
EDITIONS = "https://openlibrary.org/works/OL7W/editions.json"
COVERS = "https://covers.openlibrary.org/b/id/"
NAMED = "https://books.google.com/books?jscmd=viewapi"
GOOGLE_COVER = "https://books.google.com/books?id="
STORE = "https://ia800100.us.archive.org/view/covers/4242.jpg"
ISBN = "9780000000019"
WORK = Work(id="OL7W", title="Main Title", authors=("First Author",))
BOOK = Edition(id="OL9M", title="Main Title", isbns=(ISBN, "000000001X"), covers=(4242, 4343))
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


def found(*docs: object, total: int | None = None) -> Reply:
    """Open Library's answer to a search."""
    body = {"numFound": len(docs) if total is None else total, "docs": list(docs)}
    return Reply(200, body=json.dumps(body).encode("utf-8"))


def doc(key: str = "/works/OL7W", **fields: object) -> dict:
    fields.setdefault("title", "Main Title")
    return {"key": key, **fields}


def listed(*entries: object, size: int | None = None) -> Reply:
    """Open Library's answer to "the editions of this work"."""
    body = {"size": len(entries) if size is None else size, "entries": list(entries)}
    return Reply(200, body=json.dumps(body).encode("utf-8"))


def entry(key: str = "/books/OL9M", **fields: object) -> dict:
    fields.setdefault("title", "Main Title")
    return {"key": key, **fields}


def named(volume: str = "AbCdEf123_-x", isbn: str = ISBN) -> Reply:
    """Google's Dynamic Links answer: a line of script that names the volume of an ISBN."""
    info = {f"ISBN:{isbn}": {
        "bib_key": f"ISBN:{isbn}", "info_url": f"https://books.google.com/books?id={volume}&source=gbs_ViewAPI",
        "thumbnail_url": f"https://books.google.com/books/content?id={volume}&printsec=frontcover&img=1&zoom=5",
        "preview": "partial"}}
    return Reply(200, body=("var _GBSBookInfo = " + json.dumps(info) + ";").encode("utf-8"))


# --- the question -----------------------------------------------------------------------------------

def test_the_question_holds_the_titles_words_and_the_family_name_and_nothing_else() -> None:
    site = Site({SEARCH: found()})
    asker(site).works(["quelmire's", "brass", "lanterns"], ["vornackle-prewitt"])
    (address,) = site.asked
    parts = urllib.parse.urlsplit(address)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "openlibrary.org", "/search.json")
    query = urllib.parse.parse_qs(parts.query)
    assert query["title"] == ["quelmire's brass lanterns"] and query["author"] == ["vornackle-prewitt"]
    assert set(query) == {"title", "author", "limit", "fields"}, "no key, no contact address, nothing else"
    assert query["limit"] == ["5"] and query["fields"] == ["key,title,subtitle,author_name,edition_count"]
    assert "@" not in address


def test_a_word_that_could_be_an_instruction_to_the_site_is_left_out() -> None:
    site = Site({SEARCH: found()})
    asker(site).works(["brass", 'author:"x"', "a b", "", "-lanterns", "AND", "lanterns"], ["prewitt", "isbn:1"])
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(site.asked[0]).query)
    assert query["title"] == ["brass and lanterns"], "an operator in capitals goes as a plain word"
    assert query["author"] == ["prewitt"]


def test_at_most_six_words_of_a_title_are_asked() -> None:
    site = Site({SEARCH: found()})
    asker(site).works(["w1", "w2", "w3", "w4", "w5", "w6", "w7", "w8"], ["prewitt"])
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(site.asked[0]).query)["title"] == ["w1 w2 w3 w4 w5 w6"]


@pytest.mark.parametrize(("title", "family"), [([], ["prewitt"]), (["brass"], []), (["a b"], ["prewitt"])])
def test_a_question_without_a_title_or_a_family_name_is_not_asked(title: list[str], family: list[str]) -> None:
    site = Site({SEARCH: found()})
    with pytest.raises(ValueError):
        asker(site).works(title, family)
    assert site.asked == []


def test_the_request_names_no_project_and_no_person() -> None:
    request = ask.build_request(SEARCH + "?title=x")
    assert request.get_method() == "GET"
    assert dict(request.header_items()) == {"User-agent": ask.CLIENT_NAME, "Accept": "*/*"}
    name = ask.CLIENT_NAME.lower()
    assert not any(word in name for word in ("ebook", "automation", "joe", "fowler", "kindle", "claude", "@", "http"))


# --- the works --------------------------------------------------------------------------------------

def test_each_work_comes_with_its_title_and_its_authors() -> None:
    site = Site({SEARCH: found(
        doc("/works/OL7W", title="Main Title", subtitle="A Long Subtitle",
            author_name=["First Author", " Second Author "], edition_count=61),
        doc("/works/OL8W", title="Main Title"))})
    listing = asker(site).works(["main", "title"], ["author"])
    assert listing.status == "answered" and listing.total == 2 and not listing.full
    assert listing.works == (Work(id="OL7W", title="Main Title", subtitle="A Long Subtitle",
                                  authors=("First Author", "Second Author"), editions=61),
                             Work(id="OL8W", title="Main Title"))


def test_a_result_that_is_no_work_is_passed_over() -> None:
    site = Site({SEARCH: found({"title": "no key"}, "text", doc(title="  "), doc(title=7), None, doc("/books/OL1M"),
                               doc("/works/OL9W/x"), doc("/works/OL9W", author_name="not a list", edition_count=True,
                                                         subtitle=7))})
    assert asker(site).works(["main"], ["author"]).works == (Work(id="OL9W", title="Main Title"),)


def test_a_search_that_found_more_than_it_listed_says_so() -> None:
    assert asker(Site({SEARCH: found(doc(), total=73)})).works(["main"], ["author"]).full
    assert not asker(Site({SEARCH: found(doc(), total=1)})).works(["main"], ["author"]).full
    assert not asker(Site({SEARCH: Reply(200, body=b'{"docs": [{"key": "/works/OL7W", "title": "T"}]}')})).works(
        ["main"], ["author"]).full


@pytest.mark.parametrize("reply", [Reply(200, body=b'{"numFound": 0}'), found(), Reply(200, body=b"{}")])
def test_a_search_that_found_nothing_is_a_clean_none(reply: Reply) -> None:
    listing = asker(Site({SEARCH: reply})).works(["main"], ["author"])
    assert listing.status == "none" and listing.works == ()


FAILED_LISTS = [
    (Reply(403), "refused"), (Reply(401), "refused"), (Reply(400), "refused"), (Reply(404), "refused"),
    (Reply(429), "throttled"), (Reply(500), "server"), (Reply(503), "server"), (Reply(204), "unreadable"),
    (Reply(200, body=b"<html>not what was asked for</html>"), "unreadable"),
    (Reply(200, body=b"[1, 2]"), "unreadable"), (Reply(200, body=b"\xff\xfe\x00"), "unreadable"),
    (Reply(200, body=b"{}", cut_off=True), "too_large"),
    (AskFailed("timeout"), "timeout"), (AskFailed("no_connection"), "no_connection"),
    (AskFailed("something new"), "no_connection"), (RuntimeError("an address inside"), "no_connection"),
]


@pytest.mark.parametrize(("reply", "code"), [*FAILED_LISTS, (Reply(200, body=b'{"docs": "text"}'), "unreadable")])
def test_a_search_that_did_not_come_is_never_an_empty_one(reply: object, code: str) -> None:
    listing = asker(Site({SEARCH: reply})).works(["main"], ["author"])
    assert listing.status == code and listing.status in ask.FAILURES and listing.works == ()


# --- the editions of a work -------------------------------------------------------------------------

def test_each_edition_comes_with_its_own_year_language_isbns_and_cover_ids() -> None:
    site = Site({EDITIONS: listed(
        entry("/books/OL9M", title="Main Title", subtitle="A Long Subtitle", publish_date="Mar 01, 1997",
              languages=[{"key": "/languages/eng"}], isbn_13=["978-0-00-000001-9", "9780000000026"],
              isbn_10=["000000001x", "0000000027"], covers=[-1, 4242, 4343]),
        entry("/books/OL10M", publish_date="1997"))})
    listing = asker(site).editions_of(WORK)
    assert site.asked == ["https://openlibrary.org/works/OL7W/editions.json?limit=100"]
    assert listing.status == "answered" and listing.total == 2 and not listing.full
    first, second = listing.editions
    assert first == Edition(id="OL9M", title="Main Title", subtitle="A Long Subtitle", authors=("First Author",),
                            year=1997, language="eng", isbns=("9780000000019", "000000001X"), covers=(4242, 4343))
    assert second == Edition(id="OL10M", title="Main Title", authors=("First Author",), year=1997)


@pytest.mark.parametrize(("date", "year"), [
    ("1997", 1997), ("1997-03", 1997), ("1997-03-01", 1997), (" 1997 ", 1997), ("2016-7-1", 2016),
    ("Mar 20, 2000", 2000), ("November 22, 2000", 2000), ("July 1998", 1998), ("c1997", 1997), ("[1997]", 1997),
    ("1997?", 1997), ("1997, c1997", 1997), ("1859", 1859),
    ("", None), (None, None), ("199?", None), ("19970301", None), ("97", None), (1997, None),
    ("1997-1998", None), ("1987 (first published 1985)", None), ("0393038912", None), ("1399", None), ("2100", None),
])
def test_the_year_a_date_names(date: object, year: int | None) -> None:
    assert year_of(date) == year


def test_an_entry_that_is_no_edition_is_passed_over() -> None:
    site = Site({EDITIONS: listed({"key": "/books/OL1M"}, "text", entry(title="  "), entry(title=7), None,
                                  entry("not a key", languages=[{"key": "/languages/eng"}, {"key": "/languages/ger"},
                                                                "junk", {"key": 7}],
                                        isbn_13=["12345", 7], isbn_10="text", covers=[True, 0, "9", -1],
                                        publish_date=1997, subtitle=["x"]))})
    listing = asker(site).editions_of(WORK)
    assert listing.editions == (Edition(id=None, title="Main Title", authors=("First Author",)),)


def test_a_work_with_more_editions_than_were_listed_says_so() -> None:
    assert asker(Site({EDITIONS: listed(entry(), size=240)})).editions_of(WORK).full
    assert not asker(Site({EDITIONS: listed(entry(), size=1)})).editions_of(WORK).full
    hundred = json.dumps({"entries": [entry(f"/books/OL{number}M") for number in range(1, 101)]}).encode("utf-8")
    assert asker(Site({EDITIONS: Reply(200, body=hundred)})).editions_of(WORK).full, "no count, and a full page"
    assert not asker(Site({EDITIONS: Reply(200, body=b'{"entries": [{"title": "T"}]}')})).editions_of(WORK).full


@pytest.mark.parametrize("reply", [listed(), Reply(200, body=b"{}"), Reply(200, body=b'{"size": 0}')])
def test_a_work_without_editions_is_a_clean_none(reply: Reply) -> None:
    listing = asker(Site({EDITIONS: reply})).editions_of(WORK)
    assert listing.status == "none" and listing.editions == ()


@pytest.mark.parametrize(("reply", "code"), [*FAILED_LISTS, (Reply(200, body=b'{"entries": "text"}'), "unreadable")])
def test_a_list_of_editions_that_did_not_come_is_never_an_empty_list(reply: object, code: str) -> None:
    listing = asker(Site({EDITIONS: reply})).editions_of(WORK)
    assert listing.status == code and listing.status in ask.FAILURES and listing.editions == ()


@pytest.mark.parametrize("work", ["../OL7W", "OL7M", "OL7W/x", "", "OL7W?limit=1", "ol7w"])
def test_only_a_works_id_is_put_into_an_address(work: str) -> None:
    site = Site({"https://": listed(entry())})
    with pytest.raises(ValueError):
        asker(site).editions_of(Work(id=work, title="T"))
    assert site.asked == []


# --- a cover ----------------------------------------------------------------------------------------

def test_open_library_hands_on_to_the_archive_and_both_hosts_are_written_down() -> None:
    site = Site({COVERS + "4242.jpg": Reply(302, location=STORE), STORE: Reply(200, body=PICTURE)})
    one = asker(site)
    answer = one.cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL)
    assert answer == Answer("answered", PICTURE) and answer.clean
    assert site.asked == [COVERS + "4242.jpg?default=false", STORE]
    assert one.hosts == ["covers.openlibrary.org", "ia800100.us.archive.org"] and one.requests == 2
    assert one.hosts_refused == []


def test_the_three_routes_ask_their_addresses_the_largest_pictures_first() -> None:
    assert ask.ROUTES == (ask.GOOGLE, ask.OPEN_LIBRARY_ORIGINAL, ask.OPEN_LIBRARY_LARGE)
    site = Site({NAMED: named()})
    one = asker(site)
    for route in ask.ROUTES:
        assert one.cover(BOOK, route) == Answer("none")
    assert site.asked == [NAMED + "&bibkeys=ISBN:9780000000019,ISBN:000000001X",
                          GOOGLE_COVER + "AbCdEf123_-x&printsec=frontcover&img=1&zoom=0",
                          COVERS + "4242.jpg?default=false", COVERS + "4242-L.jpg?default=false"]
    assert site.limits == [ask.LIST_BYTES, ask.COVER_BYTES, ask.COVER_BYTES, ask.COVER_BYTES]


def test_google_names_the_volume_of_an_isbn_and_its_front_cover_is_asked_for() -> None:
    site = Site({NAMED: named("Zz9_-volume"), GOOGLE_COVER + "Zz9_-volume&": Reply(200, body=PICTURE)})
    one = asker(site)
    assert one.cover(BOOK, ask.GOOGLE) == Answer("answered", PICTURE)
    assert one.hosts == ["books.google.com"] and one.requests == 2


@pytest.mark.parametrize("body", [
    b"var _GBSBookInfo = {};",                                                  # an ISBN Google does not know
    b'var _GBSBookInfo = {"ISBN:9780000000019": {"bib_key": "ISBN:9780000000019", "preview": "noview"}};',
    b'var _GBSBookInfo = {"ISBN:9780000000019": "text"};',
])
def test_an_isbn_google_has_no_cover_for_is_a_clean_none_and_no_cover_is_asked_for(body: bytes) -> None:
    site = Site({NAMED: Reply(200, body=body), GOOGLE_COVER: Reply(200, body=PICTURE)})
    answer = asker(site).cover(BOOK, ask.GOOGLE)
    assert answer == Answer("none") and answer.clean and len(site.asked) == 1
    assert asker(Site({NAMED: Reply(404)})).cover(BOOK, ask.GOOGLE) == Answer("none")


@pytest.mark.parametrize("body", [
    b"<html>busy</html>", b"var _GBSBookInfo = [1, 2];", b"var _GBSBookInfo = {broken};", b"\xff\xfe{}", b"",
    b'var _GBSBookInfo = {"ISBN:1": {"thumbnail_url": "https://books.google.com/books/content?printsec=frontcover"}};',
    b'var _GBSBookInfo = {"ISBN:1": {"thumbnail_url": "https://books.google.com/books/content?id=a/../b"}};',
    b'var _GBSBookInfo = {"ISBN:1": {"thumbnail_url": "https://[bad/content?id=abc"}};',
])
def test_a_naming_answer_that_cannot_be_read_is_not_a_missing_cover(body: bytes) -> None:
    site = Site({NAMED: Reply(200, body=body), GOOGLE_COVER: Reply(200, body=PICTURE)})
    answer = asker(site).cover(BOOK, ask.GOOGLE)
    assert answer == Answer("unreadable") and not answer.clean
    assert len(site.asked) == 1, "nothing read from such an answer goes into an address"


@pytest.mark.parametrize(("reply", "code"), [
    (Reply(403), "refused"), (Reply(429), "throttled"), (Reply(503), "server"), (AskFailed("timeout"), "timeout"),
    (Reply(200, body=b"var _GBSBookInfo = {};", cut_off=True), "too_large"),
])
def test_a_naming_request_that_failed_is_not_a_missing_cover(reply: object, code: str) -> None:
    site = Site({NAMED: reply})
    answer = asker(site).cover(BOOK, ask.GOOGLE)
    assert answer == Answer(code) and not answer.clean and len(site.asked) == 1


def test_a_missing_cover_is_a_clean_none() -> None:
    answer = asker(Site({COVERS: Reply(404)})).cover(BOOK, ask.OPEN_LIBRARY_LARGE)
    assert answer == Answer("none") and answer.clean
    assert asker(Site({COVERS: Reply(200)})).cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL) == Answer("none")


def test_an_edition_without_the_routes_identifier_is_not_asked_about() -> None:
    site = Site()
    one = asker(site)
    with_isbn, with_cover = Edition(id="OL1M", title="T", isbns=(ISBN,)), Edition(id="OL2M", title="T", covers=(7,))
    assert one.cover(with_isbn, ask.OPEN_LIBRARY_ORIGINAL) == one.cover(with_isbn, ask.OPEN_LIBRARY_LARGE) \
        == Answer("none")
    assert one.cover(with_cover, ask.GOOGLE) == Answer("none")
    assert site.asked == [] and one.requests == 0
    with pytest.raises(ValueError):
        one.cover(BOOK, "another route")


def test_googles_no_image_picture_is_a_clean_none(monkeypatch: pytest.MonkeyPatch) -> None:
    assert {"0de4383ebad0adad5eeb8975cd796657", "a64fa89d7ebc97075c1d363fc5fea71f"} <= ask.NO_IMAGE_DIGESTS
    placeholder = b"the picture a site sends when it has none"
    monkeypatch.setattr(ask, "NO_IMAGE_DIGESTS", frozenset({hashlib.md5(placeholder).hexdigest()}))
    assert asker(Site({NAMED: named(), GOOGLE_COVER: Reply(200, body=placeholder)})).cover(BOOK, ask.GOOGLE) \
        == Answer("none")
    assert asker(Site({NAMED: named(), GOOGLE_COVER: Reply(200, body=PICTURE)})).cover(BOOK, ask.GOOGLE) \
        == Answer("answered", PICTURE)
    assert asker(Site({NAMED: named(), GOOGLE_COVER: Reply(200)})).cover(BOOK, ask.GOOGLE) == Answer("none")


@pytest.mark.parametrize(("reply", "code"), [
    (Reply(403), "throttled"), (Reply(401), "refused"), (Reply(429), "throttled"), (Reply(502), "server"),
    (Reply(302), "unreadable"), (Reply(200, body=PICTURE, cut_off=True), "too_large"),
    (AskFailed("timeout"), "timeout"), (AskFailed("no_connection"), "no_connection"),
])
def test_a_cover_request_that_failed_is_not_a_missing_cover(reply: object, code: str) -> None:
    answer = asker(Site({COVERS: reply})).cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL)
    assert answer == Answer(code) and not answer.clean


def test_forbidden_means_throttled_on_open_librarys_cover_host_only() -> None:
    """Its documentation: past the limit "the service will return 403 Forbidden"."""
    assert asker(Site({COVERS: Reply(403)})).cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("throttled")
    assert asker(Site({NAMED: named(), GOOGLE_COVER: Reply(403)})).cover(BOOK, ask.GOOGLE) == Answer("refused")
    assert asker(Site({SEARCH: Reply(403)})).works(["main"], ["author"]).status == "refused"


# --- where a request may go -------------------------------------------------------------------------

@pytest.mark.parametrize(("host", "allowed"), [
    ("openlibrary.org", True), ("covers.openlibrary.org", True), ("books.google.com", True),
    ("archive.org", True), ("ia800100.us.archive.org", True), ("IA800100.US.ARCHIVE.ORG", True),
    ("covers.openlibrary.org.", True),
    ("www.googleapis.com", False), ("www.openlibrary.org", False), ("google.com", False),
    ("books.googleusercontent.com", False), ("notarchive.org", False), ("archive.org.example.com", False),
    ("covers.openlibrary.org.example.com", False), ("example.com", False), ("", False), ("localhost", False),
    ("10.10.50.3", False),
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
    site = Site({COVERS: Reply(302, location=target), target: Reply(200, body=PICTURE)})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL) == Answer("host")
    assert site.asked == [COVERS + "4242.jpg?default=false"], "the other host was not contacted"
    assert one.hosts == ["covers.openlibrary.org"]
    assert one.hosts_refused == [{"host": host, "why": why}]


@pytest.mark.parametrize("address", ["https:///x.jpg", "https://", "", "x.jpg", "https://[bad/x.jpg",
                                     "https://archive.org:port/x.jpg"])
def test_an_address_without_a_host_is_not_asked(address: str) -> None:
    assert ask._https_host(address) == ("", "bad_address")


def test_a_relative_redirect_stays_on_its_host() -> None:
    site = Site({COVERS + "4242.jpg": Reply(301, location="/b/id/4242-M.jpg"),
                 "https://covers.openlibrary.org/b/id/4242-M.jpg": Reply(200, body=PICTURE)})
    assert asker(site).cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL) == Answer("answered", PICTURE)


def test_an_answer_that_hands_on_without_end_is_given_up() -> None:
    site = Site({COVERS: Reply(302, location=COVERS + "4242.jpg?default=false&again=1")})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL) == Answer("unreadable")
    assert len(site.asked) == ask.MAX_REDIRECTS + 1


# --- once, at a pace, within the time ---------------------------------------------------------------

def test_nothing_is_asked_twice_in_a_run() -> None:
    site = Site({COVERS: AskFailed("timeout"), SEARCH: found(doc()), EDITIONS: listed(entry())})
    one = asker(site)
    assert one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == one.cover(BOOK, ask.OPEN_LIBRARY_LARGE) == Answer("timeout")
    first = one.works(["main"], ["author"])
    assert one.works(["main"], ["author"]) == first
    editions = one.editions_of(WORK)
    assert one.editions_of(WORK) == editions
    assert len(site.asked) == 3 and one.requests == 3


def test_two_records_of_one_isbn_are_named_and_fetched_once() -> None:
    site = Site({NAMED: named(), GOOGLE_COVER: Reply(200, body=PICTURE)})
    one = asker(site)
    twins = [Edition(id=f"OL{number}M", title="T", isbns=(ISBN,)) for number in (1, 2)]
    assert [one.cover(twin, ask.GOOGLE) for twin in twins] == [Answer("answered", PICTURE)] * 2
    assert len(site.asked) == 2


def test_requests_are_more_than_a_second_apart_whatever_the_host() -> None:
    clock = Clock()
    site = Site({COVERS: Reply(302, location=STORE), STORE: Reply(200, body=PICTURE), SEARCH: found(doc()),
                 NAMED: named()})
    one = asker(site, clock)
    start = clock.now
    one.works(["main"], ["author"])                             # at once
    assert clock.now == start and clock.slept == []
    one.cover(BOOK, ask.OPEN_LIBRARY_ORIGINAL)                  # the cover host, then the store it hands on to
    assert clock.now == pytest.approx(start + 2 * ask.PACE_S)
    one.cover(BOOK, ask.GOOGLE)                                 # the naming, then the cover
    assert clock.now == pytest.approx(start + 4 * ask.PACE_S)
    clock.now += 30.0                                           # time that passed by itself counts
    waits = len(clock.slept)
    one.cover(BOOK, ask.OPEN_LIBRARY_LARGE)
    assert len(clock.slept) == waits + 1, "only the store it hands on to has to wait"
    assert ask.PACE_S > 1.0, "Open Library: one request a second for a client without a contact address"


def test_past_the_books_deadline_nothing_more_is_asked() -> None:
    clock = Clock()
    site = Site({COVERS: Reply(200, body=PICTURE), SEARCH: found(doc())})
    one = asker(site, clock)
    one.deadline = clock.now + 0.5
    assert one.works(["main"], ["author"]).status == "answered"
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
        ask.send_once("https://openlibrary.org/search.json?title=x", 2.0, 1000)
    assert failure.value.code == code
    assert "openlibrary" not in str(failure.value)
