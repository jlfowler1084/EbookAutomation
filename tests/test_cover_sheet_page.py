"""EB-496 Unit 3: the page Joe opens, the script that builds his answers file, its check, and ``guess``.

The sheets are built by ``cover_sheet.py build`` with a stand-in reader, in temporary folders, and the
pages are read back with ``html.parser``. The answers script runs under Node: the same text the page
holds. These tests need ``node`` and fail without it. All titles, names and pictures here are invented.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import logging
import os
import re
import subprocess
import sys
from functools import partial
from html.parser import HTMLParser
from pathlib import Path

import pytest
from PIL import Image

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_sheet  # noqa: E402
import cover_sheet_page  # noqa: E402
from book_own_cover import MAX_DETAIL_CHARS, OwnDetails, clean_detail, read_own  # noqa: E402

CANARY = "ZEBRAQUARTZ"
EBOOK_META = Path("C:/nowhere/ebook-meta.exe")     # never started
DAY_NS = 1_772_712_000 * 1_000_000_000             # a fixed day in March 2026
SAVE_ID, PAGE_ID = "0123456789abcdef" * 2, "fedcba9876543210" * 2

SLIP, PLAIN_TITLE, BARE, PLAIN = "A Slip - Ann Smith.kfx", "B Title - Bo Li.kfx", "C Bare.kfx", "D Plain.kfx"


def jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (30, 40), (20, 90, 160)).save(out, "JPEG")
    return out.getvalue()


def details(title: str | None = "Water Wells", author: str | None = "Ann Smith", state: str = "cover",
            **more) -> OwnDetails:
    if state.startswith("unreadable:"):
        return OwnDetails(state=state)
    picture = jpeg() if state == "cover" else None
    values = {"title_missing": title is None, "author_missing": author is None, **more}
    return OwnDetails(state=state, title=title, author=author, cover_jpeg=picture,
                      cover_sha256=hashlib.sha256(picture).hexdigest() if picture else None, **values)


FOUR = {SLIP: details(f"{CANARY} Slip", f"{CANARY} Writer"), PLAIN_TITLE: details("Dry Rivers", "Bo Li"),
        BARE: details("No Picture", None, state="no_cover"), PLAIN: details("Hills", "Cy Young")}


@pytest.fixture(autouse=True)
def never_the_real_folders(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.delenv(cover_sheet.ENV_DIR, raising=False)


@pytest.fixture
def kindle(tmp_path) -> Path:
    folder = tmp_path / "kindle"
    folder.mkdir()
    return folder


@pytest.fixture
def work(tmp_path) -> Path:
    return tmp_path / "work"


def build(kindle: Path, work: Path, books: dict[str, OwnDetails], *, reader=None, now: int = DAY_NS) -> Path:
    """One sheet of ``books``; returns its folder."""
    for name in books:
        (kindle / name).write_bytes(f"invented {name}".encode())
        os.utime(kindle / name, ns=(DAY_NS - 10**12, DAY_NS - 10**12))
    before = {path.name for path in work.iterdir()} if work.is_dir() else set()
    code = cover_sheet.main(["build", "--kindle-dir", str(kindle), "--work-dir", str(work)],
                            reader=reader or (lambda path, *, ebook_meta: books[path.name]), now=lambda: now,
                            find_meta=lambda config: EBOOK_META)
    assert code in (0, 1)
    new, = {path.name for path in work.iterdir()} - before
    return work / new


def record_of(folder: Path) -> dict:
    return json.loads((folder / "rows.json").read_text(encoding="utf-8"))


def guess(capfd, work: Path, *arguments: str) -> tuple[int, dict, str]:
    capfd.readouterr()
    code = cover_sheet.main(["guess", "--work-dir", str(work), *arguments])
    out, err = capfd.readouterr()
    assert len(out.splitlines()) == 1, out
    line = json.loads(out)
    assert line["exit_code"] == code
    return code, line, out + err


class Page(HTMLParser):
    """The tags of a page, each card's fields and words, the script blocks and the foot."""

    VOID = {"meta", "input", "img", "br", "link"}

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text
        self.tags: list[tuple[str, dict]] = []
        self.ids: dict[str, dict] = {}
        self.cards: dict[str, str] = {}
        self.card_attrs: dict[str, dict] = {}
        self.scripts: list[tuple[dict, str]] = []
        self.foot = ""
        self.words = ""
        self._open: list[str] = []
        self._card: str | None = None
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.tags.append((tag, attrs))
        if "id" in attrs:
            assert attrs["id"] not in self.ids, "an id twice"
            self.ids[attrs["id"]] = attrs
        if tag == "article":
            self._card = attrs["id"].removeprefix("card-")
            self.cards[self._card] = ""
            self.card_attrs[self._card] = attrs
        if tag == "script":
            self.scripts.append((attrs, ""))
        if tag not in self.VOID:
            self._open.append(tag)

    def handle_endtag(self, tag):
        if tag == "article":
            self._card = None
        if self._open and self._open[-1] == tag:
            self._open.pop()

    def handle_data(self, data):
        inside = self._open[-1] if self._open else ""
        if inside == "script":
            attrs, text = self.scripts[-1]
            self.scripts[-1] = (attrs, text + data)
            return
        if inside == "style":
            return
        self.words += data
        if self._card:
            self.cards[self._card] += data + "\n"
        if "footer" in self._open:
            self.foot += data + "\n"

    def state(self) -> dict:
        (attrs, text), = [s for s in self.scripts if s[0].get("type") == "application/json"]
        assert attrs["id"] == "sheet-data"
        return json.loads(text)

    def code(self) -> str:
        (_, text), = [s for s in self.scripts if "type" not in s[0]]
        return text

    def field(self, row_id: str, name: str) -> dict:
        return self.ids[f"{row_id}-{name}"]

    def value(self, row_id: str, name: str) -> str:
        return self.field(row_id, name)["value"]

    def ticked(self, row_id: str, name: str = "replace") -> bool:
        return "checked" in self.field(row_id, name)

    def rows(self) -> list[dict]:
        """What the page's own code would gather from the untouched page."""
        return [{"id": row_id, "replace": self.ticked(row_id), "title": self.value(row_id, "title"),
                 "author": self.value(row_id, "author"), "own": self.ticked(row_id, "own")}
                for row_id in self.cards]


