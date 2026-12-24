"""EB-496: the cover sheet page's own script, run under Node with a stand-in page.

The script is the one a built ``sheet.html`` holds (``ANSWERS_JS`` and the page's own code). The stand-in
gives it only what it touches, and events go up to the document as they do in a browser. Each test plays
a list of steps on one open page and reads what the page shows and saves. These tests need ``node`` and
fail without it. All titles, names and pictures here are invented.
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

# The helpers and fixtures of the page and take tests (the page tests put ``tools`` on the path).
from test_cover_sheet_answers import downloads, name_of, never_the_real_folders, put, take, taken  # noqa: F401
from test_cover_sheet_page import FOUR, build, guess, kindle, page_of, record_of, work  # noqa: F401

import cover_sheet  # noqa: E402
import cover_sheet_page  # noqa: E402

_DRIVER = r"""
"use strict";
const fs = require("fs");
const vm = require("vm");
const input = JSON.parse(fs.readFileSync(0, "utf8"));

const elements = {};
const onDocument = {};
const onWindow = {};
const blobs = {};
let downloaded = null;
let clock = null;
let choice = "all";
let confirms = 0;
let confirmAnswer = false;
let focused = null;

function fire(table, type, event) { (table[type] || []).forEach(function (run) { run(event); }); }
function bubble(node, type) {
  const event = { target: node };
  fire(node.listeners, type, event);
  fire(onDocument, type, event);
}
function element(id, extra) {
  return Object.assign({
    id: id, name: "", value: "", checked: false, hidden: false, textContent: "", dataset: {}, listeners: {},
    addEventListener: function (type, run) { (this.listeners[type] = this.listeners[type] || []).push(run); },
    click: function () { bubble(this, "click"); },
    focus: function () { focused = this.id; },
    select: function () {},
    closest: function () { return null; },
    removeAttribute: function (key) { this[key] = ""; }
  }, extra || {});
}
function add(id, extra) { elements[id] = element(id, extra); }

add("sheet-data", { textContent: JSON.stringify(input.state) });
add("looked-all", { checked: input.looked });
add("answers-text", { hidden: true });
add("large", { hidden: true });
add("large-image", { src: "", alt: "" });
["message", "ticked-count", "save", "show-text", "load", "load-file"].forEach(function (id) { add(id); });
input.rows.forEach(function (row) {
  add(row.id + "-replace", { checked: row.replace });
  add(row.id + "-title", { value: row.title });
  add(row.id + "-author", { value: row.author });
  add(row.id + "-own", { checked: row.own });
  add("card-" + row.id, { dataset: { marked: input.marked[row.id] } });
});

const context = {
  document: {
    getElementById: function (id) {
      if (!(id in elements)) { throw new Error("no element " + id); }
      return elements[id];
    },
    querySelector: function (selector) {
      if (selector !== "input[name=show]:checked") { throw new Error("unknown selector " + selector); }
      return { value: choice };
    },
    createElement: function (tag) {
      return element("new-" + tag, {
        href: "", download: "",
        click: function () {
          downloaded = { text: blobs[this.href].text, name: this.download };
          bubble(this, "click");
        },
        remove: function () {}
      });
    },
    body: { appendChild: function () {} },
    addEventListener: function (type, run) { (onDocument[type] = onDocument[type] || []).push(run); }
  },
  window: {
    addEventListener: function (type, run) { (onWindow[type] = onWindow[type] || []).push(run); },
    confirm: function () { confirms += 1; return confirmAnswer; }
  },
  URL: { createObjectURL: function (blob) {
    const url = "blob:" + Object.keys(blobs).length;
    blobs[url] = blob;
    return url;
  } },
  Blob: class { constructor(parts) { this.text = parts.join(""); } },
  crypto: require("crypto").webcrypto,
  Date: class extends Date { static now() { return clock === null ? Date.now() : clock; } }
};
vm.runInNewContext(fs.readFileSync(__dirname + "/page.js", "utf8"), context);

function read() {
  const ids = input.rows.map(function (row) { return row.id; });
  return {
    rows: ids.map(function (id) {
      return { id: id, replace: elements[id + "-replace"].checked, title: elements[id + "-title"].value,
               author: elements[id + "-author"].value, own: elements[id + "-own"].checked };
    }),
    looked: elements["looked-all"].checked,
    count: elements["ticked-count"].textContent,
    message: elements["message"].textContent,
    text: elements["answers-text"].value,
    text_hidden: elements["answers-text"].hidden,
    hidden_cards: ids.filter(function (id) { return elements["card-" + id].hidden; }),
    confirms: confirms,
    large: { hidden: elements["large"].hidden, src: elements["large-image"].src,
             alt: elements["large-image"].alt },
    focused: focused
  };
}

