"""EB-496 Unit 1: a Kindle file's own title, author, year and cover (``tools/book_own_cover.py``).

Calibre is played by a stand-in that records its arguments and writes files as ``ebook-meta`` did in the
probe. The last tests use the installed Calibre on a book made from an invented page. All titles, names
and pictures here are invented.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from PIL import Image

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import book_own_cover  # noqa: E402
from book_own_cover import clean_detail, find_ebook_meta, is_missing_author, is_missing_title, read_own  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "own_details"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
EBOOK_META = Path("C:/nowhere/ebook-meta.exe")     # never started: the stand-in runs instead
CANARY = "ZEBRAQUARTZ"
COPY_NAME = "COPY-NAME-HERE"


def picture(kind: str = "JPEG", size: tuple[int, int] = (600, 800), mode: str = "RGB",
            colour: object = (20, 90, 160)) -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, kind)
    return out.getvalue()


def opf_text(title: str | None, authors: list[str], date: str | None = None, languages: tuple[str, ...] = ()) -> str:
    body = "" if title is None else f"<dc:title>{escape(title)}</dc:title>"
    body += "".join(f"<dc:creator>{escape(a)}</dc:creator>" for a in authors)
    body += "" if date is None else f"<dc:date>{date}</dc:date>"
    body += "".join(f"<dc:language>{escape(code)}</dc:language>" for code in languages)
    return ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf">'
            f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">{body}</metadata></package>')


class Calibre:
    """Stands in for ``ebook-meta``: writes the OPF and the cover where the call names them."""

    def __init__(self, title: str | None = "The Long Road", authors: list[str] | None = None,
                 date: str | None = None, cover: bytes | None = None, opf: str | None = None,
                 writes_opf: bool = True) -> None:
        self.title, self.date, self.cover, self.opf = title, date, cover, opf
        self.authors = ["Ann Smith"] if authors is None else authors
        self.writes_opf = writes_opf
        self.calls: list[tuple[list[str], float]] = []

    def __call__(self, argv, timeout_s: float) -> None:
        argv = list(argv)
        self.calls.append((argv, timeout_s))
        name = Path(argv[1]).stem.replace("_", " ")     # Calibre reads "_" in a file name as a space
        if self.writes_opf:
            text = self.opf if self.opf is not None else opf_text(self.title, self.authors, self.date)
            Path(argv[argv.index("--to-opf") + 1]).write_text(text.replace(COPY_NAME, name), encoding="utf-8")
        if self.cover is not None:
            Path(argv[argv.index("--get-cover") + 1]).write_bytes(self.cover)


def not_a_book() -> Calibre:
    """What Calibre does for a file it cannot read: exit 0, the copy's name, "Unknown", no cover."""
    return Calibre(title=COPY_NAME, authors=["Unknown"])


@pytest.fixture
def temp_root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "temp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


@pytest.fixture
def book(tmp_path) -> Path:
    folder = tmp_path / f"{CANARY} shelf"
    folder.mkdir()
    path = folder / f"{CANARY} Title - {CANARY} Author.kfx"
    path.write_bytes(b"invented bytes")
    return path


def read(book: Path, run) -> book_own_cover.OwnDetails:
    return read_own(book, ebook_meta=EBOOK_META, run=run)


# --------------------------------------------------------------------------- happy paths

def test_reads_title_authors_cover_digest_and_a_bounded_picture(book, temp_root):
    cover = picture(size=(2550, 3300))
    own = read(book, Calibre("Water: Wells & Rivers", ["Zoë Müller", "Ann Smith"], cover=cover))
    assert (own.state, own.title, own.author) == ("cover", "Water: Wells & Rivers", "Zoë Müller & Ann Smith")
    assert (own.title_missing, own.author_missing, own.title_cleaned, own.author_cleaned) == (False,) * 4
    assert own.cover_sha256 == hashlib.sha256(cover).hexdigest()
    with Image.open(io.BytesIO(own.cover_jpeg)) as written:
        written.load()
        assert written.format == "JPEG" and written.mode == "RGB"
        assert max(written.size) == 1000
    assert _gone(temp_root)


