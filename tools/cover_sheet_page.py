"""What a cover sheet shows, drawn from its rows (EB-496): the proof pages and the page Joe opens.

A proof page holds about twenty covers, each with its row id beneath it, for the session that makes the
first guess. That session is a hosted model, so a page shows row ids and no other text, and the rows of
Joe's own books are on none (his decision).

:func:`render_page` writes ``sheet.html``: one file that loads nothing from outside its folder, with no
network allowed. ``ANSWERS_JS`` builds the answers file. It has no page access, so the tests run the same
text under Node. ``cover_sheet.check_answers`` reads what it writes, and the names and the limit of that
file reach the script through the page's data block.
"""
from __future__ import annotations

import html
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from book_own_cover import MAX_DETAIL_CHARS, clean_detail

ANSWERS_SCHEMA = "cover-sheet-answers/1"
ANSWER_KEYS = ("schema", "sheet", "rows_digest", "saved", "save_id", "page_id", "based_on", "looked_at_all",
               "rows")
ANSWER_ROW_KEYS = ("id", "replace", "title", "author", "own")
ANSWERS_FILE_NAME = "cover-sheet-{sheet}-answers.json"
# The words ``guess`` accepts, and what the page says for each.
REASON_WORDS = {"slip": "a library slip", "blank": "a blank page", "text_page": "a page of plain text",
                "other": "other"}
MARK_WORDS = {"title_page": "a plain title page", "unsure": "unsure"}
_LEFT_OUT_WORDS = {"changed": "it changed while it was read (written again, or removed)",
                   "not_opened": "it could not be opened (another program was using it)"}

PROOF_PER_PAGE = 20
PROOF_COLUMNS = 5
CELL_WIDTH, CELL_HEIGHT = 300, 400     # the box a cover is fitted into
LABEL_HEIGHT = 56
LABEL_SIZE = 40
GAP = 16
# Dark, so that a blank white cover still shows its edges.
PAGE = (64, 64, 64)
TILE = (176, 176, 176)                 # a row without a picture
INK = (255, 255, 255)


def _cell_corner(index: int) -> tuple[int, int]:
    line, column = divmod(index, PROOF_COLUMNS)
    return GAP + column * (CELL_WIDTH + GAP), GAP + line * (CELL_HEIGHT + LABEL_HEIGHT + GAP)


def cell_centre(index: int) -> tuple[int, int]:
    """The middle of the cover box of the ``index``-th cell of a page, from 0."""
    left, top = _cell_corner(index)
    return left + CELL_WIDTH // 2, top + CELL_HEIGHT // 2


def render_proofs(rows: Sequence[Mapping], sheet_dir: Path, per_page: int = PROOF_PER_PAGE,
                  *, stem: str = "proofs/proof") -> list[dict]:
    """Write ``<stem>-NN.png`` under ``sheet_dir`` and return which row ids are on which page.

    A row's ``cover`` is its picture, relative to ``sheet_dir``, or None. Own rows are left out first.
    """
    sheet_dir = Path(sheet_dir)
    shown = [row for row in rows if not row["own"]]
    pages: list[dict] = []
    for start in range(0, len(shown), per_page):
        chunk = shown[start:start + per_page]
        name = f"{stem}-{len(pages) + 1:02d}.png"
        (sheet_dir / name).parent.mkdir(exist_ok=True)
        _render_page(chunk, sheet_dir).save(sheet_dir / name, "PNG")
        pages.append({"file": name, "ids": [row["id"] for row in chunk]})
    return pages


