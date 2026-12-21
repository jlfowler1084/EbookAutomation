"""EB-420: the text-layer bench (tools/text_layer_bench.py).

Stand-in books are small PDFs made here with PyMuPDF, so no real book, model or pwsh is touched.
"""
from __future__ import annotations

import json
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
    def set_path(self) -> Path:
        return self.root / "data" / "batch_reports" / "eb420-text-layer" / "set.json"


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
    make_pdf(w.library / f"{SENTINEL} one.pdf", 9, hidden=True)
    make_pdf(w.library / "sub" / "two.pdf", 10, hidden=False)
    make_pdf(w.library / "sub" / "copy of one.pdf", 9, hidden=True)  # same size and pages: one book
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