function change(id, key, value) {
  elements[id][key] = value;
  bubble(elements[id], "input");
  bubble(elements[id], "change");
}

const STEPS = {
  tick: function (step) { change(step.row + "-replace", "checked", step.on); },
  own: function (step) { change(step.row + "-own", "checked", step.on); },
  type: function (step) { change(step.row + "-" + step.field, "value", step.value); },
  looked: function (step) { change("looked-all", "checked", step.on); },
  show: function (step) {
    choice = step.choice;
    const radio = element("radio", { name: "show" });
    bubble(radio, "input");
    bubble(radio, "change");
  },
  save: function () {
    downloaded = null;
    elements["save"].click();
    return { download: downloaded };
  },
  showText: function () { elements["show-text"].click(); },
  load: function (step) {
    confirmAnswer = step.confirm;
    const picker = elements["load-file"];
    picker.files = [{ text: function () {
      return step.text === null ? Promise.reject(new Error("unreadable")) : Promise.resolve(step.text);
    } }];
    bubble(picker, "input");
    bubble(picker, "change");
  },
  leave: function () {
    let stopped = false;
    fire(onWindow, "beforeunload", { preventDefault: function () { stopped = true; } });
    return { stopped: stopped };
  },
  clock: function (step) { clock = step.ms; },
  cover: function (step) {
    const image = { alt: step.row, getAttribute: function () { return "covers/" + step.row + ".jpg"; } };
    const button = element("cover-" + step.row, { querySelector: function () { return image; } });
    button.closest = function () { return button; };
    button.click();
  },
  key: function (step) { fire(onDocument, "keydown", { key: step.key }); },
  read: function () {}
};

(async function () {
  const seen = [];
  for (const step of input.steps) {
    const extra = STEPS[step.do](step);
    await new Promise(function (done) { setImmediate(done); });
    seen.push(Object.assign(read(), extra || {}));
  }
  process.stdout.write(JSON.stringify(seen));
})().catch(function (error) {
  process.stderr.write(String(error.stack || error));
  process.exit(1);
});
"""


def step(do: str, **more) -> dict:
    return {"do": do, **more}


def tick(row: str, on: bool = True) -> dict:
    return step("tick", row=row, on=on)


def typed(row: str, value: str, field: str = "title") -> dict:
    return step("type", row=row, field=field, value=value)


def load(text: str | None, confirm: bool = False) -> dict:
    """Choose a file. ``text`` None is a file that cannot be read; ``confirm`` is the answer, if asked."""
    return step("load", text=text, confirm=confirm)


SAVE, LEAVE, READ, SHOW_TEXT = step("save"), step("leave"), step("read"), step("showText")


@pytest.fixture
def play(tmp_path):
    """``play(folder, *steps)`` opens the sheet's page anew and returns what was seen after each step."""
    node_folder = tmp_path / "node-page"
    node_folder.mkdir()
    (node_folder / "driver.js").write_text(_DRIVER, encoding="utf-8")

    def run(folder: Path, *steps: dict) -> list[dict]:
        page = page_of(folder)
        (node_folder / "page.js").write_text(page.code(), encoding="utf-8")
        start = {"state": page.state(), "rows": page.rows(), "looked": "checked" in page.ids["looked-all"],
                 "marked": {row: attrs["data-marked"] for row, attrs in page.card_attrs.items()}, "steps": steps}
        done = subprocess.run(["node", str(node_folder / "driver.js")],
                              input=json.dumps(start).encode("ascii"), capture_output=True, timeout=60)
        assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
        return json.loads(done.stdout.decode("utf-8"))

    return run


@pytest.fixture
def folder(kindle, work) -> Path:
    return build(kindle, work, FOUR)


def saved_by(seen: dict) -> dict:
    """The answers of a ``save`` step."""
    return json.loads(seen["download"]["text"])


def download(downloads: Path, seen: dict, number: str = "", age: int = 0) -> Path:
    """Put what a ``save`` step offered into Downloads, under its own name."""
    name = seen["download"]["name"].removesuffix(".json") + number + ".json"
    return put(downloads / name, seen["download"]["text"].encode("utf-8"), age=age)


def when(answers: dict) -> datetime:
    return datetime.fromisoformat(answers["saved"].replace("Z", "+00:00"))


def fields(seen: dict) -> tuple:
    return seen["rows"], seen["looked"], seen["count"]


def fields_of(answers: dict) -> tuple:
    """What ``fields`` reads on a page that holds ``answers``: the cleaned values, not what was typed."""
    return answers["rows"], answers["looked_at_all"], str(sum(row["replace"] for row in answers["rows"]))


def the_edits() -> tuple[dict, ...]:
    return (tick("c001"), typed("c002", "  Green\tHills  "), step("own", row="c004", on=True),
            step("looked", on=True))


