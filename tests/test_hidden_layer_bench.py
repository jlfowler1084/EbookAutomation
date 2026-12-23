"""EB-494: six unused books by both routes, an answer for each kind of hidden layer (tools/hidden_layer_bench.py).

Stand-in books are small PDFs made here, so no real book, model or pwsh is touched.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_text_layer_bench import (NOW, PASSAGE_TEXT, SENTINEL, RunWorld, book_html, make_pdf, ocr_log, reference, text_log,
                                   tlb)

import hidden_layer_bench as hlb
import hidden_layer_judge as hlj

pymupdf = pytest.importorskip("pymupdf")


@pytest.fixture(autouse=True)
def short_books(monkeypatch):
    """Books of 20 to 30 pages stand in for books of 150 to 350, and a file name says which kind of layer it has."""
    monkeypatch.setattr(hlb, "MIN_PAGES", 20)
    monkeypatch.setattr(hlb, "MAX_PAGES", 30)
    monkeypatch.setattr(hlb, "layer_kind", lambda path: "one_font" if "one" in Path(path).stem else "several_fonts")


class Library(RunWorld):
    """A library of small hidden-layer books, and the new tool's command line."""

    def __init__(self, tmp_path: Path, one: int = 4, several: int = 4):
        super().__init__(tmp_path)
        self.library = tmp_path / "library"
        self.set_dir = self.root / hlb.DEFAULT_OUT_DIR
        for kind, n in (("one", one), ("several", several)):
            for i in range(n):
                self.book(f"{SENTINEL} {kind} {i}", 21 + i)

    def book(self, name: str, pages: int, **kw) -> Path:
        return make_pdf(self.library / f"{name}.pdf", pages, text=f"{name} word " * 12, **kw)

    def go(self, *argv: str, capsys=None) -> tuple[int, dict]:
        if capsys is not None:
            capsys.readouterr()
        code = hlb.main(["--work-dir", str(self.work), *argv], deps=self.deps())
        out = capsys.readouterr().out.strip().splitlines() if capsys is not None else []
        return code, json.loads(out[-1]) if out else {}

    def pool(self, *used: Path) -> None:
        listed = self.work / "used.json"
        tlb.write_json(listed, [str(p) for p in used])
        assert self.go("pool", "--library-root", str(self.library), "--used", str(listed), "--workers", "0")[0] == 0

    def ready(self) -> list[str]:
        """The six chosen books with their references and transcriptions."""
        self.pool()
        assert self.go("books")[0] == 0
        chosen = hlb.chosen_books(self.work)[0]
        for row in chosen:
            self.write_reference(row["id"])
            self.transcribe(row["id"], text=PASSAGE_TEXT, checked_by="second agent")
        return [r["id"] for r in chosen]

    def frozen(self) -> list[str]:
        ids = self.ready()
        assert self.go("draw")[0] == 0 and self.go("freeze")[0] == 0
        return ids

    def convert(self, book_id: str, *, ocr: dict | None = None, text: dict | None = None) -> None:
        pages = {b["id"]: b["pages"] for b in self.set()["books"]}[book_id]
        self.child.html = {"text": marked(book_html(**(text or {}))), "ocr": marked(book_html(**(ocr or {})))}
        self.child.stdout = text_log()
        assert self.go("run", "--arm", "text", "--book", book_id)[0] == 0
        self.child.stdout = ocr_log(pages=pages, reused=pages)
        assert self.go("run", "--arm", "ocr", "--book", book_id, "--quiet-attested-by", "Joe")[0] == 0
        assert self.go("measure", "--book", book_id)[0] == 0

    def judge_headings(self, book_id: str, answer) -> None:
        assert self.go("headings", "--book", book_id)[0] == 0
        sheet = json.loads((self.work / "headings" / book_id / "sheet.json").read_text(encoding="utf-8"))
        tlb.write_json(self.work / "headings" / book_id / "answers.json", {str(h["n"]): answer(h) for h in sheet})
        assert self.go("headings", "--book", book_id, "--score")[0] == 0

    def set(self) -> dict:
        return json.loads((self.set_dir / "set.json").read_text(encoding="utf-8"))

    def reports(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.set_dir.glob("report-*.json"))]


def marked(html: str) -> str:
    """The HTML with a page mark at its beginning, as a converted book has."""
    return html.replace("<body>", '<body><a id="page_5"></a>')