@pytest.mark.parametrize("mode, clear", [("RGBA", (0, 0, 0, 0)), ("LA", (0, 0)), ("P", 0)])
def test_a_see_through_png_is_laid_on_white(book, mode, clear):
    image = Image.new(mode, (300, 400), clear)
    out = io.BytesIO()
    image.save(out, "PNG", **({"transparency": 0} if mode == "P" else {}))
    own = read(book, Calibre(cover=out.getvalue()))
    with Image.open(io.BytesIO(own.cover_jpeg)) as written:
        assert written.format == "JPEG"
        assert min(written.convert("RGB").getpixel((0, 0))) > 250


def test_a_small_cover_is_not_enlarged(book):
    with Image.open(io.BytesIO(read(book, Calibre(cover=picture(size=(60, 80)))).cover_jpeg)) as written:
        assert written.size == (60, 80)


def test_a_cover_with_only_the_copys_name_and_unknown_is_a_cover_with_both_missing(book):
    own = read(book, Calibre(COPY_NAME, ["Unknown"], cover=picture()))
    assert (own.state, own.title, own.author) == ("cover", None, None)
    assert own.title_missing and own.author_missing


# --------------------------------------------------------------------------- edge cases

@pytest.mark.parametrize("title", ["Unknown", "UNKNOWN", "untitled", COPY_NAME])
def test_a_title_that_says_nothing_is_no_title(book, title):
    own = read(book, Calibre(title, ["Ann Smith"]))
    assert own.title is None and own.title_missing
    assert own.author == "Ann Smith"


def test_the_copys_name_is_no_title_in_capitals_too(book):
    class Capitals(Calibre):
        def __call__(self, argv, timeout_s):
            self.title = Path(argv[1]).stem.upper()
            super().__call__(argv, timeout_s)

    assert read(book, Capitals()).title is None


def test_each_author_is_tested_before_the_join(book):
    own = read(book, Calibre(authors=["Unknown", "Ann Smith"]))
    assert own.author == "Ann Smith" and not own.author_missing


@pytest.mark.parametrize("author", ["moocow", "Administrator", "someAuthor"])
def test_a_junk_author_is_kept_and_marked_missing(book, author):
    own = read(book, Calibre(authors=[author]))
    assert own.author == author and own.author_missing


@pytest.mark.parametrize("author", ["Plato", "Dads Computer"])
def test_an_author_the_junk_rule_passes_is_not_marked(book, author):
    assert not read(book, Calibre(authors=[author])).author_missing


def test_a_junk_title_is_kept_and_marked_missing(book):
    own = read(book, Calibre("Microsoft Word - draft.doc"))
    assert own.title == "Microsoft Word - draft.doc" and own.title_missing


@pytest.mark.parametrize("value", [None, "", "  ", "Unknown", "UNTITLED", "someTitle", "Document1"])
def test_is_missing_title(value):
    assert is_missing_title(value)


@pytest.mark.parametrize("value, missing", [
    (None, True), ("", True), ("unknown", True), ("Untitled", True), ("Administrator", True),
    ("moocow & Administrator", True), ("moocow & Ann Smith", False), ("Ann Smith", False),
])
def test_is_missing_author_needs_every_joined_name_to_be_missing(value, missing):
    assert is_missing_author(value) is missing


def test_a_title_and_an_author_without_a_cover_file_is_no_cover(book):
    own = read(book, Calibre())
    assert (own.state, own.title, own.author) == ("no_cover", "The Long Road", "Ann Smith")
    assert own.cover_sha256 is None and own.cover_jpeg is None


@pytest.mark.parametrize("date, year", [
    ("0101-01-01T00:00:00+00:00", None),
    (None, None),
    ("2026-12-23T18:51:53.507330-05:00", None),
    ("2026-12-23T00:00:00.507330-05:00", None),
    ("1987-01-01T00:00:00-05:00", 1987),
    ("1987-01-01", 1987),
    ("not a date", None),
])
def test_the_year_is_read_only_from_a_date_of_publication(book, date, year):
    assert read(book, Calibre(date=date)).year == year


@pytest.mark.parametrize(("languages", "language"), [
    (("en",), "en"), (("eng",), "eng"), (("de-AT",), "de-AT"), ((" fr ",), "fr"), (("de", "en"), "de"),
    ((), None), (("",), None), (("und",), None), (("UND",), None), (("", "la"), "la"),
    (("a language that is no code",), None), (("<b>",), None), (("x" * 40,), None),
])
def test_the_language_is_the_first_code_the_file_gives(book, languages, language):
    own = read(book, Calibre(opf=opf_text("The Long Road", ["Ann Smith"], languages=languages)))
    assert own.language == language and own.title == "The Long Road"