def page_of(folder: Path) -> Page:
    return Page((folder / "sheet.html").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- the page

def test_four_rows_give_four_cards_with_names_values_ticks_reasons_and_marks(capfd, kindle, work):
    folder = build(kindle, work, FOUR)
    guess(capfd, work, "--poor", "c001=slip", "--look", "c002=title_page")
    page = page_of(folder)
    assert list(page.cards) == ["c001", "c002", "c003", "c004"]
    for row_id, name in zip(page.cards, FOUR):
        assert row_id in page.cards[row_id] and name in page.cards[row_id]
        assert page.value(row_id, "title") == (FOUR[name].title or "")
        assert page.value(row_id, "author") == (FOUR[name].author or "")
        assert "Replace this cover" in page.cards[row_id] and "My own book" in page.cards[row_id]
    assert [page.ticked(row_id) for row_id in page.cards] == [True, False, True, False]
    assert not any(page.ticked(row_id, "own") for row_id in page.cards)
    assert "Guess: a library slip." in page.cards["c001"]
    assert "Look at this one: a plain title page." in page.cards["c002"]
    assert "No cover in the file" in page.cards["c003"] and "no cover in the file" in page.cards["c003"]
    assert "The author counts as missing." in page.cards["c003"]
    assert "title counts as missing" not in page.cards["c003"]
    for word in ("Guess", "Look at this one", "counts as missing", "No cover"):
        assert word not in page.cards["c004"]
    assert [page.card_attrs[row_id]["data-marked"] for row_id in page.cards] == ["0", "1", "0", "0"]
    images = [attrs for tag, attrs in page.tags if tag == "img" and "src" in attrs]
    assert [(a["src"], a["alt"]) for a in images] == [
        (f"covers/{row}.jpg", row) for row in ("c001", "c002", "c004")]
    assert '<span id="ticked-count">2</span> of 4' in page.text
    for control in ("save", "show-text", "load", "load-file", "looked-all"):
        assert control in page.ids
    assert "checked" not in page.ids["looked-all"] and "from-answers" not in page.ids
    for words in ("library slip", "plain title page is your call", "Nothing changes yet",
                  "matter only for the books you tick", "I looked at every cover"):
        assert words in page.words


def test_build_writes_the_page_with_only_the_no_cover_row_ticked(kindle, work):
    page = page_of(build(kindle, work, FOUR))
    assert [page.ticked(row_id) for row_id in page.cards] == [False, False, True, False]
    assert "Guess:" not in page.words
    assert page.state()["based_on"] is None


def test_the_other_reasons_and_marks_and_an_unreadable_row_are_said_in_words(capfd, kindle, work):
    books = {"A.kfx": details(), "B.kfx": details(), "C.kfx": details(), "D.kfx": details(state="unreadable:timeout")}
    folder = build(kindle, work, books)
    guess(capfd, work, "--poor", "c001=blank", "c002=text_page", "--look", "c003=unsure")
    page = page_of(folder)
    assert "a blank page" in page.cards["c001"] and "a page of plain text" in page.cards["c002"]
    assert "Look at this one: unsure." in page.cards["c003"]
    assert "could not be read (timeout)" in page.cards["c004"]
    assert "The file could not be read (timeout)." in page.cards["c004"]
    assert not page.ticked("c004") and page.card_attrs["c004"]["data-marked"] == "1"


def test_an_own_row_is_on_the_page_marked_as_own_and_without_a_guess(kindle, work):
    page = page_of(build(kindle, work, {"Plain.kfx": details(), "SB_notes.kfx": details("Notes", None)}))
    assert list(page.cards) == ["c001", "c002"]
    assert page.ticked("c002", "own") and not page.ticked("c001", "own")
    assert not page.ticked("c002")
    assert "the session did not see it, so it has no guess" in page.cards["c002"]
    assert "did not see it" not in page.cards["c001"]


def test_a_left_out_file_is_named_at_the_foot_with_its_reason_and_is_no_card(kindle, work):
    def reader(path, *, ebook_meta):
        if path.name == "Moving.kfx":
            path.write_bytes(b"written again, and longer than before")
        return details()

    page = page_of(build(kindle, work, {"A.kfx": details(), "Moving.kfx": details()}, reader=reader))
    assert list(page.cards) == ["c001"]
    assert "Moving.kfx: it changed while it was read" in page.foot
    assert "Moving.kfx" not in page.cards["c001"]


def a_record(title: str, author: str, name: str) -> dict:
    row = {"id": "c001", "file": name, "sha256": "a", "cover_sha256": "b", "state": "cover", "title": title,
           "author": author, "title_missing": False, "author_missing": False, "own": False,
           "cover": "covers/c001.jpg"}
    return {"sheet": "20260305-1", "rows": [row], "rows_digest": cover_sheet.rows_digest([row]),
            "left_out": [{"file": name, "reason": "changed"}]}


def test_hostile_text_is_escaped_everywhere_and_comes_back_from_the_data_block():
    title = "</script><img src=x onerror=alert(1)>"
    author = '"><svg onload=alert(1)>'
    name = "<b>bold</b> & 'so'.kfx"
    page = Page(cover_sheet_page.render_page(a_record(title, author, name)))

    for raw in (title, author, name, "<img src=x", "<svg", "<b>"):
        assert raw not in page.text
    assert page.text.count("</script>") == 2
    assert [tag for tag, _ in page.tags if tag in ("svg", "b")] == []
    assert [attrs.get("src") for tag, attrs in page.tags if tag == "img"] == ["covers/c001.jpg", None]
    assert not [key for _, attrs in page.tags for key in attrs if key.startswith("on")]
    assert sorted(i for i in page.ids if i.startswith("c001-")) == [
        "c001-author", "c001-own", "c001-replace", "c001-title"]
    assert len([1 for tag, _ in page.tags if tag == "input"]) == 4 + 3 + 1 + 1   # card, radios, looked, file
    assert (page.value("c001", "title"), page.value("c001", "author")) == (title, author)
    assert name in page.cards["c001"] and name in page.foot
    assert len(page.scripts) == 2
    row, = page.state()["rows"]
    assert (row["title"], row["author"], row["file"]) == (title, author, name)
    (_, block), _ = page.scripts
    assert not set("<>&") & set(block)


def test_half_a_surrogate_pair_in_a_file_name_does_not_stop_the_page_being_written():
    data = cover_sheet.page_bytes(a_record("T", "A", "odd \udc80 name.kfx"))
    assert Page(data.decode("utf-8")).state()["rows"][0]["file"] == "odd \udc80 name.kfx"


def test_the_page_loads_nothing_from_outside_its_folder(capfd, kindle, work):
    folder = build(kindle, work, FOUR)
    guess(capfd, work, "--poor", "c001=slip")
    page = page_of(folder)
    assert "http://" not in page.text and "https://" not in page.text
    assert "url(" not in page.text and "@import" not in page.text
    assert not [tag for tag, _ in page.tags if tag in ("link", "iframe", "object", "embed", "base", "form")]
    for tag, attrs in page.tags:
        for key in ("src", "href", "srcset", "action"):
            value = attrs.get(key)
            assert value is None or re.fullmatch(r"covers/c\d{3}\.jpg", value), (tag, key)
    assert not [attrs for attrs, _ in page.scripts if "src" in attrs]
    assert [attrs for attrs, _ in page.scripts] == [{"type": "application/json", "id": "sheet-data"}, {}]
    policy, = [attrs["content"] for tag, attrs in page.tags
               if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy"]
    assert policy == ("default-src 'none'; img-src file: data:; style-src 'unsafe-inline'; "
                      "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'")


def test_every_field_has_a_label_and_leaving_with_unsaved_changes_asks(kindle, work):
    page = page_of(build(kindle, work, FOUR))
    labelled = {attrs["for"] for tag, attrs in page.tags if tag == "label" and "for" in attrs}
    assert {f"{row}-{name}" for row in page.cards for name in ("title", "author")} <= labelled
    assert "beforeunload" in page.code() and "Escape" in page.code()
    assert ":focus-visible" in page.text


def test_a_page_written_from_taken_answers_starts_from_them_and_says_so(capfd, kindle, work):
    folder = build(kindle, work, FOUR)
    record = record_of(folder)
    answers = good_answers(record)
    answers["looked_at_all"] = True
    answers["rows"][1].update(replace=True, title="Typed by Joe", own=True)
    answers["rows"][2].update(replace=False)
    the_guess = {"poor": {"c001": "slip"}, "look": {}}
    page = Page(cover_sheet_page.render_page(record, the_guess, answers))
    assert [page.ticked(row_id) for row_id in page.cards] == [False, True, False, False]
    assert page.value("c002", "title") == "Typed by Joe" and page.ticked("c002", "own")
    assert "checked" in page.ids["looked-all"]
    assert page.state()["based_on"] == answers["save_id"] and page.state()["looked_at_all"] is True
    assert "from-answers" in page.ids and "which have been taken" in page.words
    assert "Guess: a library slip." in page.cards["c001"]


# --------------------------------------------------------------------------- the check of an answers file

def good_answers(record: dict) -> dict:
    return {
        "schema": "cover-sheet-answers/1", "sheet": record["sheet"], "rows_digest": record["rows_digest"],
        "saved": "2026-03-05T12:00:00.000Z", "save_id": SAVE_ID, "page_id": PAGE_ID, "based_on": None,
        "looked_at_all": False,
        "rows": [{"id": row["id"], "replace": False, "title": row["title"] or "", "author": row["author"] or "",
                  "own": row["own"]} for row in record["rows"]],
    }


RECORD = {"sheet": "20260305-1", "rows_digest": "d" * 64,
          "rows": [{"id": f"c00{n}", "title": "T", "author": None, "own": False} for n in (1, 2)]}


def refusal(data: object) -> str | None:
    try:
        cover_sheet.check_answers(data, RECORD)
    except cover_sheet.Refused as exc:
        assert exc.code == 2
        assert CANARY not in exc.reason + str(exc)
        return exc.reason
    return None


def test_right_answers_are_accepted():
    data = good_answers(RECORD)
    assert refusal(data) is None
    data.update(based_on="a" * 16, save_id="B" * 64, saved="2026-03-05T12:00:00+01:00", looked_at_all=True)
    assert refusal(data) is None


@pytest.mark.parametrize("data", [None, [], "text", 7, {}, {"schema": CANARY}])
def test_not_an_object_or_another_schema_is_bad_file(data):
    assert refusal(data) == "bad_file"


def changed(**values) -> dict:
    return {**good_answers(RECORD), **values}


def changed_row(**values) -> dict:
    data = copy.deepcopy(good_answers(RECORD))
    data["rows"][1].update(values)
    return data


def without(key: str, row: bool = False) -> dict:
    data = copy.deepcopy(good_answers(RECORD))
    del (data["rows"][0] if row else data)[key]
    return data


def rows_as(change) -> dict:
    data = good_answers(RECORD)
    data["rows"] = change(data["rows"])
    return data


@pytest.mark.parametrize("data, reason", [
    (changed(sheet=CANARY), "unknown_sheet"),
    (without("sheet"), "unknown_sheet"),
    (changed(rows_digest=CANARY), "changed:rows"),
    (rows_as(lambda rows: rows[:1]), "incomplete"),
    (rows_as(lambda rows: [*rows, {**rows[0], "id": "c003"}]), "incomplete"),
    (rows_as(lambda rows: rows[::-1]), "incomplete"),
    (rows_as(lambda rows: [rows[0], rows[0]]), "incomplete"),
    (without("rows"), "incomplete"),
    (without("id", row=True), "incomplete"),
    (changed(rows=CANARY), "bad_value:rows"),
    (changed(rows=[CANARY, CANARY]), "bad_value:rows"),
    (changed_row(replace="yes"), "bad_value:replace"),
    (changed_row(replace=1), "bad_value:replace"),
    (changed_row(own=None), "bad_value:own"),
    (changed_row(title=None), "bad_value:title"),
    (changed_row(title=f"{CANARY}\t"), "bad_value:title"),
    (changed_row(title=f"\ufeff{CANARY}"), "bad_value:title"),
    (changed_row(author="x" * (MAX_DETAIL_CHARS + 1)), "bad_value:author"),
    (changed_row(author="\udc80"), "bad_value:author"),
    (without("title", row=True), "bad_value:title"),
    (changed(save_id="abc"), "bad_value:save_id"),
    (changed(save_id="g" * 32), "bad_value:save_id"),
    (changed(page_id="a" * 65), "bad_value:page_id"),
    (changed(page_id=None), "bad_value:page_id"),
    (changed(based_on=""), "bad_value:based_on"),
    (changed(based_on=CANARY), "bad_value:based_on"),
    (without("based_on"), "bad_value:based_on"),
    (changed(saved=CANARY), "bad_value:saved"),
    (changed(saved="2026-13-05T12:00:00Z"), "bad_value:saved"),
    (changed(saved="2026-03-05T12:00:00." + "0" * 40), "bad_value:saved"),
    (changed(looked_at_all="true"), "bad_value:looked_at_all"),
    (changed(**{CANARY: 1}), "bad_value:unknown_key"),
    (changed_row(**{CANARY: 1}), "bad_value:unknown_key"),
])
def test_a_wrong_answers_file_is_refused_with_a_fixed_code(data, reason):
    assert refusal(data) == reason


# --------------------------------------------------------------------------- the seam: the script under Node

_DRIVER = """
const script = require("./answers.js");
const calls = JSON.parse(require("fs").readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(calls.map(([name, ...args]) => {
  try { return { value: script[name](...args) }; } catch (error) { return { error: error.message }; }
})));
"""


@pytest.fixture
def node(tmp_path):
    """Calls functions of ``ANSWERS_JS`` under Node: ``node(("cleanDetail", value, state), ...)``."""
    folder = tmp_path / "node"
    folder.mkdir()
    (folder / "answers.js").write_text(cover_sheet_page.ANSWERS_JS, encoding="utf-8")
    (folder / "driver.js").write_text(_DRIVER, encoding="utf-8")

    def call(*calls):
        done = subprocess.run(["node", str(folder / "driver.js")], input=json.dumps(calls).encode("ascii"),
                              capture_output=True, timeout=60)
        assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
        return json.loads(done.stdout.decode("utf-8"))

    return call


META = {"saved": "2026-03-05T12:00:00.000Z", "save_id": SAVE_ID, "page_id": PAGE_ID, "based_on": None,
        "looked_at_all": True}


def test_the_page_holds_the_script_that_node_runs_and_it_has_no_page_access(kindle, work, tmp_path):
    code = page_of(build(kindle, work, FOUR)).code()
    assert code.startswith(cover_sheet_page.ANSWERS_JS)
    assert not re.search(r"\b(document|window)\b", cover_sheet_page.ANSWERS_JS)
    script = tmp_path / "page.js"
    script.write_text(code, encoding="utf-8")
    done = subprocess.run(["node", "--check", str(script)], capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


def test_answers_built_by_the_page_script_are_accepted_and_read_back(node, kindle, work):
    folder = build(kindle, work, FOUR)
    page, record = page_of(folder), record_of(folder)
    rows = page.rows()
    rows[0]["replace"] = True
    rows[1]["title"] = 'Zoë\'s "Road"'
    rows[2]["replace"] = False
    rows[3]["own"] = True

    built, = node(("buildAnswers", page.state(), rows, META))
    answers = built["value"]

    cover_sheet.check_answers(answers, record)
    assert list(answers) == list(cover_sheet_page.ANSWER_KEYS)
    assert list(answers["rows"][0]) == list(cover_sheet_page.ANSWER_ROW_KEYS)
    assert (answers["sheet"], answers["rows_digest"]) == (record["sheet"], record["rows_digest"])
    assert [row["replace"] for row in answers["rows"]] == [True, False, False, False]
    assert answers["rows"][1]["title"] == 'Zoë\'s "Road"'
    assert [row["own"] for row in answers["rows"]] == [False, False, False, True]
    assert answers["looked_at_all"] is True and answers["based_on"] is None


def test_a_title_cleaned_when_it_was_read_and_saved_untouched_is_accepted(node, kindle, work):
    raw = "A\tvery long title " + "x" * 3000

    def calibre(argv, timeout_s):
        Path(argv[argv.index("--to-opf") + 1]).write_text(
            '<package xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{raw}</dc:title><dc:creator>Ann Smith</dc:creator></package>", encoding="utf-8")

    folder = build(kindle, work, {"Long.kfx": details()}, reader=partial(read_own, run=calibre))
    page, record = page_of(folder), record_of(folder)
    assert record["rows"][0]["title_cleaned"] is True
    assert page.value("c001", "title") == clean_detail(raw)[0]

    built, = node(("buildAnswers", page.state(), page.rows(), META))

    cover_sheet.check_answers(built["value"], record)
    assert built["value"]["rows"][0]["title"] == clean_detail(raw)[0]


def test_a_typed_title_with_a_tab_a_lone_surrogate_and_600_letters_is_cleaned_and_accepted(node, kindle, work):
    folder = build(kindle, work, FOUR)
    page, record = page_of(folder), record_of(folder)
    rows = page.rows()
    rows[0]["title"] = "\tA\udc80B" + "y" * 600
    rows[0]["author"] = "  Ann Smith \u0085"

    built, = node(("buildAnswers", page.state(), rows, META))

    cover_sheet.check_answers(built["value"], record)
    assert built["value"]["rows"][0]["title"] == "AB" + "y" * (MAX_DETAIL_CHARS - 2)
    assert built["value"]["rows"][0]["author"] == "Ann Smith"


TABLE = [
    "", "  spaced  ", "a\tb\r\nc", "\x00\x1f\x7f\x80\x9f", "\xa0kept inside\xa0here\xa0", "lone \ud800 and \udfff",
    "\ud83d\x01\ude00", "pair \U0001F600", "x" * 499 + "\U0001F600\U0001F600", "\U0001F600" * 600,
    "\t" * 10 + "z" * 600, "a" * 499 + " b", "Zoë’s [1] \"Road\" <b> & 'co'", "e\u0301 \u2028 \u200b mid\ufeffdle",
    "\ufeff Title", "Ti\ufefftle", "Title \ufeff", " \ufeff Title \ufeff ", "\ufeff", "Title\xa0\ufeff",
]


def test_the_scripts_cleaning_agrees_with_pythons(node):
    results = node(*[("cleanDetail", value, {"limit": MAX_DETAIL_CHARS}) for value in TABLE])
    assert [result["value"] for result in results] == [clean_detail(value)[0].strip() for value in TABLE]


def test_the_limit_reaches_the_script_through_the_data_block(node, kindle, work):
    state = page_of(build(kindle, work, FOUR)).state()
    assert state["limit"] == MAX_DETAIL_CHARS
    cut, = node(("cleanDetail", "abcdef", {**state, "limit": 3}))
    assert cut["value"] == "abc"


def test_the_shown_text_is_the_same_object_as_the_answers(node, kindle, work):
    page = page_of(build(kindle, work, FOUR))
    rows = page.rows()
    rows[0]["title"] = 'Zoë\'s "Road" </script>'
    built, = node(("buildAnswers", page.state(), rows, META))
    text, = node(("answersText", built["value"]))
    assert json.loads(text["value"]) == built["value"]


def test_rows_that_are_not_the_sheets_rows_in_order_build_nothing(node, kindle, work):
    page = page_of(build(kindle, work, FOUR))
    rows = page.rows()
    results = node(*[("buildAnswers", page.state(), bad, META)
                     for bad in (rows[:3], rows[::-1], [*rows, rows[0]])])
    assert all("error" in result and "value" not in result for result in results)


def test_loading_accepts_this_sheets_save_and_refuses_others(node, kindle, work):
    folder = build(kindle, work, FOUR)
    state, record = page_of(folder).state(), record_of(folder)
    answers = good_answers(record)
    answers["looked_at_all"] = True
    answers["rows"][0].update(replace=True, title='Zoë\'s "Road"', own=True)
    texts = [
        json.dumps(answers), "\ufeff" + json.dumps(answers),
        json.dumps({**answers, "sheet": "20260101-1"}), json.dumps({**answers, "rows_digest": "0" * 64}),
        json.dumps({**answers, "rows": answers["rows"][:2]}), "not json", "null", "[]",
        json.dumps({**answers, "schema": "other/1"}), json.dumps({**answers, "save_id": "x"}),
    ]
    results = [result["value"] for result in node(*[("readLoaded", state, text) for text in texts])]
    assert results[0] == results[1] == {
        "ok": True, "save_id": SAVE_ID, "looked_at_all": True, "rows": answers["rows"]}
    assert [result["reason"] for result in results[2:]] == [
        "other_sheet", "changed_rows", "incomplete", "bad_file", "bad_file", "bad_file", "bad_file", "bad_file"]
    assert not any(result["ok"] for result in results[2:])


# --------------------------------------------------------------------------- guess

def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}


def test_guess_records_ticks_and_marks_and_writes_the_page_again(capfd, caplog, kindle, work):
    caplog.set_level(logging.DEBUG)
    folder = build(kindle, work, FOUR)
    code, line, said = guess(capfd, work, "--poor", "c001=slip", "--poor", "c002=blank",
                             "--look", "c004=unsure")
    assert code == 0
    assert line == {
        "event": "cover_sheet_guessed", "sheet": folder.name, "poor": 2, "look": 1,
        "by_reason": {"slip": 1, "blank": 1, "text_page": 0, "other": 0},
        "by_mark": {"title_page": 0, "unsure": 1}, "exit_code": 0}
    assert json.loads((folder / "guess.json").read_text(encoding="utf-8")) == {
        "schema": "cover-sheet-guess/1", "sheet": folder.name,
        "poor": {"c001": "slip", "c002": "blank"}, "look": {"c004": "unsure"}}
    page = page_of(folder)
    # c003 holds no cover: the tool ticked it, and the guess may not name it.
    assert [page.ticked(row_id) for row_id in page.cards] == [True, True, True, False]
    assert "Look at this one: unsure." in page.cards["c004"]
    assert sorted(contents(folder)) == ["guess.json", "rows.json", "sheet.html"]
    said += "\n".join(record.getMessage() for record in caplog.records)
    for secret in (CANARY, "Ann Smith", "Bo Li", "Dry Rivers", ".kfx"):
        assert secret not in said


def test_a_second_guess_replaces_the_first(capfd, kindle, work):
    folder = build(kindle, work, FOUR)
    guess(capfd, work, "--poor", "c001=slip", "--look", "c002=title_page")
    code, line, _ = guess(capfd, work, "--poor", "c004=other")
    assert (code, line["poor"], line["look"]) == (0, 1, 0)
    page = page_of(folder)
    assert [page.ticked(row_id) for row_id in page.cards] == [False, False, True, True]
    assert "a library slip" not in page.cards["c001"] and "Look at this one" not in page.cards["c002"]


def test_guess_goes_to_the_newest_sheet_unless_one_is_named(capfd, kindle, work):
    first = build(kindle, work, FOUR)
    newest = build(kindle, work, FOUR, now=DAY_NS + 10**12)
    for _ in range(9):     # -10 is newer than -2: by number, not by letters
        newest = build(kindle, work, FOUR, now=DAY_NS + 10**12)
    assert newest.name.endswith("-11")
    untouched = contents(newest)
    _, line, _ = guess(capfd, work, "--sheet", first.name, "--poor", "c001=slip")
    assert line["sheet"] == first.name and (first / "guess.json").is_file()
    assert contents(newest) == untouched
    _, line, _ = guess(capfd, work, "--poor", "c001=slip")
    assert line["sheet"] == newest.name


@pytest.mark.parametrize("arguments, reason", [
    (["--poor", "c099=slip"], "unknown_id"),
    (["--look", f"{CANARY}=unsure"], "unknown_id"),
    (["--poor", "c005=slip"], "not_on_proofs"),
    (["--look", "c005=unsure"], "not_on_proofs"),
    (["--poor", "c001=ugly"], "bad_word"),
    (["--poor", "c001=unsure"], "bad_word"),
    (["--look", "c001=slip"], "bad_word"),
    (["--poor", "c001"], "bad_word"),
    (["--poor", "=slip"], "bad_word"),
    (["--poor", CANARY], "bad_word"),
    (["--poor", "c001=slip", "c001=blank"], "duplicate_id"),
    (["--poor", "c001=slip", "--look", "c001=unsure"], "duplicate_id"),
    (["--sheet", f"{CANARY}", "--poor", "c001=slip"], "unknown_sheet"),
    (["--sheet", "../20260305-1", "--poor", "c001=slip"], "unknown_sheet"),
])
def test_a_refused_guess_says_a_code_and_changes_nothing(capfd, kindle, work, arguments, reason):
    folder = build(kindle, work, {**FOUR, "SB_own.kfx": details(f"{CANARY} own")})
    guess(capfd, work, "--poor", "c002=blank")
    before = contents(folder)
    code, line, said = guess(capfd, work, *arguments)
    assert code == 2
    assert line == {"event": "cover_sheet_refused", "reason": reason, "exit_code": 2}
    assert contents(folder) == before
    assert CANARY not in said


@pytest.mark.parametrize("arguments", [
    ["--poor", "c003=other"], ["--look", "c003=unsure"],                            # no cover in the file
    ["--poor", "c005=blank"], ["--look", "c005=unsure"],                            # could not be read
    ["--poor", "c001=slip", "c003=other"],
])
def test_a_guess_about_a_row_without_a_picture_is_refused(capfd, kindle, work, arguments):
    folder = build(kindle, work, {**FOUR, "E Broken.kfx": details(state="unreadable:timeout")})
    guess(capfd, work, "--poor", "c002=blank")
    before = contents(folder)
    code, line, _ = guess(capfd, work, *arguments)
    assert code == 2
    assert line == {"event": "cover_sheet_refused", "reason": "no_picture", "exit_code": 2}
    assert contents(folder) == before


def test_a_guess_after_the_answers_were_taken_is_refused(capfd, kindle, work):
    folder = build(kindle, work, FOUR)
    (folder / "answers.json").write_text("{}", encoding="utf-8")
    before = contents(folder)
    code, line, _ = guess(capfd, work, "--poor", "c001=slip")
    assert (code, line["reason"]) == (2, "answers_taken")
    assert contents(folder) == before


def test_a_guess_without_a_sheet_is_refused_and_makes_no_folder(capfd, work):
    code, line, _ = guess(capfd, work, "--poor", "c001=slip")
    assert (code, line["reason"]) == (2, "no_sheet")
    assert not work.exists()


def test_a_guess_in_a_work_folder_inside_a_git_work_tree_is_refused(capfd, tmp_path):
    (tmp_path / "tree" / ".git").mkdir(parents=True)
    code, line, _ = guess(capfd, tmp_path / "tree" / "work", "--poor", "c001=slip")
    assert (code, line["reason"]) == (3, "work_dir_refused")


@pytest.mark.parametrize("failing", ["guess.json", "sheet.html"])
@pytest.mark.parametrize("guessed_before", [True, False], ids=["second_guess", "first_guess"])
def test_a_guess_that_cannot_be_written_leaves_the_old_files(
        capfd, caplog, kindle, work, monkeypatch, failing, guessed_before):
    caplog.set_level(logging.DEBUG)
    folder = build(kindle, work, FOUR)
    if guessed_before:
        guess(capfd, work, "--poor", "c002=blank")
    before = contents(folder)
    assert ("guess.json" in before) is guessed_before
    caplog.clear()
    real = os.replace

    def replace(source, target):
        if Path(target).name == failing:
            raise OSError(f"cannot write {CANARY}")
        real(source, target)

    monkeypatch.setattr(cover_sheet.os, "replace", replace)
    code, line, said = guess(capfd, work, "--poor", "c001=slip")
    assert (code, line["reason"]) == (3, "error")
    assert contents(folder) == before      # every file: no guess.json of a first guess, and no *.writing-*
    said += "".join(record.getMessage() + str(record.exc_info or "") for record in caplog.records)
    for secret in (CANARY, *FOUR):
        assert secret not in said


# --------------------------------------------------------------------------- replacing files

def test_the_first_failure_is_raised_when_an_earlier_file_cannot_be_put_back(tmp_path, caplog, monkeypatch):
    (tmp_path / "a").write_bytes(b"old a")
    (tmp_path / "b").write_bytes(b"old b")
    real_move, moves, real_write = cover_sheet._move, [], Path.write_bytes

    def move(source, target, **kwargs):
        moves.append(target)
        if len(moves) == 2:
            raise OSError("first")
        real_move(source, target, **kwargs)

    def write_bytes(path, data):
        if path.name == "a":               # not "a.writing-...": only the putting back
            raise OSError("second")
        return real_write(path, data)

    monkeypatch.setattr(cover_sheet, "_move", move)
    monkeypatch.setattr(Path, "write_bytes", write_bytes)
    with pytest.raises(OSError, match="first"):
        cover_sheet.replace_files(tmp_path, {"a": b"new a", "b": b"new b"})

    assert "an earlier file of the sheet could not be put back" in [r.getMessage() for r in caplog.records]
    assert sorted(path.name for path in tmp_path.iterdir() if path.name in ("a", "b")) == ["a", "b"]
    assert (tmp_path / "b").read_bytes() == b"old b"
    assert not list(tmp_path.glob("*.writing-*"))
