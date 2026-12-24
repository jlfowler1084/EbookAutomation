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
import re
import socket
import sys
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_lookup  # noqa: E402
import cover_lookup_ask as ask  # noqa: E402
from cover_lookup import Book, look_up, question_of, same_author, same_language, same_title, year_band  # noqa: E402
from cover_lookup_ask import AskFailed, Asker, Edition, Reply  # noqa: E402

SEARCH = "https://openlibrary.org/search.json"
WORKS = "https://openlibrary.org/works/"
COVERS = "https://covers.openlibrary.org/b/id/"
NAMED = "https://books.google.com/books?jscmd=viewapi"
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
            year: int | None = 1987, language: str | None = "eng", number: int = 1) -> Edition:
    return Edition(id=f"OL{number}M", title=title, subtitle=subtitle, authors=authors, year=year,
                   language=language, isbns=(f"97800000{number:05d}",), covers=(4000 + number,))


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
    ("Thessaly Vornackle Ph.D.", ("Thessaly Vornackle",)),                    # a title behind the name
    ("Thessaly Vornackle, M.D.", ("Thessaly Vornackle",)),
    ("Thessaly Vornackle, Ph. D.", ("Vornackle, Thessaly",)),
    ("Vornackle, Thessaly, M.D.", ("Thessaly Vornackle",)),
    ("Thessaly Vornackle", ("Thessaly Vornackle, Ph.D.",)),
    ("Thessaly Vornackle", ("Thessaly Vornackle Jr., M.D.",)),
    ("M. D. Vornackle", ("Maud Dorcas Vornackle",)),                          # initials are no title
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
    ("Thessaly Vornackle Ph.D.", ("Orrin D.",)),                              # "D." is no family name
    ("Thessaly Vornackle, M.D.", ("Thessaly M. D.",)),
    ("Ph.D.", ("Thessaly Vornackle",)),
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
    ("en", "eng", True), ("en", "ger", False), ("de", "ger", True),         # as Open Library writes them
    ("ko", "kor", True), ("fi", "fin", True), ("uk", "ukr", True), ("fa", "per", True), ("ko", "fin", False),
    ("en", "kor", False),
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


@pytest.mark.parametrize(("title", "author", "asked"), [
    ("Either/Or: A Fragment", "Thessaly Vornackle", (["either", "or"], ["vornackle"])),   # a sign between two words
    ("Brass—Lanterns (Steel) [1987]", "Thessaly Vornackle", (["brass", "lanterns", "steel", "1987"], ["vornackle"])),
    ("J.R.R. Uppendrake's Lanterns", "T.Q. Vornackle", (["jrr", "uppendrake's", "lanterns"], ["vornackle"])),
    ("Main Title", "Thessaly Vornackle Ph.D.", (["main", "title"], ["vornackle"])),
    ("Main Title", "Thessaly Vornackle, M.D.", (["main", "title"], ["vornackle"])),
    ("Main Title", "Thessaly Vornackle Ph. D.", (["main", "title"], ["vornackle"])),
    ("Main Title", "van der Bergh Jr., Jan", (["main", "title"], ["van", "der", "bergh"])),
    ("İstanbul Lanterns", "Thessaly İ", (["istanbul", "lanterns"], ["i"])),     # small letters leave a mark
    ("Café Zolá", "Thessaly Öztürk", (["café", "zolá"], ["öztürk"])),
    ("Main_Title", "Thessaly Vornackle", (["main", "title"], ["vornackle"])),
    ("-- ' --", "Thessaly Vornackle", ([], ["vornackle"])),
])
def test_the_words_of_a_question(title: str, author: str, asked: tuple) -> None:
    assert question_of(Book(title, author, 1987)) == asked
    assert all(ask.askable(word) for words in asked for word in words), "what is counted here is what is sent"


def test_a_name_that_small_letters_change_is_asked_about_like_any_other() -> None:
    sites = Sites([])
    assert run(sites, Book("İstanbul Lanterns", "Thessaly İ", 1987)).code == "none_found"
    assert len(sites.asked) == 1 and "title=istanbul+lanterns&author=i&" in sites.asked[0]


