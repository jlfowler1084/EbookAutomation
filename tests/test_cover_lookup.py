"""EB-496 stage 2, Unit 9: the match rule and the outcomes of the cover lookup (``tools/cover_lookup.py``).

The book sites are played by a stand-in that answers from a table; no test opens a connection, and a
socket that tried to connect would fail the test. The real services are covered by the rehearsal
alone. Every title, name, number and picture is invented.
"""
from __future__ import annotations

import io
import json
import logging
import random
import socket
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_lookup  # noqa: E402
import cover_lookup_ask as ask  # noqa: E402
from cover_lookup import Book, look_up, question_of, same_author, same_language, same_title, year_band  # noqa: E402
from cover_lookup_ask import AskFailed, Asker, Edition, Reply  # noqa: E402

LIST = "https://www.googleapis.com/books/v1/volumes"
OL = "https://covers.openlibrary.org/b/isbn/"
GOOGLE = "https://books.google.com/books?id="
TITLE = "The Brass Lanterns of Uppendrake"
AUTHOR = "Thessaly Vornackle"
BOOK = Book(title=TITLE + ": A Long Subtitle", author=AUTHOR, year=1987, language="en")


@pytest.fixture(autouse=True)
def no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def edition(title: str = TITLE, subtitle: str | None = None, authors: tuple[str, ...] = (AUTHOR,),
            year: int | None = 1987, language: str | None = "en", number: int = 1) -> Edition:
    return Edition(id=f"vol{number:03d}", title=title, subtitle=subtitle, authors=authors, year=year,
                   language=language, isbns=(f"97800000{number:05d}",))


# === the match: the title ===========================================================================

@pytest.mark.parametrize(("book", "title", "subtitle"), [
    ("Main Title", "Main Title", None),
    ("Main Title: A Long Subtitle", "Main title", None),                      # a subtitle on one side only
    ("Main Title", "Main Title", "A Long Subtitle"),
    ("Main Title", "Main Title: A Long Subtitle", None),                      # the site wrote it in one line
    ("Main Title - A Long Subtitle", "Main Title", "A Long Subtitle"),
    ("Main Title: A Long Subtitle", "Main Title", "a long subtitle"),
    ("Main Title: A Long Subtitle", "Main Title", "A Long Subtitle, With Seven Plates and a Map"),
    ("Main Title: Long Subtitle Here and More of It", "Main Title", "Long Subtitle Here"),
    ("MAIN TITLE!", "main title", None),
    ("The Main Title", "Main Title", None),                                   # a leading article
    ("Main Title", "A Main Title", None),
    ("Brass & Lanterns", "Brass and Lanterns", None),
    ("Café Zolá Élan", "Cafe Zola Elan", None),                               # accents
    ("Quelmire's Lanterns", "Quelmires Lanterns", None),
    ("Quelmire\u2019s Lanterns", "Quelmire's Lanterns", None),
    ("Sixteenth-Century Lanterns", "Sixteenth Century Lanterns", None),
    ("Brass, Lanterns, and Steel", "Brass Lanterns and Steel", None),
    ("Main Title A Long Subtitle", "Main Title", "A Long Subtitle"),          # the same words, written together
    ("Main Title: A Long Subtitle", "Main Title A Long Subtitle", None),
])
def test_the_same_title(book: str, title: str, subtitle: str | None) -> None:
    assert same_title(book, edition(title, subtitle))


@pytest.mark.parametrize(("book", "title", "subtitle"), [
    ("Main Title", "Another Title", None),
    ("Main Title", "Main Title Revisited", None),
    ("Main Title", "The Making of Main Title", None),
    ("Main Title: A Long Subtitle", "Main Title", "A Study Guide"),            # two different subtitles
    ("Main Title: A Novel", "Main Title", "A Novel Study Guide for Schools"),  # too short to count as its start
    ("Main Title A Long Subtitle", "Main Title", None),                       # written together: no guessing
    ("Main Title", "Main Title A Long Subtitle", None),
    ("Main Title: Volume One", "Main Title", "Volume Two"),
    ("", "Main Title", None),
    ("Main Title", "!!!", None),
    ("The", "A", None),
])
def test_another_title(book: str, title: str, subtitle: str | None) -> None:
    assert not same_title(book, edition(title, subtitle))