def test_a_tab_is_removed_and_a_long_value_is_cut_and_both_are_marked(book):
    own = read(book, Calibre("Water\tWells", ["x" * 3000]))
    assert own.title == "WaterWells" and own.title_cleaned
    assert own.author == "x" * book_own_cover.MAX_DETAIL_CHARS and own.author_cleaned


@pytest.mark.parametrize("value", ["plain", "a\tb\nc\x7f\x85", "y" * 3000, "lone \ud800 half", " spaced "])
def test_cleaning_a_cleaned_value_changes_nothing(value):
    cleaned, _ = clean_detail(value)
    assert clean_detail(cleaned) == (cleaned, False)


def test_a_byte_order_mark_is_removed_wherever_it_stands():
    assert clean_detail("\ufeffWater\ufeff Wells") == ("Water Wells", True)
    assert clean_detail("Water Wells") == ("Water Wells", False)


def test_the_wait_grows_with_the_files_size(book):
    book.write_bytes(b"\0" * (8 * 1024 * 1024))
    calibre = Calibre()
    read(book, calibre)
    assert calibre.calls[0][1] == pytest.approx(62.0)


# --------------------------------------------------------------------------- error paths

def _gone(tmp: Path) -> bool:
    """No folder is left. (Files here can be pytest's own capture files.)"""
    return not [path for path in tmp.iterdir() if path.is_dir()]


FAILURES = {
    "not_a_book": (not_a_book, "unreadable:nothing_read"),
    "nothing_written": (lambda: Calibre(writes_opf=False), "unreadable:nothing_read"),
    "broken_opf": (lambda: Calibre(opf=f"<package>{CANARY}"), "unreadable:nothing_read"),
    "cover_empty": (lambda: Calibre(f"{CANARY} held", cover=b""), "unreadable:cover_empty"),
    "cover_not_image": (lambda: Calibre(f"{CANARY} held", cover=CANARY.encode()), "unreadable:cover_not_image"),
    "cover_cut_off": (lambda: Calibre(f"{CANARY} held", cover=picture()[:-200]), "unreadable:cover_not_image"),
    "cover_a_gif": (lambda: Calibre(f"{CANARY} held", cover=picture("GIF")), "unreadable:cover_not_image"),
    "cover_too_large": (lambda: Calibre(f"{CANARY} held", cover=picture("PNG", (8000, 6000), "1", 1)),
                        "unreadable:cover_too_large"),
}


@pytest.mark.parametrize("case", FAILURES)
def test_a_file_that_cannot_be_read_gives_its_code_and_leaves_nothing(case, book, temp_root):
    make, state = FAILURES[case]
    own = read(book, make())
    assert own.state == state
    assert own.cover_sha256 is None and own.cover_jpeg is None
    assert _gone(temp_root)


def test_the_details_are_still_given_when_the_cover_cannot_be_used(book):
    own = read(book, Calibre(cover=b"", date="1987-01-01T00:00:00-05:00"))
    assert (own.title, own.author, own.year) == ("The Long Road", "Ann Smith", 1987)


def test_a_picture_pillow_calls_a_bomb_is_too_large(book, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)
    assert read(book, Calibre(cover=picture(size=(60, 80)))).state == "unreadable:cover_too_large"


def _waiting_calibre(marker: Path):
    """A stand-in that outlasts the wait: a real process with a child of its own, run by the real runner."""
    grandchild = f"import time, pathlib; time.sleep(4); pathlib.Path({str(marker)!r}).write_text('alive')"
    child = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); time.sleep(60)"

    def run(argv, timeout_s):
        book_own_cover.run_calibre([sys.executable, "-c", child], 1.5)

    return run


def test_a_call_over_the_wait_is_stopped_with_everything_under_it(book, temp_root, tmp_path):
    marker = tmp_path / "marker"
    started = time.monotonic()
    own = read(book, _waiting_calibre(marker))
    assert own.state == "unreadable:timeout"
    assert time.monotonic() - started < 30
    time.sleep(4.5)
    assert not marker.exists()
    assert _gone(temp_root)


def test_a_file_that_is_not_there_cannot_be_copied(tmp_path, temp_root):
    calibre = Calibre()
    assert read(tmp_path / "gone.kfx", calibre).state == "unreadable:copy_failed"
    assert calibre.calls == [] and _gone(temp_root)