def test_a_title_of_any_length_is_read_at_once() -> None:
    spaces = " " * 30_000
    started = time.perf_counter()
    assert question_of(Book(f"Main{spaces}Title", f"Thessaly{spaces}Vornackle", 1987)) == (["main", "title"],
                                                                                      ["vornackle"])
    assert same_title(f"Main{spaces}Title", edition(f"Main{spaces}Title", f"A{spaces}Long Subtitle"))
    assert same_author(f"Thessaly{spaces}Vornackle", edition())
    assert not same_title("x" * 100_000, edition("Main Title"))
    assert time.perf_counter() - started < 2.0, "the breaks of a title are looked for in one line of single spaces"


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
    """Stands in for both sites.

    Open Library: the editions given, as one work for each set of authors. Google: it names the volume
    ``vol<number>`` for every ISBN. A cover address answers what the table says, else "no such cover".
    """

    def __init__(self, editions: list[Edition] | object, covers: dict[str, object] | None = None, *,
                 editions_reply: object = None, named: object = None, found: int | None = None) -> None:
        self.editions = editions
        self.covers = dict(covers or {})
        self.editions_reply = editions_reply
        self.named = named
        self.found = found                  # how many works the search says it found, when not the ones it lists
        self.asked: list[str] = []

    def __call__(self, address: str, timeout: float, max_bytes: int) -> Reply:
        self.asked.append(address)
        if address.startswith(SEARCH):
            if not isinstance(self.editions, list):
                return self._given(self.editions)
            docs = [{"key": f"/works/OL{number}W", "title": editions[0].title, "author_name": list(authors),
                     "edition_count": len(editions)} for number, (authors, editions) in enumerate(self._works(), 1)]
            total = len(docs) if self.found is None else self.found
            return Reply(200, body=json.dumps({"numFound": total, "docs": docs}).encode("utf-8"))
        if address.startswith(WORKS):
            if self.editions_reply is not None:
                return self._given(self.editions_reply)
            number = int(re.fullmatch(r"OL(\d+)W/editions\.json\?limit=100", address[len(WORKS):]).group(1))
            entries = [{"key": f"/books/{one.id}", "title": one.title, "subtitle": one.subtitle,
                        "publish_date": None if one.year is None else f"May {one.year}",
                        "languages": [{"key": f"/languages/{one.language}"}] if one.language else [],
                        "isbn_13": list(one.isbns), "covers": list(one.covers)}
                       for one in self._works()[number - 1][1]]
            return Reply(200, body=json.dumps({"size": len(entries), "entries": entries}).encode("utf-8"))
        if address.startswith(NAMED):
            if self.named is not None:
                return self._given(self.named)
            isbn = re.fullmatch(r"&bibkeys=ISBN:(\d{13})", address[len(NAMED):]).group(1)
            info = {f"ISBN:{isbn}": {"thumbnail_url": "https://books.google.com/books/content?id="
                                                      f"vol{int(isbn[-5:]):03d}&printsec=frontcover&img=1&zoom=5"}}
            return Reply(200, body=("var _GBSBookInfo = " + json.dumps(info) + ";").encode("utf-8"))
        for start, answer in self.covers.items():
            if address.startswith(start):
                return self._given(answer)
        return Reply(404)

    @staticmethod
    def _given(answer: object) -> Reply:
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, Reply) else Reply(200, body=answer)  # type: ignore[arg-type]

    def _works(self) -> list[tuple[tuple[str, ...], list[Edition]]]:
        works: dict[tuple[str, ...], list[Edition]] = {}
        for one in self.editions:  # type: ignore[union-attr]
            works.setdefault(one.authors, []).append(one)
        return list(works.items())

    @property
    def cover_requests(self) -> list[str]:
        return [address for address in self.asked if not address.startswith((SEARCH, WORKS, NAMED))]

    @property
    def lists_asked(self) -> list[str]:
        return [address for address in self.asked if address.startswith(WORKS)]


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
    return f"{COVERS}{4000 + number}-L.jpg"