# --------------------------------------------------------------------------- the pool and the order
def test_the_pool_says_why_each_book_is_out(tmp_path):
    w = Library(tmp_path, one=1, several=1)
    used = w.book("one used", 22)
    w.book("one short", 19)
    w.book("one long", 31)
    w.book("one visible", 23, hidden=False)
    w.refused.add("one refused")
    w.book("one refused", 25)
    (w.library / "copy").mkdir()
    (w.library / "copy" / "zz one used again.pdf").write_bytes(used.read_bytes())
    (w.library / "copy" / "zz second copy.pdf").write_bytes((w.library / f"{SENTINEL} several 0.pdf").read_bytes())
    (w.library / "one broken.pdf").write_bytes(b"no pdf")
    w.pool(used)
    rows = json.loads((w.work / "pool.json").read_text(encoding="utf-8"))["rows"]
    why = {Path(r["path"]).stem: r["reason"] for r in rows}
    assert why["one used"] == "used" and why["zz one used again"] == "used"
    assert sorted((why["zz second copy"], why[f"{SENTINEL} several 0"])) == ["duplicate", "eligible"]
    assert why["one short"] == "too_short" and why["one long"] == "too_long"
    assert why["one visible"] == "not_invisible" and why["one refused"] == "intake_source:under_root"
    assert why["one broken"] == "unreadable"
    assert sorted(r["kind"] for r in rows if r["reason"] == "eligible") == ["one_font", "several_fonts"]


def test_a_book_that_is_not_in_latin_letters_is_out():
    assert hlb.latin_share("\u03bb\u03cc\u03b3\u03bf\u03c2 and word") == pytest.approx(7 / 12)
    assert hlb.pool_reason({"pages": 25, "s0": 1.0, "latin": 0.6}, used=False, seen=False) == "not_latin"
    assert hlb.latin_share("12 34") is None


def test_the_order_is_seeded_and_the_ids_name_no_book(tmp_path):
    w = Library(tmp_path)
    w.pool()
    w.go("books")
    first = (w.work / "books.json").read_bytes()
    rows = json.loads(first)["books"]
    assert [r["id"] for r in rows] == ["F1", "F2", "F3", "F4", "S1", "S2", "S3", "S4"]
    assert all(("one" in Path(r["path"]).stem) == (r["role"] == "one_font") for r in rows)
    w.go("books", "--force")
    assert (w.work / "books.json").read_bytes() == first
    w.go("books", "--force", "--seed", "7")
    other = json.loads((w.work / "books.json").read_text(encoding="utf-8"))["books"]
    assert [r["id"] for r in other] == [r["id"] for r in rows]
    assert [r["sha256"] for r in other] != [r["sha256"] for r in rows]


def test_the_order_is_not_drawn_twice_by_accident(tmp_path, capsys):
    w = Library(tmp_path)
    w.pool()
    w.go("books")
    code, line = w.go("books", capsys=capsys)
    assert code == 3 and line["reason"] == "books_exist"


def test_an_unfit_book_gives_way_to_the_next_of_its_kind(tmp_path, capsys):
    w = Library(tmp_path)
    w.pool()
    w.go("books")
    tlb.write_json(w.work / "passed-over.json", {"F2": "second_scan"})
    code, line = w.go("prepare", capsys=capsys)
    assert code == 0 and line["chosen"] == ["F1", "F3", "F4", "S1", "S2", "S3"] and line["short"] == []
    assert line["missing_reference"] == line["chosen"]


def test_an_unknown_reason_to_pass_over_a_book_is_refused(tmp_path, capsys):
    w = Library(tmp_path)
    w.pool()
    w.go("books")
    tlb.write_json(w.work / "passed-over.json", {"F2": "looks hard"})
    code, line = w.go("prepare", capsys=capsys)
    assert code == 3 and line["reason"] == "passed_over_invalid:F2"


def test_too_few_books_of_a_kind_are_named(tmp_path, capsys):
    w = Library(tmp_path, one=2)
    w.pool()
    w.go("books")
    code, line = w.go("prepare", capsys=capsys)
    assert code == 2 and line["short"] == ["one_font"]


