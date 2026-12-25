"""The page of what a cover pass did (EB-496, stage 2, Unit 5).

``render_page`` turns a plain model (built by ``cover_change.py result``) into one HTML page for Joe: for
every ticked book of a sheet, and every book changed by name, the cover before, the cover now or offered,
where it came from or why nothing changed, and whether the book can be mailed.

* Every value goes through :func:`_text`, in text and in attributes: a title, a file name and a path come
  from books and folders, not from this tool.
* The page holds no script, and its policy line allows none and no load from the network.
* The words for each code are here, in one place. A code without words is shown as it is.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence

POLICY = "default-src 'none'; img-src file:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

# Where the cover of a changed book came from.
SOURCE_WORDS = {
    "own_choice": "your own picture",
    "cut": "the front, cut out of the book's own cover",
    "published": "the published cover",
}
FOUND_BY_WORDS = {
    "sheet": "found by the title, author and year on the sheet",
    "given": "found by details given on the command",
}
# How a book stands that carries no cover of this tool's now.
STATE_WORDS = {
    "not_back": "The cover was withdrawn, but the file still carries it: the undo did not finish. "
                "Run undo for this row again.",
    "put_back": "Put back: the book is as it was before.",
    "changed_since": "The file is not the one this tool left (converted again, or replaced), so the cover is "
                     "not in it. The first file is still kept.",
    "missing": "No file lies under this name any more.",
    "renamed": "The file was renamed or moved after its cover went in.",
    "waiting": "A cover is offered and not put in yet.",
    "no_candidate": "Not changed: no cover has been offered or found for it yet.",
}
# Why a cover that was tried did not go in.
TRIED_WORDS = {
    "changed:file": "the file is not the one the cover was offered for (converted again, or replaced)",
    "renamed": "the file this tool changed lies under another name now",
    "file_in_use": "another program had the file open",
    "no_space": "there was not enough room on a disk",
    "not_a_kfx": "the file is no KFX file, and only a KFX file can take a cover for now",
    "name_too_long": "the file's name leaves no room for the names this tool needs beside it",
    "read_only": "the file is marked read-only",
    "not_opened": "Calibre could not open the file",
    "details_changed": "the new file's title, author or other details came out changed, so it was thrown away",
    "no_cover_to_replace": "the file holds no cover of its own to replace",
    "cover_page_kept": "the book's first page would have kept the old cover",
    "writer_failed": "Calibre wrote no new file",
    "cover_degraded": "the cover read back from the new file was not the picture, so it was thrown away",
    "copy_changed": "the working copy changed while it was read",
    "text_changed": "the new file's text came out changed, so it was thrown away",
    "pictures_changed": "the new file's other pictures came out changed, so it was thrown away",
    "contents_changed": "the new file's contents list came out changed, so it was thrown away",
    "timeout": "Calibre took too long",
    "kept_changed": "the kept first file no longer has its bytes",
    "picture_missing": "the stored picture is gone or altered",
    "not_ticked": "the row is not ticked any more",
    "changed:details": "the title or the author on the sheet changed after the cover was found",
    "error": "an error nobody foresaw",
    "journal_unreadable": "the journal could not be read",
    "no_kfx_output": "Calibre's KFX Output plugin was not found",
}
# Why the lookup of a published cover gave none.
LOOKUP_WORDS = {
    "none_found": "Open Library lists no edition of it with this title, author and language",
    "no_cover": "Open Library lists the edition, and no book site has a cover of it",
    "too_small": "the published cover is too small",
    "year_differs": "Open Library lists the book, but no edition of the year its file gives",
    "no_year": "its file gives no year, and a published cover is taken only for an edition of the same year",
    "details_missing": "it has no title or no author that could be looked up",
    "own": "it is your own book: no published cover is looked up for it or put in",
    "not_asked": "the lookup was stopped before this book was reached; the next one asks",
}
COULD_NOT_ASK = "could_not_ask"
COULD_NOT_ASK_WORDS = "the book sites did not answer all that was asked; the next lookup asks again"
MATCH_WORDS = {"title_author_year": "the same title, author and year"}
MAIL_COPY = "mail_copy:"
MAIL_WORDS = {
    "mail_ready": "Can be mailed now: the mail copy beside it carries the new cover.",
    "mail_copy_older": "The mail copy beside it is older than the Kindle file: it holds an earlier conversion's "
                       "text and is not mailed.",
    "mail_copy_other_cover": "The mail copy beside it holds another cover, not the new one. Mailed as it is, the "
                             "book arrives with that one.",
    "mail_copy_no_cover": "The mail copy beside it holds no cover. Mailed as it is, the book arrives without one.",
    "mail_copy_unread": "The mail copy beside it could not be read.",
    "no_mail_copy": "No mail copy lies beside it. Send-ToKindle -Email builds one with the new cover, when it is "
                    "run from a checkout that has that change (EB-496, #356). An older checkout builds one "
                    "without any cover and leaves it beside the book.",
}
MAILED_BEFORE = ("Mailed before, by the logs: an old copy is on the Kindle. It keeps its old cover and its reading "
                 "place; the new cover shows on a copy mailed now, which is a second copy.")

_YEAR = re.compile(r"[12]\d{3}")
_ISBN = re.compile(r"97[89]\d{10}|\d{9}[\dX]")

_CSS = """
body { font-family: system-ui, "Segoe UI", sans-serif; margin: 0; padding: 1rem 1.5rem; color: #1c1c1c;
       background: #f4f3f0; line-height: 1.4; }
h1 { font-size: 1.4rem; margin: 0 0 .5rem; }
h2 { font-size: 1.1rem; margin: 1.5rem 0 .5rem; }
.top, footer { max-width: 60rem; }
.grid { display: flex; flex-wrap: wrap; gap: 1rem; align-items: stretch; }
.card { width: 22rem; background: #fff; border: 1px solid #aaa; padding: .6rem; overflow-wrap: anywhere; }
.card.changed { border: 3px solid #1c1c1c; }
.id { font-weight: bold; margin-right: .5rem; }
.file { font-size: .8rem; color: #444; margin: .25rem 0; }
.pair { display: flex; gap: .5rem; }
figure { margin: .25rem 0; flex: 1; text-align: center; font-size: .8rem; }
figure img { max-width: 100%; max-height: 240px; background: #555; }
.tile { display: flex; align-items: center; justify-content: center; height: 240px; background: #b0b0b0; }
.what { font-weight: bold; }
.mail, .mailed, .edition { font-size: .9rem; }
"""


# What the second picture of a book is that carries no cover of this tool's now.
_SECOND_CAPTION = {"not_back": "still in the file", "changed_since": "was put in", "missing": "was put in",
                   "renamed": "was put in"}


def _text(value: object) -> str:
    """Every value written into the page goes through here, in text and in attributes."""
    return html.escape("" if value is None else str(value), quote=True)


def tried_words(code: str) -> str:
    """Why a cover did not go in, in words; a code without words stands for itself."""
    if code.startswith(MAIL_COPY):
        return "its mail copy (the EPUB beside it): " + TRIED_WORDS.get(code[len(MAIL_COPY):], code[len(MAIL_COPY):])
    if code.startswith(COULD_NOT_ASK):
        return COULD_NOT_ASK_WORDS
    return TRIED_WORDS.get(code) or LOOKUP_WORDS.get(code, code)


def _lookup_more(outcome: str, lookup: object) -> str:
    """What the lookup measured: the size of a cover that was too small, or how far off the nearest year lay."""
    lookup = lookup if isinstance(lookup, Mapping) else {}
    size, distance = lookup.get("small"), lookup.get("year_distance")
    if outcome == "too_small":
        sound = isinstance(size, Sequence) and len(size) == 2 and all(type(side) is int for side in size)
        return f": {size[0]} x {size[1]} pixels" if sound else ""
    if outcome == "year_differs":
        if type(distance) is not int:
            return "; the site gives no year for any"
        return f"; the nearest edition is {distance} year{'' if distance == 1 else 's'} away"
    return ""


def edition_words(edition: object) -> str | None:
    """The edition a published cover is of, as the book site gives it; None when nothing is known of it.

    A year and an ISBN count only as digits: whatever else stands in their place is left off.
    """
    if not isinstance(edition, Mapping) or not isinstance(edition.get("title"), str) or not edition["title"]:
        return None
    words = f'The published cover is of "{edition["title"]}"'
    if isinstance(edition.get("author"), str) and edition["author"]:
        words += f" by {edition['author']}"
    if type(edition.get("year")) is int and _YEAR.fullmatch(str(edition["year"])):
        words += f", {edition['year']}"
    if isinstance(edition.get("isbn"), str) and _ISBN.fullmatch(edition["isbn"]):
        words += f", ISBN {edition['isbn']}"
    match = MATCH_WORDS.get(edition["match"]) if isinstance(edition.get("match"), str) else None
    return words + (f" ({match})." if match else ".")


def outcome_words(entry: Mapping) -> str:
    """What became of one book, in a sentence or two."""
    outcome = entry["outcome"]
    if entry["changed"]:
        words = "Changed: " + SOURCE_WORDS.get(outcome, outcome)
        if entry.get("found_by") in FOUND_BY_WORDS:
            words += ", " + FOUND_BY_WORDS[entry["found_by"]]
        words += "."
        if entry.get("also_waiting"):
            words += " Another cover has been offered since and is not put in yet."
        return words
    if outcome in STATE_WORDS:
        words = STATE_WORDS[outcome]
        if entry.get("withdrawn_reason") == "not_a_cover":
            words += " The published cover was withdrawn as no actual cover image."
        return words
    return f"Not changed: {tried_words(outcome)}{_lookup_more(outcome, entry.get('lookup'))}."


def _picture(uri: str | None, caption: str, missing: str) -> str:
    shown = f'<img src="{_text(uri)}" alt="{_text(caption)}">' if uri else f'<div class="tile">{_text(missing)}</div>'
    return f"<figure>{shown}<figcaption>{_text(caption)}</figcaption></figure>"


def _card(entry: Mapping) -> str:
    row_id = _text(entry["id"])
    outcome = entry["outcome"]
    no_before = "no cover in the file" if entry.get("before_known") else "the sheet was built after the change"
    before = _picture(entry.get("old_cover"), "before", no_before)
    if entry["changed"]:
        after = _picture(entry.get("new_cover"), "now", "the stored picture is gone")
    elif outcome == "put_back":             # as it was: the old cover in both places, and what was taken out
        after = _picture(entry.get("new_cover"), "now", no_before)
        if entry.get("withdrawn_cover"):
            after += _picture(entry["withdrawn_cover"], "withdrawn", "")
    elif entry.get("new_cover"):
        after = _picture(entry["new_cover"], _SECOND_CAPTION.get(outcome, "offered"), "")
    else:
        after = ""
    marks = []
    if not entry["ticked"]:
        marks.append("Not ticked on the sheet: here because a cover was offered or put in by name.")
    if entry.get("own"):
        marks.append("Your own book.")
    lines = [
        f'<article class="card{" changed" if entry["changed"] else ""}" id="card-{row_id}">',
        f'<div><span class="id">{row_id}</span>{_text(entry.get("title"))}'
        f'{" <span class=by>by " + _text(entry["author"]) + "</span>" if entry.get("author") else ""}</div>',
        f'<p class="file">{_text(entry["file"])}</p>',
        f'<div class="pair">{before}{after}</div>',
        f'<p class="what">{_text(outcome_words(entry))}</p>',
    ]
    if edition_words(entry.get("edition")):
        lines.append(f'<p class="edition">{_text(edition_words(entry["edition"]))}</p>')
    if entry.get("mail"):
        lines.append(f'<p class="mail">{_text(MAIL_WORDS.get(entry["mail"], entry["mail"]))}</p>')
    if entry.get("mailed_before"):
        lines.append(f'<p class="mailed">{_text(MAILED_BEFORE)}</p>')
    lines += [f'<p class="mark">{_text(mark)}</p>' for mark in marks]
    lines.append("</article>")
    return "\n".join(lines)


def _megabytes(count: int) -> str:
    return f"{count / (1 << 20):.1f} MB"


def _foot(model: Mapping) -> str:
    logs = model["logs"]
    if not logs["folder_found"]:
        mailed = "No log folder was found, so nothing is known here of books mailed before."
    elif not logs["mailed"]:
        mailed = f"The daily logs ({logs['files']} read) name no changed book as mailed before."
    else:
        mailed = f"The daily logs ({logs['files']} read) name {logs['mailed']} of the changed books as mailed before."
    lines = [
        "<footer>",
        "<h2>Mailed before</h2>",
        f"<p>{_text(mailed)} A book that was sent another way, or before the logs begin, is not known here.</p>",
        "<h2>Putting a book back</h2>",
        "<p>Every changed book can be put back byte for byte: "
        "<code>python tools\\cover_change.py undo --row ID</code>, or <code>undo --all</code>. The first files are kept in "
        f"<code>{_text(model['kept_dir'])}</code> and take {_text(_megabytes(model['kept_bytes']))}.</p>",
    ]
    if model["set_aside"]:
        items = "".join(f"<li>{_text(item['name'])}: <code>{_text(item['path'])}</code></li>" for item in model["set_aside"])
        lines += ["<h2>Mail copies an undo set aside</h2>",
                  "<p>Each was built with a cover that was then withdrawn, so it was moved out of the Kindle folder:</p>",
                  f'<ul id="set-aside">{items}</ul>']
    if model["elsewhere"]:
        lines.append(f'<p id="elsewhere">Changed books that are not on this sheet: {_text(model["elsewhere"])}.</p>')
    lines.append("</footer>")
    return "\n".join(lines)


def render_page(model: Mapping) -> str:
    """The result page of one sheet. ``model`` is what ``cover_change.py result`` put together."""
    entries: Sequence[Mapping] = model["entries"]
    ticked = [entry for entry in entries if entry["ticked"]]
    named = len(entries) - len(ticked)
    return "\n".join([
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{POLICY}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Cover result {_text(model['sheet'])}</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        '<header class="top">',
        f"<h1>Cover result {_text(model['sheet'])}</h1>",
        f'<p id="summary">{sum(1 for entry in ticked if entry["changed"])} of {len(ticked)} ticked books carry a new '
        f'cover{f"; books here that are not ticked, because a cover was offered or put in by name: {named}" if named else ""}. '
        f"Written {_text(model['written'])}. This page shows how the books stood then; run "
        "<code>result</code> again after a change.</p>",
        "</header>",
        '<main class="grid">',
        "\n".join(_card(entry) for entry in entries),
        "</main>",
        _foot(model),
        "</body>",
        "</html>",
        "",
    ])