def original(number: int) -> str:
    return f"{COVERS}{4000 + number}.jpg"


def google(number: int) -> str:
    return f"{GOOGLE}vol{number:03d}&"


GOOGLE_ASKED = "printsec=frontcover&img=1&zoom=0"


def test_the_second_edition_is_in_the_right_year_and_its_cover_is_found() -> None:
    sites = Sites([edition(year=1991, number=1), edition(year=1987, number=2)], {original(2): GOOD})
    outcome = run(sites)
    assert outcome.code == "found" and outcome.kind == "title_author_year"
    assert outcome.edition.isbns == ("9780000000002",) and outcome.edition.year == 1987
    assert outcome.route == ask.OPEN_LIBRARY_ORIGINAL and outcome.cover.ok and outcome.cover.size == (1200, 1800)
    assert sites.cover_requests == [google(2) + GOOGLE_ASKED, original(2) + "?default=false"], \
        "the edition of another year is not asked about"
    assert outcome.works == 1 and outcome.listed == 2 and outcome.matched == 2 and outcome.passed_by == {
        "title": 0, "author": 0, "language": 0, "year": 1}


def test_the_same_title_by_another_author_is_none_found() -> None:
    sites = Sites([edition(authors=("Orrin Dastwick",)), edition("Another Title", number=2),
                   edition(language="ger", number=3)], {COVERS: GOOD, GOOGLE: GOOD})
    outcome = run(sites)
    assert outcome.code == "none_found" and outcome.cover is None and outcome.edition is None
    assert outcome.passed_by == {"title": 1, "author": 1, "language": 1, "year": 0} and outcome.matched == 0
    assert outcome.works == 2 and outcome.listed == 2 and outcome.tries == ()
    assert sites.lists_asked == [WORKS + "OL2W/editions.json?limit=100"], "another author's work is not listed"


@pytest.mark.parametrize(("years", "distance", "band"), [
    ((1988,), 1, "1"), ((1993, 1984), 3, "2_to_5"), ((1993,), 6, "more"), ((None,), None, "no_date"),
    ((None, 1990), 3, "2_to_5"),
])
def test_an_edition_of_another_year_is_year_differs_with_its_distance(years: tuple, distance: int | None,
                                                                      band: str) -> None:
    sites = Sites([edition(year=year, number=index + 1) for index, year in enumerate(years)], {COVERS: GOOD})
    outcome = run(sites)
    assert outcome.code == "year_differs" and outcome.year_distance == distance and outcome.year_band == band
    assert sites.cover_requests == [], "no cover is asked for an edition of another year"


def test_a_book_without_a_year_is_never_asked_about() -> None:
    sites = Sites([edition()], {COVERS: GOOD})
    assert run(sites, Book(TITLE, AUTHOR, None)).code == "no_year"
    assert sites.asked == []


@pytest.mark.parametrize("book", [Book("", AUTHOR, 1987), Book(TITLE, "", 1987), Book("?!", AUTHOR, 1987),
                                  Book(TITLE, " & ", 1987)])
def test_a_book_without_a_title_or_an_author_is_never_asked_about(book: Book) -> None:
    sites = Sites([edition()], {COVERS: GOOD})
    assert run(sites, book).code == "details_missing"
    assert sites.asked == []


FAILED = [(Reply(403), "refused"), (Reply(429), "throttled"), (Reply(500), "server"),
          (Reply(200, body=b"<html>busy</html>"), "unreadable"), (AskFailed("timeout"), "timeout"),
          (AskFailed("no_connection"), "no_connection")]


@pytest.mark.parametrize(("reply", "code"), FAILED)
def test_a_search_that_did_not_come_is_could_not_ask(reply: object, code: str) -> None:
    outcome = run(Sites(reply))
    assert outcome.code == f"could_not_ask:{code}" and outcome.listed == 0


