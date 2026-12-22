"""EB-438: the one junk-metadata rule that pattern_db and the book filer share.

The behaviour of each copy is tested where that copy is (tools/test_metadata.py for
pattern_db, tests/test_book_filer_metadata.py and tests/test_book_filer_scan.py for the
filer). This file tests the rule itself and that both copies use it.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import junk_metadata  # noqa: E402

JUNK_TITLES = [
    "Untitled", "UNTITLED", "unnamed", "Document", "Document1", "document42", "Microsoft Word",
    "someTitle", "Microsoft Word - Document1", "Microsoft Word - Chapter 3.doc",
    "Microsoft PowerPoint - Lecture 4.ppt", "Microsoft Excel - Budget.xls",
    "microsoft word - notes", "  Untitled  ", "\tDocument1\n",
]
REAL_TITLES = [
    "Microsoft Word 2019 Step by Step", "Document Management Handbook", "The Untitled Project",
    "Documents of the Christian Church", "Some Title", "None of the Above",
]
JUNK_AUTHORS = [
    "Administrator", "admin", "ADMIN", "Owner", "owner", "User", "user", "Windows User",
    "Microsoft Office User", "someAuthor", "Microsoft Word", "Adobe InDesign", "LaTeX", "calibre",
    "svejk", "Svejk, Josef", "svejk.josef", "jroe", "jdoe42", "JDoe42", "j_smith", "J_Smith", "1999",
    "  administrator  ",
]
REAL_AUTHORS = [
    "Plato", "Origen", "Homer", "Admin, Jane", "jane doe", "bell hooks", "Andrew Scott Cooper",
    "Cooper, Andrew Scott", "Ann someAuthor", "Administrator of the Estate",
]


@pytest.mark.parametrize("value", JUNK_TITLES)
def test_junk_title(value):
    assert junk_metadata.is_junk_title(value)


@pytest.mark.parametrize("value", REAL_TITLES)
def test_real_title(value):
    assert not junk_metadata.is_junk_title(value)


@pytest.mark.parametrize("value", JUNK_AUTHORS)
def test_junk_author(value):
    assert junk_metadata.is_junk_author(value)


@pytest.mark.parametrize("value", REAL_AUTHORS)
def test_real_author(value):
    assert not junk_metadata.is_junk_author(value)


def test_placeholders_count_in_every_field():
    for value in ("None", "null", "N/A", "undefined", "nil", "someTitle", "someAuthor"):
        assert junk_metadata.is_placeholder(value)
        assert junk_metadata.is_junk_title(value)
        assert junk_metadata.is_junk_author(value)


def test_lists_are_per_field():
    """The title list judges titles and the author list authors, as the decision has them."""
    assert not junk_metadata.is_junk_title("Administrator")
    assert not junk_metadata.is_junk_author("Untitled")
    assert not junk_metadata.is_junk_author("Document")


@pytest.mark.parametrize("value", [None, "", "   "])
def test_blank_is_not_judged(value):
    """Blank is already missing; the callers handle it before they ask."""
    assert not junk_metadata.is_junk_title(value)
    assert not junk_metadata.is_junk_author(value)
    assert not junk_metadata.is_placeholder(value)


def test_both_copies_use_this_module():
    import pattern_db
    from book_filer import metadata as filer_metadata

    assert pattern_db.junk_metadata is junk_metadata
    assert filer_metadata.junk_metadata is junk_metadata
