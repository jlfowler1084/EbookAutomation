"""EB-420: the text-layer bench (tools/text_layer_bench.py).

Stand-in books are small PDFs made here with PyMuPDF, so no real book, model or pwsh is touched.
"""
from __future__ import annotations

import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import text_layer_bench as tlb  # noqa: E402

pymupdf = pytest.importorskip("pymupdf")

SENTINEL = "ZQXJ-SENTINEL-WORDS"
NOW = datetime(2026, 12, 21, 18, 0, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- stand-ins
def make_pdf(path: Path, pages: int, *, hidden: bool = True, text: str = "word " * 40) -> Path:
    """A PDF of ``pages`` pages whose text is drawn invisible (render mode 3), as a scan's OCR layer is."""
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), f"{text} page {i + 1}", render_mode=3 if hidden else 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()
    return path


def reference(body_first=3, body_last=20, skip=(), entries=("Preface", "The First Chapter")) -> dict:
    return {"contents_pages": [2], "contents_entries": list(entries), "body_first": body_first,
            "body_last": body_last, "skip_pages": list(skip)}


class World:
    """A work folder with a books file, stand-in PDFs, references and transcriptions."""

    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "repo"
        (self.root / "data" / "batch_reports" / "eb420-text-layer").mkdir(parents=True)
        self.work = tmp_path / "work"
        self.books_dir = tmp_path / "books"
        self.refused: set[str] = set()
        self.entries: list[dict] = []

    def add(self, book_id: str, role: str, pages: int, *, hidden: bool = True, text: str | None = None,
            sha: str | None = None) -> Path:
        path = make_pdf(self.books_dir / f"{book_id}.pdf", pages, hidden=hidden,
                        text=text if text is not None else f"{book_id} " * 30)
        entry = {"id": book_id, "role": role, "path": str(path)}
        if sha:
            entry["sha256"] = sha
        self.entries.append(entry)
        return path

    def write_books(self) -> Path:
        path = self.work / "books.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"books": self.entries}), encoding="utf-8")
        return path

    def write_reference(self, book_id: str, data: dict | None = None) -> None:
        tlb.write_json(self.work / "reference" / f"{book_id}.json", data or reference())

    def transcribe(self, book_id: str, *, checked_by: str | None = "Joe", pages: list[int] | None = None,
                   text: str = "the quick brown fox " * 20) -> None:
        drawn = tlb.draw_passages(tlb.load_reference(self.work, book_id), book_id, tlb.DRAW_SEED)
        pages = drawn["pages"] if pages is None else pages
        data = {"passages": [{"page": p, "text": text} for p in pages]}
        if checked_by:
            data["checked"] = {"page": drawn["check_page"], "by": checked_by, "corrections": 0}
        tlb.write_json(self.work / "transcriptions" / f"{book_id}.json", data)

    def deps(self) -> tlb.Deps:
        return tlb.Deps(repo_root=self.root,
                        check_input=lambda p: "intake_source:under_root" if Path(p).stem in self.refused else None,
                        now=lambda: NOW, manifest=None)

    def run(self, *argv: str, capsys=None) -> tuple[int, dict]:
        code = tlb.main(["--work-dir", str(self.work), *argv], deps=self.deps())
        line = {}
        if capsys is not None:
            out = capsys.readouterr().out.strip().splitlines()
            line = json.loads(out[-1]) if out else {}
        return code, line

    @property
    def out_dir(self) -> Path:
        return self.root / "data" / "batch_reports" / "eb420-text-layer"

    @property
    def set_path(self) -> Path:
        return self.out_dir / "set.json"


def ready_world(tmp_path: Path) -> World:
    """Two scored books and a pool of three, all with references and transcriptions where needed."""
    w = World(tmp_path)
    w.add("P1", "problem", 24)
    w.add("C1", "control", 22)
    for pool_id in ("ARC1", "ARC2", "ARC3"):
        w.add(pool_id, "pool", 21)
    w.write_books()
    facts = {e["id"]: tlb.book_facts(Path(e["path"])) for e in w.entries}
    for e in w.entries:
        facts[e["id"]]["s0"] = tlb.hidden_share(Path(e["path"]))["s0"]
    pool = [{"id": e["id"], **facts[e["id"]]} for e in w.entries if e["role"] == "pool"]
    drawn = tlb.draw_controls(pool, tlb.DRAW_SEED, exclude_sha={facts["P1"]["sha256"], facts["C1"]["sha256"]})
    for book_id in ["P1", "C1", *drawn["drawn"]]:
        w.write_reference(book_id)
        w.transcribe(book_id)
    return w


# --------------------------------------------------------------------------- S0, the hidden share
def test_hidden_share_of_an_invisible_layer_is_one(tmp_path):
    assert tlb.hidden_share(make_pdf(tmp_path / "a.pdf", 3, hidden=True))["s0"] == 1.0


def test_hidden_share_of_visible_text_is_zero(tmp_path):
    assert tlb.hidden_share(make_pdf(tmp_path / "a.pdf", 3, hidden=False))["s0"] == 0.0


def test_hidden_share_of_a_book_without_text_is_none_not_zero(tmp_path):
    share = tlb.hidden_share(make_pdf(tmp_path / "a.pdf", 3, text=""))
    assert share["s0"] is None and share["chars"] == 0 and share["pages_with_text"] == 0


