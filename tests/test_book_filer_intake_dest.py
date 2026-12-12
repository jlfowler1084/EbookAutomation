"""EB-402 Unit 5: the one destination function."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import intake_dest as dest  # noqa: E402

HASH = "ab12cd34" + "0" * 56
SHELF = ("History", "Ancient & Classical")


def roots(tmp_path, limit=240):
    return dest.Roots(tmp_path / "Books", tmp_path / "docs" / "From_Book_Library", limit)


def book(tmp_path, *, limit=240, taken=lambda folder, name: False, **kwargs):
    args = {"shelf": SHELF, "author": "Writer, Ann", "title": "A Long Winter", "year": 1999, "content_hash": HASH,
            "ext": ".pdf", **kwargs}
    return dest.destination(dest.ROUTE_BOOK, roots=roots(tmp_path, limit), taken=taken, **args)


def test_a_books_folder_and_name(tmp_path):
    got = book(tmp_path)
    assert got.folder == tmp_path / "Books" / "History" / "Ancient & Classical" / "Writer, Ann"
    assert (got.name, got.flags, got.refusal) == ("Writer, Ann - A Long Winter (1999).pdf", (), "")


def test_a_name_that_is_taken_gets_the_hash_mark(tmp_path):
    got = book(tmp_path, taken=lambda folder, name: "[sha" not in name)
    assert got.name == "Writer, Ann - A Long Winter (1999) [sha ab12cd34].pdf"
    assert got.flags == (dest.FLAG_IN_USE,)


def test_a_long_name_is_shortened_and_flagged(tmp_path):
    limit = len(str(tmp_path)) + 110
    got = book(tmp_path, limit=limit, title="Word " * 60)
    assert got.flags == (dest.FLAG_SHORTENED,) and "…" in got.name and got.name.endswith("(1999).pdf")
    assert len(str(got.folder / got.name)) <= limit


def test_a_mark_that_pushes_a_name_over_the_limit_gives_both(tmp_path):
    plain = book(tmp_path, title="Word " * 8)
    limit = len(str(plain.folder / plain.name)) + 3
    got = book(tmp_path, limit=limit, title="Word " * 8, taken=lambda folder, name: "[sha" not in name)
    assert got.flags == (dest.FLAG_SHORTENED, dest.FLAG_IN_USE)
    assert len(str(got.folder / got.name)) <= limit and "[sha ab12cd34]" in got.name


def test_a_typed_name_over_the_limit_is_refused(tmp_path):
    got = book(tmp_path, limit=len(str(tmp_path)) + 80, title="", name="x" * 200, typed=True)
    assert got.refusal == dest.REFUSED_TOO_LONG


def test_a_typed_name_gives_its_own_author_folder_and_no_second_extension(tmp_path):
    got = book(tmp_path, title="", name="Other, Bo - Their Book.pdf", typed=True)
    assert (got.folder.name, got.name) == ("Other, Bo", "Other, Bo - Their Book.pdf")


def test_a_document_or_a_duplicate_over_the_limit_is_refused(tmp_path):
    r = roots(tmp_path, len(str(tmp_path)) + 40)
    for route, kwargs in ((dest.ROUTE_DOCUMENT, {"name": "y" * 100}), (dest.ROUTE_DUPLICATE, {"relative": "a/" + "y" * 100})):
        got = dest.destination(route, roots=r, content_hash=HASH, ext=".pdf", taken=lambda f, n: False, **kwargs)
        assert got.refusal == dest.REFUSED_TOO_LONG, route


def test_a_document_keeps_its_own_name_and_a_duplicate_its_relative_path(tmp_path):
    common = {"roots": roots(tmp_path), "content_hash": HASH, "ext": ".pdf", "taken": lambda f, n: False}
    doc = dest.destination(dest.ROUTE_DOCUMENT, name="My Letter", **common)
    assert (doc.folder, doc.name) == (tmp_path / "docs" / "From_Book_Library", "My Letter.pdf")
    dup = dest.destination(dest.ROUTE_DUPLICATE, relative="sub one/two/Copy.pdf", **common)
    assert (dup.folder, dup.name) == (tmp_path / "Books" / "_Duplicates_Pending" / "sub one" / "two", "Copy.pdf")


@pytest.mark.parametrize("bad", ["CON", "nul .txt", "trailing dots... ", "a: b", "bell\x07name", "over‮ride", "c1\x85x"])
def test_every_title_gives_a_name_windows_can_hold_inside_the_root(tmp_path, bad):
    for kwargs in ({"title": bad}, {"title": "", "name": bad}, {"author": bad}, {"title": "", "name": bad, "typed": True}):
        got = book(tmp_path, **kwargs)
        assert got.refusal == "", kwargs
        for part in (*got.folder.relative_to(tmp_path / "Books").parts, got.name):
            assert not set(part) & set('<>:"/\\|?*‮') and all(ord(c) >= 32 and not 0x7F <= ord(c) < 0xA0 for c in part)
            assert part == part.rstrip(". ") and part.split(".")[0].strip().upper() not in ("CON", "NUL")
        assert (tmp_path / "Books").resolve() in (got.folder / got.name).resolve().parents


@pytest.mark.parametrize("typed", ["..", "../up", "a\\..\\..\\b", "...", " . "])
def test_a_typed_name_that_climbs_or_is_empty_is_refused(tmp_path, typed):
    assert book(tmp_path, title="", name=typed, typed=True).refusal == dest.REFUSED_BAD_NAME


def test_a_duplicate_path_that_climbs_stays_inside(tmp_path):
    got = dest.destination(dest.ROUTE_DUPLICATE, roots=roots(tmp_path), content_hash=HASH, ext=".pdf",
                           taken=lambda f, n: False, relative="../../up.pdf")
    assert (got.folder, got.name) == (tmp_path / "Books" / "_Duplicates_Pending", "up.pdf")


def test_a_document_named_twice_over_with_its_extension_keeps_its_own_name(tmp_path):
    got = dest.destination(dest.ROUTE_DOCUMENT, roots=roots(tmp_path), content_hash=HASH, ext=".pdf",
                           taken=lambda f, n: False, name="report.pdf")
    assert got.name == "report.pdf.pdf"