@pytest.mark.parametrize(("reply", "code"), FAILED)
def test_a_list_of_editions_that_did_not_come_is_could_not_ask_and_never_none_found(reply: object, code: str) -> None:
    sites = Sites([edition()], {COVERS: GOOD}, editions_reply=reply)
    outcome = run(sites)
    assert outcome.code == f"could_not_ask:{code}" and outcome.works == 1 and sites.cover_requests == []


def test_a_search_that_found_nothing_is_none_found() -> None:
    assert run(Sites([])).code == "none_found"


def test_the_editions_of_at_most_two_works_are_listed_and_the_outcome_says_there_were_more() -> None:
    names = (("Thessaly Vornackle",), ("T. Vornackle",), ("Thessaly Q. Vornackle",))
    sites = Sites([edition(authors=name, year=1990, number=index) for index, name in enumerate(names, 1)])
    outcome = run(sites)
    assert outcome.code == "year_differs" and outcome.works == 3 and outcome.listed == 2 and outcome.list_full
    assert len(sites.lists_asked) == cover_lookup.MAX_WORKS_ASKED == 2
    assert not run(Sites([edition(year=1990)])).list_full


def test_a_work_with_more_editions_than_were_listed_makes_the_outcome_say_so() -> None:
    entry = {"key": "/books/OL1M", "title": TITLE, "publish_date": "1990"}
    more = Reply(200, body=json.dumps({"size": 240, "entries": [entry]}).encode("utf-8"))
    outcome = run(Sites([edition()], editions_reply=more))
    assert outcome.code == "year_differs" and outcome.list_full and outcome.listed == 1 and outcome.total == 240


def test_a_search_that_found_more_works_than_it_listed_makes_the_outcome_say_so() -> None:
    assert run(Sites([edition(year=1990)], found=73)).list_full
    assert not run(Sites([edition(year=1990)], found=1)).list_full


def test_the_editions_of_two_works_are_counted_together() -> None:
    sites = Sites([edition(year=1990, number=1), edition(year=1991, number=2),
                   edition(authors=(AUTHOR, "Orrin Dastwick"), year=1992, number=3)])
    outcome = run(sites)
    assert outcome.code == "year_differs" and outcome.works == 2 and len(sites.lists_asked) == 2
    assert (outcome.listed, outcome.total, outcome.matched) == (3, 3, 3)


def test_an_answer_without_its_list_is_could_not_ask_and_never_none_found() -> None:
    assert run(Sites(Reply(200, body=b'{"error": "busy"}'))).code == "could_not_ask:unreadable"
    assert run(Sites([edition()], editions_reply=Reply(200, body=b"{}"))).code == "could_not_ask:unreadable"


def test_an_edition_with_a_cover_is_tried_before_three_with_nothing_to_ask_by() -> None:
    bare = [Edition(id=f"OL{number}M", title=TITLE, authors=(AUTHOR,), year=1987) for number in (1, 2, 3)]
    cover_only = Edition(id="OL4M", title=TITLE, authors=(AUTHOR,), year=1987, covers=(4004,))
    outcome = run(Sites([*bare, cover_only], {original(4): GOOD}))
    assert outcome.code == "found" and outcome.edition.id == "OL4M", "it would have been the fourth, and not tried"


def test_an_edition_with_an_isbn_is_tried_before_one_without() -> None:
    bare = Edition(id="OL1M", title=TITLE, authors=(AUTHOR,), year=1987)
    cover_only = Edition(id="OL2M", title=TITLE, authors=(AUTHOR,), year=1987, covers=(4002,))
    sites = Sites([bare, cover_only, edition(number=3)], {google(3): GOOD, original(2): GOOD})
    outcome = run(sites)
    assert outcome.code == "found" and outcome.route == ask.GOOGLE and outcome.edition.id == "OL3M"
    assert sites.cover_requests == [google(3) + GOOGLE_ASKED]
    sites = Sites([bare, cover_only])
    assert run(sites).code == "no_cover"
    assert sites.cover_requests == [original(2) + "?default=false", large(2) + "?default=false"], \
        "an edition with nothing to ask by costs no request"