def _no_copy(source, target):
    Path(target).write_bytes(b"half")
    raise OSError(f"cannot copy {source}")


def test_a_copy_that_fails_halfway_leaves_nothing(book, temp_root, monkeypatch):
    monkeypatch.setattr(shutil, "copyfile", _no_copy)
    assert read(book, Calibre()).state == "unreadable:copy_failed"
    assert _gone(temp_root)


def test_the_temporary_folder_is_removed_when_the_runner_raises(book, temp_root):
    def run(argv, timeout_s):
        Path(argv[3]).write_text("half", encoding="utf-8")
        raise RuntimeError("no such program")

    with pytest.raises(RuntimeError):
        read(book, run)
    assert _gone(temp_root)


# --------------------------------------------------------------------------- guards

def test_calibre_is_given_only_a_copy_and_only_options_that_read(book, temp_root):
    calibre = Calibre(cover=picture())
    before = (book.read_bytes(), book.stat().st_mtime_ns)
    read(book, calibre)
    (argv, _), = calibre.calls
    # Exactly these: --disallow-rendered-cover, which stood here, makes Calibre write the file it reads (EB-496).
    program, copy, opf_option, opf, cover_option, cover = argv
    assert program == str(EBOOK_META)
    assert (opf_option, cover_option) == ("--to-opf", "--get-cover")
    for named in (copy, opf, cover):
        assert Path(named).is_relative_to(temp_root)
    assert Path(copy).suffix == ".kfx"
    assert not any(CANARY in argument for argument in argv)
    assert (book.read_bytes(), book.stat().st_mtime_ns) == before


def _said(capfd, caplog) -> str:
    out, err = capfd.readouterr()
    return out + err + "\n".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)


def test_no_name_or_title_is_printed_or_logged_on_the_happy_path(book, capfd, caplog):
    caplog.set_level(logging.DEBUG)
    own = read(book, Calibre(f"{CANARY} held", [f"{CANARY} writer"], cover=picture()))
    assert own.state == "cover" and CANARY in own.title
    assert CANARY not in _said(capfd, caplog)


@pytest.mark.parametrize("case", [*FAILURES, "timeout", "copy_failed"])
def test_no_name_or_title_is_printed_or_logged_on_a_failure(case, book, capfd, caplog, monkeypatch, tmp_path):
    caplog.set_level(logging.DEBUG)
    if case == "timeout":
        run = _waiting_calibre(tmp_path / "marker")
    else:
        if case == "copy_failed":
            monkeypatch.setattr(shutil, "copyfile", _no_copy)
        run = FAILURES[case][0]() if case in FAILURES else Calibre()
    assert read(book, run).state.startswith("unreadable:")
    assert CANARY not in _said(capfd, caplog)


def test_what_calibre_prints_goes_nowhere(capfd):
    child = f"import sys; print('{CANARY}'); print('{CANARY}', file=sys.stderr)"
    book_own_cover.run_calibre([sys.executable, "-c", child], 60)
    assert capfd.readouterr() == ("", "")


def test_what_a_script_prints_goes_into_the_file_it_is_given_and_nowhere_else(capfd, tmp_path):
    child = "import sys; print('a fixed code'); print('an error', file=sys.stderr)"
    said = tmp_path / "said.txt"
    book_own_cover.run_calibre([sys.executable, "-c", child], 60, stdout=said)
    assert said.read_text(encoding="utf-8").split() == ["a", "fixed", "code"]
    assert capfd.readouterr() == ("", "")
    said.unlink()       # the runner holds it no longer


def test_the_file_is_let_go_also_when_the_call_is_stopped_at_its_time_limit(tmp_path):
    said = tmp_path / "said.txt"
    with pytest.raises(subprocess.TimeoutExpired) as stopped:
        book_own_cover.run_calibre([sys.executable, "-c", "import time; time.sleep(60)"], 0.5, stdout=said)
    said.unlink()       # while the error is still held, and with it the runner's own names
    assert stopped.value.timeout == 0.5


def test_the_covers_own_bytes_are_given_only_when_asked_for(book):
    cover = picture(size=(1600, 2400))
    assert read(book, Calibre(cover=cover)).cover_data is None
    own = read_own(book, ebook_meta=EBOOK_META, run=Calibre(cover=cover), keep_cover=True)
    assert own.cover_data == cover and hashlib.sha256(own.cover_data).hexdigest() == own.cover_sha256
    with Image.open(io.BytesIO(own.cover_jpeg)) as written:
        assert max(written.size) == 1000        # the sheet's picture is still the small one