def test_hidden_share_counts_the_pages_that_decide_it(tmp_path):
    """A no-text scan with one visible cover page reads 0.0 from that page alone; the count shows it."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Downloaded from somewhere " * 5)
    for _ in range(4):
        doc.new_page()
    doc.save(tmp_path / "a.pdf")
    share = tlb.hidden_share(tmp_path / "a.pdf")
    assert share["s0"] == 0.0 and share["pages_with_text"] == 1 and share["pages_sampled"] == 5


def test_hidden_share_samples_at_most_the_given_pages(tmp_path):
    share = tlb.hidden_share(make_pdf(tmp_path / "a.pdf", 40), sample_pages=25)
    assert share["pages_sampled"] == 25


# --------------------------------------------------------------------------- the draws
def test_the_same_seed_gives_the_same_passages_and_check_page():
    ref = reference(body_first=5, body_last=200, skip=range(50, 60))
    a = tlb.draw_passages(ref, "A6", 7)
    b = tlb.draw_passages(ref, "A6", 7)
    assert a == b and len(a["pages"]) == 8 and a["pages"] == sorted(a["pages"])
    assert a["check_page"] in a["pages"]
    assert tlb.draw_passages(ref, "A4", 7)["pages"] != a["pages"]  # each book draws on its own stream


def test_skipped_pages_are_never_drawn():
    ref = reference(body_first=1, body_last=30, skip=range(1, 21))
    for seed in range(20):
        assert all(p > 20 for p in tlb.draw_passages(ref, "X", seed)["pages"])


def test_a_short_body_draws_every_page_once_and_says_so():
    drawn = tlb.draw_passages(reference(body_first=4, body_last=10, skip=[6]), "X", 1)
    assert drawn["pages"] == [4, 5, 7, 8, 9, 10] and drawn["short"] is True


def test_the_control_pool_leaves_out_duplicates_long_books_and_visible_layers():
    pool = [
        {"id": "ARC1", "sha256": "a" * 64, "pages": 300, "s0": 1.0},
        {"id": "ARC2", "sha256": "a" * 64, "pages": 300, "s0": 1.0},   # duplicate of ARC1
        {"id": "ARC3", "sha256": "b" * 64, "pages": 601, "s0": 1.0},   # over 600 pages
        {"id": "ARC4", "sha256": "c" * 64, "pages": 300, "s0": 0.5},   # not an invisible layer
        {"id": "ARC5", "sha256": "d" * 64, "pages": 300, "s0": None},  # no text at all
        {"id": "ARC6", "sha256": "e" * 64, "pages": 400, "s0": 0.95},
        {"id": "ARC7", "sha256": "f" * 64, "pages": 200, "s0": 1.0},   # one of the scored books
    ]
    drawn = tlb.draw_controls(pool, 3, exclude_sha={"f" * 64})
    reasons = {row["id"]: row["reason"] for row in drawn["pool"]}
    assert reasons == {"ARC1": "eligible", "ARC2": "duplicate", "ARC3": "too_long", "ARC4": "not_invisible",
                       "ARC5": "no_text", "ARC6": "eligible", "ARC7": "scored_book"}
    assert sorted(drawn["drawn"]) == ["ARC1", "ARC6"]
    assert tlb.draw_controls(pool, 3, exclude_sha={"f" * 64}) == drawn


def test_too_few_eligible_controls_draws_what_there_is_and_says_so():
    drawn = tlb.draw_controls([{"id": "ARC1", "sha256": "a" * 64, "pages": 300, "s0": 1.0}], 3, exclude_sha=set())
    assert drawn["drawn"] == ["ARC1"] and drawn["short"] is True


# --------------------------------------------------------------------------- draw: the set file
def test_draw_writes_books_marks_passages_and_digests(tmp_path, capsys):
    w = ready_world(tmp_path)
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 0, line
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    assert data["schema"] == tlb.SET_SCHEMA and data["ticket"] == "EB-420"
    roles = {b["id"]: b["role"] for b in data["books"]}
    assert roles["P1"] == "problem" and roles["C1"] == "control"
    assert sum(1 for b in data["books"] if b.get("drawn_control")) == len(data["controls"]["drawn"]) == 2
    p1 = next(b for b in data["books"] if b["id"] == "P1")
    assert len(p1["passage_pages"]) == 8 and p1["checked_page"] in p1["passage_pages"]
    assert len(p1["reference_sha256"]) == 64 and len(p1["transcription_sha256"]) == 64
    assert p1["contents_entries"] == 2 and p1["checked_by"] == "Joe"
    assert data["marks"]["E"] == {"ratio": 0.5, "min_diff": 10}
    assert data["time_limits"]["ocr"] == {"base_s": 600, "per_page_s": 20}
    # The text check gets the OCR route's 20 s a page: on A1's text route it took 7.9 s a call and passed 5 s a page
    # (EB-420 smoke, Joe's decision 2026-12-22).
    assert data["time_limits"]["text_check"] == {"base_s": 600, "per_page_s": 20}
    assert any(mark.startswith("P, h1 to h3 headings beyond the one that opens each contents entry")
               for mark in data["text_of_marks"])
    assert data["s0_threshold"] == 0.90 and data["code_sha256"] is None
    assert line["event"] == "draw_finished" and line["exit_code"] == 0


def test_the_set_file_never_holds_the_text_of_a_reference_or_transcription(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.write_reference("P1", reference(entries=(SENTINEL, "Another")))
    w.transcribe("P1", text=f"{SENTINEL} " * 80)
    assert w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)[0] == 0
    assert SENTINEL not in w.set_path.read_text(encoding="utf-8")
    assert SENTINEL not in capsys.readouterr().out


def test_a_changed_file_hash_exits_3(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.entries[0]["sha256"] = "0" * 64
    w.write_books()
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "sha_mismatch:P1"
    assert not w.set_path.exists()


def test_a_missing_reference_or_transcription_exits_3_and_names_the_book(tmp_path, capsys):
    w = ready_world(tmp_path)
    (w.work / "transcriptions" / "C1.json").unlink()
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "missing_transcription:C1"
    (w.work / "reference" / "P1.json").unlink()
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "missing_reference:P1"


def test_a_transcription_of_other_pages_is_refused(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.transcribe("P1", pages=[3, 4, 5, 6, 7, 8, 9, 10])
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"].startswith("transcription_pages:P1")


def test_a_passage_joe_has_not_checked_is_refused(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.transcribe("C1", checked_by=None)
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "unchecked:C1"


@pytest.mark.parametrize("checked", [
    {"by": "", "corrections": 0},     # nobody named
    {"by": "  ", "corrections": 0},   # only spaces
    {"by": "Joe", "corrections": 0, "page_offset": 1},  # a page other than the one drawn for the check
])
def test_a_check_without_a_name_or_of_the_wrong_page_is_refused(tmp_path, capsys, checked):
    w = ready_world(tmp_path)
    path = w.work / "transcriptions" / "P1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    pages = [p["page"] for p in data["passages"]]
    drawn = data["checked"]["page"]
    offset = checked.pop("page_offset", 0)
    data["checked"] = {**checked, "page": pages[(pages.index(drawn) + offset) % len(pages)]}
    tlb.write_json(path, data)
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "unchecked:P1"


def test_a_spark_book_under_an_intake_root_is_refused_with_its_code(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.refused.add("P1")
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "intake_source:under_root:P1"


def test_a_pool_book_under_an_intake_root_is_not_drawn(tmp_path):
    w = World(tmp_path)
    w.add("ARC1", "pool", 21)
    w.add("ARC2", "pool", 21)
    w.refused.add("ARC1")
    pool = [{"id": e["id"], **tlb.book_facts(Path(e["path"])), "s0": 1.0, "path": e["path"]} for e in w.entries]
    drawn = tlb.prepare_controls(pool, seed=1, exclude_sha=set(), check_input=w.deps().check_input)
    assert drawn["drawn"] == ["ARC2"]
    assert {r["id"]: r["reason"] for r in drawn["pool"]}["ARC1"] == "intake_source:under_root"


def test_a_second_draw_without_force_exits_3_and_leaves_the_file(tmp_path, capsys):
    w = ready_world(tmp_path)
    assert w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)[0] == 0
    before = w.set_path.read_bytes()
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "set_exists"
    assert w.set_path.read_bytes() == before
    assert w.run("draw", "--books", str(w.work / "books.json"), "--force", capsys=capsys)[0] == 0
    redrawn = json.loads(w.set_path.read_text(encoding="utf-8"))["redrawn"]
    assert len(redrawn) == 1 and redrawn[0]["previous_sha256"] == tlb.bytes_sha256(before)


def test_freeze_records_the_judging_code_digest_once(tmp_path, capsys):
    w = ready_world(tmp_path)
    assert w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)[0] == 0
    code, line = w.run("draw", "--freeze", capsys=capsys)
    assert code == 0
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    assert data["code_sha256"] == tlb.judging_code_sha256() and data["frozen_at"] == "2026-12-21T18:00:00Z"
    assert line["code_sha256"] == data["code_sha256"]
    code, line = w.run("draw", "--freeze", capsys=capsys)
    assert code == 3 and line["reason"] == "already_frozen"


def test_the_judging_digest_covers_the_judging_file_only():
    digest = tlb.judging_code_sha256()
    assert len(digest) == 64
    assert tlb.JUDGING_CODE == ("text_layer_judge.py",)


def test_a_run_from_a_worktree_is_refused(tmp_path, capsys):
    w = ready_world(tmp_path)
    w.root = tmp_path / ".worktrees" / "branch"
    code, line = w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 3 and line["reason"] == "worktree"


def test_prepare_lists_controls_and_pages_without_book_text(tmp_path, capsys):
    w = World(tmp_path)
    w.add("P1", "problem", 24, text=f"{SENTINEL} " * 10)
    for pool_id in ("ARC1", "ARC2", "ARC3"):
        w.add(pool_id, "pool", 21)
    w.write_books()
    w.write_reference("P1", reference(entries=(SENTINEL,)))
    code, line = w.run("prepare", "--books", str(w.work / "books.json"), capsys=capsys)
    assert code == 0
    assert len(line["controls"]) == 2 and set(line["missing_reference"]) == set(line["controls"])
    assert len(line["passages"]["P1"]["pages"]) == 8
    assert SENTINEL not in json.dumps(line)


def test_books_file_rows_from_the_bench_manifest_take_its_path_and_hash(tmp_path):
    pdf = make_pdf(tmp_path / "a1.pdf", 3)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"books": [{"id": "A1", "source_path": str(pdf),
                                                "sha256": tlb.file_sha256(pdf)}]}), encoding="utf-8")
    books = tmp_path / "books.json"
    books.write_text(json.dumps({"books": [{"id": "A1", "role": "smoke"},
                                           {"id": "B5", "role": "problem", "path": str(pdf)}]}), encoding="utf-8")
    rows = tlb.load_books(books, manifest)
    assert rows[0] == {"id": "A1", "role": "smoke", "path": str(pdf), "sha256": tlb.file_sha256(pdf)}
    assert rows[1]["path"] == str(pdf) and rows[1]["sha256"] is None


@pytest.mark.parametrize("bad", [
    {"books": [{"id": "X", "role": "boss", "path": "x.pdf"}]},
    {"books": [{"id": "X", "role": "problem", "path": "x.pdf"}, {"id": "X", "role": "pool", "path": "y.pdf"}]},
    {"books": [{"id": "Q9", "role": "problem"}]},
    {"rows": []},
])
def test_a_malformed_books_file_is_a_config_error(tmp_path, bad):
    path = tmp_path / "books.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(tlb.BenchError):
        tlb.load_books(path, None)


def test_clean_removes_one_run_folder_only(tmp_path, capsys):
    w = World(tmp_path)
    keep = w.work / "runs" / "20261221-170000"
    gone = w.work / "runs" / "20261221-180000"
    for folder in (keep, gone):
        folder.mkdir(parents=True)
        (folder / "x.txt").write_text("x", encoding="utf-8")
    code, _ = w.run("clean", "--run", "20261221-180000", capsys=capsys)
    assert code == 0 and keep.exists() and not gone.exists()
    code, line = w.run("clean", "--run", "..", capsys=capsys)
    assert code == 3 and line["reason"] == "bad_run_name"


# =========================================================================== unit 2: the census
def test_s2_counts_a_run_of_four_letters_once_and_a_double_letter_never():
    sig = tlb.text_signals("KKKKK Mississippi " + "word " * 998)
    assert sig["words"] == 1000 and sig["runs_per_1kw"] == 1.0


def test_s1_counts_cid_codes_per_thousand_words():
    sig = tlb.text_signals("(cid:12) " * 10 + "word " * 90)
    assert sig["words"] == 90 and sig["cid_per_1kw"] == 111.11  # the codes are not counted as words


def test_s3_is_the_share_of_words_on_the_frozen_list():
    sig = tlb.text_signals("The OF and Zanzibar Quetzal")
    assert sig["common_share"] == 0.6 and len(tlb.COMMON_WORDS) > 100
    assert tlb.text_signals("")["common_share"] is None


def test_a_page_whose_trace_fails_is_counted_unreadable_not_visible(tmp_path, monkeypatch):
    pdf = make_pdf(tmp_path / "a.pdf", 3, hidden=True)
    real = pymupdf.Page.get_texttrace

    def flaky(self):
        if self.number == 1:
            raise RuntimeError("bad page")
        return real(self)

    monkeypatch.setattr(pymupdf.Page, "get_texttrace", flaky)
    share = tlb.hidden_share(pdf)
    assert share["pages_unreadable"] == 1 and share["s0"] == 1.0


def test_hours_of_a_route_all_rule():
    hours = tlb.route_hours([100, 300, 500, 700, 900])
    assert hours["books"] == 5 and hours["pages_median"] == 500
    assert hours["spark_hours_median"] == round(500 * 12 / 3600, 2)
    assert hours["spark_hours_total"] == round(2500 * 12 / 3600, 2)
    assert hours["text_check_hours_total"] == round(2500 * 2 / 3600, 2)
    assert tlb.route_hours([])["books"] == 0
    assert tlb.route_hours(list(range(1, 21)))["pages_p90"] == 18  # nearest rank: the 18th of 20
    assert tlb.route_hours(list(range(1, 11)))["pages_p90"] == 9


class CensusWorld(World):
    def __init__(self, tmp_path: Path):
        super().__init__(tmp_path)
        self.archive = tmp_path / "archive"
        self.library = tmp_path / "library"
        self.manifest = tmp_path / "manifest.json"

    def deps(self) -> tlb.Deps:
        deps = super().deps()
        deps.manifest = self.manifest
        return deps


def census_world(tmp_path: Path) -> CensusWorld:
    w = CensusWorld(tmp_path)
    b1 = make_pdf(tmp_path / "bench" / "B1.pdf", 4, hidden=False)
    a1 = make_pdf(tmp_path / "bench" / "A1.pdf", 5, hidden=True)
    w.manifest.write_text(json.dumps({"books": [
        {"id": "A1", "track": "A", "source_path": str(a1), "sha256": tlb.file_sha256(a1)},
        {"id": "B1", "track": "B", "source_path": str(b1), "sha256": tlb.file_sha256(b1)}]}), encoding="utf-8")
    make_pdf(w.archive / "b.pdf", 6, hidden=True)
    make_pdf(w.archive / "a.pdf", 7, hidden=False)
    w.add("P1", "problem", 8)
    w.entries.append({"id": "A1", "role": "smoke"})
    w.write_books()
    one = make_pdf(w.library / f"{SENTINEL} one.pdf", 9, hidden=True)
    make_pdf(w.library / "sub" / "two.pdf", 10, hidden=False)
    # A copy, as a duplicate in the library is: the same bytes. Two PDFs built alike can differ by a few bytes, since
    # PyMuPDF writes the trailer's random /ID sometimes as hex and sometimes as an escaped string (EB-449).
    shutil.copyfile(one, w.library / "sub" / "copy of one.pdf")  # same size and pages: one book
    (w.library / "broken.pdf").write_bytes(b"%PDF-1.4 not really")
    return w


def test_census_writes_ids_signals_edges_and_hours_without_names(tmp_path, capsys):
    w = census_world(tmp_path)
    out = tmp_path / "out"
    code, line = w.run("census", "--books", str(w.work / "books.json"), "--archive-dir", str(w.archive),
                       "--library-root", str(w.library), "--out-dir", str(out), capsys=capsys)
    assert code == 0, line
    record = json.loads(Path(line["record"]).read_text(encoding="utf-8"))
    assert record["schema"] == tlb.CENSUS_SCHEMA
    rows = {r["id"]: r for r in record["bench_archive"]}
    assert set(rows) == {"A1", "B1", "ARC00", "ARC01"}  # archive ids follow the sorted file names
    assert rows["ARC00"]["s0"] == 0.0 and rows["ARC01"]["s0"] == 1.0 and rows["A1"]["s0"] == 1.0
    signals = {r["id"] for r in record["scored_signals"]}
    assert signals == {"P1", "A1", "B1"}  # the scored books, A1 and Track B
    assert record["library"]["pdfs_distinct"] == 2 and record["library"]["errors"] == 1
    assert record["library"]["s0_bands"]["ge_0_90"] == 1
    assert record["hours"]["library"]["books"] == 1
    text = Path(line["record"]).read_text(encoding="utf-8") + Path(line["markdown"]).read_text(encoding="utf-8")
    assert SENTINEL not in text and "one.pdf" not in text and "two" not in text
    assert line["census_sha256"] == tlb.file_sha256(Path(line["record"]))


def test_census_lists_the_edge_books(tmp_path):
    rows = [
        {"id": "X1", "s0": 0.7, "classification": "scan_with_text"},
        {"id": "X2", "s0": 0.95, "classification": "digital_native"},
        {"id": "X3", "s0": 1.0, "classification": "scan_with_text"},
        {"id": "X4", "s0": None, "classification": "scan_only"},
    ]
    assert tlb.edge_lists(rows) == {"s0_0_50_to_0_90": ["X1"], "invisible_but_digital_native": ["X2"]}


def test_census_lists_an_unreadable_bench_book_and_goes_on(tmp_path, capsys):
    w = census_world(tmp_path)
    (w.archive / "c.pdf").write_bytes(b"not a pdf")
    out = tmp_path / "out"
    code, line = w.run("census", "--books", str(w.work / "books.json"), "--archive-dir", str(w.archive),
                       "--library-root", str(w.library), "--out-dir", str(out), capsys=capsys)
    assert code == 0
    record = json.loads(Path(line["record"]).read_text(encoding="utf-8"))
    assert {r["id"]: r.get("error") for r in record["bench_archive"]}["ARC02"] == "unreadable"


def test_census_without_its_library_root_exits_3(tmp_path, capsys):
    w = census_world(tmp_path)
    code, line = w.run("census", "--books", str(w.work / "books.json"), "--archive-dir", str(w.archive),
                       "--library-root", str(tmp_path / "nowhere"), "--out-dir", str(tmp_path / "out"),
                       capsys=capsys)
    assert code == 3 and line["reason"] == "library_root_missing"


def test_freeze_records_the_census_digest(tmp_path, capsys):
    w = ready_world(tmp_path)
    assert w.run("draw", "--books", str(w.work / "books.json"), capsys=capsys)[0] == 0
    census = tmp_path / "census.json"
    census.write_text('{"schema": "x"}', encoding="utf-8")
    code, line = w.run("draw", "--freeze", "--census", str(census), capsys=capsys)
    assert code == 0
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    assert data["census_sha256"] == tlb.file_sha256(census) and data["census_file"] == "census.json"


# =========================================================================== unit 3: the two routes (run)
from types import SimpleNamespace  # noqa: E402

from llm_targets import identity as ident  # noqa: E402

SPARK_EP = "127.0.0.1:13000"
TEXT_EP = "localhost:8000"
SHA_A = "a" * 64
SHA_B = "b" * 64


def spark(sha: str = SHA_A, run_id: str = "run-1", available: bool = True, reason: str = ""):
    if not available:
        return ident.TargetIdentity.unavailable("spark", reason or "tunnel")
    return ident.TargetIdentity(machine="spark", available=True, identity_sha=sha, run_id=run_id)


def log_line(message: str, level: str = "INFO") -> str:
    return f"[18:00:00] [{level:<7}] {message}"


def text_log(route: str = "text") -> str:
    return "\n".join([
        log_line(f"Kindle: route={route} reason=text_layer low_text_pages=0/24"),
        log_line("Kindle: cache BYPASSED (-NoCache flag)"),
        log_line("Kindle: extracted 120 KB of clean HTML in 3.1s", "SUCCESS"),
    ])


def ocr_log(pages: int = 24, reused: int = 20, sha: str = SHA_A, run_id: str = "run-1",
            result: str = "ok", extra: str = "") -> str:
    end = (f"Kindle: ocr-target end target=spark result=ok identity_sha={sha} run_id={run_id} "
           f"pages={pages} reused={reused}") if result == "ok" else \
        f"Kindle: ocr-target end target=spark result={result} reason=page_failed -- nothing published"
    return "\n".join([
        log_line("Kindle: route=ocr reason=forced low_text_pages=24/24"),
        log_line(f"Kindle: ocr-target start target=spark identity_sha={sha} run_id={run_id} "
                 f"base_url=http://127.0.0.1:13000/v1 model=sb-flash-unc n_ctx=32768"),
        log_line("Kindle: cache BYPASSED (-NoCache flag)"),
        log_line("Kindle: page layout: 41 headings, 30 of 32 printed contents entries matched, 700 of 769 notes linked"),
        log_line("Kindle: page layout: 2 printed contents entries have no heading in the book", "WARN"),
        log_line("Kindle: page layout: 3 paragraphs stop in mid-sentence (pages 4, 9, 11)", "WARN"),
        log_line(end, "SUCCESS" if result == "ok" else "ERROR"),
        extra,
    ])


class Child:
    """A stand-in for pwsh/Convert-ToKindle and text_check_book.py: writes what a real run leaves behind."""

    def __init__(self, world: "RunWorld"):
        self.world = world
        self.stdout = text_log()
        self.py_log = f"Extraction cache bypassed (--no-cache)\n{SENTINEL} a line of the book\n"
        self.returncode = 0
        self.timed_out = False
        self.html_files = 1
        self.html: dict[str, str] = {}   # arm -> the intermediate HTML to write (default: a sentinel page)
        self.kfx = True
        self.calls: list[dict] = [{"job_kind": "bench", "endpoint": TEXT_EP, "outcome": "ok"}] * 2
        self.text_check = (1, {"event": "text_check_finished", "exit_code": 1, "reason": None, "claims": 4,
                               "pages": 24, "pages_checked": 20, "pages_empty": 4, "pages_failed": 0,
                               "pages_not_checked": 0})
        self.commands: list[list[str]] = []
        self.envs: list[dict] = []
        self.timeouts: list[int] = []

    def __call__(self, cmd, timeout, env, log_path):
        self.commands.append(list(cmd))
        self.envs.append(dict(env))
        self.timeouts.append(timeout)
        if str(cmd[1]).endswith("text_check_book.py"):
            code, line = self.text_check
            return SimpleNamespace(returncode=code, stdout="noise\n" + json.dumps(line) + "\n", stderr="",
                                   elapsed=2.0, timed_out=False)
        arm_dir = Path(log_path).parent
        out = arm_dir / "out"
        Path(env["TEMP"], "kindle_py_out_1.txt").write_text(self.py_log, encoding="utf-8")
        for i in range(self.html_files):
            inter = out / ".intermediates"
            inter.mkdir(parents=True, exist_ok=True)
            page = self.html.get(arm_dir.name, f"<h1>{SENTINEL}</h1><p>{i}</p>")
            (inter / f"Book {i}_kindle.html").write_text(page, encoding="utf-8")
        if self.kfx:
            out.mkdir(parents=True, exist_ok=True)
            (out / "Book.kfx").write_bytes(b"kfx")
        with open(self.world.call_log, "a", encoding="utf-8") as fh:
            for line in self.calls:
                fh.write(json.dumps(line) + "\n")
        return SimpleNamespace(returncode=None if self.timed_out else self.returncode, stdout=self.stdout,
                               stderr="", elapsed=12.5, timed_out=self.timed_out)


class RunWorld(World):
    def __init__(self, tmp_path: Path):
        super().__init__(tmp_path)
        (self.root / "module").mkdir(parents=True)
        (self.root / "module" / "EbookAutomation.psd1").write_text("@{}", encoding="utf-8")
        (self.root / "tools").mkdir(parents=True)
        (self.root / "tools" / "extract_tts_text.py").write_text("# extractor\n", encoding="utf-8")
        (self.root / "tools" / "ocr_page_layout.py").write_text("# layout\n", encoding="utf-8")
        (self.root / "tools" / "ocr_double_pages.py").write_text("# double\n", encoding="utf-8")
        (self.root / "tools" / "blank_pages.py").write_text("# blank\n", encoding="utf-8")
        (self.root / "tools" / "fitted_ocr_layer.py").write_text("# fitted\n", encoding="utf-8")
        (self.root / "tools" / "hidden_text.py").write_text("# hidden\n", encoding="utf-8")
        (self.root / "tools" / "scan_pictures.py").write_text("# pictures\n", encoding="utf-8")
        (self.root / "tools" / "ink_note_marks.py").write_text("# ink\n", encoding="utf-8")
        (self.root / "tools" / "printed_lines.py").write_text("# lines\n", encoding="utf-8")
        (self.root / "tools" / "text_check_book.py").write_text("# check\n", encoding="utf-8")
        self.call_log = tmp_path / "calls.jsonl"
        self.call_log.write_text(json.dumps({"job_kind": "production", "endpoint": TEXT_EP, "outcome": "ok"}) + "\n",
                                 encoding="utf-8")
        self.call_log_enabled = True
        self.child = Child(self)
        self.identities: list = []
        self.identity_reads = 0

    def read_identity(self, name: str):
        assert name == "spark"
        self.identity_reads += 1
        return self.identities.pop(0) if self.identities else spark()

    def deps(self) -> tlb.Deps:
        base = super().deps()
        base.run_child = self.child
        base.read_identity = self.read_identity
        base.endpoints = lambda: {"spark": SPARK_EP, "blackwell": TEXT_EP}
        base.call_log = lambda env: self.call_log if self.call_log_enabled else None
        base.pwsh = lambda: "pwsh"
        base.git_state = lambda root: {"commit": "c0ffee", "dirty": False}
        base.base_env = {"PATH": "x", "LOCAL_LLM_BASE_URL": "http://elsewhere:1/v1", "EBOOK_LLM_JOB_KIND": "production"}
        return base

    def records(self, book_id: str, arm: str) -> list[dict]:
        found = sorted((self.work / "runs").glob(f"*/{book_id}/{arm}/record.json"))
        return [json.loads(p.read_text(encoding="utf-8")) for p in found]


def run_world(tmp_path: Path, *, freeze: bool = True) -> RunWorld:
    w = RunWorld(tmp_path)
    w.add("P1", "problem", 24)
    w.add("S1", "smoke", 21)
    w.add("C1", "control", 22)
    w.write_books()
    for book_id in ("P1", "S1", "C1"):
        w.write_reference(book_id)
        w.transcribe(book_id)
    assert w.run("draw")[0] == 0
    if freeze:
        assert w.run("draw", "--freeze")[0] == 0
    return w


def run_lines(capsys) -> list[dict]:
    return [json.loads(x) for x in capsys.readouterr().out.strip().splitlines() if x.startswith("{")]


# --------------------------------------------------------------------------- the commands
def test_the_text_command_reads_fresh_and_never_asks_for_ocr():
    cmd = tlb.build_route_command("pwsh", Path("C:/m/E.psd1"), Path("C:/b/x.pdf"), Path("C:/o"), "text")
    script = cmd[-1]
    assert cmd[:2] == ["pwsh", "-NoProfile"]
    assert "Convert-ToKindle" in script and "-NoCache" in script and "-NoTextCheck" in script
    assert "-UseOCR" not in script and "-OcrTarget" not in script


def test_the_ocr_command_asks_for_the_spark_and_keeps_saved_pages():
    script = tlb.build_route_command("pwsh", Path("C:/m/E.psd1"), Path("C:/b/x.pdf"), Path("C:/o"), "ocr")[-1]
    assert "-UseOCR" in script and "-OcrTarget spark" in script and "-NoTextCheck" in script
    assert "-NoCache" not in script


def test_a_path_with_a_curly_apostrophe_and_a_dollar_reaches_the_command_single_quoted():
    src = Path("C:/books/Joe\u2019s $(Get-Date) book.pdf")
    script = tlb.build_route_command("pwsh", Path("C:/m/E.psd1"), src, Path("C:/o"), "text")[-1]
    assert "-InputFile 'C:" in script and "Joe\u2019\u2019s $(Get-Date) book.pdf'" in script
    assert '"' not in script


def test_a_failed_conversion_exits_non_zero_from_the_command():
    script = tlb.build_route_command("pwsh", Path("C:/m/E.psd1"), Path("C:/b/x.pdf"), Path("C:/o"), "text")[-1]
    assert ".Success" in script and "exit 1" in script


def test_an_unknown_route_is_refused():
    with pytest.raises(ValueError):
        tlb.build_route_command("pwsh", Path("C:/m/E.psd1"), Path("C:/b/x.pdf"), Path("C:/o"), "both")


# --------------------------------------------------------------------------- the log
def test_the_log_gives_the_route_and_the_cache_lines():
    facts = tlb.parse_route_log(text_log(), "Extraction cache bypassed (--no-cache)\n")
    assert facts["route"] == "text" and facts["cache_bypassed"] is True and facts["cache_hit"] is False


def test_the_bypass_line_counts_only_from_the_extractor_log():
    assert tlb.parse_route_log(text_log() + "\nExtraction cache bypassed", "")["cache_bypassed"] is False


@pytest.mark.parametrize("module_line, py_line", [
    (log_line("Kindle: cache HIT -- 'x.pdf' was previously converted (score: 90/100)"), ""),
    ("", "EXTRACTION CACHE HIT (score 88)"),
])
def test_either_cache_hit_is_seen(module_line, py_line):
    assert tlb.parse_route_log(text_log() + "\n" + module_line, py_line)["cache_hit"] is True


def test_the_ocr_end_line_gives_pages_reused_and_the_start_identity():
    facts = tlb.parse_route_log(ocr_log(pages=498, reused=498), "")
    assert (facts["ocr_result"], facts["ocr_pages"], facts["ocr_reused"]) == ("ok", 498, 498)
    assert facts["ocr_start"] == {"target": "spark", "identity_sha": SHA_A, "run_id": "run-1"}


def test_the_page_layout_line_is_parsed_into_counts():
    layout = tlb.parse_route_log(ocr_log(), "")["layout"]
    assert layout == {"headings": 41, "contents_matched": 30, "contents_entries": 32, "notes_linked": 700,
                      "notes": 769, "contents_without_heading": 2, "unaccounted_lines": 0,
                      "broken_off_paragraphs": 3, "picture_pages_missing": 0, "whole_page_pictures": 0}


def test_a_log_without_a_layout_line_has_no_layout():
    assert tlb.parse_route_log(text_log(), "")["layout"] is None


# --------------------------------------------------------------------------- a run, end to end
def test_a_text_run_records_its_route_window_html_and_text_check(tmp_path, capsys):
    w = run_world(tmp_path)
    capsys.readouterr()
    code, _ = w.run("run", "--arm", "text", "--book", "P1")
    lines = run_lines(capsys)
    assert code == 0
    assert [x["event"] for x in lines] == ["run_started", "run_finished"]
    (rec,) = w.records("P1", "text")
    assert rec["status"] == "finished" and rec["outcome"] == "ok" and rec["code"] is None
    assert rec["attempt"] == 1 and rec["scored"] is True and rec["role"] == "problem"
    assert rec["route"]["route"] == "text" and rec["cache"] == {"bypassed": True, "hit": False}
    assert rec["calls"]["blackwell"]["ok"] == 2 and rec["calls"]["spark"]["ok"] == 0
    html = next((w.work / "runs").glob("*/P1/text/out/.intermediates/*_kindle.html"))
    assert rec["html"]["sha256"] == tlb.file_sha256(html)
    assert rec["commit"] == "c0ffee" and rec["pipeline_hash"] and len(rec["pipeline_hash"]) == 16
    assert rec["second_text_run"] == "not_needed:eb429_merged"
    assert rec["text_check"]["outcome"] == "ok" and rec["text_check"]["line"]["claims"] == 4
    assert rec["identity"] is None
    assert rec["set_sha256"] and rec["time_limit_s"] == 600 + 2 * 24


def test_a_run_record_holds_no_book_text(tmp_path, capsys):
    w = run_world(tmp_path)
    w.run("run", "--arm", "text", "--book", "P1")
    assert SENTINEL not in json.dumps(w.records("P1", "text"))


def test_the_child_gets_the_pinned_bench_environment_and_its_own_temp(tmp_path, capsys):
    w = run_world(tmp_path)
    w.run("run", "--arm", "text", "--book", "P1")
    env = w.child.envs[0]
    assert env["EBOOK_LLM_JOB_KIND"] == "bench"
    assert env["LOCAL_LLM_BASE_URL"] == "" and env["EBOOK_OCR_DEFAULT_TARGET"] == "none"
    temp = Path(env["TEMP"])
    assert env["TMP"] == env["TEMP"] and temp.parent.name == "text" and temp.is_relative_to(w.work)


def test_the_output_goes_to_the_work_folder_never_output_kindle(tmp_path, capsys):
    w = run_world(tmp_path)
    w.run("run", "--arm", "text", "--book", "P1")
    script = w.child.commands[0][-1]
    out = script.split("-OutputDir '", 1)[1].split("'", 1)[0]
    assert Path(out).is_relative_to(w.work / "runs") and "output" not in Path(out).parts


def test_an_ocr_run_records_pages_reused_identity_and_failed_attempts(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(pages=24, reused=20)
    w.child.calls = [{"job_kind": "bench", "endpoint": SPARK_EP, "outcome": "failed"}] + \
                    [{"job_kind": "bench", "endpoint": SPARK_EP, "outcome": "ok"}] * 4
    code, _ = w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    (rec,) = w.records("P1", "ocr")
    assert code == 0 and rec["outcome"] == "ok"
    assert rec["ocr"] == {"result": "ok", "reason": None, "pages": 24, "reused": 20, "failed_attempts": 1}
    assert rec["identity"]["before"]["identity_sha"] == SHA_A and rec["identity"]["after"]["run_id"] == "run-1"
    assert rec["layout"]["notes_linked"] == 700 and rec["quiet_attested_by"] == "Joe"
    assert rec["time_limit_s"] == 600 + 20 * 24
    assert w.child.timeouts[0] == 600 + 20 * 24


def test_a_text_run_of_a_book_that_routes_ocr_gives_routes_ocr(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = text_log(route="ocr") + "\n" + log_line("Kindle: route refused reason=route:no_target", "ERROR")
    w.child.returncode = 1
    code, _ = w.run("run", "--arm", "text", "--book", "P1")
    (rec,) = w.records("P1", "text")
    assert code == 2 and (rec["outcome"], rec["code"]) == ("could_not_assess", "routes_ocr")


@pytest.mark.parametrize("route_line, code", [
    ("Kindle: route=text reason=text_layer low_text_pages=0/24", "route:text"),
    ("Kindle: extracting text... (3s elapsed)", "route:none"),
])
def test_an_ocr_run_that_did_not_take_the_ocr_route_cannot_be_assessed(tmp_path, capsys, route_line, code):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(reused=24).replace("Kindle: route=ocr reason=forced low_text_pages=24/24", route_line)
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == code


def test_a_cache_hit_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = text_log() + "\n" + log_line("Kindle: cache HIT -- 'x' was previously converted (score: 9/100)")
    w.run("run", "--arm", "text", "--book", "P1")
    assert w.records("P1", "text")[0]["code"] == "cache_hit"


def test_a_text_run_without_the_bypass_line_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.py_log = "nothing about the cache\n"
    w.run("run", "--arm", "text", "--book", "P1")
    assert w.records("P1", "text")[0]["code"] == "cache_not_bypassed"


def test_an_ocr_target_refusal_gives_its_code(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = log_line("Kindle: route=ocr reason=forced low_text_pages=24/24") + "\n" + \
        log_line("Kindle: ocr-target refused target=spark reason=unavailable:tunnel", "ERROR")
    w.child.returncode = 1
    w.child.html_files = 0
    code, _ = w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    rec = w.records("P1", "ocr")[0]
    assert code == 2 and (rec["outcome"], rec["code"]) == ("could_not_assess", "unavailable:tunnel")
    assert rec["text_check"] is None


def test_a_spark_that_changed_during_the_run_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(reused=24)
    w.identities = [spark(), spark(run_id="run-2")]
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == "identity_changed"


def test_a_spark_unreadable_after_the_run_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(reused=24)
    w.identities = [spark(), spark(available=False, reason="stale_status")]
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == "identity_unreadable:stale_status"


def test_a_logged_identity_other_than_the_one_read_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(reused=24, sha=SHA_B)
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == "identity_changed"


def test_an_ocr_result_that_is_not_ok_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(result="failed")
    w.child.returncode = 1
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == "ocr_not_ok:failed:page_failed"


def test_fewer_spark_answers_than_pages_read_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(pages=24, reused=0)
    w.child.calls = [{"job_kind": "bench", "endpoint": SPARK_EP, "outcome": "ok"}] * 23 + \
                    [{"job_kind": "production", "endpoint": SPARK_EP, "outcome": "ok"}] * 5
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.records("P1", "ocr")[0]["code"] == "spark_calls_short"


def test_a_failed_attempt_a_retry_recovered_is_assessable_and_counted(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.stdout = ocr_log(pages=24, reused=22)
    w.child.calls = [{"job_kind": "bench", "endpoint": SPARK_EP, "outcome": o} for o in ("ok", "failed", "ok")]
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    rec = w.records("P1", "ocr")[0]
    assert rec["outcome"] == "ok" and rec["ocr"]["failed_attempts"] == 1


def test_a_child_past_its_limit_is_recorded_as_timeout(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.timed_out = True
    code, _ = w.run("run", "--arm", "text", "--book", "P1")
    rec = w.records("P1", "text")[0]
    assert code == 2 and rec["code"] == "timeout" and rec["timed_out"] is True and rec["exit_code"] is None


@pytest.mark.parametrize("files", [0, 2])
def test_no_single_intermediate_html_cannot_be_assessed(tmp_path, capsys, files):
    w = run_world(tmp_path)
    w.child.html_files = files
    w.run("run", "--arm", "text", "--book", "P1")
    rec = w.records("P1", "text")[0]
    assert rec["code"] == "no_intermediate_html" and rec["html"] is None


def test_a_failed_conversion_with_clean_lines_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.returncode = 1
    w.run("run", "--arm", "text", "--book", "P1")
    assert w.records("P1", "text")[0]["code"] == "convert_failed:1"


def test_a_text_check_that_could_not_assess_marks_only_that_figure(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.text_check = (2, {"event": "text_check_finished", "exit_code": 2, "reason": "unavailable"})
    code, _ = w.run("run", "--arm", "text", "--book", "P1")
    rec = w.records("P1", "text")[0]
    assert code == 0 and rec["outcome"] == "ok"
    assert (rec["text_check"]["outcome"], rec["text_check"]["code"]) == ("could_not_assess", "unavailable")


def test_the_text_check_reads_the_converted_book(tmp_path, capsys):
    w = run_world(tmp_path)
    w.run("run", "--arm", "text", "--book", "P1")
    check = w.child.commands[1]
    assert check[1].endswith("text_check_book.py") and check[check.index("--input") + 1].endswith("Book.kfx")
    assert w.child.envs[1]["EBOOK_LLM_JOB_KIND"] == "bench"


def test_without_a_converted_book_the_text_check_cannot_be_assessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.kfx = False
    w.run("run", "--arm", "text", "--book", "P1")
    rec = w.records("P1", "text")[0]
    assert rec["outcome"] == "ok" and rec["text_check"]["code"] == "no_book_output"
    assert len(w.child.commands) == 1


# --------------------------------------------------------------------------- reruns
def test_a_finished_route_is_skipped(tmp_path, capsys):
    w = run_world(tmp_path)
    w.run("run", "--arm", "text", "--book", "P1")
    capsys.readouterr()
    code, _ = w.run("run", "--arm", "text", "--book", "P1")
    finished = run_lines(capsys)[-1]
    assert code == 0 and len(w.child.commands) == 2 and len(w.records("P1", "text")) == 1
    assert finished["books"]["P1"]["skipped"] == "finished"


def test_a_rerun_after_could_not_assess_needs_again_and_is_listed_not_scored(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.returncode = 1
    w.run("run", "--arm", "text", "--book", "P1")
    first_path = next((w.work / "runs").glob("*/P1/text/record.json"))
    first_bytes = first_path.read_bytes()
    w.run("run", "--arm", "text", "--book", "P1")
    assert len(w.records("P1", "text")) == 1
    w.child.returncode = 0
    w.run("run", "--arm", "text", "--book", "P1", "--again")  # the same second as the first run
    first, second = w.records("P1", "text")
    assert first_path.read_bytes() == first_bytes
    assert (second["attempt"], second["scored"], second["outcome"]) == (2, False, "ok")


def test_an_interrupted_record_is_resumed_in_place(tmp_path, capsys):
    w = run_world(tmp_path)
    arm_dir = w.work / "runs" / "20261220-100000" / "P1" / "text"
    tlb.write_json(arm_dir / "record.json", {"schema": tlb.RUN_SCHEMA, "book": "P1", "arm": "text", "attempt": 1,
                                             "status": "started", "resumed": 0})
    (arm_dir / "out").mkdir(parents=True)
    (arm_dir / "out" / "stale.kfx").write_bytes(b"old")
    w.run("run", "--arm", "text", "--book", "P1")
    (rec,) = w.records("P1", "text")
    assert rec["status"] == "finished" and rec["attempt"] == 1 and rec["resumed"] == 1
    assert not (arm_dir / "out" / "stale.kfx").exists()


# --------------------------------------------------------------------------- refusals
def _refusal(w: RunWorld, capsys, *argv: str) -> str:
    capsys.readouterr()
    code, line = w.run(*argv, capsys=capsys)
    assert code == 3 and w.child.commands == []
    return line["reason"]


def test_a_spark_run_without_attestation_or_waiver_exits_3(tmp_path, capsys):
    w = run_world(tmp_path)
    assert _refusal(w, capsys, "run", "--arm", "ocr", "--book", "P1") == "quiet_not_attested"


def test_joes_waiver_in_the_set_file_stands_for_the_attestation(tmp_path, capsys):
    w = run_world(tmp_path)
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    data["waiver"] = {"by": "Joe", "date": "2026-12-21"}
    tlb.write_json(w.set_path, data)
    w.child.stdout = ocr_log(reused=24)
    code, _ = w.run("run", "--arm", "ocr", "--book", "P1")
    rec = w.records("P1", "ocr")[0]
    assert code == 0 and rec["quiet_attested_by"] is None and rec["waiver"] is True


def test_a_disabled_call_log_refuses_to_start(tmp_path, capsys):
    w = run_world(tmp_path)
    w.call_log_enabled = False
    assert _refusal(w, capsys, "run", "--arm", "text", "--book", "P1") == "call_log_disabled"


def test_a_scored_book_needs_the_frozen_set(tmp_path, capsys):
    w = run_world(tmp_path, freeze=False)
    assert _refusal(w, capsys, "run", "--arm", "text", "--book", "P1") == "not_frozen"


def test_the_smoke_book_runs_before_the_freeze_and_is_never_scored(tmp_path, capsys):
    w = run_world(tmp_path, freeze=False)
    code, _ = w.run("run", "--arm", "text", "--book", "S1")
    rec = w.records("S1", "text")[0]
    assert code == 0 and rec["scored"] is False and rec["frozen"] is False


def test_judging_code_changed_since_the_freeze_is_refused(tmp_path, capsys, monkeypatch):
    w = run_world(tmp_path)
    monkeypatch.setattr(tlb, "judging_code_sha256", lambda: "f" * 64)
    assert _refusal(w, capsys, "run", "--arm", "text", "--book", "P1") == "code_changed"


def test_failed_text_model_calls_and_spark_calls_on_the_text_route_are_warned(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.calls = [{"job_kind": "bench", "endpoint": TEXT_EP, "outcome": o} for o in ("ok", "failed", "skipped")] + \
                    [{"job_kind": "bench", "endpoint": SPARK_EP, "outcome": "ok"}]
    w.run("run", "--arm", "text", "--book", "P1")
    rec = w.records("P1", "text")[0]
    assert rec["outcome"] == "ok"
    assert rec["warnings"] == ["text_model_calls_failed:2", "spark_calls_on_text_route:1"]


def test_a_book_not_in_the_set_is_refused(tmp_path, capsys):
    w = run_world(tmp_path)
    assert _refusal(w, capsys, "run", "--arm", "text", "--book", "X9") == "not_in_set:X9"


def test_a_book_whose_file_changed_is_refused(tmp_path, capsys):
    w = run_world(tmp_path)
    make_pdf(w.books_dir / "P1.pdf", 24, text="changed " * 30)
    assert _refusal(w, capsys, "run", "--arm", "text", "--book", "P1") == "sha_mismatch:P1"


def test_an_ocr_book_under_an_intake_root_is_refused(tmp_path, capsys):
    w = run_world(tmp_path)
    w.refused.add("P1")
    assert _refusal(w, capsys, "run", "--arm", "ocr", "--book", "P1",
                    "--quiet-attested-by", "Joe") == "intake_source:under_root:P1"


def test_a_spark_unavailable_before_the_run_starts_nothing(tmp_path, capsys):
    w = run_world(tmp_path)
    w.identities = [spark(available=False, reason="tunnel")]
    capsys.readouterr()
    code, _ = w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    finished = run_lines(capsys)[-1]
    assert code == 2 and w.child.commands == [] and w.records("P1", "ocr") == []
    assert finished["books"]["P1"] == {"outcome": "not_started", "code": "unavailable:tunnel"}


def test_a_run_from_a_worktree_is_refused_before_anything_starts(tmp_path, capsys):
    w = run_world(tmp_path)
    deps = w.deps()
    deps.repo_root = tmp_path / ".worktrees" / "x"
    code = tlb.main(["--work-dir", str(w.work), "run", "--arm", "text", "--book", "P1"], deps=deps)
    assert code == 3 and w.child.commands == []


def test_records_sort_by_run_name_not_by_path(tmp_path):
    for name, attempt in (("20261221-180000-a2", 2), ("20261221-180000", 1), ("20261222-090000", 3)):
        tlb.write_json(tmp_path / "runs" / name / "P1" / "text" / "record.json", {"attempt": attempt})
    tlb.write_json(tmp_path / "runs" / "notes" / "P1" / "text" / "record.json", {"attempt": 9})
    assert [r["attempt"] for _, r in tlb._records(tmp_path, "P1", "text")] == [1, 2, 3]


def test_the_pipeline_hash_is_the_extractors_own():
    import extract_tts_text

    assert tlb.pipeline_hash(Path(tlb.TOOLS_DIR)) == extract_tts_text._PIPELINE_HASH



# =========================================================================== unit 4: the measures (measure)
PASSAGE_TEXT = "the quick brown fox " * 20   # World.transcribe's passage text, 80 words


def book_html(*, passages: bool = True, extra: str = "", notes: int = 2, false_headings: int = 0,
              chapter: str = "The First Chapter") -> str:
    refs = "".join(f'<sup><a id="noteref_{n}" href="#endnote_{n}">{n}</a></sup>' for n in range(notes))
    endnotes = "".join(f'<p><a id="endnote_{n}"></a><a href="#noteref_{n}">{n}.</a> Note {n}.</p>'
                       for n in range(notes))
    body = f"<p>{PASSAGE_TEXT}{refs}</p>" if passages else "<p>other words entirely</p>"
    false = "".join(f"<h2>It was a line of the text {n}</h2>" for n in range(false_headings))
    return (f"<html><head><title>{SENTINEL}</title></head><body><h1>Preface</h1>{body}{extra}"
            f"<h1>CHAPTER I.<br/>{chapter}</h1>{false}<p>{SENTINEL} more words here</p>{endnotes}"
            "</body></html>")


def measured_world(tmp_path: Path, **html) -> RunWorld:
    w = run_world(tmp_path)
    w.child.html = {"text": book_html(**html.get("text", {})), "ocr": book_html(**html.get("ocr", {}))}
    w.run("run", "--arm", "text", "--book", "P1")
    w.child.stdout = ocr_log(reused=24)
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    return w


def measures_of(w: RunWorld, book_id: str = "P1") -> dict:
    return json.loads((w.work / "measures" / f"{book_id}.json").read_text(encoding="utf-8"))


def test_measure_gives_both_routes_their_numbers(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"false_headings": 3, "notes": 5})
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    m = measures_of(w)
    assert code == 0 and line["event"] == "measure_finished"
    text, ocr = m["routes"]["text"], m["routes"]["ocr"]
    assert text["code"] is None and text["E"] == 0.0 and ocr["E"] == 0.0
    assert (text["F"], text["F_found"], text["entries"], text["P"]) == (1.0, 2, 2, 0)
    assert ocr["P"] == 3 and (text["N"], ocr["N"]) == (2, 5)
    assert text["body_words"] > 80 and len(text["passages"]) == 8
    assert all(p["status"] == "aligned" and p["errors"] == 0 for p in text["passages"])
    assert ocr["layout"]["notes_linked"] == 700 and text["layout"] is None
    assert m["code_sha256"] == tlb.judging_code_sha256() and m["records"]["text"]["attempt"] == 1
    assert line["books"]["P1"]["text"] == {"E": 0.0, "code": None}


def test_the_text_check_figures_are_per_ten_thousand_words(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.html = {"text": book_html()}
    w.child.text_check = (1, {"event": "text_check_finished", "exit_code": 1, "reason": None, "claims": 3,
                              "pages": 52, "pages_empty": 2, "pages_failed": 1, "pages_not_checked": 0})
    w.run("run", "--arm", "text", "--book", "P1")
    w.run("measure", "--book", "P1")
    tc = measures_of(w)["routes"]["text"]["text_check"]
    words = measures_of(w)["routes"]["text"]["body_words"]
    assert tc["claims_per_10k"] == pytest.approx(3 * 10000 / words) and tc["unanswered_share"] == 0.02
    assert tc["code"] is None


def test_too_many_unanswered_pages_make_the_text_check_figure_unassessed(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.html = {"text": book_html()}
    w.child.text_check = (1, {"event": "text_check_finished", "exit_code": 1, "reason": None, "claims": 3,
                              "pages": 52, "pages_empty": 2, "pages_failed": 1, "pages_not_checked": 1})
    w.run("run", "--arm", "text", "--book", "P1")
    w.run("measure", "--book", "P1")
    tc = measures_of(w)["routes"]["text"]["text_check"]
    assert tc["code"] == "unanswered_pages" and tc["claims_per_10k"] is None


def test_debris_is_counted_per_ten_thousand_words(tmp_path, capsys):
    w = measured_world(tmp_path, text={"extra": "<p>I(J) {'.ir !!! ok</p>"})
    w.run("measure", "--book", "P1")
    text = measures_of(w)["routes"]["text"]
    assert text["debris"] == 3 and text["debris_per_10k"] == pytest.approx(3 * 10000 / text["body_words"])


def test_measure_holds_no_book_text(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    capsys.readouterr()
    w.run("measure", "--book", "P1")
    out = capsys.readouterr().out
    assert SENTINEL not in out and "quick" not in out
    stored = (w.work / "measures" / "P1.json").read_text(encoding="utf-8")
    assert SENTINEL not in stored and "quick" not in stored
    tracked = "".join(p.read_text(encoding="utf-8") for p in (w.root / "data").rglob("*") if p.is_file())
    assert SENTINEL not in tracked and "quick" not in tracked


def test_a_route_that_could_not_be_assessed_keeps_its_code(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.returncode = 1
    w.run("run", "--arm", "text", "--book", "P1")
    code, _ = w.run("measure", "--book", "P1")
    routes = measures_of(w)["routes"]
    assert code == 2 and routes["text"]["code"] == "convert_failed:1" and routes["text"]["E"] is None
    assert routes["ocr"]["code"] == "not_run"


@pytest.mark.parametrize("change, expected", [("edit", "html_changed"), ("remove", "html_missing")])
def test_an_html_changed_or_removed_after_its_run_cannot_be_measured(tmp_path, capsys, change, expected):
    w = measured_world(tmp_path)
    html = next((w.work / "runs").glob("*/P1/text/out/.intermediates/*_kindle.html"))
    if change == "edit":
        html.write_text(book_html() + " ", encoding="utf-8")
    else:
        html.unlink()
    code, _ = w.run("measure", "--book", "P1")
    assert code == 2 and measures_of(w)["routes"]["text"]["code"] == expected


def test_a_possibly_absent_passage_is_listed_locally_and_leaves_e_open(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    ocr = measures_of(w)["routes"]["ocr"]
    absent = json.loads((w.work / "absent" / "P1.json").read_text(encoding="utf-8"))
    assert code == 2 and ocr["E"] is None and len(ocr["unjudged"]) == 8
    assert {a["arm"] for a in absent["passages"]} == {"ocr"} and len(absent["passages"]) == 8
    assert all(len(a["search_words"]) == 3 for a in absent["passages"])
    assert "search_words" not in json.dumps(measures_of(w))
    assert line["books"]["P1"]["unjudged"] == 8


def _judge_all(w: RunWorld, answer: str, arm: str = "ocr") -> Path:
    absent = json.loads((w.work / "absent" / "P1.json").read_text(encoding="utf-8"))
    path = w.work / "judgments" / "P1.json"
    tlb.write_json(path, {f"{a['arm']}:{a['page']}": answer for a in absent["passages"] if a["arm"] == arm})
    return path


def test_a_confirmed_absent_passage_counts_its_words_and_the_judgments_are_sealed(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    path = _judge_all(w, "absent")
    code, _ = w.run("measure", "--book", "P1")
    m = measures_of(w)
    seal = json.loads((w.root / "data" / "batch_reports" / "eb420-text-layer" / "judgments-seal.json")
                      .read_text(encoding="utf-8"))
    assert code == 0 and m["routes"]["ocr"]["E"] == 1000.0 and m["routes"]["text"]["E"] == 0.0
    assert seal["books"]["P1"]["sha256"] == tlb.file_sha256(path) == m["judgments_sha256"]


def test_judgments_edited_after_sealing_are_refused(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    _judge_all(w, "absent")
    w.run("measure", "--book", "P1")
    _judge_all(w, "aligner_miss")
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "judgments_changed:P1"


def test_a_reseal_keeps_the_digest_it_replaces(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    first = tlb.file_sha256(_judge_all(w, "absent"))
    w.run("measure", "--book", "P1")
    _judge_all(w, "aligner_miss")
    code, _ = w.run("measure", "--book", "P1", "--reseal", "P1")
    seal = json.loads((w.root / "data" / "batch_reports" / "eb420-text-layer" / "judgments-seal.json")
                      .read_text(encoding="utf-8"))
    m = measures_of(w)
    assert seal["books"]["P1"]["history"][0]["sha256"] == first and m["judgments_sha256"] != first
    # every passage was an aligner miss, so neither route has an E left: measured, but not assessable
    assert code == 2 and len(m["accuracy"]["excluded"]) == 8
    assert m["routes"]["ocr"]["E"] is None and m["routes"]["text"]["E"] is None


@pytest.mark.parametrize("which", ["reference", "transcriptions"])
def test_a_reference_or_transcription_changed_since_the_draw_is_refused(tmp_path, capsys, which):
    w = measured_world(tmp_path)
    path = w.work / which / "P1.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["edited"] = True
    tlb.write_json(path, data)
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    name = "reference" if which == "reference" else "transcription"
    assert code == 3 and line["reason"] == f"{name}_changed:P1"


def test_measuring_a_scored_book_needs_the_frozen_judging_code(tmp_path, capsys, monkeypatch):
    w = measured_world(tmp_path)
    monkeypatch.setattr(tlb, "judging_code_sha256", lambda: "f" * 64)
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "code_changed"


def test_later_attempts_are_listed_beside_the_first(tmp_path, capsys):
    w = run_world(tmp_path)
    w.child.returncode = 1
    w.run("run", "--arm", "text", "--book", "P1")
    w.child.returncode = 0
    w.child.html = {"text": book_html()}
    w.run("run", "--arm", "text", "--book", "P1", "--again")
    w.run("measure", "--book", "P1")
    m = measures_of(w)
    assert m["routes"]["text"]["code"] == "convert_failed:1"
    assert [r["attempt"] for r in m["listed"]["text"]] == [2] and m["listed"]["text"][0]["outcome"] == "ok"


def test_measure_without_a_book_measures_every_book_with_a_record(tmp_path, capsys):
    w = measured_world(tmp_path)
    capsys.readouterr()
    code, line = w.run("measure", capsys=capsys)
    assert set(line["books"]) == {"P1"}


def test_a_judgment_for_a_passage_that_aligned_is_refused(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    page = json.loads((w.work / "absent" / "P1.json").read_text(encoding="utf-8"))["passages"][0]["page"]
    tlb.write_json(w.work / "judgments" / "P1.json", {f"text:{page}": "aligner_miss"})
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "judgment_unlisted:P1"
    assert not (w.root / "data" / "batch_reports" / "eb420-text-layer" / "judgments-seal.json").exists()


@pytest.mark.parametrize("bad", [["ocr:3"], {"ocr:3": "maybe"}, {"OCR 3": "absent"}])
def test_a_malformed_judgments_file_is_refused(tmp_path, capsys, bad):
    w = measured_world(tmp_path, ocr={"passages": False})
    tlb.write_json(w.work / "judgments" / "P1.json", bad)
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "judgments_invalid:P1"


def test_measure_refuses_a_book_not_in_the_set_and_a_worktree(tmp_path, capsys):
    w = measured_world(tmp_path)
    capsys.readouterr()
    assert w.run("measure", "--book", "ZZ", capsys=capsys)[1]["reason"] == "not_in_set:ZZ"
    deps = w.deps()
    deps.repo_root = tmp_path / ".worktrees" / "x"
    code = tlb.main(["--work-dir", str(w.work), "measure", "--book", "P1"], deps=deps)
    assert code == 3 and json.loads(capsys.readouterr().out.strip().splitlines()[-1])["reason"] == "worktree"



@pytest.mark.parametrize("check, expected", [
    ((2, {"event": "text_check_finished", "exit_code": 2, "reason": "unavailable"}), "unavailable"),
    ((1, {"event": "text_check_finished", "exit_code": 1, "reason": None, "claims": 3}), "line_incomplete"),
])
def test_a_text_check_without_its_figure_keeps_a_code_and_leaves_e_alone(tmp_path, capsys, check, expected):
    w = run_world(tmp_path)
    w.child.html = {"text": book_html()}
    w.child.text_check = check
    w.run("run", "--arm", "text", "--book", "P1")
    w.run("measure", "--book", "P1")
    text = measures_of(w)["routes"]["text"]
    assert text["text_check"]["code"] == expected and text["text_check"]["claims_per_10k"] is None
    assert text["code"] is None and text["E"] == 0.0


def test_an_unfinished_record_is_not_measured(tmp_path, capsys):
    w = measured_world(tmp_path)
    path = next((w.work / "runs").glob("*/P1/text/record.json"))
    record = json.loads(path.read_text(encoding="utf-8"))
    record["status"] = "started"
    tlb.write_json(path, record)
    w.run("measure", "--book", "P1")
    assert measures_of(w)["routes"]["text"]["code"] == "unfinished"


def test_removing_sealed_judgments_is_refused(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    path = _judge_all(w, "absent")
    w.run("measure", "--book", "P1")
    path.unlink()
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "judgments_missing:P1"


def test_measuring_a_scored_book_of_an_unfrozen_set_is_refused(tmp_path, capsys):
    w = run_world(tmp_path, freeze=False)
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", capsys=capsys)
    assert code == 3 and line["reason"] == "not_frozen"


def test_measure_uses_the_marks_in_the_set_file(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    data["marks"]["absent_window"] = 0.0   # nothing is possibly absent: every passage is scored where it best fits
    tlb.write_json(w.set_path, data)
    w.run("measure", "--book", "P1")
    ocr = measures_of(w)["routes"]["ocr"]
    assert ocr["unjudged"] == [] and all(p["status"] == "aligned" for p in ocr["passages"]) and ocr["E"] > 900
    assert measures_of(w)["marks"]["absent_window"] == 0.0



def test_a_near_heading_matches_by_the_similarity_mark_in_the_set_file(tmp_path, capsys):
    w = measured_world(tmp_path, text={"chapter": "The First Chapters"})
    w.run("measure", "--book", "P1")
    assert (measures_of(w)["routes"]["text"]["F_found"], measures_of(w)["routes"]["text"]["P"]) == (2, 0)
    data = json.loads(w.set_path.read_text(encoding="utf-8"))
    data["marks"]["heading_similarity"] = 0.99
    tlb.write_json(w.set_path, data)
    w.run("measure", "--book", "P1")
    assert (measures_of(w)["routes"]["text"]["F_found"], measures_of(w)["routes"]["text"]["P"]) == (1, 1)


def test_a_refusal_on_one_book_seals_nothing_for_another(tmp_path, capsys):
    w = measured_world(tmp_path, ocr={"passages": False})
    w.run("measure", "--book", "P1")
    _judge_all(w, "absent")
    path = w.work / "reference" / "C1.json"
    path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    capsys.readouterr()
    code, line = w.run("measure", "--book", "P1", "--book", "C1", capsys=capsys)
    assert code == 3 and line["reason"] == "reference_changed:C1"
    assert not (w.root / "data" / "batch_reports" / "eb420-text-layer" / "judgments-seal.json").exists()



# =========================================================================== unit 5: the report (report)
def report_world(tmp_path: Path, problems=("P1", "P2", "P3"), controls=("C1", "C2"), census: bool = True) -> RunWorld:
    """A frozen set of scored books, with the census sealed; measures are written with ``put_measures``."""
    w = RunWorld(tmp_path)
    for book_id in problems:
        w.add(book_id, "problem", 24)
    for book_id in controls:
        w.add(book_id, "control", 22)
    w.write_books()
    for book_id in (*problems, *controls):
        w.write_reference(book_id)
        w.transcribe(book_id)
    assert w.run("draw")[0] == 0
    freeze = ["draw", "--freeze"]
    if census:
        path = w.out_dir / "census-20261221-170000.json"
        tlb.write_json(path, {"schema": tlb.CENSUS_SCHEMA, "hours": {"library": {"books": 3, "spark_hours_total": 12.5}},
                              "scored_signals": [{"id": b, "role": "problem", "pages": 24, "s0": 1.0, "s1": 0.5,
                                                  "s2": 0.0, "s3": 0.41} for b in (*problems, *controls)]})
        freeze += ["--census", str(path)]
    assert w.run(*freeze)[0] == 0
    return w


def put_measures(w: RunWorld, book_id: str, ocr: dict | None = None, text: dict | None = None, **extra) -> None:
    """A measures file as ``measure`` writes it, with the given route numbers."""
    set_data, set_sha = tlb.load_set(w.set_path)
    row = next(r for r in set_data["books"] if r["id"] == book_id)

    def route(values: dict | None) -> dict:
        base = {"code": None, "E": 20.0, "F": 0.5, "F_found": 1, "entries": 2, "P": 20, "N": 100, "body_words": 10000,
                "debris_per_10k": 0.5, "text_check": {"code": None, "claims_per_10k": 1.0}, "unjudged": [],
                "passages": [{"page": 3, "words": 80, "status": "aligned", "errors": 1}], "layout": None}
        return {**base, **(values or {})}

    measures = {
        "schema": tlb.MEASURE_SCHEMA, "ticket": "EB-420", "book": book_id, "role": row["role"],
        "set_sha256": set_sha, "code_sha256": tlb.judging_code_sha256(),
        "reference_sha256": row["reference_sha256"], "transcription_sha256": row["transcription_sha256"],
        "judgments_sha256": None,
        "records": {arm: {"attempt": 1, "outcome": "ok", "frozen": True, "source_sha256": row["sha256"]}
                    for arm in ("text", "ocr")},
        "listed": {"text": [], "ocr": []}, "accuracy": {"excluded": []},
        "routes": {"ocr": route(ocr), "text": route(text)},
    }
    measures.update(extra)
    tlb.write_json(w.work / "measures" / f"{book_id}.json", measures)


OCR_WINS = ({"E": 5.0}, {"E": 40.0})
TEXT_WINS = ({"E": 40.0}, {"E": 5.0})


def report_of(line: dict) -> dict:
    return json.loads(Path(line["record"]).read_text(encoding="utf-8"))


def test_the_report_gives_the_candidate_and_exits_0(tmp_path, capsys):
    w = report_world(tmp_path)
    for book_id in ("P1", "P2", "P3", "C1", "C2"):
        put_measures(w, book_id, *OCR_WINS)
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    rep = report_of(line)
    assert code == 0 and line["event"] == "report_finished" and line["class"] == "candidate"
    assert Path(line["record"]).parent == w.out_dir and Path(line["markdown"]).is_file()
    assert rep["class"] == "candidate" and rep["classes"] == list(tlb.judge.CLASSES)
    p1 = rep["books"]["P1"]
    assert p1["verdict"] == "ocr_better" and p1["routes"]["ocr"]["E"] == 5.0 and p1["signals"]["s0"] == 1.0
    assert p1["passages"] == [{"page": 3, "words": 80, "ocr": 1, "text": 1, "excluded": False}]
    assert rep["hours"]["library"]["spark_hours_total"] == 12.5 and rep["interim"] is None
    assert rep["code_sha256"] == tlb.judging_code_sha256()


def test_a_report_of_another_class_exits_1(tmp_path, capsys):
    w = report_world(tmp_path)
    for book_id in ("P1", "P2", "P3", "C1", "C2"):
        put_measures(w, book_id)
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code == 1 and line["class"] == "keep_routing"


def test_a_book_not_measured_or_with_a_failed_route_is_could_not_assess_and_named(tmp_path, capsys):
    w = report_world(tmp_path)
    for book_id in ("P1", "C1", "C2"):
        put_measures(w, book_id, *OCR_WINS)
    put_measures(w, "P2", {"code": "timeout", "E": None}, {"E": 5.0})
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    rep = report_of(line)
    assert code == 2 and rep["class"] == "could_not_assess"
    assert rep["books"]["P2"]["verdict"] == "could_not_assess" and rep["books"]["P2"]["codes"] == {"ocr": "timeout"}
    assert rep["books"]["P2"]["flags"] == [] and rep["books"]["P2"]["parts"] is None
    assert rep["books"]["P3"]["codes"] == {"ocr": "not_measured", "text": "not_measured"}
    assert line["books"]["P2"] == "could_not_assess"


def test_unjudged_passages_leave_a_book_could_not_assess(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", {"E": None, "unjudged": [4, 9]}, {"E": 5.0})
    capsys.readouterr()
    _, line = w.run("report", capsys=capsys)
    assert report_of(line)["books"]["P1"]["codes"] == {"ocr": "unjudged:2"}


def test_a_provisional_verdict_is_flagged(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", {"E": 5.0, "body_words": 7000}, {"E": 40.0})
    capsys.readouterr()
    _, line = w.run("report", capsys=capsys)
    p1 = report_of(line)["books"]["P1"]
    assert p1["verdict"] == "ocr_better" and "provisional" in p1["flags"] and p1["body_words_ratio"] == 0.7


def test_a_changed_judging_code_gives_exit_2_naming_code_sha256_and_writes_nothing(tmp_path, capsys, monkeypatch):
    w = report_world(tmp_path)
    put_measures(w, "P1", *OCR_WINS)
    monkeypatch.setattr(tlb, "judging_code_sha256", lambda: "f" * 64)
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code == 2 and line["reason"] == "changed:code_sha256"
    assert not list(w.out_dir.glob("report-*"))


def test_a_changed_census_gives_exit_2_naming_census_sha256(tmp_path, capsys):
    w = report_world(tmp_path)
    path = w.out_dir / "census-20261221-170000.json"
    path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code == 2 and line["reason"] == "changed:census_sha256"


@pytest.mark.parametrize("field, change", [
    ("set_sha256", {"set_sha256": "0" * 64}),
    ("code_sha256", {"code_sha256": "0" * 64}),
    ("reference_sha256", {"reference_sha256": "0" * 64}),
    ("transcription_sha256", {"transcription_sha256": "0" * 64}),
    ("judgments_sha256", {"judgments_sha256": "0" * 64}),
    ("source_sha256", {"records": {"text": {"frozen": True, "source_sha256": "0" * 64},
                                   "ocr": {"frozen": True, "source_sha256": "0" * 64}}}),
    ("frozen", {"records": {"text": {"frozen": False, "source_sha256": None},
                            "ocr": {"frozen": True, "source_sha256": None}}}),
])
def test_measures_that_differ_from_the_freeze_give_exit_2_naming_the_field_and_book(tmp_path, capsys, field, change):
    w = report_world(tmp_path)
    put_measures(w, "P1", *OCR_WINS)
    if field in ("source_sha256", "frozen"):
        row = next(r for r in tlb.load_set(w.set_path)[0]["books"] if r["id"] == "P2")
        for record in change["records"].values():
            record["source_sha256"] = record["source_sha256"] or row["sha256"]
    put_measures(w, "P2", *OCR_WINS, **change)
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code == 2 and line["reason"] == f"changed:{field}" and line["changes"] == [{"book": "P2", "field": field}]


def test_judgments_resealed_after_their_measures_give_exit_2(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", *OCR_WINS, judgments_sha256="1" * 64)
    tlb.write_json(w.out_dir / tlb.SEAL_FILE, {"schema": tlb.SEAL_SCHEMA, "ticket": "EB-420",
                                                "books": {"P1": {"sha256": "2" * 64, "history": []}}})
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code == 2 and line["changes"] == [{"book": "P1", "field": "judgments_sha256"}]


def test_a_set_without_a_sealed_census_or_unfrozen_is_refused(tmp_path, capsys):
    w = report_world(tmp_path, census=False)
    capsys.readouterr()
    assert w.run("report", capsys=capsys)[1]["reason"] == "census_not_sealed"
    w2 = run_world(tmp_path / "second", freeze=False)
    capsys.readouterr()
    code, line = w2.run("report", capsys=capsys)
    assert code == 3 and line["reason"] == "not_frozen"


def test_interim_names_the_books_not_run_and_the_decided_class(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", *TEXT_WINS)
    put_measures(w, "P2", *TEXT_WINS)
    put_measures(w, "P3", {"code": "not_run", "E": None}, {"E": 5.0})
    capsys.readouterr()
    code, line = w.run("report", "--interim", capsys=capsys)
    rep = report_of(line)
    assert code == 1 and line["class"] == "keep_routing"
    assert rep["interim"] == {"decided": True, "class": "keep_routing", "possible": ["keep_routing"],
                              "not_run": ["P3", "C1", "C2"]}
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)   # without --interim the books not run cannot be assessed
    assert code == 2 and line["class"] == "could_not_assess"


def test_an_undecided_interim_exits_2_and_counts_unjudged_books_as_not_run(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", *OCR_WINS)
    put_measures(w, "P2", {"E": None, "unjudged": [4]}, {"E": 5.0})
    capsys.readouterr()
    code, line = w.run("report", "--interim", capsys=capsys)
    assert code == 2 and line["class"] is None and line["reason"] == "interim_undecided"
    assert report_of(line)["interim"]["decided"] is False
    assert report_of(line)["interim"]["not_run"] == ["P2", "P3", "C1", "C2"]


def test_a_passage_the_aligner_missed_is_marked_excluded(tmp_path, capsys):
    w = report_world(tmp_path)
    put_measures(w, "P1", *OCR_WINS, accuracy={"excluded": [3]})
    capsys.readouterr()
    _, line = w.run("report", capsys=capsys)
    assert report_of(line)["books"]["P1"]["passages"][0]["excluded"] is True


def test_the_report_holds_no_book_text(tmp_path, capsys):
    w = report_world(tmp_path)
    w.child.html = {"text": book_html(), "ocr": book_html()}
    w.run("run", "--arm", "text", "--book", "P1")
    w.child.stdout = ocr_log(reused=24)
    w.run("run", "--arm", "ocr", "--book", "P1", "--quiet-attested-by", "Joe")
    assert w.run("measure", "--book", "P1")[0] == 0
    for book_id in ("P2", "P3", "C1", "C2"):
        put_measures(w, book_id, *OCR_WINS)
    capsys.readouterr()
    code, line = w.run("report", capsys=capsys)
    assert code in (0, 1) and report_of(line)["books"]["P1"]["verdict"] == "no_clear_difference"
    tracked = "".join(p.read_text(encoding="utf-8") for p in w.out_dir.rglob("*") if p.is_file())
    assert SENTINEL not in tracked and "quick" not in tracked
    assert "| P1 |" in Path(line["markdown"]).read_text(encoding="utf-8")


def test_report_refuses_a_worktree(tmp_path, capsys):
    w = report_world(tmp_path)
    deps = w.deps()
    deps.repo_root = tmp_path / ".worktrees" / "x"
    capsys.readouterr()
    assert tlb.main(["--work-dir", str(w.work), "report"], deps=deps) == 3
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["reason"] == "worktree"