def test_an_edition_without_a_cover_anywhere_is_no_cover() -> None:
    sites = Sites([edition()])
    outcome = run(sites)
    assert outcome.code == "no_cover" and outcome.edition is None and outcome.cover is None
    assert sites.cover_requests == [google(1) + GOOGLE_ASKED, original(1) + "?default=false",
                                    large(1) + "?default=false"]
    assert [(one.route, one.status) for one in outcome.tries] == [(route, "none") for route in ask.ROUTES]


def test_a_cover_under_the_floor_is_too_small_with_its_size() -> None:
    outcome = run(Sites([edition()], {large(1): SMALL, google(1): cover_bytes((300, 450))}))
    assert outcome.code == "too_small" and outcome.small == (300, 450), "the largest one seen"
    assert outcome.cover is None


def test_a_broken_picture_file_is_could_not_ask_picture() -> None:
    assert run(Sites([edition()], {original(1): BROKEN})).code == "could_not_ask:picture"
    assert run(Sites([edition()], {original(1): BROKEN, large(1): SMALL})).code == "could_not_ask:picture", \
        "a file that cannot be read may have been the cover: not too_small"
    assert run(Sites([edition()], {google(1): b"<html>a page, not a picture</html>"})).code == "could_not_ask:picture"


def test_a_picture_that_is_no_cover_counts_as_no_cover() -> None:
    """A whole jacket or a plain page is a sound answer: the site has no cover for the book."""
    plain = io.BytesIO()
    Image.new("RGB", (1200, 1800), "white").save(plain, "JPEG")
    assert run(Sites([edition()], {original(1): WIDE, google(1): plain.getvalue()})).code == "no_cover"


def test_a_throttled_route_beside_an_empty_one_is_partial_and_never_no_cover() -> None:
    assert run(Sites([edition()], {original(1): Reply(429)})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {google(1): AskFailed("timeout")})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {original(1): Reply(401), large(1): SMALL})).code == "could_not_ask:partial"
    assert run(Sites([edition()], {original(1): BROKEN, google(1): Reply(503)})).code == "could_not_ask:partial"


@pytest.mark.parametrize("named", [Reply(429), Reply(500), AskFailed("timeout"), Reply(200, body=b"<html>busy</html>")])
def test_a_naming_that_did_not_come_is_partial_and_never_no_cover(named: object) -> None:
    sites = Sites([edition()], named=named)
    assert run(sites).code == "could_not_ask:partial"
    assert not any(address.startswith(GOOGLE) for address in sites.asked)


def test_an_isbn_google_does_not_know_is_a_clean_none() -> None:
    sites = Sites([edition()], {original(1): GOOD}, named=b"var _GBSBookInfo = {};")
    outcome = run(sites)
    assert outcome.code == "found" and outcome.route == ask.OPEN_LIBRARY_ORIGINAL
    assert run(Sites([edition()], named=b"var _GBSBookInfo = {};")).code == "no_cover"


def test_a_throttled_route_does_not_hide_a_cover_on_another() -> None:
    outcome = run(Sites([edition()], {google(1): Reply(429), original(1): GOOD}))
    assert outcome.code == "found" and outcome.route == ask.OPEN_LIBRARY_ORIGINAL


def test_a_fourth_edition_is_not_asked_about() -> None:
    sites = Sites([edition(number=number) for number in range(1, 6)], {original(4): GOOD, original(5): GOOD})
    outcome = run(sites)
    assert outcome.code == "no_cover" and outcome.matched == 5
    assert len(sites.cover_requests) == 9
    assert not any(mark in address for address in sites.asked for mark in ("00004", "4004", "vol004"))


def test_the_first_cover_that_passes_is_taken_and_no_more_is_asked() -> None:
    sites = Sites([edition(number=1), edition(number=2)], {google(1): SMALL, original(1): GOOD, original(2): GOOD})
    outcome = run(sites)
    assert outcome.code == "found" and outcome.route == ask.OPEN_LIBRARY_ORIGINAL
    assert outcome.edition.isbns == ("9780000000001",)
    assert len(sites.cover_requests) == 2