# --------------------------------------------------------------------------- saving

def test_a_save_holds_what_is_on_the_page_and_passes_the_check(play, folder):
    *_, seen = play(folder, *the_edits(), SAVE)
    answers = saved_by(seen)

    assert list(answers) == list(cover_sheet_page.ANSWER_KEYS)
    cover_sheet.check_answers(answers, record_of(folder))
    assert [row["replace"] for row in answers["rows"]] == [True, False, True, False]
    assert answers["rows"][1]["title"] == "GreenHills"
    assert [row["own"] for row in answers["rows"]] == [False, False, False, True]
    assert answers["looked_at_all"] is True and answers["based_on"] is None
    assert seen["download"]["name"] == name_of(folder)
    assert seen["message"].startswith("Saved as cover-sheet-")
    assert "Check that the file is in your Downloads folder" in seen["message"]


def test_two_saves_of_a_fresh_page_go_back_to_nothing_and_time_never_goes_back(play, folder):
    later = 1_800_000_000_000
    seen = play(folder, step("clock", ms=later), SAVE, tick("c001"), step("clock", ms=later - 3_600_000), SAVE)
    first, second = saved_by(seen[1]), saved_by(seen[4])

    assert first["page_id"] == second["page_id"]
    assert first["save_id"] != second["save_id"]
    assert first["based_on"] is None and second["based_on"] is None
    assert when(second) >= when(first)


def test_two_saves_of_a_page_written_from_taken_answers_both_go_back_to_the_taken_save(
        capfd, play, folder, work, downloads):
    *_, seen = play(folder, step("looked", on=True), SAVE)
    download(downloads, seen)
    assert take(capfd, work, downloads)[0] == 0

    seen = play(folder, SAVE, tick("c001"), SAVE)
    first, second = saved_by(seen[0]), saved_by(seen[2])

    assert first["based_on"] == second["based_on"] == taken(folder)["save_id"]
    assert first["page_id"] == second["page_id"] != taken(folder)["page_id"]
    assert first["save_id"] != second["save_id"]


# --------------------------------------------------------------------------- leaving

def test_leaving_asks_only_while_there_are_unsaved_changes(play, folder):
    other, = play(folder, SAVE)

    seen = play(folder, LEAVE, tick("c001"), LEAVE, SAVE, LEAVE, typed("c002", "New"), LEAVE,
                load(other["download"]["text"], confirm=True), LEAVE)

    assert [one["stopped"] for one in seen if "stopped" in one] == [False, True, False, True, False]
    assert seen[-2]["message"] == "Your saved answers are loaded."


# --------------------------------------------------------------------------- loading

def test_loading_a_save_restores_every_field_and_the_next_save_goes_back_to_it(play, folder):
    *_, other = play(folder, *the_edits(), SAVE)

    seen = play(folder, load(other["download"]["text"]), SAVE)

    assert fields(seen[0]) == fields_of(saved_by(other))
    assert seen[0]["count"] == "2" and seen[0]["looked"] is True
    assert seen[0]["rows"][1]["title"] == "GreenHills"
    assert seen[0]["message"] == "Your saved answers are loaded."
    assert seen[0]["confirms"] == 0                  # the page was untouched
    assert saved_by(seen[1])["based_on"] == saved_by(other)["save_id"]
    assert saved_by(seen[1])["page_id"] != saved_by(other)["page_id"]


def test_loading_over_unsaved_changes_asks_and_no_keeps_them(play, folder):
    *_, other = play(folder, *the_edits(), SAVE)
    text = other["download"]["text"]

    seen = play(folder, typed("c004", "Mine"), load(text, confirm=False), LEAVE, SAVE)

    assert seen[1]["confirms"] == 1
    assert fields(seen[1]) == fields(seen[0])
    assert seen[2]["stopped"] is True
    assert saved_by(seen[3])["based_on"] is None


def test_loading_over_unsaved_changes_asks_and_yes_takes_the_loaded_values(play, folder):
    *_, other = play(folder, *the_edits(), SAVE)

    _, seen = play(folder, typed("c004", "Mine"), load(other["download"]["text"], confirm=True))

    assert seen["confirms"] == 1
    assert fields(seen) == fields_of(saved_by(other))


def test_a_refused_or_unreadable_file_changes_nothing_and_says_why(play, folder):
    *_, other = play(folder, *the_edits(), SAVE)
    good = saved_by(other)
    refused = [
        ("not json", "That file is not a saved answers file."),
        (json.dumps({**good, "sheet": "20200101-1"}), "Those answers belong to another sheet."),
        (json.dumps({**good, "rows_digest": "0" * 64}), "Those answers were given on other rows."),
        (json.dumps({**good, "rows": good["rows"][:3]}), "Those answers do not cover the rows of this sheet."),
        (None, "That file could not be read."),
    ]

    seen = play(folder, typed("c004", "Mine"), *[load(text, confirm=True) for text, _ in refused], SAVE)

    for (_, why), one in zip(refused, seen[1:]):
        assert one["message"] == f"{why} Nothing was changed."
        assert fields(one) == fields(seen[0])
        assert one["confirms"] == 0
    assert saved_by(seen[-1])["based_on"] is None