# === the match: the author ==========================================================================

@pytest.mark.parametrize(("book", "authors"), [
    ("Thessaly Vornackle", ("Thessaly Vornackle",)),
    ("Vornackle, Thessaly", ("Thessaly Vornackle",)),                         # "Last, First"
    ("Thessaly Vornackle", ("Vornackle, Thessaly",)),
    ("T. Vornackle", ("Thessaly Q. Vornackle",)),
    ("Thessaly Vornackle Jr.", ("Thessaly Vornackle",)),
    ("Thessaly Vornackle", ("Thessaly Vornackle, Jr.",)),
    ("THESSALY VORNACKLE", ("thessaly vornackle",)),
    ("Thessaly Vörnackle", ("Thessaly Vornackle",)),
    ("Thessaly Vornackle", ("Orrin Dastwick", "Thessaly Vornackle")),         # the edition names more
    ("Thessaly Vornackle & Orrin Dastwick", ("Orrin Dastwick", "Thessaly Vornackle")),
    ("Thessaly Vornackle and Orrin Dastwick", ("Thessaly Vornackle", "Orrin Dastwick")),
    ("Thessaly Vornackle; Orrin Dastwick", ("Thessaly Vornackle", "Orrin Dastwick")),
    ("Alaric de Montferrand", ("Alaric De Montferrand",)),
    ("Montferrand, Alaric de", ("Alaric de Montferrand",)),
    ("van der Bergh, Jan", ("Jan van der Bergh",)),
    ("Thessaly Vornackle-Prewitt", ("Thessaly Vornackle-Prewitt",)),
    ("Uppendrake", ("Uppendrake",)),                                          # one name
])
def test_the_same_author(book: str, authors: tuple[str, ...]) -> None:
    assert same_author(book, edition(authors=authors))


@pytest.mark.parametrize(("book", "authors"), [
    ("Thessaly Vornackle", ("Orrin Dastwick",)),
    ("Thessaly Vornackle", ()),
    ("Thessaly Vornackle & Orrin Dastwick", ("Thessaly Vornackle",)),         # the edition names only one
    ("Thessaly Vornackle", ("Vornackle Dastwick",)),                          # a first name is no family name
    ("Thessaly Vornackle", ("Thessaly Vornackleson",)),
    ("van der Bergh, Jan", ("Jan Bergh",)),
    ("", ("Thessaly Vornackle",)),
    ("&", ("Thessaly Vornackle",)),
    ("Jr.", ("Thessaly Vornackle",)),
])
def test_another_author(book: str, authors: tuple[str, ...]) -> None:
    assert not same_author(book, edition(authors=authors))


# === the match: the language and the year ===========================================================

@pytest.mark.parametrize(("book", "site", "same"), [
    ("en", "en", True), ("eng", "en", True), ("en-US", "en", True), ("EN", "en-GB", True), ("en", "de", False),
    ("deu", "de", True), ("ger", "de", True), ("fra", "fr", True), ("eng", "fr", False),
    ("en", None, True),             # a site that gives no language is not passed by
    (None, "de", True), ("", "de", True), ("und", "de", True),      # a book whose language is not known
    ("xx", "xx", True), ("xx", "yy", False),
])
def test_the_language(book: str | None, site: str | None, same: bool) -> None:
    assert same_language(book, edition(language=site)) is same


@pytest.mark.parametrize(("distance", "band"), [(1, "1"), (2, "2_to_5"), (5, "2_to_5"), (6, "more"), (90, "more"),
                                                (None, "no_date")])
def test_how_far_the_nearest_year_lay(distance: int | None, band: str) -> None:
    assert year_band(distance) == band


# === the question ===================================================================================