def test_measuring_asks_every_route_of_every_edition_and_decides_the_same() -> None:
    covers = {google(1): SMALL, original(1): GOOD, large(1): Reply(429), original(2): GOOD}
    plain = run(Sites([edition(number=1), edition(number=2)], covers))
    sites = Sites([edition(number=1), edition(number=2)], covers)
    measured = run(sites, measure=True)
    assert len(sites.cover_requests) == 6
    assert (measured.code, measured.route, measured.edition) == (plain.code, plain.route, plain.edition)
    assert [(one.edition, one.route, one.status, one.picture) for one in measured.tries] == [
        (1, ask.GOOGLE, "answered", "too_small"), (1, ask.OPEN_LIBRARY_ORIGINAL, "answered", "ok"),
        (1, ask.OPEN_LIBRARY_LARGE, "throttled", None), (2, ask.GOOGLE, "none", None),
        (2, ask.OPEN_LIBRARY_ORIGINAL, "answered", "ok"), (2, ask.OPEN_LIBRARY_LARGE, "none", None)]
    assert measured.tries[0].size == (200, 300) and measured.tries[0].body == SMALL
    assert plain.tries[0].body == b"", "the bytes are kept only for measuring"


def test_past_the_books_deadline_the_answer_is_could_not_ask() -> None:
    clock = Clock()
    sites = Sites([edition()], {COVERS: GOOD})
    asker = Asker(sites, clock=clock, sleep=clock.sleep)
    outcome = look_up(BOOK, asker, clock=clock, deadline_s=0.0)
    assert outcome.code == "could_not_ask:timeout" and sites.asked == []
    listing = Sites([edition()], {COVERS: GOOD})
    during_the_lists = look_up(BOOK, Asker(listing, clock=clock, sleep=clock.sleep), clock=clock, deadline_s=0.5)
    assert during_the_lists.code == "could_not_ask:timeout" and len(listing.asked) == 1
    slow = Asker(Sites([edition()]), clock=clock, sleep=clock.sleep)
    assert look_up(BOOK, slow, clock=clock, deadline_s=3.0).code == "could_not_ask:partial"


def test_each_book_gets_its_own_time_and_asks_what_the_last_one_could_not() -> None:
    clock = Clock()
    sites = Sites([edition()], {original(1): GOOD})
    asker = Asker(sites, clock=clock, sleep=clock.sleep)
    assert look_up(BOOK, asker, clock=clock, deadline_s=0.0).code == "could_not_ask:timeout"
    clock.now += 500.0                                          # long past the first book's time
    again = look_up(BOOK, asker, clock=clock)
    assert again.code == "found", "the same questions, asked now: a time limit is one book's"
    assert asker.deadline == pytest.approx(clock.now + cover_lookup.BOOK_DEADLINE_S, abs=30.0)


def test_every_outcome_is_one_of_the_fixed_codes() -> None:
    codes = {"found", "too_small", "no_cover", "year_differs", "none_found", "no_year", "details_missing"}
    assert set(cover_lookup.OUTCOMES) == codes
    assert cover_lookup.COULD_NOT_ASK == tuple(f"could_not_ask:{code}" for code in (*ask.FAILURES, "partial", "picture"))


def test_neither_stream_nor_the_log_holds_the_title_or_the_author(capsys: pytest.CaptureFixture,
                                                                 caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for sites in (Sites([edition()], {original(1): GOOD}), Sites([edition()], {original(1): BROKEN}),
                  Sites(Reply(403)), Sites([edition("Another Title")]), Sites(RuntimeError(f"{TITLE} by {AUTHOR}")),
                  Sites([edition()], editions_reply=RuntimeError(f"{TITLE} by {AUTHOR}"))):
        run(sites)
    seen = capsys.readouterr()
    for text in (seen.out, seen.err, caplog.text):
        assert "Uppendrake" not in text and "Vornackle" not in text and "Lanterns" not in text