# --------------------------------------------------------------------------- the answers as text

def test_the_shown_text_is_the_answers_on_the_page(play, folder):
    *_, seen = play(folder, *the_edits(), SHOW_TEXT)
    answers = json.loads(seen["text"])

    cover_sheet.check_answers(answers, record_of(folder))
    assert seen["text_hidden"] is False and seen["focused"] == "answers-text"
    assert [row["replace"] for row in answers["rows"]] == [True, False, True, False]
    assert answers["rows"][1]["title"] == "GreenHills"
    assert answers["rows"][3]["own"] is True and answers["looked_at_all"] is True


@pytest.mark.parametrize("change", [tick("c001"), typed("c002", "New"), step("looked", on=True)],
                         ids=["tick", "title", "looked"])
def test_the_shown_text_goes_away_when_an_answer_is_changed(play, folder, change):
    shown, after = play(folder, SHOW_TEXT, change)

    assert shown["text_hidden"] is False and shown["text"]
    assert after["text_hidden"] is True and after["text"] == ""


def test_the_shown_text_goes_away_after_a_load(play, folder):
    other, = play(folder, SAVE)

    shown, after = play(folder, SHOW_TEXT, load(other["download"]["text"]))

    assert shown["text_hidden"] is False
    assert after["message"] == "Your saved answers are loaded."
    assert after["text_hidden"] is True and after["text"] == ""


def test_the_shown_text_stays_when_only_the_filter_changes(play, folder):
    shown, after = play(folder, SHOW_TEXT, step("show", choice="ticked"))

    assert after["text_hidden"] is False and after["text"] == shown["text"]


def test_the_shown_text_stays_when_a_file_is_refused(play, folder):
    shown, after = play(folder, SHOW_TEXT, load("not json"))

    assert after["message"] == "That file is not a saved answers file. Nothing was changed."
    assert after["text_hidden"] is False and after["text"] == shown["text"]


# --------------------------------------------------------------------------- the count and the filters

def test_the_count_follows_the_ticks_and_the_filters_hide_the_other_cards(capfd, play, folder, work):
    guess(capfd, work, "--look", "c004=unsure")

    seen = play(folder, READ, tick("c001"), tick("c002"), tick("c003", on=False),
                step("show", choice="ticked"), step("show", choice="marked"), step("show", choice="all"))

    assert [one["count"] for one in seen[:4]] == ["1", "2", "3", "2"]
    assert [one["hidden_cards"] for one in seen[4:]] == [["c003", "c004"], ["c001", "c002", "c003"], []]


def test_a_click_on_a_cover_shows_it_large_and_escape_closes_it(play, folder):
    opened, closed = play(folder, step("cover", row="c002"), step("key", key="Escape"))

    assert opened["large"] == {"hidden": False, "src": "covers/c002.jpg", "alt": "c002"}
    assert opened["focused"] == "large"
    assert closed["large"]["hidden"] is True and closed["large"]["src"] == ""
    assert closed["focused"] == "cover-c002"


# --------------------------------------------------------------------------- the whole way to take

@pytest.mark.parametrize("looked, code", [(True, 0), (False, 1)], ids=["looked_at_all", "not_looked_at_all"])
def test_take_accepts_the_pages_download_and_counts_what_was_done(
        capfd, play, folder, work, downloads, looked, code):
    *_, seen = play(folder, tick("c001"), tick("c002"), step("own", row="c004", on=True),
                    step("looked", on=looked), SAVE)
    download(downloads, seen)

    got, line, _ = take(capfd, work, downloads)

    assert got == code
    assert (line["event"], line["looked_at_all"]) == ("cover_sheet_taken", looked)
    assert (line["ticked"], line["own"], line["ticked_own"]) == (3, 1, 0)
    assert taken(folder) == saved_by(seen)


def test_a_save_after_a_cancelled_download_is_still_taken(capfd, play, folder, work, downloads):
    *_, seen = play(folder, step("looked", on=True), SAVE)
    download(downloads, seen, age=60)
    assert take(capfd, work, downloads)[0] == 0

    seen = play(folder, tick("c001"), SAVE, tick("c002"), SAVE)
    # The download of the first of these two saves was cancelled: only the second reaches the folder.
    download(downloads, seen[3], number=" (1)")

    code, line, _ = take(capfd, work, downloads)

    assert code == 0, line
    assert taken(folder) == saved_by(seen[3])