def _render_page(rows: Sequence[Mapping], sheet_dir: Path) -> Image.Image:
    columns = min(len(rows), PROOF_COLUMNS)
    lines = (len(rows) + PROOF_COLUMNS - 1) // PROOF_COLUMNS
    page = Image.new("RGB", (GAP + columns * (CELL_WIDTH + GAP),
                             GAP + lines * (CELL_HEIGHT + LABEL_HEIGHT + GAP)), PAGE)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=LABEL_SIZE)
    for index, row in enumerate(rows):
        left, top = _cell_corner(index)
        if row["cover"]:
            with Image.open(sheet_dir / row["cover"]) as cover:
                fitted = ImageOps.contain(cover.convert("RGB"), (CELL_WIDTH, CELL_HEIGHT),
                                          Image.Resampling.LANCZOS)
            page.paste(fitted, (left + (CELL_WIDTH - fitted.width) // 2, top + (CELL_HEIGHT - fitted.height) // 2))
        else:
            draw.rectangle((left, top, left + CELL_WIDTH - 1, top + CELL_HEIGHT - 1), fill=TILE)
        draw.text((left + CELL_WIDTH // 2, top + CELL_HEIGHT + LABEL_HEIGHT // 2), row["id"],
                  fill=INK, font=font, anchor="mm")
    return page


# =========================================================================== the answers script
# Plain script with no page access: the page embeds it, and the tests run this same text under Node.
ANSWERS_JS = r"""
"use strict";

// The rule of Python's clean_detail: control characters, lone surrogate halves and U+FEFF go, and the
// length is cut, counted in code points. Then the ends are trimmed. (trim() takes U+FEFF for a space and
// Python's strip() does not, so it may not stay in a value.)
function cleanDetail(value, start) {
  var kept = Array.from(String(value)).filter(function (ch) {
    var code = ch.codePointAt(0);
    return !(code <= 0x1f || (code >= 0x7f && code <= 0x9f) || (code >= 0xd800 && code <= 0xdfff) ||
             code === 0xfeff);
  });
  return kept.slice(0, start.limit).join("").trim();
}

function inOrder(keys, values) {
  var out = {};
  keys.forEach(function (key) {
    if (!(key in values)) { throw new Error("no value for a key of the answers file"); }
    out[key] = values[key];
  });
  return out;
}

function sameIds(start, rows) {
  return Array.isArray(rows) && rows.length === start.rows.length && start.rows.every(function (row, i) {
    return rows[i] !== null && typeof rows[i] === "object" && rows[i].id === row.id;
  });
}

function buildAnswers(start, rows, meta) {
  if (!sameIds(start, rows)) { throw new Error("the rows are not the sheet's rows"); }
  return inOrder(start.keys, {
    schema: start.schema,
    sheet: start.sheet,
    rows_digest: start.rows_digest,
    saved: meta.saved,
    save_id: meta.save_id,
    page_id: meta.page_id,
    based_on: meta.based_on,
    looked_at_all: meta.looked_at_all === true,
    rows: rows.map(function (row) {
      return inOrder(start.row_keys, {
        id: row.id,
        replace: row.replace === true,
        title: cleanDetail(row.title, start),
        author: cleanDetail(row.author, start),
        own: row.own === true
      });
    })
  });
}

function answersText(answers) {
  return JSON.stringify(answers, null, 1) + "\n";
}

function readLoaded(start, text) {
  function no(reason) { return { ok: false, reason: reason }; }
  var data;
  try {
    data = JSON.parse(String(text).replace(/^\uFEFF/, ""));
  } catch (error) {
    return no("bad_file");
  }
  if (data === null || typeof data !== "object" || Array.isArray(data) || data.schema !== start.schema) {
    return no("bad_file");
  }
  if (data.sheet !== start.sheet) { return no("other_sheet"); }
  if (data.rows_digest !== start.rows_digest) { return no("changed_rows"); }
  if (!sameIds(start, data.rows)) { return no("incomplete"); }
  var typed = data.rows.every(function (row) {
    return typeof row.replace === "boolean" && typeof row.own === "boolean" &&
      typeof row.title === "string" && typeof row.author === "string";
  });
  if (!typed || typeof data.save_id !== "string" || !/^[0-9a-fA-F]{16,64}$/.test(data.save_id) ||
      typeof data.looked_at_all !== "boolean") {
    return no("bad_file");
  }
  return {
    ok: true,
    save_id: data.save_id,
    looked_at_all: data.looked_at_all,
    rows: data.rows.map(function (row) {
      return { id: row.id, replace: row.replace, title: cleanDetail(row.title, start),
               author: cleanDetail(row.author, start), own: row.own };
    })
  };
}

if (typeof module !== "undefined") {
  module.exports = { cleanDetail: cleanDetail, buildAnswers: buildAnswers, answersText: answersText,
                     readLoaded: readLoaded };
}
"""

# The page's own code: it gathers the fields, calls the functions above and saves the file.
_PAGE_JS = r"""
(function () {
  var start = JSON.parse(document.getElementById("sheet-data").textContent);
  var basedOn = start.based_on;
  var lookedAll = document.getElementById("looked-all");
  var message = document.getElementById("message");
  var shown = document.getElementById("answers-text");
  var large = document.getElementById("large");
  var largeImage = document.getElementById("large-image");
  var opener = null;

  function byId(id) { return document.getElementById(id); }

  function hexId() {
    var bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    return Array.from(bytes, function (b) { return b.toString(16).padStart(2, "0"); }).join("");
  }
  var pageId = hexId();
  var lastSaved = 0;

  function gather() {
    return start.rows.map(function (row) {
      return { id: row.id, replace: byId(row.id + "-replace").checked, title: byId(row.id + "-title").value,
               author: byId(row.id + "-author").value, own: byId(row.id + "-own").checked };
    });
  }
  function state() { return JSON.stringify([gather(), lookedAll.checked]); }
  var savedState = state();

  function count() {
    byId("ticked-count").textContent = String(gather().filter(function (row) { return row.replace; }).length);
  }

  function choose() {
    var choice = document.querySelector("input[name=show]:checked").value;
    start.rows.forEach(function (row) {
      var card = byId("card-" + row.id);
      var show = choice === "all" || (choice === "ticked" && byId(row.id + "-replace").checked) ||
        (choice === "marked" && card.dataset.marked === "1");
      card.hidden = !show;
    });
  }

  function newAnswers() {
    // Saves of one open page are told apart by their time, so a clock that was set back may not put a
    // later save before an earlier one.
    lastSaved = Math.max(Date.now(), lastSaved);
    return buildAnswers(start, gather(), { saved: new Date(lastSaved).toISOString(), save_id: hexId(),
                                           page_id: pageId, based_on: basedOn,
                                           looked_at_all: lookedAll.checked });
  }

  function save() {
    var answers = newAnswers();
    var link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([answersText(answers)], { type: "application/json" }));
    link.download = start.file_name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    // basedOn stays what this page started from. The page cannot tell whether the file was written (a
    // download can be cancelled), and a save that names a file that does not exist goes back to nothing.
    savedState = state();
    message.textContent = "Saved as " + start.file_name + ". Check that the file is in your Downloads folder " +
      "before you close this page. If it is not, use Show my answers as text.";
  }

  function hideText() {
    shown.hidden = true;
    shown.value = "";
  }

  function showText() {
    shown.value = answersText(newAnswers());
    shown.hidden = false;
    shown.focus();
    shown.select();
  }

  var REFUSALS = {
    bad_file: "That file is not a saved answers file.",
    other_sheet: "Those answers belong to another sheet.",
    changed_rows: "Those answers were given on other rows.",
    incomplete: "Those answers do not cover the rows of this sheet."
  };

  function load(event) {
    var file = event.target.files[0];
    event.target.value = "";
    if (!file) { return; }
    file.text().then(function (text) {
      var read = readLoaded(start, text);
      if (!read.ok) {
        message.textContent = REFUSALS[read.reason] + " Nothing was changed.";
        return;
      }
      if (state() !== savedState && !window.confirm("Replace your unsaved changes with the loaded answers?")) {
        return;
      }
      read.rows.forEach(function (row) {
        byId(row.id + "-replace").checked = row.replace;
        byId(row.id + "-title").value = row.title;
        byId(row.id + "-author").value = row.author;
        byId(row.id + "-own").checked = row.own;
      });
      lookedAll.checked = read.looked_at_all;
      basedOn = read.save_id;
      savedState = state();
      count();
      choose();
      hideText();
      message.textContent = "Your saved answers are loaded.";
    }, function () {
      message.textContent = "That file could not be read. Nothing was changed.";
    });
  }

  function closeLarge() {
    if (large.hidden) { return; }
    large.hidden = true;
    largeImage.removeAttribute("src");
    if (opener) { opener.focus(); }
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest("button.cover");
    if (button) {
      opener = button;
      largeImage.src = button.querySelector("img").getAttribute("src");
      largeImage.alt = button.querySelector("img").alt;
      large.hidden = false;
      large.focus();
    }
  });
  large.addEventListener("click", closeLarge);
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") { closeLarge(); }
  });
  // The text that is shown holds the answers as they were: it goes as soon as one is changed. Choosing a
  // view or a file to load changes no answer.
  function isAnswer(target) { return target.name !== "show" && target.id !== "load-file"; }
  document.addEventListener("change", function (event) {
    if (event.target.name === "show") { choose(); } else if (isAnswer(event.target)) { count(); hideText(); }
  });
  document.addEventListener("input", function (event) {
    if (isAnswer(event.target)) { hideText(); }
  });
  byId("save").addEventListener("click", save);
  byId("show-text").addEventListener("click", showText);
  byId("load").addEventListener("click", function () { byId("load-file").click(); });
  byId("load-file").addEventListener("change", load);
  window.addEventListener("beforeunload", function (event) {
    if (state() !== savedState) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  count();
})();
"""

_CSS = """
body { font-family: system-ui, "Segoe UI", sans-serif; margin: 0; padding: 1rem 1.5rem; color: #1c1c1c;
       background: #f4f3f0; line-height: 1.4; }
h1 { font-size: 1.4rem; margin: 0 0 .5rem; }
h2 { font-size: 1.1rem; }
.top { max-width: 60rem; }
.note { background: #fff; border: 1px solid #999; padding: .5rem .75rem; }
.controls { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; margin: .75rem 0; }
fieldset { border: 1px solid #999; display: flex; gap: .75rem; margin: 0; padding: .25rem .75rem; }
button { font: inherit; padding: .3rem .8rem; }
textarea { width: 100%; height: 14rem; font-family: ui-monospace, Consolas, monospace; }
.grid { display: flex; flex-wrap: wrap; gap: 1rem; align-items: stretch; }
.card { width: 15rem; background: #fff; border: 1px solid #aaa; padding: .6rem; margin: 3px;
        overflow-wrap: anywhere; }
.card:has(.f-replace:checked) { border: 6px double #1c1c1c; margin: 0; padding: .4rem; background: #fbe9c8; }
.badge { display: none; font-weight: bold; text-align: center; background: #1c1c1c; color: #fff; }
.card:has(.f-replace:checked) .badge { display: block; }
.card[hidden], #large[hidden] { display: none; }
.cover, .tile { display: flex; align-items: center; justify-content: center; width: 100%; height: 240px;
                padding: 0; margin: .25rem 0; }
.cover { background: #555; border: 0; cursor: zoom-in; }
.cover img { max-width: 100%; max-height: 240px; }
.tile { background: #b0b0b0; text-align: center; }
.id { font-weight: bold; margin-right: .5rem; }
.file { font-size: .8rem; color: #444; margin: .25rem 0; }
.marks { font-size: .85rem; padding-left: 1.1rem; margin: .4rem 0; }
.card label { display: block; font-size: .85rem; }
.card input[type=text] { box-sizing: border-box; width: 100%; font: inherit; font-size: .85rem; }
:focus-visible { outline: 3px solid #0a57c2; outline-offset: 2px; }
#large { position: fixed; inset: 0; background: rgba(0, 0, 0, .85); display: flex; align-items: center;
         justify-content: center; cursor: zoom-out; z-index: 10; }
#large img { max-width: 96vw; max-height: 96vh; }
"""

_POLICY = ("default-src 'none'; img-src file: data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
           "base-uri 'none'; form-action 'none'")


# =========================================================================== the page
def _text(value: object) -> str:
    """Every value written into the page goes through here, in text and in attributes."""
    return html.escape("" if value is None else str(value), quote=True)


def _data_block(state: dict) -> str:
    """JSON that cannot close its own tag."""
    text = json.dumps(state, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def starts_ticked(row: Mapping, guess: Mapping) -> bool:
    """True for a row that is ticked before Joe sees it: its file holds no cover, or the guess calls its
    cover poor."""
    return row["state"] == "no_cover" or row["id"] in guess.get("poor", {})


def _start_state(record: Mapping, guess: Mapping, answers: Mapping | None) -> dict:
    taken = {row["id"]: row for row in answers["rows"]} if answers else {}
    rows = []
    for row in record["rows"]:
        if answers:
            values = taken[row["id"]]
        else:
            values = {"replace": starts_ticked(row, guess),
                      "title": row["title"] or "", "author": row["author"] or "", "own": row["own"]}
        rows.append({"id": row["id"], "replace": values["replace"], "title": values["title"],
                     "author": values["author"], "own": values["own"], "file": row["file"]})
    return {
        "schema": ANSWERS_SCHEMA, "keys": ANSWER_KEYS, "row_keys": ANSWER_ROW_KEYS, "limit": MAX_DETAIL_CHARS,
        "sheet": record["sheet"], "rows_digest": record["rows_digest"],
        "file_name": ANSWERS_FILE_NAME.format(sheet=record["sheet"]),
        "based_on": answers["save_id"] if answers else None,
        "looked_at_all": bool(answers and answers["looked_at_all"]),
        "rows": rows,
    }


def untouched_answers(record: Mapping, guess: Mapping, answers: Mapping | None, *, saved: str, save_id: str,
                      page_id: str) -> dict:
    """The answers file the page would save as it first stands, with no field touched.

    It is ``buildAnswers`` of ``ANSWERS_JS`` on the page's own first values (:func:`_start_state`), for a
    sheet that is answered without the page. ``tests/test_cover_sheet_answers.py`` holds the two together
    under Node. "I looked at every cover" is what the taken ``answers`` say, and is never set here.
    """
    state = _start_state(record, guess, answers)

    def cleaned(value: str) -> str:
        return clean_detail(value)[0].strip()

    values = {
        "schema": state["schema"], "sheet": state["sheet"], "rows_digest": state["rows_digest"],
        "saved": saved, "save_id": save_id, "page_id": page_id, "based_on": state["based_on"],
        "looked_at_all": state["looked_at_all"],
        "rows": [{"id": row["id"], "replace": row["replace"] is True, "title": cleaned(row["title"]),
                  "author": cleaned(row["author"]), "own": row["own"] is True} for row in state["rows"]],
    }
    return {key: values[key] for key in ANSWER_KEYS}


def _marks(row: Mapping, guess: Mapping) -> list[str]:
    """What is marked on a row, in words."""
    marks = []
    state = row["state"]
    if state == "no_cover":
        marks.append("No cover in the file (ticked by the tool).")
    elif state.startswith("unreadable:"):
        marks.append(f"The file could not be read ({state.partition(':')[2]}).")
    if row["title_missing"]:
        marks.append("The title counts as missing.")
    if row["author_missing"]:
        marks.append("The author counts as missing.")
    if row["own"]:
        marks.append("Your own book: the session did not see it, so it has no guess.")
    reason = guess.get("poor", {}).get(row["id"])
    if reason:
        marks.append(f"Guess: {REASON_WORDS[reason]}.")
    mark = guess.get("look", {}).get(row["id"])
    if mark:
        marks.append(f"Look at this one: {MARK_WORDS[mark]}.")
    return marks


def _card(row: Mapping, values: Mapping, guess: Mapping) -> str:
    row_id = _text(row["id"])
    if row["cover"]:
        picture = (f'<button type="button" class="cover" aria-label="Show cover {row_id} large">'
                   f'<img src="{_text(row["cover"])}" alt="{row_id}"></button>')
    elif row["state"].startswith("unreadable:"):
        picture = f'<div class="tile">could not be read ({_text(row["state"].partition(":")[2])})</div>'
    else:
        picture = '<div class="tile">no cover in the file</div>'
    marked = row["id"] in guess.get("look", {}) or row["state"].startswith("unreadable:")
    checked = {True: " checked", False: ""}
    marks = "".join(f"<li>{_text(mark)}</li>" for mark in _marks(row, guess))
    return "\n".join([
        f'<article class="card" id="card-{row_id}" data-marked="{int(marked)}">',
        '<div class="badge" aria-hidden="true">WILL BE REPLACED</div>',
        picture,
        f'<div><span class="id">{row_id}</span></div>',
        f'<p class="file">{_text(row["file"])}</p>',
        f'<label><input type="checkbox" class="f-replace" id="{row_id}-replace" autocomplete="off"'
        f'{checked[values["replace"]]}> Replace this cover</label>',
        f'<label for="{row_id}-title">Title</label>',
        f'<input type="text" class="f-title" id="{row_id}-title" autocomplete="off" '
        f'value="{_text(values["title"])}">',
        f'<label for="{row_id}-author">Author</label>',
        f'<input type="text" class="f-author" id="{row_id}-author" autocomplete="off" '
        f'value="{_text(values["author"])}">',
        f'<label><input type="checkbox" class="f-own" id="{row_id}-own" autocomplete="off"'
        f'{checked[values["own"]]}> My own book</label>',
        f'<ul class="marks">{marks}</ul>' if marks else "",
        "</article>",
    ])


def _left_out(left_out: Sequence[Mapping]) -> str:
    if not left_out:
        return ""
    items = "".join(f'<li>{_text(item["file"])}: {_text(_LEFT_OUT_WORDS.get(item["reason"], item["reason"]))}</li>'
                    for item in left_out)
    return f'<footer id="left-out"><h2>Files left out of this sheet</h2><ul>{items}</ul></footer>'


def render_page(record: Mapping, guess: Mapping | None = None, answers: Mapping | None = None) -> str:
    """The page of one sheet. ``record`` is its ``rows.json``, ``guess`` its ``guess.json``.

    With ``answers`` (a checked answers file) the fields start from them instead of from the guess.
    """
    guess = guess or {}
    state = _start_state(record, guess, answers)
    cards = "\n".join(_card(row, values, guess) for row, values in zip(record["rows"], state["rows"]))
    ticked = sum(values["replace"] for values in state["rows"])
    taken = ('<p class="note" id="from-answers">This page was written from the answers you saved at '
             f'{_text(answers["saved"])}, which have been taken.</p>') if answers else ""
    looked = " checked" if state["looked_at_all"] else ""
    return "\n".join([
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{_POLICY}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Cover sheet {_text(record['sheet'])}</title>",
        f"<style>{_CSS}</style>",
        "</head>",
        "<body>",
        '<header class="top">',
        f"<h1>Cover sheet {_text(record['sheet'])}</h1>",
        taken,
        "<p>Tick a cover that is not the book's cover: a library slip, a blank page, a page of plain text. "
        "A plain title page is your call. Nothing changes yet: no book is touched by ticking or saving. "
        "Titles and authors matter only for the books you tick. Click a cover to see it large.</p>",
        '<div class="controls">',
        f'<strong>Ticked: <span id="ticked-count">{ticked}</span> of {len(record["rows"])}</strong>',
        "<fieldset><legend>Show</legend>",
        '<label><input type="radio" name="show" value="all" autocomplete="off" checked> All rows</label>',
        '<label><input type="radio" name="show" value="ticked" autocomplete="off"> Ticked rows</label>',
        '<label><input type="radio" name="show" value="marked" autocomplete="off"> Marked rows '
        "(look at this one, or could not be read)</label>",
        "</fieldset></div>",
        '<div class="controls">',
        f'<label><input type="checkbox" id="looked-all" autocomplete="off"{looked}> I looked at every cover'
        "</label>",
        '<button type="button" id="save">Save my answers</button>',
        '<button type="button" id="show-text">Show my answers as text</button>',
        '<button type="button" id="load">Load my saved answers</button>',
        '<input type="file" id="load-file" accept=".json,application/json" hidden>',
        "</div>",
        '<p id="message" role="status"></p>',
        '<textarea id="answers-text" aria-label="My answers as text" readonly hidden></textarea>',
        "</header>",
        '<main class="grid">',
        cards,
        "</main>",
        _left_out(record["left_out"]),
        '<div id="large" tabindex="-1" hidden><img id="large-image" alt=""></div>',
        f'<script type="application/json" id="sheet-data">{_data_block(state)}</script>',
        f"<script>{ANSWERS_JS}{_PAGE_JS}</script>",
        "</body>",
        "</html>",
        "",
    ])