def test_the_question_is_the_main_titles_words_and_the_first_authors_family_name() -> None:
    book = Book("The Brass Lanterns of Uppendrake: A Long Subtitle", "Thessaly Vornackle & Orrin Dastwick", 1987)
    assert question_of(book) == (["brass", "lanterns", "of", "uppendrake"], ["vornackle"])
    assert question_of(Book("Quelmire\u2019s Sixteenth-Century \u201cLanterns\u201d", "van der Bergh, Jan", 1987)) == (
        ["quelmire's", "sixteenth-century", "lanterns"], ["van", "der", "bergh"])
    assert question_of(Book("!!!", "Thessaly Vornackle", 1987)) == ([], ["vornackle"])
    assert question_of(Book("Main Title", "", 1987)) == (["main", "title"], [])


# === the lookup, against a stand-in for the two sites ===============================================

def cover_bytes(size: tuple[int, int] = (1200, 1800), seed: int = 1) -> bytes:
    rng = random.Random(seed)
    image = Image.new("RGB", size, tuple(rng.randrange(40, 200) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for top in range(0, size[1], max(20, size[1] // 12)):
        draw.rectangle((0, top, size[0], top + max(8, size[1] // 30)), fill=tuple(rng.randrange(256) for _ in range(3)))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


GOOD = cover_bytes()
SMALL = cover_bytes((200, 300))
BROKEN = GOOD[: len(GOOD) // 2]
WIDE = cover_bytes((1800, 1200))


class Sites:
    """Stands in for both sites: a list of editions, and what each cover address answers."""

    def __init__(self, editions: list[Edition] | object, covers: dict[str, object] | None = None) -> None:
        self.editions = editions
        self.covers = dict(covers or {})
        self.asked: list[str] = []

    def __call__(self, address: str, timeout: float, max_bytes: int) -> Reply:
        self.asked.append(address)
        if address.startswith(LIST):
            if not isinstance(self.editions, list):
                if isinstance(self.editions, Exception):
                    raise self.editions
                return self.editions  # type: ignore[return-value]
            items = [{"id": one.id, "volumeInfo": {
                "title": one.title, "subtitle": one.subtitle, "authors": list(one.authors),
                "publishedDate": None if one.year is None else f"{one.year}-05", "language": one.language,
                "industryIdentifiers": [{"type": "ISBN_13", "identifier": isbn} for isbn in one.isbns]}}
                for one in self.editions]
            return Reply(200, body=json.dumps({"totalItems": len(items), "items": items}).encode("utf-8"))
        for start, answer in self.covers.items():
            if address.startswith(start):
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, Reply) else Reply(200, body=answer)  # type: ignore[arg-type]
        return Reply(404)

    @property
    def cover_requests(self) -> list[str]:
        return [address for address in self.asked if not address.startswith(LIST)]


class Clock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def run(sites: Sites, book: Book = BOOK, **options: object) -> cover_lookup.Outcome:
    clock = Clock()
    return look_up(book, Asker(sites, clock=clock, sleep=clock.sleep), clock=clock, **options)  # type: ignore[arg-type]


def large(number: int) -> str:
    return f"{OL}97800000{number:05d}-L.jpg"


def original(number: int) -> str:
    return f"{OL}97800000{number:05d}.jpg"


def google(number: int) -> str:
    return f"{GOOGLE}vol{number:03d}&"


def test_the_second_edition_is_in_the_right_year_and_its_cover_is_found() -> None:
    sites = Sites([edition(year=1991, number=1), edition(year=1987, number=2)], {large(2): GOOD})
    outcome = run(sites)
    assert outcome.code == "found" and outcome.kind == "title_author_year"
    assert outcome.edition.isbns == ("9780000000002",) and outcome.edition.year == 1987
    assert outcome.route == ask.OPEN_LIBRARY_LARGE and outcome.cover.ok and outcome.cover.size == (1200, 1800)
    assert sites.cover_requests == [large(2) + "?default=false"], "the edition of another year is not asked about"
    assert outcome.listed == 2 and outcome.matched == 2 and outcome.passed_by == {
        "title": 0, "author": 0, "language": 0, "year": 1}


def test_the_same_title_by_another_author_is_none_found() -> None:
    outcome = run(Sites([edition(authors=("Orrin Dastwick",)), edition("Another Title", number=2),
                         edition(language="de", number=3)], {OL: GOOD, GOOGLE: GOOD}))
    assert outcome.code == "none_found" and outcome.cover is None and outcome.edition is None
    assert outcome.passed_by == {"title": 1, "author": 1, "language": 1, "year": 0} and outcome.matched == 0
    assert outcome.tries == ()


@pytest.mark.parametrize(("years", "distance", "band"), [
    ((1988,), 1, "1"), ((1993, 1984), 3, "2_to_5"), ((1993,), 6, "more"), ((None,), None, "no_date"),
    ((None, 1990), 3, "2_to_5"),
])
def test_an_edition_of_another_year_is_year_differs_with_its_distance(years: tuple, distance: int | None,
                                                                      band: str) -> None:
    sites = Sites([edition(year=year, number=index + 1) for index, year in enumerate(years)], {OL: GOOD})
    outcome = run(sites)
    assert outcome.code == "year_differs" and outcome.year_distance == distance and outcome.year_band == band
    assert sites.cover_requests == [], "no cover is asked for an edition of another year"


def test_a_book_without_a_year_is_never_asked_about() -> None:
    sites = Sites([edition()], {OL: GOOD})
    assert run(sites, Book(TITLE, AUTHOR, None)).code == "no_year"
    assert sites.asked == []


@pytest.mark.parametrize("book", [Book("", AUTHOR, 1987), Book(TITLE, "", 1987), Book("?!", AUTHOR, 1987),
                                  Book(TITLE, " & ", 1987)])
def test_a_book_without_a_title_or_an_author_is_never_asked_about(book: Book) -> None:
    sites = Sites([edition()], {OL: GOOD})
    assert run(sites, book).code == "details_missing"
    assert sites.asked == []


@pytest.mark.parametrize(("reply", "code"), [
    (Reply(403), "refused"), (Reply(429), "throttled"), (Reply(500), "server"),
    (Reply(200, body=b"<html>busy</html>"), "unreadable"), (AskFailed("timeout"), "timeout"),
    (AskFailed("no_connection"), "no_connection"),
])
def test_a_list_that_did_not_come_is_could_not_ask(reply: object, code: str) -> None:
    outcome = run(Sites(reply))
    assert outcome.code == f"could_not_ask:{code}" and outcome.listed == 0


def test_an_empty_list_is_none_found() -> None:
    assert run(Sites([])).code == "none_found"


def test_an_edition_without_a_cover_anywhere_is_no_cover() -> None:
    sites = Sites([edition()])
    outcome = run(sites)
    assert outcome.code == "no_cover" and outcome.edition is None and outcome.cover is None
    assert sites.cover_requests == [large(1) + "?default=false", original(1) + "?default=false",
                                    f"{GOOGLE}vol001&printsec=frontcover&img=1&zoom=0"]
    assert [(one.route, one.status) for one in outcome.tries] == [(route, "none") for route in ask.ROUTES]


def test_a_cover_under_the_floor_is_too_small_with_its_size() -> None:
    outcome = run(Sites([edition()], {large(1): SMALL, google(1): cover_bytes((300, 450))}))
    assert outcome.code == "too_small" and outcome.small == (300, 450), "the largest one seen"
    assert outcome.cover is None


def test_a_broken_picture_file_is_could_not_ask_picture() -> None:
    assert run(Sites([edition()], {large(1): BROKEN})).code == "could_not_ask:picture"
    assert run(Sites([edition()], {large(1): b"<html>a page, not a picture</html>"})).code == "could_not_ask:picture"


def test_a_picture_that_is_no_cover_counts_as_no_cover() -> None:
    """A whole jacket or a plain page is a sound answer: the site has no cover for the book."""
    plain = io.BytesIO()
    Image.new("RGB", (1200, 1800), "white").save(plain, "JPEG")
    assert run(Sites([edition()], {large(1): WIDE, google(1): plain.getvalue()})).code == "no_cover"


def test_a_throttled_route_beside_an_empty_one_is_partial_and_never_no_cover() -> None:
    assert run(Sites([edition()], {large(1): Reply(429)})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {google(1): AskFailed("timeout")})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {large(1): Reply(403), original(1): SMALL})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {large(1): BROKEN, google(1): Reply(503)})).code == "could_not_ask:partial"


def test_a_throttled_route_does_not_hide_a_cover_on_another() -> None:
    outcome = run(Sites([edition()], {large(1): Reply(429), google(1): GOOD}))
    assert outcome.code == "found" and outcome.route == ask.GOOGLE


def test_a_fourth_edition_is_not_asked_about() -> None:
    sites = Sites([edition(number=number) for number in range(1, 6)], {large(4): GOOD, large(5): GOOD})
    outcome = run(sites)
    assert outcome.code == "no_cover" and outcome.matched == 5
    assert len(sites.cover_requests) == 9 and not any("00004" in address for address in sites.cover_requests)


def test_the_first_cover_that_passes_is_taken_and_no_more_is_asked() -> None:
    sites = Sites([edition(number=1), edition(number=2)], {large(1): SMALL, original(1): GOOD, large(2): GOOD})
    outcome = run(sites)
    assert outcome.code == "found" and outcome.route == ask.OPEN_LIBRARY_ORIGINAL
    assert outcome.edition.isbns == ("9780000000001",)
    assert len(sites.cover_requests) == 2


def test_measuring_asks_every_route_of_every_edition_and_decides_the_same() -> None:
    covers = {large(1): SMALL, original(1): GOOD, google(1): Reply(429), large(2): GOOD}
    plain = run(Sites([edition(number=1), edition(number=2)], covers))
    sites = Sites([edition(number=1), edition(number=2)], covers)
    measured = run(sites, measure=True)
    assert len(sites.cover_requests) == 6
    assert (measured.code, measured.route, measured.edition) == (plain.code, plain.route, plain.edition)
    assert [(one.edition, one.route, one.status, one.picture) for one in measured.tries] == [
        (1, ask.OPEN_LIBRARY_LARGE, "answered", "too_small"), (1, ask.OPEN_LIBRARY_ORIGINAL, "answered", "ok"),
        (1, ask.GOOGLE, "throttled", None), (2, ask.OPEN_LIBRARY_LARGE, "answered", "ok"),
        (2, ask.OPEN_LIBRARY_ORIGINAL, "none", None), (2, ask.GOOGLE, "none", None)]
    assert measured.tries[0].size == (200, 300) and measured.tries[0].body == SMALL
    assert plain.tries[0].body == b"", "the bytes are kept only for measuring"


def test_past_the_books_deadline_the_answer_is_could_not_ask() -> None:
    clock = Clock()
    sites = Sites([edition()], {OL: GOOD})
    asker = Asker(sites, clock=clock, sleep=clock.sleep)
    outcome = look_up(BOOK, asker, clock=clock, deadline_s=0.0)
    assert outcome.code == "could_not_ask:timeout" and sites.asked == []
    slow = Asker(Sites([edition()]), clock=clock, sleep=clock.sleep)
    assert look_up(BOOK, slow, clock=clock, deadline_s=2.5).code == "could_not_ask:partial"


def test_every_outcome_is_one_of_the_fixed_codes() -> None:
    codes = {"found", "too_small", "no_cover", "year_differs", "none_found", "no_year", "details_missing"}
    assert set(cover_lookup.OUTCOMES) == codes
    assert cover_lookup.COULD_NOT_ASK == tuple(f"could_not_ask:{code}" for code in (*ask.FAILURES, "partial", "picture"))


def test_neither_stream_nor_the_log_holds_the_title_or_the_author(capsys: pytest.CaptureFixture,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for sites in (Sites([edition()], {large(1): GOOD}), Sites([edition()], {large(1): BROKEN}), Sites(Reply(403)),
                  Sites([edition("Another Title")]), Sites(RuntimeError(f"{TITLE} by {AUTHOR}"))):
        run(sites)
    seen = capsys.readouterr()
    for text in (seen.out, seen.err, caplog.text):
        assert "Uppendrake" not in text and "Vornackle" not in text and "Lanterns" not in text