# --------------------------------------------------------------------------- the set
def test_the_set_holds_marks_limits_and_digests_but_no_book_text(tmp_path):
    w = Library(tmp_path)
    ids = w.ready()
    tlb.write_json(w.work / "passed-over.json", {})
    assert w.go("draw")[0] == 0
    raw = (w.set_dir / "set.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    assert SENTINEL not in raw and ".pdf" not in raw and "quick brown" not in raw
    assert data["schema"] == tlb.SECOND_SET_SCHEMA and data["ticket"] == "EB-494"
    assert [b["id"] for b in data["books"]] == ids and {b["role"] for b in data["books"]} == set(hlj.KINDS)
    assert data["judging_code"] == ["hidden_layer_judge.py", "text_layer_judge.py"] and data["code_sha256"] is None
    assert data["time_limits"]["ocr"] == {"base_s": 600, "per_page_s": 45}
    assert data["second_run_after"] == ["timeout", "identity_unreadable"]
    assert data["pool"]["eligible"] == {"one_font": 4, "several_fonts": 4} and data["marks"] == tlb.MARKS
    assert data["books"][0]["checked_by"] == "second agent"


def test_a_book_from_the_first_measurement_can_be_the_trial(tmp_path):
    w = Library(tmp_path)
    w.pool()
    trial = make_pdf(tmp_path / "trial.pdf", 22)
    w.go("books", "--trial", f"Genesis={trial}")
    for row in [*hlb.chosen_books(w.work)[0], {"id": "Genesis"}]:
        w.write_reference(row["id"])
        w.transcribe(row["id"], text=PASSAGE_TEXT)
    assert w.go("draw")[0] == 0
    assert {b["id"]: b["role"] for b in w.set()["books"]}["Genesis"] == "smoke"


def test_the_set_is_not_overwritten_by_accident_and_not_frozen_twice(tmp_path, capsys):
    w = Library(tmp_path)
    w.frozen()
    assert w.set()["code_sha256"] == tlb.judging_code_sha256(hlb.JUDGING_CODE)
    assert w.go("draw", capsys=capsys) == (3, {"event": "draw_finished", "exit_code": 3, "outcome": "refused",
                                               "reason": "set_exists"})
    assert w.go("freeze", capsys=capsys)[1]["reason"] == "already_frozen"


def test_nothing_runs_from_a_worktree(tmp_path, capsys):
    w = Library(tmp_path)
    deps = w.deps()
    deps.repo_root = tmp_path / ".worktrees" / "x"
    capsys.readouterr()
    assert hlb.main(["--work-dir", str(w.work), "prepare"], deps=deps) == 3
    assert json.loads(capsys.readouterr().out)["reason"] == "worktree"


# --------------------------------------------------------------------------- the blind heading check
def test_the_sheet_does_not_say_which_route_a_heading_is_from(tmp_path):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 3}, text={"false_headings": 14})
    assert w.go("headings", "--book", book)[0] == 0
    folder = w.work / "headings" / book
    sheet = json.loads((folder / "sheet.json").read_text(encoding="utf-8"))
    assert len(sheet) == 3 + 12 and set(sheet[0]) == {"n", "page", "images", "line"}
    assert sheet[0]["images"] == ["p0004.png", "p0005.png", "p0006.png"] and (folder / "p0005.png").is_file()
    assert "ocr" not in (folder / "sheet.json").read_text(encoding="utf-8")
    key = json.loads((w.work / "heading-keys" / f"{book}.json").read_text(encoding="utf-8"))
    assert key["totals"] == {"ocr": 3, "text": 14}


def test_the_score_gives_the_false_headings_of_each_route(tmp_path):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 3}, text={"false_headings": 24})
    w.judge_headings(book, lambda h: "heading" if h["n"] % 2 else "running_head")
    score = json.loads((w.work / "heading-scores" / f"{book}.json").read_text(encoding="utf-8"))
    for arm, extra in (("ocr", 3), ("text", 24)):
        r = score["routes"][arm]
        assert r["extra_headings"] == extra and r["judged"] == min(extra, 12)
        assert r["P"] == extra * (r["judged"] - r["heading"]) / r["judged"]


def test_a_judged_sheet_is_not_drawn_again_and_its_answers_do_not_change(tmp_path, capsys):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 3})
    w.judge_headings(book, lambda h: "heading")
    assert w.go("headings", "--book", book, capsys=capsys)[1]["reason"] == f"already_judged:{book}"
    tlb.write_json(w.work / "headings" / book / "answers.json", {"1": "other", "2": "other", "3": "other"})
    assert w.go("headings", "--book", book, "--score", capsys=capsys)[1]["reason"] == f"answers_changed:{book}"


def test_an_unanswered_heading_is_refused(tmp_path, capsys):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 3})
    w.go("headings", "--book", book)
    tlb.write_json(w.work / "headings" / book / "answers.json", {"1": "heading"})
    assert w.go("headings", "--book", book, "--score", capsys=capsys)[1]["reason"] == f"answers_incomplete:{book}"


# --------------------------------------------------------------------------- the report
def test_ocr_ahead_in_all_three_books_of_a_kind_gives_route(tmp_path, capsys):
    w = Library(tmp_path)
    ids = w.frozen()
    for book in ids:
        w.convert(book, ocr={"notes": 80}, text={"notes": 2 if book.startswith("F") else 80})
    code, line = w.go("report", capsys=capsys)
    assert code == 0 and line["answers"] == {"one_font": "route", "several_fonts": "leave"}
    rep = w.reports()[0]
    assert rep["books"]["F1"]["verdict"] == "ocr_structure_only" and rep["books"]["F1"]["side"] == "ocr"
    assert rep["books"]["S1"]["verdict"] == "no_clear_difference"
    text = next(w.set_dir.glob("report-*.md")).read_text(encoding="utf-8")
    assert "one_font: **route**" in text and SENTINEL not in text + json.dumps(rep)


