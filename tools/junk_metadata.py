"""Embedded book metadata that is not real: one rule for the pipeline and the filer (EB-438).

``pattern_db._clean_meta_field`` (the conversion pipeline's metadata) and
``book_filer.metadata`` (the library filer) each kept their own copy of this rule; both
now ask this module. A value it calls junk counts as missing, and each caller then falls
back to the file name as it did before.

Every test compares the whole field, trimmed and in lower case; nothing matches inside a
longer value. The exceptions: the Office title prefixes ("Microsoft Word - <file name>"),
the shape of a one-word user handle, and the uploader handles, which are compared with
punctuation folded to spaces as the filer always compared them.

Standard library only, so the filer can import it without pattern_db's weight.
"""
from __future__ import annotations

import re

# Written into a field instead of leaving it empty, so they count in every field:
# Pdf995 writes "None" (SCRUM-322); "someAuthor" / "someTitle" are a PDF template's own
# field names (EB-376).
PLACEHOLDERS = frozenset({"none", "null", "n/a", "na", "undefined", "nil", "someauthor", "sometitle"})

# What a word processor calls a document that has no title of its own.
JUNK_TITLES = frozenset({"untitled", "unnamed", "document", "microsoft word"})
_NUMBERED_DOCUMENT = re.compile(r"document[0-9]+")  # Document1, Document12
# Office writes "<application> - <file name>" as the title. The spaced hyphen is part of
# the prefix: "Microsoft Word 2019 Step by Step" is a book.
OFFICE_TITLE_PREFIXES = ("microsoft word - ", "microsoft powerpoint - ", "microsoft excel - ")

# The tool that made the file, written where the author belongs (pattern_db also drops
# these from the publisher field, which it fills from the PDF's creator).
SOFTWARE_NAMES = frozenset({
    "microsoft word", "adobe indesign", "adobe acrobat", "latex",
    "pdflatex", "xelatex", "lualatex", "tex", "pdftex", "xetex",
    "quarkxpress", "libreoffice", "openoffice", "google docs",
    "calibre", "prince", "wkhtmltopdf", "phantomjs", "chrome",
    "firefox", "acrobat distiller", "acrobat pdfmaker",
    "microsoft office word", "pages",
})

# The computer's account, written where the author belongs.
ACCOUNT_NAMES = frozenset({"administrator", "admin", "owner", "user", "windows user", "microsoft office user"})

# Uploaders' handles seen as the author of library files (EB-355). Compared with every
# run of characters other than a-z and 0-9 folded to one space, so "Svejk, Josef" is
# "svejk josef".
FAKE_AUTHOR_HANDLES = frozenset({"svejk", "svejk josef"})
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_DIGIT_OR_UNDERSCORE = re.compile(r"[0-9_]")


def _key(value: str) -> str:
    return value.strip().lower()


def is_placeholder(value: str | None) -> bool:
    """A literal placeholder; it counts as missing in any field."""
    return bool(value and value.strip()) and _key(value) in PLACEHOLDERS


def is_software_name(value: str | None) -> bool:
    """The name of the tool that made the file."""
    return bool(value and value.strip()) and _key(value) in SOFTWARE_NAMES


def is_user_handle(value: str | None) -> bool:
    """One token (no space) that is all lower case or holds a digit or an underscore:
    "jroe", "jdoe42", "j_smith". A capitalized single name ("Plato") is not a handle, nor
    are two lower-case words ("bell hooks")."""
    if not value or not value.strip():
        return False
    tokens = value.split()
    if len(tokens) != 1:
        return False
    token = tokens[0]
    return token.islower() or _DIGIT_OR_UNDERSCORE.search(token) is not None


def is_junk_title(value: str | None) -> bool:
    """True when this title counts as missing. Blank is not judged (it is missing already)."""
    if not value or not value.strip():
        return False
    key = _key(value)
    return (
        key in PLACEHOLDERS
        or key in JUNK_TITLES
        or _NUMBERED_DOCUMENT.fullmatch(key) is not None
        or key.startswith(OFFICE_TITLE_PREFIXES)
    )


def is_junk_author(value: str | None) -> bool:
    """True when this author counts as missing. Blank is not judged (it is missing already)."""
    if not value or not value.strip():
        return False
    key = _key(value)
    if key in PLACEHOLDERS or key in ACCOUNT_NAMES or key in SOFTWARE_NAMES:
        return True
    if " ".join(_NON_ALNUM.sub(" ", key).split()) in FAKE_AUTHOR_HANDLES:
        return True
    return is_user_handle(value)