def test_a_cover_that_cannot_be_used_is_not_given_either(book):
    own = read_own(book, ebook_meta=EBOOK_META, run=Calibre(cover=b"not a picture"), keep_cover=True)
    assert own.state == "unreadable:cover_not_image" and own.cover_data is None


def test_importing_the_module_prints_nothing():
    done = subprocess.run(
        [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(TOOLS)!r}); import book_own_cover"],
        capture_output=True, check=True)
    assert (done.stdout, done.stderr) == (b"", b"")


# --------------------------------------------------------------------------- finding ebook-meta

def test_ebook_meta_is_found_beside_ebook_convert(tmp_path):
    (tmp_path / "ebook-meta.exe").write_bytes(b"stub")
    config = tmp_path / "settings.json"
    config.write_text(json.dumps({"paths": {"calibre": str(tmp_path / "ebook-convert.exe")}}), encoding="utf-8")
    assert find_ebook_meta(config) == tmp_path / "ebook-meta.exe"


@pytest.mark.parametrize("text", [None, "{broken", "{}", '{"paths": {"calibre": "C:/nowhere/ebook-convert.exe"}}'])
def test_no_ebook_meta_is_none(tmp_path, text):
    config = tmp_path / "settings.json"
    if text is not None:
        config.write_text(text, encoding="utf-8")
    assert find_ebook_meta(config) is None


# --------------------------------------------------------------------------- parity with Get-EbookOwnDetails

def test_every_fixture_has_its_expectation():
    assert sorted(path.name for path in FIXTURES.glob("*.opf")) == sorted(EXPECTED)


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_shared_opf_files_give_what_is_expected(name, book):
    own = read(book, Calibre(opf=(FIXTURES / name).read_text(encoding="utf-8")))
    expected = EXPECTED[name]["python"]
    assert {key: getattr(own, key) for key in expected} == expected


# --------------------------------------------------------------------------- the installed Calibre

INSTALLED = find_ebook_meta()
needs_calibre = pytest.mark.skipif(INSTALLED is None, reason="Calibre is not installed")


def _make_book(folder: Path, name: str, *options: str) -> Path:
    page = folder / "page.html"
    page.write_text("<html><body><p>Invented words about water.</p></body></html>", encoding="utf-8")
    made = folder / name
    convert = INSTALLED.with_name("ebook-convert" + INSTALLED.suffix)
    subprocess.run([str(convert), str(page), str(made), "--title", "Water: Wells & Rivers",
                    "--authors", "Zoë Müller & Ann Smith", *options], capture_output=True, check=True, timeout=300)
    return made


@needs_calibre
def test_calibre_reads_a_made_book_letter_for_letter_with_its_cover(tmp_path, temp_root, capfd):
    plain = tmp_path / "plain.jpg"
    plain.write_bytes(picture())
    made = _make_book(tmp_path, "made.azw3", "--cover", str(plain), "--pubdate", "1987-01-01", "--language", "de")
    own = read_own(made, ebook_meta=INSTALLED)
    assert own.language in ("de", "deu", "ger")
    assert (own.state, own.title, own.author, own.year) == (
        "cover", "Water: Wells & Rivers", "Zoë Müller & Ann Smith", 1987)
    with Image.open(io.BytesIO(own.cover_jpeg)) as written:
        assert written.format == "JPEG"
    assert capfd.readouterr() == ("", "")
    assert _gone(temp_root)


@needs_calibre
def test_calibre_gives_no_cover_and_no_year_for_a_book_made_without_them(tmp_path):
    own = read_own(_make_book(tmp_path, "bare.azw3"), ebook_meta=INSTALLED)
    assert (own.state, own.title, own.author, own.year) == (
        "no_cover", "Water: Wells & Rivers", "Zoë Müller & Ann Smith", None)


@needs_calibre
@pytest.mark.parametrize("suffix", [".azw3", ".kfx"])
def test_calibre_gives_nothing_for_a_file_that_is_no_book(tmp_path, suffix):
    path = tmp_path / f"Ann Smith - The Long Road{suffix}"
    path.write_text("not a book", encoding="utf-8")
    own = read_own(path, ebook_meta=INSTALLED)
    assert (own.state, own.title, own.author) == ("unreadable:nothing_read", None, None)
