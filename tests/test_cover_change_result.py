"""``cover_change.py result`` (EB-496 stage 2, Unit 5): the page of what became of a sheet's books.

Every book, sheet, picture and daily log here is invented. The books are the small zips of
``cover_file_fakes``. No test opens a real Kindle file, a real log or a connection.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_file  # noqa: E402
import cover_result_page  # noqa: E402
from cover_change_fakes import CANARY, OLD_TIME_NS, Crash, Shelf, jacket, killed_at, sha  # noqa: E402
from cover_file_fakes import picture  # noqa: E402

SHEET = "20261223-1"
IDS = tuple(f"c00{n}" for n in range(1, 8))
ADDRESS = "reader_77@kindle.example"
# Every element the page is made of. Anything else on it came out of a value.
ELEMENTS = {"html", "head", "meta", "title", "style", "body", "header", "h1", "h2", "p", "code", "main", "article",
            "div", "span", "figure", "img", "figcaption", "footer", "ul", "li"}
CARD = re.compile(r'<article class="card[^"]*" id="card-([^"]+)">(.*?)</article>', re.DOTALL)
FIGURE = re.compile(r'<figure>(?:<img src="([^"]*)"[^>]*>|<div class="tile">[^<]*</div>)<figcaption>([^<]*)</figcaption></figure>')


def name(n: int) -> str:
    return f"{CANARY} Book {n} - Writer {n}.kfx"


def epub_of(n: int) -> str:
    return Path(name(n)).with_suffix(".epub").name


ROWS = [(row, name(n)) for n, row in enumerate(IDS, 1)]


@pytest.fixture
def shelf(tmp_path, capsys) -> Shelf:
    made = Shelf(tmp_path, capsys)
    for n in range(1, 8):
        made.book(name(n), text=f"Book number {n}.")
    made.sheet(SHEET, ROWS, ticked=IDS)
    return made


class Elements(HTMLParser):
    """What a browser makes of a page: its elements, the addresses of its pictures, and its text."""

    def __init__(self, page: str) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.pictures: list[str | None] = []
        self.pieces: list[str] = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if tag == "img":
            self.pictures.append(dict(attrs).get("src"))

    def handle_data(self, data):
        self.pieces.append(data)

    @property
    def text(self) -> str:
        return "".join(self.pieces)


def _words(markup: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def cards(page: str) -> dict[str, str]:
    """The words of each book's entry, by row id and in the page's order. A row is there once."""
    found = CARD.findall(page)
    assert len({row for row, _ in found}) == len(found)
    return {row: _words(body) for row, body in found}


def figures(page: str) -> dict[str, list[tuple[str, str | None]]]:
    """Each entry's pictures: what it is called, and its address (None for a grey tile)."""
    return {row: [(caption, src or None) for src, caption in FIGURE.findall(body)] for row, body in CARD.findall(page)}


def on_the_sheet(shelf: Shelf, row: str, sheet: str = SHEET) -> str:
    return (shelf.sheets / sheet / "covers" / f"{row}.jpg").resolve().as_uri()


def stored(shelf: Shelf, digest: str) -> str:
    return (shelf.work / "pictures" / f"{digest}.jpg").resolve().as_uri()


def stored_bytes(shelf: Shelf, digest: str) -> bytes:
    return (shelf.work / "pictures" / f"{digest}.jpg").read_bytes()


def candidate(shelf: Shelf, row: str) -> dict:
    return next(entry for entry in shelf.candidates() if entry["row"] == row)


def mail_log(shelf: Shelf, *mailed: str, day: str = "2026-12-20", folder: Path | None = None) -> Path:
    """A daily log as the module writes it, with one line for each file that was mailed."""
    folder = folder or shelf.work.parent / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    lines = ["[09:59:58] [INFO] SendToKindle: mailing a book", "[09:59:59] [ERROR] SendToKindle: EMAIL FAILED (exit code 1)"]
    lines += [f"[10:00:{second:02d}] [SUCCESS] SendToKindle: EMAIL SUCCESS -- '{sent}' sent to {ADDRESS} (12s)"
              for second, sent in enumerate(mailed)]
    (folder / f"ebook-automation-{day}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


def real_epub(path: Path, cover: bytes | None) -> Path:
    """An EPUB as Calibre builds one, small: a container, an OPF that declares the cover, and the picture."""
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>An Invented Title</dc:title>'
           + ('<meta name="cover" content="cover"/>' if cover else "") + "</metadata><manifest>"
           + ('<item id="cover" href="cover.jpg" media-type="image/jpeg"/>' if cover else "")
           + '<item id="page" href="page.html" media-type="application/xhtml+xml"/></manifest>'
             '<spine><itemref idref="page"/></spine></package>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml",
                         '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                         'version="1.0"><rootfiles><rootfile full-path="content.opf" '
                         'media-type="application/oebps-package+xml"/></rootfiles></container>')
        archive.writestr("content.opf", opf)
        archive.writestr("page.html", "<html><body><p>A page.</p></body></html>")
        if cover:
            archive.writestr("cover.jpg", cover)
    return path


def tree(folder: Path) -> dict[str, str]:
    """Every file under a folder, with its digest."""
    return {path.relative_to(folder).as_posix(): sha(path.read_bytes()) for path in sorted(folder.rglob("*")) if path.is_file()}


