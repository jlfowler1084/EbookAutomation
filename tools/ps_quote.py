"""Quote a value for a ``pwsh -Command`` string (EB-392, EB-421).

The harnesses that call ``Convert-ToKindle`` build one PowerShell command line, with the book's path in it. Book
names come verbatim from third-party download sources and are never sanitized, so a path must reach PowerShell
exactly as it is and must never end its string early.
"""

from __future__ import annotations

import os

# PowerShell's tokenizer counts all five as single quotes, for opening, closing and escaping alike.
PS_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def ps_quote(value: str | os.PathLike) -> str:
    """Wrap ``value`` in a PowerShell *single*-quoted string literal.

    PowerShell single-quoted strings do no interpolation at all: no ``$var``/``$(...)`` expansion and no backtick
    escapes. The only special character is the quote delimiter itself, escaped by doubling (``'`` -> ``''``). A
    double-quoted string does interpolate ``$`` and honour backticks, and the curly double quotes U+201C, U+201D and
    U+201E end it, so a double-quoted path can be changed, cut, or turned into a second statement (EB-421).

    The curly single quotes U+2018, U+2019 (the apostrophe in every "Anna's Archive" file name), U+201A and U+201B
    are single quotes to PowerShell too, so each is doubled as well; a curly apostrophe cannot end the literal early
    (EB-392: five corpus books failed to convert in under a second, pwsh exit 1 with nothing on stderr). A doubled
    quote reads back as that same character.
    """
    text = str(value)
    for quote in PS_SINGLE_QUOTES:
        text = text.replace(quote, quote + quote)
    return "'" + text + "'"