def test_real_section_headings_do_not_count_against_a_route(tmp_path):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 40, "notes": 80}, text={"false_headings": 2})
    w.judge_headings(book, lambda h: "heading")
    w.go("report")
    entry = w.reports()[0]["books"][book]
    assert entry["routes"]["ocr"]["P_extra"] == 40 and entry["routes"]["ocr"]["P"] == 0.0
    assert entry["verdict"] == "ocr_structure_only"


def test_books_not_yet_judged_leave_a_kind_undecided_unless_nothing_can_change_it(tmp_path, capsys):
    w = Library(tmp_path)
    ids = w.frozen()
    w.convert(ids[0], ocr={"notes": 80})
    w.convert(ids[1], ocr={"false_headings": 3, "notes": 80})      # its headings are not judged yet
    w.convert(ids[3], text={"notes": 80})                          # the text layer is ahead: that decides the kind
    code, line = w.go("report", capsys=capsys)
    rep = w.reports()[0]
    assert rep["kinds"]["one_font"] == {"answer": "open", "decided": False, "possible": ["route", "leave", "open"],
                                        "books": {ids[0]: "ocr", ids[1]: "pending", ids[2]: "pending"}}
    assert rep["kinds"]["several_fonts"]["answer"] == "leave" and rep["kinds"]["several_fonts"]["decided"] is True
    assert code == 1 and line["pending"] == [ids[1], ids[2], ids[4], ids[5]]


def test_a_route_that_failed_leaves_its_kind_open(tmp_path):
    w = Library(tmp_path)
    ids = w.frozen()
    for book in ids[:2]:
        w.convert(book, ocr={"notes": 80})
    w.child.returncode, w.child.stdout = 1, text_log()
    w.go("run", "--arm", "text", "--book", ids[2])
    w.child.returncode, w.child.stdout = 0, ocr_log(pages=30, reused=30)
    w.go("run", "--arm", "ocr", "--book", ids[2], "--quiet-attested-by", "Joe")
    w.go("measure", "--book", ids[2])
    w.go("report")
    rep = w.reports()[0]
    assert rep["books"][ids[2]]["codes"] == {"text": "convert_failed:1"}
    assert rep["kinds"]["one_font"] == {"answer": "open", "decided": True, "possible": ["open"],
                                        "books": {ids[0]: "ocr", ids[1]: "ocr", ids[2]: "open"}}


@pytest.mark.parametrize("what, field", [("code", "code_sha256"), ("html", "headings")])
def test_the_report_names_what_changed_since_the_freeze(tmp_path, capsys, monkeypatch, what, field):
    w = Library(tmp_path)
    book = w.frozen()[0]
    w.convert(book, ocr={"false_headings": 3})
    w.judge_headings(book, lambda h: "heading")
    if what == "code":
        monkeypatch.setattr(tlb, "judging_code_sha256", lambda names=(): "f" * 64)
    else:
        path = w.work / "heading-scores" / f"{book}.json"
        score = json.loads(path.read_text(encoding="utf-8"))
        tlb.write_json(path, {**score, "html_sha256": {"ocr": "0" * 64, "text": "0" * 64}})
    code, line = w.go("report", capsys=capsys)
    assert code == 2 and line["reason"] == f"changed:{field}" and not w.reports()


def test_runs_by_different_converter_code_are_not_compared(tmp_path, capsys):
    w = Library(tmp_path)
    ids = w.frozen()
    w.convert(ids[0], ocr={"notes": 80})
    (w.root / "tools" / "ocr_page_layout.py").write_text("# another layout\n", encoding="utf-8")
    w.convert(ids[1], ocr={"notes": 80})
    code, line = w.go("report", capsys=capsys)
    assert code == 2 and line["reason"] == "changed:pipeline_hash" and not w.reports()


def test_a_used_book_that_is_gone_stops_the_pool(tmp_path, capsys):
    w = Library(tmp_path, one=1, several=1)
    tlb.write_json(w.work / "used.json", [str(tmp_path / "gone.pdf")])
    code, line = w.go("pool", "--library-root", str(w.library), "--used", str(w.work / "used.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "used_missing:1"


def test_a_book_without_printed_contents_is_not_measured(tmp_path, capsys):
    w = Library(tmp_path)
    book = w.ready()[0]
    w.write_reference(book, reference(entries=()))
    code, line = w.go("draw", capsys=capsys)
    assert code == 3 and line["reason"] == f"no_contents:{book}"


def test_the_odds_stand_in_the_report(tmp_path):
    w = Library(tmp_path)
    w.frozen()
    w.go("report")
    assert "three times in ten" in next(w.set_dir.glob("report-*.md")).read_text(encoding="utf-8")
    assert w.reports()[0]["created"] == NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