# ---------------------------------------------------------------------------------------------------------------
# One entry for each book, with what became of it
# ---------------------------------------------------------------------------------------------------------------

def test_every_ticked_book_is_on_the_page_once_with_what_became_of_it(shelf):
    shelf.book(name(2), text="Book number 2.", cover=jacket())
    shelf.book(name(4), text="Book number 4.", with_cover=False)
    shelf.sheet(SHEET, ROWS, ticked=IDS)
    own = shelf.offered("c001", picture(2))                 # his own picture
    shelf.run("--row", "c002", "--cut", "0.5,0,1,1")        # the front, cut out of the jacket
    third = shelf.offered("c003", picture(3))
    fourth = shelf.offered("c004", picture(4))              # for a book that holds no cover
    back = shelf.offered("c005", picture(5))                # put in, and taken back
    found = shelf.found("c007", picture(6))                 # the published cover; nothing for c006
    shelf.book(name(3), text="Converted again.")            # since the offer
    assert shelf.apply(expect=1)["changed"] == 4
    shelf.undo("--row", "c005")

    line = shelf.result()
    assert (line["event"], line["sheet"], line["page"]) == ("cover_change_result", SHEET, f"result/{SHEET}/result.html")
    assert (line["ticked"], line["entries"], line["named"], line["named_by_outcome"]) == (7, 7, 0, {})
    assert line["by_outcome"] == {"changed:file": 1, "cut": 1, "no_candidate": 1, "no_cover_to_replace": 1, "own_choice": 1,
                                  "published": 1, "put_back": 1}
    assert sum(line["by_outcome"].values()) == line["ticked"] and list(line)[-1] == "exit_code"

    page = shelf.page(SHEET)
    text = cards(page)
    assert list(text) == list(IDS)
    for row, words in {
        "c001": "Changed: your own picture.",
        "c002": "Changed: the front, cut out of the book's own cover.",
        "c003": "Not changed: the file is not the one the cover was offered for (converted again, or replaced).",
        "c004": "Not changed: the file holds no cover of its own to replace.",
        "c005": "Put back: the book is as it was before.",
        "c006": "Not changed: no cover has been offered or found for it yet.",
        "c007": "Changed: the published cover, found by the title, author and year on the sheet.",
    }.items():
        assert words in text[row], row
    assert all(f"{CANARY} title of {row}" in text[row] and name(n) in text[row] for n, row in enumerate(IDS, 1))
    assert "3 of 7 ticked books carry a new cover." in _words(page) and "not ticked" not in _words(page)
    assert figures(page) == {
        "c001": [("before", on_the_sheet(shelf, "c001")), ("now", stored(shelf, own))],
        "c002": [("before", on_the_sheet(shelf, "c002")), ("now", stored(shelf, candidate(shelf, "c002")["picture"]))],
        "c003": [("before", on_the_sheet(shelf, "c003")), ("offered", stored(shelf, third))],
        "c004": [("before", None), ("offered", stored(shelf, fourth))],
        # As it was: the old cover in both places, and the one that was taken out.
        "c005": [("before", on_the_sheet(shelf, "c005")), ("now", on_the_sheet(shelf, "c005")), ("withdrawn", stored(shelf, back))],
        "c006": [("before", on_the_sheet(shelf, "c006"))],
        "c007": [("before", on_the_sheet(shelf, "c007")), ("now", stored(shelf, found))],
    }
    assert "no cover in the file" in text["c004"] and not any("Another cover" in words for words in text.values())
    assert "withdrawn as no actual cover image" not in text["c005"]
    # Only a book that carries a new cover is said to be mailable or not.
    assert all(words not in text[row] for words in cover_result_page.MAIL_WORDS.values() for row in ("c003", "c004", "c005", "c006"))
    assert all(cover_result_page.MAIL_WORDS["no_mail_copy"] in text[row] for row in ("c001", "c002", "c007"))


def test_a_book_that_is_not_ticked_is_on_the_page_only_when_a_cover_was_offered_or_put_in(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",), own=("c003",), marked_own=("c002",))    # his own by the build, by his mark
    shelf.offered("c002", picture(2))
    shelf.apply()
    shelf.offered("c003", picture(3))                       # offered, and not put in

    line = shelf.result()
    assert (line["ticked"], line["entries"], line["named"]) == (1, 3, 2)
    assert (line["by_outcome"], line["named_by_outcome"]) == ({"no_candidate": 1}, {"own_choice": 1, "waiting": 1})
    page = shelf.page(SHEET)
    text = cards(page)
    assert list(text) == ["c001", "c002", "c003"]
    assert "Not ticked on the sheet" in text["c002"] and "Your own book." in text["c002"]
    assert "A cover is offered and not put in yet." in text["c003"] and "Your own book." in text["c003"]
    assert "Not ticked" not in text["c001"] and "Your own book." not in text["c001"]
    assert figures(page)["c003"][1][0] == "offered"
    assert ("0 of 1 ticked books carry a new cover; books here that are not ticked, because a cover was offered or "
            "put in by name: 2.") in _words(page)


def test_a_changed_book_is_on_the_page_by_the_journal_alone(shelf):
    shelf.sheet(SHEET, ROWS, ticked=("c001",))
    digest = shelf.offered("c002", picture(2))
    shelf.apply()
    (shelf.work / "candidates.json").unlink()               # what was offered is not known any more

    line = shelf.result()
    assert (line["entries"], line["named_by_outcome"]) == (2, {"own_choice": 1})
    assert figures(shelf.page(SHEET))["c002"] == [("before", on_the_sheet(shelf, "c002")), ("now", stored(shelf, digest))]


def test_a_cover_offered_after_an_undo_waits_and_is_the_one_shown(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.undo("--row", "c001")
    again = shelf.offered("c001", picture(3))

    assert shelf.result()["by_outcome"] == {"no_candidate": 6, "waiting": 1}
    assert figures(shelf.page(SHEET))["c001"] == [("before", on_the_sheet(shelf, "c001")), ("offered", stored(shelf, again))]


def test_a_picture_that_is_gone_is_a_grey_tile_and_no_address_that_leads_nowhere(shelf):
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    (shelf.work / "pictures" / f"{digest}.jpg").unlink()
    (shelf.sheets / SHEET / "covers" / "c001.jpg").unlink()

    assert shelf.result()["by_outcome"]["own_choice"] == 1
    page = shelf.page(SHEET)
    assert figures(page)["c001"] == [("before", None), ("now", None)]
    assert "the stored picture is gone" in cards(page)["c001"]


def test_another_kindle_folder_can_be_named(shelf, tmp_path):
    shelf.offered("c001", picture(2))
    shelf.apply()
    elsewhere = tmp_path / "another shelf"
    elsewhere.mkdir()

    assert shelf.result()["by_outcome"] == {"no_candidate": 6, "own_choice": 1}
    line = shelf.result("--kindle-dir", str(elsewhere))     # an empty folder: none of the sheet's books lies there
    assert (line["by_outcome"], line["elsewhere"]) == ({"missing": 7}, 1)
    for n in range(1, 8):
        (elsewhere / name(n)).write_bytes(b"a file of that folder")
    line = shelf.result("--kindle-dir", str(elsewhere))     # no book of that folder was changed
    assert (line["by_outcome"], line["elsewhere"]) == ({"no_candidate": 7}, 1)


def test_a_second_cover_offered_after_the_first_went_in_is_said_to_wait(shelf):
    first = shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.offered("c001", picture(3))

    assert shelf.result()["by_outcome"] == {"no_candidate": 6, "own_choice": 1}
    page = shelf.page(SHEET)
    assert "Changed: your own picture. Another cover has been offered since and is not put in yet." in cards(page)["c001"]
    assert figures(page)["c001"] == [("before", on_the_sheet(shelf, "c001")), ("now", stored(shelf, first))]


def test_a_published_cover_says_how_it_was_found_and_why_it_was_withdrawn(shelf):
    shelf.found("c001", picture(2))
    shelf.found("c002", picture(3), found_by="given")
    shelf.apply()
    shelf.undo("--row", "c001", "--not-a-cover")

    assert shelf.result()["by_outcome"] == {"no_candidate": 5, "published": 1, "put_back": 1}
    text = cards(shelf.page(SHEET))
    assert ("Put back: the book is as it was before. The published cover was withdrawn as no actual cover image."
            in text["c001"])
    assert "Changed: the published cover, found by details given on the command." in text["c002"]


def test_a_sheet_built_after_the_change_does_not_pass_the_new_cover_off_as_the_old_one(shelf):
    digest = shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.sheet("20261224-1", ROWS, ticked=IDS)             # built from the folder as it lies now

    line = shelf.result()
    assert line["sheet"] == "20261224-1" and line["by_outcome"] == {"no_candidate": 6, "own_choice": 1}
    page = shelf.page("20261224-1")
    assert figures(page)["c001"] == [("before", None), ("now", stored(shelf, digest))]
    assert "the sheet was built after the change" in cards(page)["c001"]
    assert figures(page)["c002"] == [("before", on_the_sheet(shelf, "c002", "20261224-1"))]

    shelf.undo("--row", "c001")
    shelf.result()
    assert figures(shelf.page("20261224-1"))["c001"] == [("before", None), ("now", None), ("withdrawn", stored(shelf, digest))]
    # The older sheet was built from the first file: its picture is the cover of before.
    shelf.result("--sheet", SHEET)
    assert figures(shelf.page(SHEET))["c001"][:2] == [("before", on_the_sheet(shelf, "c001")), ("now", on_the_sheet(shelf, "c001"))]


def test_a_book_that_is_not_as_the_change_left_it_is_shown_as_it_stands_and_does_not_stop_the_page(shelf, monkeypatch):
    digests = [shelf.offered(row, picture(seed)) for seed, row in enumerate(IDS[:4], 2)]
    assert shelf.apply()["changed"] == 4
    shelf.book(name(1), text="Converted again.")                                    # other bytes under its name
    (shelf.kindle / name(2)).unlink()                                               # gone
    (shelf.kindle / name(3)).rename(shelf.kindle / f"{CANARY} another name.kfx")    # under another name
    with monkeypatch.context() as patch:                                            # an undo that was killed half way
        killed_at(patch, "withdrawn")
        with pytest.raises(Crash):
            shelf.undo("--row", "c004")

    line = shelf.result()
    assert line["by_outcome"] == {"changed_since": 1, "missing": 1, "no_candidate": 3, "not_back": 1, "renamed": 1}
    assert line["mail"] == {} and line["elsewhere"] == 0
    page = shelf.page(SHEET)
    text = cards(page)
    for row, state in zip(IDS, ("changed_since", "missing", "renamed", "not_back")):
        assert cover_result_page.STATE_WORDS[state] in text[row], row
    assert figures(page) | {} == {
        "c001": [("before", on_the_sheet(shelf, "c001")), ("was put in", stored(shelf, digests[0]))],
        "c002": [("before", on_the_sheet(shelf, "c002")), ("was put in", stored(shelf, digests[1]))],
        "c003": [("before", on_the_sheet(shelf, "c003")), ("was put in", stored(shelf, digests[2]))],
        "c004": [("before", on_the_sheet(shelf, "c004")), ("still in the file", stored(shelf, digests[3]))],
        **{row: [("before", on_the_sheet(shelf, row))] for row in IDS[4:]},
    }
    # What the page tells him to do for the fourth book does it.
    assert shelf.undo("--row", "c004")["rows"] == {"put_back": ["c004"]}
    assert shelf.result()["by_outcome"]["put_back"] == 1


# ---------------------------------------------------------------------------------------------------------------
# Can it be mailed, and was it mailed before
# ---------------------------------------------------------------------------------------------------------------

def test_the_page_says_of_each_changed_book_whether_it_can_be_mailed(shelf):
    shelf.book(epub_of(1), text="A mail copy.")                             # beside its book when the cover goes in
    older = shelf.book(epub_of(3), text="An earlier conversion.")
    os.utime(older, ns=(OLD_TIME_NS - 10**9, OLD_TIME_NS - 10**9))
    shelf.book(epub_of(5), text="A mail copy.")
    digests = {row: shelf.offered(row, picture(seed)) for seed, row in enumerate(IDS, 2)}
    assert shelf.apply()["changed"] == 7
    # Mail copies that came after the covers went in: the journal knows none of them.
    shelf.book(epub_of(4), text="Built at send time.", cover=stored_bytes(shelf, digests["c004"]))
    shelf.book(epub_of(5), text="Built by an older checkout.", with_cover=False)     # in place of the one changed
    shelf.book(epub_of(6), text="Built from another file.")
    (shelf.kindle / epub_of(7)).write_bytes(b"no book at all")

    line = shelf.result()
    assert line["mail"] == {"mail_copy_no_cover": ["c005"], "mail_copy_older": ["c003"], "mail_copy_other_cover": ["c006"],
                            "mail_copy_unread": ["c007"], "mail_ready": ["c001", "c004"], "no_mail_copy": ["c002"]}
    text = cards(shelf.page(SHEET))
    for state, rows in line["mail"].items():
        for row in rows:
            said = [key for key, words in cover_result_page.MAIL_WORDS.items() if words in text[row]]
            assert said == [state], row
    assert "Send-ToKindle -Email builds one with the new cover" in text["c002"]         # what to wait for


def test_a_mail_copy_is_read_without_calibre(shelf):
    digests = [shelf.offered(row, picture(seed)) for seed, row in enumerate(IDS[:4], 2)]
    shelf.apply()
    real_epub(shelf.kindle / epub_of(1), stored_bytes(shelf, digests[0]))
    real_epub(shelf.kindle / epub_of(2), picture(9))
    real_epub(shelf.kindle / epub_of(3), None)
    (shelf.kindle / epub_of(4)).write_bytes(b"no book at all")
    shelf.calibre = None                                    # as the command runs outside the tests

    assert shelf.result()["mail"] == {"mail_copy_no_cover": ["c003"], "mail_copy_other_cover": ["c002"],
                                      "mail_copy_unread": ["c004"], "mail_ready": ["c001"]}


def test_a_changed_book_that_the_logs_name_as_mailed_is_marked_and_the_address_is_nowhere(shelf, caplog):
    caplog.set_level(logging.INFO)
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    mail_log(shelf, epub_of(1), epub_of(3), f"{CANARY} another book.epub")   # the third book carries no new cover

    line = shelf.result()
    assert (line["mailed_before"], line["logs"]) == (1, 1)
    page = shelf.page(SHEET)
    text = cards(page)
    assert [row for row in IDS if cover_result_page.MAILED_BEFORE in text[row]] == ["c001"]
    assert "The daily logs (1 read) name 1 of the changed books as mailed before." in _words(page)
    assert "A book that was sent another way, or before the logs begin, is not known here." in _words(page)
    everything = page + shelf.said + caplog.text
    assert ADDRESS not in everything and "kindle.example" not in everything


@pytest.mark.parametrize("sent, marked", [
    ("{stem}.epub", 1), ("{upper}.EPUB", 1), ("{stem}.pdf", 1),
    ("{stem} - Part 2.epub", 0), ("{stem}_compressed.epub", 0), ("Part 1 - {stem}.epub", 0),
])
def test_only_a_mail_of_a_file_with_the_books_own_name_marks_it(shelf, sent, marked):
    stem = Path(name(1)).stem
    shelf.offered("c001", picture(2))
    shelf.apply()
    mail_log(shelf, sent.format(stem=stem, upper=stem.upper()))

    assert shelf.result()["mailed_before"] == marked
    assert (cover_result_page.MAILED_BEFORE in cards(shelf.page(SHEET))["c001"]) == bool(marked)


def test_without_a_log_folder_or_without_a_mail_line_nothing_is_marked_and_the_page_says_so(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()

    line = shelf.result()
    assert (line["mailed_before"], line["logs"]) == (0, 0)
    assert "No log folder was found, so nothing is known here of books mailed before." in _words(shelf.page(SHEET))

    mail_log(shelf)                                         # a log, and no mail line in it
    line = shelf.result()
    assert (line["mailed_before"], line["logs"]) == (0, 1)
    said = _words(shelf.page(SHEET))
    assert "The daily logs (1 read) name no changed book as mailed before." in said
    assert cover_result_page.MAILED_BEFORE not in said


def test_a_log_is_read_whatever_its_first_bytes_and_only_the_modules_own_logs_are(shelf):
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    folder = mail_log(shelf)
    line = "[10:00:00] [SUCCESS] SendToKindle: EMAIL SUCCESS -- '{}' sent to {} (3s)\n"
    (folder / "ebook-automation-2026-12-21.log").write_bytes(
        b"\xef\xbb\xbf" + b"\xff\xfe no text at all\n" + line.format(epub_of(1), ADDRESS).encode("utf-8"))
    (folder / "another-tool-2026-12-21.log").write_text(line.format(epub_of(2), ADDRESS), encoding="utf-8")
    (folder / "ebook-automation-2026-12-22.log").mkdir()    # a folder with a log's name

    line = shelf.result()
    assert (line["mailed_before"], line["logs"]) == (1, 2)
    assert cover_result_page.MAILED_BEFORE not in cards(shelf.page(SHEET))["c002"]


def test_the_logs_are_looked_for_in_the_project_that_owns_the_kindle_folder(tmp_path, capsys):
    (tmp_path / "project" / "output").mkdir(parents=True)
    made = Shelf(tmp_path / "project" / "output", capsys)
    made.book(name(1), text="Book number 1.")
    made.sheet(SHEET, ROWS[:1], ticked=("c001",))
    made.offered("c001", picture(2))
    made.apply()
    mail_log(made, epub_of(1), folder=tmp_path / "project" / "logs")

    line = made.command("result")                           # no folder named
    assert (line["mailed_before"], line["logs"]) == (1, 1)


# ---------------------------------------------------------------------------------------------------------------
# The foot
# ---------------------------------------------------------------------------------------------------------------

def test_the_foot_gives_the_room_of_the_kept_files_the_mail_copies_set_aside_and_the_books_changed_elsewhere(shelf):
    shelf.sheet("20261222-1", [("c090", name(7))], ticked=("c090",))    # an older sheet has the seventh book
    shelf.sheet(SHEET, ROWS[:6], ticked=IDS[:6])
    digest = shelf.offered("c001", picture(2))
    shelf.offered("c090", picture(3), "--sheet", "20261222-1")
    shelf.apply()
    epub = shelf.book(epub_of(1), text="Built at send time.", cover=stored_bytes(shelf, digest))
    built = sha(epub.read_bytes())
    assert shelf.undo("--row", "c001")["epub_rows"] == {"epub_set_aside": ["c001"]}

    line = shelf.result("--sheet", SHEET)
    kept = sum(path.stat().st_size for path in (shelf.work / "kept").iterdir())
    assert (line["set_aside"], line["elsewhere"], line["kept_bytes"]) == (1, 1, kept) and kept > 0
    assert (line["ticked"], line["by_outcome"]) == (6, {"no_candidate": 5, "put_back": 1})
    page = shelf.page(SHEET)
    foot = Elements(page[page.index("<footer>"):]).text
    assert f"{epub.name}: {shelf.work / 'set_aside' / (built + '.epub')}" in foot
    assert str(shelf.work / "kept") in foot and f"take {kept / (1 << 20):.1f} MB" in foot
    assert "Changed books that are not on this sheet: 1." in foot
    assert "undo --row ID" in foot and "undo --all" in foot

    # With nothing set aside and nothing changed elsewhere, the foot says neither.
    shelf.undo("--all")
    (shelf.work / "set_aside" / f"{built}.epub").unlink()
    line = shelf.result("--sheet", SHEET)
    assert (line["set_aside"], line["elsewhere"]) == (0, 0)
    page = shelf.page(SHEET)
    assert "set aside" not in page[page.index("<footer>"):] and 'id="elsewhere"' not in page


# ---------------------------------------------------------------------------------------------------------------
# What is on the page is text
# ---------------------------------------------------------------------------------------------------------------

EVIL_TITLE = '<script>alert(1)</script> & "quoted" <img src=x onerror=alert(2)>'
EVIL_AUTHOR = "O'Brien <b>& Sons</b>"


def test_what_comes_from_a_book_or_a_folder_is_on_the_page_as_text_and_makes_no_element(tmp_path, capsys):
    (tmp_path / "Tom & Jerry's shelf").mkdir()
    made = Shelf(tmp_path / "Tom & Jerry's shelf", capsys)
    book = f"{CANARY} R&D's best - A. Writer.kfx"
    made.book(book, text="A book.")
    made.sheet(SHEET, [("c001", book)], ticked=("c001",), titles={"c001": EVIL_TITLE})
    answers = made.sheets / SHEET / "answers.json"
    held = json.loads(answers.read_text(encoding="utf-8"))
    held["rows"][0]["author"] = EVIL_AUTHOR
    answers.write_text(json.dumps(held), encoding="utf-8")
    digest = made.offered("c001", picture(2))
    made.apply()
    epub = made.book(Path(book).with_suffix(".epub").name, text="Built at send time.", cover=stored_bytes(made, digest))
    made.undo("--row", "c001")                              # the mail copy is set aside, and named in the foot
    made.offered("c001", picture(3))
    made.apply()
    mail_log(made, f"<b>{epub.name}</b>", epub.name)

    line = made.result()
    assert (line["by_outcome"], line["set_aside"], line["mailed_before"]) == ({"own_choice": 1}, 1, 1)
    page = made.page(SHEET)
    seen = Elements(page)
    assert set(seen.tags) <= ELEMENTS and "script" not in seen.tags and "<script" not in page.lower()
    assert len(seen.pictures) == 2 and all(src.startswith("file:///") for src in seen.pictures)
    for value in (EVIL_TITLE, EVIL_AUTHOR, book, epub.name, str(made.work / "kept"), str(made.work / "set_aside")):
        assert value in seen.text, value
    assert f'content="{cover_result_page.POLICY}"' in page


def test_the_page_escapes_every_value_of_its_model_also_in_an_address():
    evil = '"><script>alert(1)</script><b title="'
    entry = {"id": evil, "file": evil, "title": evil, "author": evil, "ticked": False, "own": True, "changed": True,
             "outcome": evil + "K", "found_by": evil, "withdrawn_reason": evil, "also_waiting": True, "before_known": True,
             "old_cover": "file:///x" + evil, "new_cover": "file:///y" + evil, "withdrawn_cover": None,
             "mail": evil + "M", "mailed_before": True}
    back = dict(entry, id="c2", changed=False, outcome="put_back", withdrawn_cover="file:///z" + evil, mail=None)
    tried = dict(entry, id="c3", changed=False, outcome="mail_copy:" + evil, mail=None, title=None, author=None)
    model = {"sheet": evil, "written": evil, "kept_dir": evil, "kept_bytes": 5 << 20, "elsewhere": 2,
             "set_aside": [{"name": evil, "path": evil}], "logs": {"folder_found": True, "files": 3, "mailed": 1},
             "entries": [entry, back, tried]}

    page = cover_result_page.render_page(model)
    seen = Elements(page)
    assert set(seen.tags) <= ELEMENTS and "<script" not in page
    assert seen.pictures == ["file:///x" + evil, "file:///y" + evil,
                             "file:///x" + evil, "file:///y" + evil, "file:///z" + evil,
                             "file:///x" + evil, "file:///y" + evil]
    assert seen.text.count(evil) >= 16 and "take 5.0 MB" in seen.text and "None" not in seen.text
    # A kind of cover, a reason and a state of the mail copy that have no words yet stand for themselves.
    assert f"Not changed: its mail copy (the EPUB beside it): {evil}." in seen.text
    assert f"Changed: {evil}K." in seen.text and f"{evil}M" in seen.text


def test_the_page_allows_no_script_and_no_load_from_the_network():
    policy = dict(part.strip().split(" ", 1) for part in cover_result_page.POLICY.split(";"))
    assert policy["default-src"] == "'none'" and policy["img-src"] == "file:"
    assert not any("script" in key for key in policy) and "http" not in cover_result_page.POLICY


def test_every_code_a_cover_can_be_left_with_has_words_and_an_unknown_one_stands_for_itself():
    codes = [cover_file.FILE_CHANGED, cover_file.RENAMED, cover_file.FILE_IN_USE, cover_file.NO_SPACE, cover_file.NOT_A_KFX,
             cover_file.NOT_OPENED, cover_file.DETAILS_CHANGED, cover_file.NO_COVER_TO_REPLACE, cover_file.COVER_PAGE_KEPT,
             cover_file.WRITER_FAILED, cover_file.COVER_DEGRADED, cover_file.COPY_CHANGED, cover_file.TEXT_CHANGED,
             cover_file.PICTURES_CHANGED, cover_file.CONTENTS_CHANGED, cover_file.TIMEOUT, cover_file.KEPT_CHANGED,
             cover_file.JOURNAL_UNREADABLE, cover_file.NAME_TOO_LONG, cover_file.READ_ONLY,
             "picture_missing", "not_ticked", "changed:details", "error", "no_kfx_output"]
    assert all(code in cover_result_page.TRIED_WORDS for code in codes)
    assert cover_result_page.tried_words("a_new_code") == "a_new_code"
    assert cover_result_page.tried_words("mail_copy:file_in_use") == (
        "its mail copy (the EPUB beside it): another program had the file open")
    assert all(state in cover_result_page.STATE_WORDS for state in (
        cover_file.NOT_BACK, cover_file.PUT_BACK, cover_file.CHANGED_SINCE, cover_file.MISSING, cover_file.RENAMED))


def test_a_book_that_its_mail_copy_stopped_says_so(shelf):
    shelf.book(epub_of(1), text="A mail copy.", with_cover=False)
    shelf.offered("c001", picture(2))
    assert shelf.apply(expect=1)["rows"] == {"mail_copy:no_cover_to_replace": ["c001"]}

    assert shelf.result()["by_outcome"] == {"mail_copy:no_cover_to_replace": 1, "no_candidate": 6}
    assert ("Not changed: its mail copy (the EPUB beside it): the file holds no cover of its own to replace."
            in cards(shelf.page(SHEET))["c001"])


# ---------------------------------------------------------------------------------------------------------------
# What it writes, and what it refuses
# ---------------------------------------------------------------------------------------------------------------

def test_the_command_writes_its_page_and_nothing_else(shelf):
    shelf.book(epub_of(1), text="A mail copy.")
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    shelf.undo("--row", "c002")
    logs = mail_log(shelf, epub_of(1))
    folders = (shelf.work, shelf.kindle, shelf.sheets, logs)
    before, lies = {folder: tree(folder) for folder in folders}, shelf.lies()

    shelf.result()
    page = f"result/{SHEET}/result.html"
    assert tree(shelf.work) == before[shelf.work] | {page: sha((shelf.work / page).read_bytes())}
    assert all(tree(folder) == before[folder] for folder in folders[1:]) and shelf.lies() == lies
    shelf.result()                                          # a second page takes the place of the first
    assert sorted(path.name for path in (shelf.work / "result" / SHEET).iterdir()) == ["result.html"]
    assert sorted(path.name for path in (shelf.work / "result").iterdir()) == [SHEET]


def test_a_sheet_that_is_not_there_or_has_no_answers_gets_no_page(shelf):
    assert shelf.result("--sheet", "20200101-1", expect=2)["reason"] == "unknown_sheet"
    shelf.sheet("20261224-1", ROWS)                         # a newer sheet that he has not answered
    assert shelf.result(expect=2)["reason"] == "no_answers"     # the newest is meant, and no older one in its place
    assert shelf.result("--sheet", "20261224-1", expect=2)["reason"] == "no_answers"
    assert not (shelf.work / "result").exists()
    assert shelf.result("--sheet", SHEET)["sheet"] == SHEET


def test_without_any_sheet_there_is_no_page(tmp_path, capsys):
    made = Shelf(tmp_path, capsys)
    assert made.result(expect=2)["reason"] == "no_sheet" and not (made.work / "result").exists()


def test_a_second_command_candidates_that_cannot_be_read_or_a_work_folder_among_the_books_give_no_page(shelf):
    shelf.offered("c001", picture(2))
    with cover_file.locked(shelf.store):
        assert shelf.result(expect=2)["reason"] == "busy"
    (shelf.work / "candidates.json").write_text("{", encoding="utf-8")
    assert shelf.result(expect=3)["reason"] == "candidates_unreadable"
    assert not (shelf.work / "result").exists()
    shelf.work = shelf.kindle / "work"
    assert shelf.result(expect=3)["reason"] == "work_dir_refused" and not shelf.work.exists()


@pytest.mark.parametrize("argv", [["--row", "c001"], ["--all"], ["--rehearse"], ["--log-dir"], ["--picture", "x.png"]])
def test_a_command_that_cannot_be_read_is_usage(shelf, argv):
    assert shelf.result(*argv, expect=3)["reason"] == "usage" and not (shelf.work / "result").exists()


def test_what_a_broken_run_left_is_closed_before_the_page_is_written(shelf, monkeypatch):
    shelf.offered("c001", picture(2))
    with monkeypatch.context() as patch:
        killed_at(patch, "intent_written")
        with pytest.raises(Crash):
            shelf.apply()

    line = shelf.result()
    assert line["settled"] == {"not_done": 1} and list(line)[-1] == "exit_code"
    assert line["by_outcome"] == {"no_candidate": 6, "waiting": 1}
    assert "settled" not in shelf.result()


def test_no_line_and_no_log_entry_holds_a_title_a_file_name_or_a_path(shelf, caplog):
    caplog.set_level(logging.INFO)
    shelf.book(epub_of(1), text="A mail copy.")
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    shelf.undo("--row", "c002")
    mail_log(shelf, epub_of(1))
    said = []
    for run in (lambda: shelf.result(), lambda: shelf.result("--sheet", "20200101-1", expect=2),
                lambda: shelf.result("--row", name(1), expect=3)):
        run()
        said.append(shelf.said)

    everything = "".join(said) + caplog.text
    assert CANARY not in everything and ADDRESS not in everything
    assert str(shelf.work.parent) not in everything and json.dumps(str(shelf.work.parent))[1:-1] not in everything
    assert "result: sheet=" in caplog.text


# ---------------------------------------------------------------------------------------------------------------
# What a review found
# ---------------------------------------------------------------------------------------------------------------

def test_a_book_put_back_and_then_converted_again_or_gone_is_not_said_to_be_as_before(shelf):
    shelf.offered("c001", picture(2))
    shelf.offered("c002", picture(3))
    shelf.apply()
    shelf.undo("--all")
    shelf.book(name(1), text="Converted again.")
    (shelf.kindle / name(2)).unlink()

    assert shelf.result()["by_outcome"] == {"changed_since": 1, "missing": 1, "no_candidate": 5}
    text = cards(shelf.page(SHEET))
    for row, state in (("c001", "changed_since"), ("c002", "missing")):
        assert cover_result_page.STATE_WORDS[state] in text[row] and "as it was before" not in text[row]


def test_a_new_sheet_of_a_book_converted_again_shows_what_is_offered_for_it_now(shelf):
    shelf.offered("c001", picture(2))
    shelf.apply()
    shelf.book(name(1), text="Converted again.", with_cover=False)
    new_sheet = "20261224-1"
    shelf.sheet(new_sheet, ROWS, ticked=IDS)                # built from the new file
    offered = shelf.offered("c001", picture(5))
    assert shelf.apply("--row", "c001", expect=1)["rows"] == {"no_cover_to_replace": ["c001"]}

    line = shelf.result()
    assert line["sheet"] == new_sheet and line["by_outcome"] == {"no_candidate": 6, "no_cover_to_replace": 1}
    page = shelf.page(new_sheet)
    assert "Not changed: the file holds no cover of its own to replace." in cards(page)["c001"]
    assert "the sheet was built after the change" not in cards(page)["c001"]
    assert figures(page)["c001"] == [("before", None), ("offered", stored(shelf, offered))]
    # The older sheet was built from another file: there the book is one that changed since.
    assert shelf.result("--sheet", SHEET)["by_outcome"] == {"changed_since": 1, "no_candidate": 6}


def test_a_ticked_book_that_is_gone_before_any_change_is_said_to_be_missing(shelf):
    (shelf.kindle / name(3)).unlink()
    assert shelf.result()["by_outcome"] == {"missing": 1, "no_candidate": 6}
    assert cover_result_page.STATE_WORDS["missing"] in cards(shelf.page(SHEET))["c003"]


def test_what_the_journal_says_of_a_change_is_on_no_line_and_makes_no_address_unless_it_is_what_it_should_be(shelf):
    book = shelf.kindle / name(1)
    with cover_file.locked(shelf.store):
        cover_file.change(shelf.store, book, picture(2), expected=sha(book.read_bytes()), calibre=shelf.calibre,
                          record={"kind": f"{CANARY} no kind"})
    line = shelf.result()
    assert line["by_outcome"] == {"applied": 1, "no_candidate": 6} and CANARY not in shelf.said

    (shelf.work.parent / "elsewhere.jpg").write_bytes(picture(3))       # a picture outside the pictures folder
    journal = shelf.work / "journal.jsonl"
    lines = [json.loads(text) for text in journal.read_text(encoding="utf-8").splitlines()]
    for entry in lines:
        if entry.get("op") == "change":
            entry["picture"] = "..\\..\\elsewhere"
    journal.write_text("".join(json.dumps(entry) + "\n" for entry in lines), encoding="utf-8")
    shelf.result()
    assert figures(shelf.page(SHEET))["c001"][1] == ("now", None)


def marked_encrypted(path: Path, member: str) -> Path:
    """A zip whose member is marked as encrypted: it lists the member, and reading it fails."""
    raw = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as archive:
        local = archive.getinfo(member).header_offset
    central = raw.find(b"PK\x01\x02")
    while raw[central + 46:central + 46 + len(member)] != member.encode():
        central = raw.find(b"PK\x01\x02", central + 4)
        assert central != -1
    raw[local + 6] |= 1
    raw[central + 8] |= 1
    path.write_bytes(bytes(raw))
    return path


def test_a_damaged_mail_copy_is_unread_and_the_page_is_written_all_the_same(shelf):
    digests = [shelf.offered(row, picture(seed)) for seed, row in enumerate(IDS[:2], 2)]
    shelf.apply()
    marked_encrypted(real_epub(shelf.kindle / epub_of(1), stored_bytes(shelf, digests[0])), "content.opf")
    marked_encrypted(real_epub(shelf.kindle / epub_of(2), stored_bytes(shelf, digests[1])), "cover.jpg")
    shelf.calibre = None                                    # as the command runs outside the tests
    assert shelf.result()["mail"] == {"mail_copy_unread": ["c001", "c002"]}


def test_a_file_name_that_utf8_cannot_hold_stops_neither_the_offer_nor_the_page(tmp_path, capsys):
    odd = f"{CANARY} half \ud83d pair - Writer.kfx"         # half a surrogate pair: Windows allows it in a name
    shelf = Shelf(tmp_path, capsys)
    shelf.book(odd, text="A book.")
    shelf.sheet(SHEET, [("c001", odd)], ticked=("c001",))
    shelf.offered("c001", picture(2))
    assert shelf.candidates()[0]["name"] == odd
    assert shelf.apply()["rows"] == {"changed": ["c001"]}
    assert shelf.result()["by_outcome"] == {"own_choice": 1}
    assert "half ? pair" in cards(shelf.page(SHEET))["c001"]
