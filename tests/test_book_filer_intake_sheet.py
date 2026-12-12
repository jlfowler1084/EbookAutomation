"""EB-402 Unit 5: the review sheet, built from made-up files and a scripted model."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import LEGACY, SENTINEL, make_intake_world, put  # noqa: E402

import book_intake as cli  # noqa: E402
from book_filer import intake_assess  # noqa: E402
from book_filer import intake_dest as dest  # noqa: E402
from book_filer import intake_registry as reg  # noqa: E402
from book_filer import intake_rows  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer.move import sha256_file  # noqa: E402
from book_filer import intake_sheet as sheet  # noqa: E402
from book_filer import intake_state as st  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer.card import NO_FIT, shelf_values  # noqa: E402
from book_filer.local_model import STATUS_COMPLETED, STATUS_INVALID, ModelAnswer  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402
from book_filer.textprobe import STATUS_READABLE, STATUS_UNREADABLE, Limits, ProbeResult  # noqa: E402
from pilot_fixtures import NOW, FakeClient, identity, snapshot  # noqa: E402

TAX = load_taxonomy()
SHELF = shelf_values(TAX)[0]
SECTION, SUB = SHELF.split(" | ")


def answer(title, authors=("Ann Writer",), *, kind="book", year="", series="", shelf=SHELF, category="",
           quote="The sea was calm that morning."):
    return {"kind": kind, "title": title, "authors": list(authors), "year": year, "series": series, "shelf": shelf,
            "suggested_category": category, "quote": quote}


class Script:
    """Files by name: the text the reader gives and the answer the model gives."""

    def __init__(self):
        self.files: dict[str, tuple[str, object]] = {}

    def add(self, name, body, text=None):
        if text is None:
            said = body if isinstance(body, dict) else {}
            text = f"{said.get('title', '')} by {' and '.join(said.get('authors', []))}. The sea was calm that morning."
        self.files[name] = (text + f" [{name}]", body)

    def probe(self, path, limits=None, error_log=None):
        name = Path(path).name
        if name.startswith("canary_"):
            text = "CANARYMARK The Lighthouse Keeper by Jane Q. Author."
        elif self.files.get(name, ("", None))[1] == "no text":
            return ProbeResult(status=STATUS_UNREADABLE, category="no_text", reason="x", page_count=3)
        else:
            text = self.files[name][0]
        return ProbeResult(status=STATUS_READABLE, page_count=3, pages_read=3, chars_read=len(text), front_text=text,
                           evidence_text=text, text_digest=hashlib.sha256(text.encode()).hexdigest())


class Model(FakeClient):
    def __init__(self, script, ident=None):
        super().__init__(ident)
        self.script = script

    def complete(self, system, user, schema, *, max_tokens, expected_identity, prior_attempts=0):
        if "CANARYMARK" in user:
            body = answer("The Lighthouse Keeper", ("Jane Q. Author",), quote="")
        else:
            body = next(b for n, (_, b) in self.script.files.items() if f"file name: {n}\n" in user)
        if body == "invalid":
            return ModelAnswer(STATUS_INVALID, text="", reason="empty", attempts_used=1)
        return ModelAnswer(STATUS_COMPLETED, text=json.dumps(body), attempts_used=1)


class Lib:
    def __init__(self, tmp_path, review="show", downloads="show"):
        self.w = make_intake_world(tmp_path)
        self.script = Script()
        self.review = self.w.work / "review"
        parts = pk.build_surface(TAX, taxonomy_path=None, limits=Limits())
        self.registry = tmp_path / "measured.json"
        self.registry.write_text(json.dumps({"schema": 1, "sets": [{
            "surface": parts, "surface_digest": reg.surface_digest(parts), "fingerprint": identity().fingerprint,
            "date": "2026-12-12", "decisions": {"review": review, "downloads": downloads},
            "design_digest": "d" * 64, "key_digest": "k" * 64}]}), encoding="utf-8")

    def file(self, rel, body=None, *, text=None, content=None):
        path = put(self.w.lib / rel, content)
        if body is not None:
            self.script.add(path.name, body, text)
        return path

    def go(self, *argv, ident=None, console=None, ask=None):
        return cli.main(
            ["--settings", str(self.w.settings), "--registry", str(self.registry), *argv],
            client_factory=lambda cfg: Model(self.script, ident), ignore_check=lambda p: True, now=lambda: NOW,
            probe=self.script.probe, console=console, ask=ask,
        )

    def build(self):
        assert self.go("assess") in (0, 1)
        assert self.go("sheet") == 0
        return self.lines()

    def lines(self):
        with open(self.review / sheet.SHEET_FILE, encoding="utf-8-sig", newline="") as fh:
            return {r["file"]: r for r in csv.DictReader(fh)}

    def edit(self, file_name, encoding="utf-8-sig", **cells):
        path = self.review / sheet.SHEET_FILE
        with open(path, encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        next(r for r in rows if r["file"] == file_name).update(cells)
        with open(path, "w", encoding=encoding, errors="replace", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=sheet.COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def decide(self, row_id, action=st.ACTION_APPROVE, **extra):
        self.review.mkdir(parents=True, exist_ok=True)
        path = self.review / st.DECISIONS_FILE
        number = len(path.read_text(encoding="utf-8").splitlines()) + 1 if path.exists() else 1
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"n": number, "row_id": row_id, "action": action, **extra}) + "\n")

    def journal(self, *records):
        batch = self.review / st.BATCHES_DIR / "b1"
        batch.mkdir(parents=True)
        (batch / st.JOURNAL_FILE).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    def legend(self):
        return (self.review / sheet.LEGEND_FILE).read_text(encoding="utf-8-sig")

    def codes(self):
        return dict((m[1], m[2]) for m in re.finditer(r"^  (.+?): code (G-[0-9a-f]+)", self.legend(), re.M))


@pytest.fixture
def lib(tmp_path):
    return Lib(tmp_path)


def flags(line):
    return set(filter(None, line["flags"].split("; ")))


def test_a_clean_book_row(lib):
    lib.file("_Needs_Review/Winter Tale By Someone.pdf", answer("Winter Tale", year="1999"),
             text="Winter Tale by Ann Writer, 1999. The sea was calm that morning.")
    line = lib.build()["Winter Tale By Someone.pdf"]
    assert (line["group"], line["kind"], line["suggested_shelf"]) == (SECTION, "book", SHELF)
    assert line["name_on_disk"] == "Writer, Ann - Winter Tale (1999).pdf"
    assert line["folder"] == "_Needs_Review" and line["quote"] == "The sea was calm that morning."
    assert line["needs_its_own_decision"] == "no", line["flags"]
    assert "Writer, Ann" in line["a_decision_would"] and SUB.replace("/", " - ") in line["a_decision_would"]
    assert (line["decision"], line["shelf"], line["name"]) == ("", "", "")


def test_one_row_of_each_kind_lands_in_its_group(lib):
    lib.file("_Needs_Review/No Fit Volume Here.pdf", answer("No Fit Volume", shelf=NO_FIT, category="Basket Weaving"))
    lib.file("_Needs_Review/Private Letter Here.pdf", answer("Private Letter", kind="non_library_document"))
    lib.file(f"{SECTION}/{SUB.replace('/', ' - ')}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Twin Copy Here.pdf", answer("Twin Copy"), content=b"twin")
    for i in (1, 2, 3):
        lib.file(f"_Needs_Review/Split Work ({i}).pdf", answer("Split Work"))
    lib.file("_Needs_Review/scan0001.pdf")
    lib.file("_Needs_Review/Kindle Edition Book.mobi")
    lib.file("_Needs_Review/Silent Harbour By Somebody.pdf", "no text")
    lib.file("_Needs_Review/Garbled Answer Book.pdf", "invalid")
    lib.file("_Needs_Review/Cannot Tell Book.pdf", answer("Cannot Tell", kind="cannot_tell"))
    got = lib.build()
    assert {n: line["group"] for n, line in got.items()} == {
        "No Fit Volume Here.pdf": "no fit", "Private Letter Here.pdf": "non-library documents",
        "Twin Copy Here.pdf": "duplicates", "Split Work (1).pdf": "fragments", "Split Work (2).pdf": "fragments",
        "Split Work (3).pdf": "fragments", "scan0001.pdf": "no suggestion", "Kindle Edition Book.mobi": "no suggestion",
        "Silent Harbour By Somebody.pdf": "unreadable", "Garbled Answer Book.pdf": "no suggestion",
        "Cannot Tell Book.pdf": "no suggestion"}
    needs = {n: line["needs_its_own_decision"] for n, line in got.items()}
    by_group = {"Private Letter Here.pdf", "Twin Copy Here.pdf"}
    assert {n for n, v in needs.items() if v == "no"} == by_group
    letter = got["Private Letter Here.pdf"]
    assert (letter["quote"], letter["suggested_shelf"], letter["name_on_disk"]) == ("", "", "Private Letter Here.pdf")
    assert got["No Fit Volume Here.pdf"]["suggested_shelf"] == "no fit: Basket Weaving"
    assert "_Duplicates_Pending" in got["Twin Copy Here.pdf"]["a_decision_would"]
    assert "documents folder" in letter["a_decision_would"]
    assert "only skip" in got["Split Work (1).pdf"]["a_decision_would"]
    assert "unless you type a shelf" in got["scan0001.pdf"]["a_decision_would"]
    for n in ("scan0001.pdf", "Silent Harbour By Somebody.pdf"):
        assert (got[n]["kind"], got[n]["suggested_shelf"], got[n]["name_on_disk"], got[n]["quote"]) == ("", "", "", "")
    assert flags(got["scan0001.pdf"]) == {"opaque name"}


def test_a_row_not_yet_assessed(lib):
    lib.file("_Needs_Review/Waiting Title Here.pdf", answer("Waiting Title"))
    assert lib.go("sheet") == 0
    assert lib.lines()["Waiting Title Here.pdf"]["group"] == "not yet assessed"


@pytest.mark.parametrize("body, text, flag", [
    (answer("Invented Heading"), "Nothing like it. Ann Writer. The sea was calm that morning.", sheet.F_TITLE),
    (answer("Real Heading", ("Nobody Atall",)), "Real Heading. The sea was calm that morning.", sheet.F_AUTHOR),
    (answer("Real Heading", ()), "Real Heading. The sea was calm that morning.", sheet.F_NO_AUTHOR),
    (answer("Real Heading", quote="words that are not there"), None, sheet.F_QUOTE),
])
def test_a_failed_card_check_blocks(lib, body, text, flag):
    lib.file("_Needs_Review/Some Source File.pdf", body, text=text)
    line = lib.build()["Some Source File.pdf"]
    assert flag in flags(line) and line["needs_its_own_decision"] == "yes"


def test_a_removed_title_leaves_the_files_own_name_and_shows_the_models_value(lib):
    lib.file("_Needs_Review/Some Source File.pdf", answer("Invented Heading", ("Nobody Atall",), year="1850"),
             text="Plain prose with nothing in it. The sea was calm that morning.")
    line = lib.build()["Some Source File.pdf"]
    assert line["name_on_disk"] == "Some Source File.pdf"
    assert (line["unverified_title"], line["unverified_author"], line["unverified_year"]) == (
        "Invented Heading", "Nobody Atall", "1850")
    assert sheet.F_YEAR in flags(line)


def test_a_card_with_no_author_gets_an_unknown_name(lib):
    lib.file("_Needs_Review/Some Source File.pdf", answer("Real Heading", ()), text="Real Heading. The sea was calm that morning.")
    line = lib.build()["Some Source File.pdf"]
    assert line["name_on_disk"] == "Unknown - Real Heading.pdf" and line["needs_its_own_decision"] == "yes"


@pytest.mark.parametrize("field, flag", [({"year": "1850"}, sheet.F_YEAR), ({"series": "Nope Saga"}, sheet.F_SERIES)])
def test_a_missing_year_or_series_does_not_block(lib, field, flag):
    lib.file("_Needs_Review/Some Source File.pdf", answer("Real Heading", **field),
             text="Real Heading by Ann Writer. The sea was calm that morning.")
    line = lib.build()["Some Source File.pdf"]
    assert flag in flags(line) and line["needs_its_own_decision"] == "no", line["flags"]


def test_the_keyword_rules(lib):
    # a word the rules know that points at one shelf outside the model's section
    keyword = next(k for k, shelves in sorted(TAX._index.items())  # noqa: SLF001
                   if len(shelves) == 1 and next(iter(shelves))[0] != SECTION and k not in TAX.format_keywords
                   and k.isalpha() and len(k) > 5)
    lib.file(f"_Needs_Review/The {keyword} Volume.pdf", answer(f"The {keyword} Volume"))
    lib.file("_Needs_Review/Zqx Vvv Wwqy.pdf", answer("Zqx Vvv Wwqy"))
    got = lib.build()
    disagree = got[f"The {keyword} Volume.pdf"]
    assert sheet.F_DISAGREE in flags(disagree) and disagree["needs_its_own_decision"] == "yes"
    quiet = got["Zqx Vvv Wwqy.pdf"]
    assert sheet.F_NO_OPINION in flags(quiet) and quiet["needs_its_own_decision"] == "no"


def test_the_same_work_as_a_shelved_file(lib):
    lib.file(f"{SECTION}/{SUB.replace('/', ' - ')}/Writer, Ann/Writer, Ann - [Saga 2] Winter Tale (1990) [sha 00000000].epub")
    lib.file("_Needs_Review/Winter Tale Scan Copy.pdf", answer("Winter Tale"))
    line = lib.build()["Winter Tale Scan Copy.pdf"]
    assert sheet.F_SAME_WORK in flags(line) and line["needs_its_own_decision"] == "yes"


def test_the_same_bytes_twice_get_no_hash_mark(lib):
    lib.file("_Needs_Review/Summer Story Pages.pdf", answer("Summer Story"), content=b"same")
    lib.file("_Inbox/Summer Story Again.pdf", answer("Summer Story"), content=b"same")
    got = lib.build()
    for name in ("Summer Story Pages.pdf", "Summer Story Again.pdf"):
        assert "same bytes as another unsorted file" in flags(got[name]) and got[name]["needs_its_own_decision"] == "yes"
        assert "[sha" not in got[name]["name_on_disk"]


def test_a_name_in_use_and_two_rows_that_would_share_one(lib):
    folder = f"{SECTION}/{SUB.replace('/', ' - ')}/Writer, Ann"
    lib.file(f"{folder}/writer, ann - WINTER TALE.pdf")
    lib.file("_Needs_Review/Winter Tale Scan.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/Summer Story One.pdf", answer("Summer Story"))
    lib.file("_Inbox/Summer Story Two.pdf", answer("Summer Story"))
    got = lib.build()
    for name in ("Winter Tale Scan.pdf", "Summer Story One.pdf", "Summer Story Two.pdf"):
        assert re.search(r"\[sha [0-9a-f]{8}\]\.pdf$", got[name]["name_on_disk"]), name
        assert dest.FLAG_IN_USE in flags(got[name]) and got[name]["needs_its_own_decision"] == "yes"
    assert got["Summer Story One.pdf"]["name_on_disk"] != got["Summer Story Two.pdf"]["name_on_disk"]


def test_legacy_rows_and_unmeasured_cards_need_their_own_decision(lib):
    lib.file(f"{LEGACY[0]}/Legacy Shelf Tale.pdf", answer("Legacy Shelf Tale"))
    got = lib.build()
    assert reg.SOURCE_NOT_MEASURED in flags(got["Legacy Shelf Tale.pdf"])
    assert got["Legacy Shelf Tale.pdf"]["needs_its_own_decision"] == "yes"
    lib.file("_Needs_Review/New Build Tale.pdf", answer("New Build Tale"))
    assert lib.go("assess", "--ask-unmeasured", ident=identity("Weights-B.gguf")) == 0
    assert lib.go("sheet") == 0
    line = lib.lines()["New Build Tale.pdf"]
    assert sheet.F_UNMEASURED in flags(line) and line["needs_its_own_decision"] == "yes"
    assert line["name_on_disk"] == "Writer, Ann - New Build Tale.pdf"


def test_a_withheld_card_is_not_shown(tmp_path):
    lib = Lib(tmp_path)
    lib.file("_Inbox/Arrival Tale Here.pdf", answer("Arrival Tale"))
    lib.file("_Needs_Review/Pile Tale Here.pdf", answer("Pile Tale"))
    lib.build()
    registry = json.loads(lib.registry.read_text(encoding="utf-8"))
    registry["sets"][0]["decisions"]["downloads"] = "do not show"
    lib.registry.write_text(json.dumps(registry), encoding="utf-8")
    assert lib.go("sheet") == 0
    got = lib.lines()
    assert got["Pile Tale Here.pdf"]["suggested_shelf"] == SHELF
    arrival = got["Arrival Tale Here.pdf"]
    assert (arrival["kind"], arrival["suggested_shelf"], arrival["name_on_disk"]) == ("", "", "")
    assert arrival["group"] == "no suggestion" and sheet.F_WITHHELD in flags(arrival)


def test_building_twice_gives_the_same_bytes(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/scan0001.pdf")
    lib.build()
    files = (sheet.SHEET_FILE, sheet.LEGEND_FILE, sheet.MOVED_FILE)
    first = [(lib.review / f).read_bytes() for f in files]
    assert lib.go("sheet") == 0
    assert [(lib.review / f).read_bytes() for f in files] == first


def test_a_groups_code_changes_only_when_the_group_does(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.build()
    first = lib.codes()
    assert set(first) == set(TAX.sections) | {"non-library documents", "duplicates"}
    assert lib.go("sheet") == 0 and lib.codes() == first
    added = lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    lib.build()
    second = lib.codes()
    assert {k for k in first if first[k] != second[k]} == {SECTION}
    added.unlink()
    assert lib.go("sheet") == 0 and lib.codes() == first


def test_no_token_or_code_reads_as_a_number_or_a_date(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    (line,) = lib.build().values()
    assert re.fullmatch(r"T-[0-9a-f]{12}", line["token"])
    shelf_codes = re.findall(r"^  (K\d\d[a-z]) = ", lib.legend(), re.M)
    assert len(shelf_codes) == len(shelf_values(TAX)) - 1 == len(set(shelf_codes))
    assert all(re.fullmatch(r"G-[0-9a-f]{10}", c) for c in lib.codes().values())


def test_a_decided_row_keeps_its_decision_and_a_moved_row_leaves(lib):
    kept = lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    moved = lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    lib.file("_Needs_Review/Autumn Note Here.pdf", answer("Autumn Note"))
    got = lib.build()
    folder = str(lib.w.lib / "History")
    lib.decide(got["Winter Tale Here.pdf"]["row_id"], folder=folder, name="Kept Name.pdf", route="book",
               corrected=["name"], typed_name="Kept Name")
    summer = got["Summer Story Here.pdf"]["row_id"]
    lib.decide(summer, folder=folder, name="x.pdf", route="book")
    lib.decide(got["Autumn Note Here.pdf"]["row_id"], st.ACTION_SKIP)
    landed = put(lib.w.lib / "History" / "x.pdf", b"moved")
    lib.journal({"state": "intent", "seq": 0, "row_id": summer, "decision": 2, "src": str(moved), "dst": str(landed)},
                {"state": "commit", "seq": 0, "row_id": summer, "decision": 2})
    moved.unlink()
    assert lib.go("sheet") == 0
    after = lib.lines()
    assert "Summer Story Here.pdf" not in after and kept.exists()
    line = after["Winter Tale Here.pdf"]
    assert (line["decision"], line["shelf"], line["name"], line["name_on_disk"]) == ("approve", "", "Kept Name", "Kept Name.pdf")
    assert after["Autumn Note Here.pdf"]["group"] == "skipped" and after["Autumn Note Here.pdf"]["decision"] == "skip"
    with open(lib.review / sheet.MOVED_FILE, encoding="utf-8-sig", newline="") as fh:
        (row,) = list(csv.DictReader(fh))
    assert (row["batch"], row["first_name"], row["folder"]) == ("b1", "Summer Story Here.pdf", "_Needs_Review")
    assert row["present_place"] == str(landed)


def test_a_void_decision_shows_its_reason_and_blocks(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    row_id = lib.build()["Winter Tale Here.pdf"]["row_id"]
    lib.decide(row_id, folder=str(lib.w.lib), name="x.pdf", route="book")
    assert lib.go("sheet") == 0
    assert lib.lines()["Winter Tale Here.pdf"]["decision"] == "approve"
    lib.journal({"state": "skip", "seq": 0, "row_id": row_id, "decision": 1, "outcome": "void",
                 "reason": "destination taken"})
    assert lib.go("sheet") == 0  # the cells the sheet itself wrote are not unimported work
    line = lib.lines()["Winter Tale Here.pdf"]
    assert "void: destination taken" in flags(line) and line["needs_its_own_decision"] == "yes" and line["decision"] == ""


@pytest.mark.parametrize("raw, shown", [
    ("=cmd()", "'=cmd()"), ("@here", "'@here"), ("-dash", "'-dash"), ("+1", "'+1"), ("\tTab", "'\\tTab"),
    ("es\x1bcape", "es\\x1bcape"), ("over‮ride", "over\\u202eride"), ("line\nbreak", "line\\nbreak"),
    ('a "quoted", name', 'a "quoted", name'),
])
def test_a_cell_is_inert_and_reads_back_whole(raw, shown):
    assert sheet.safe_cell(raw) == shown
    buf = io.StringIO(newline="")
    csv.writer(buf).writerow([shown])
    assert next(csv.reader(io.StringIO(buf.getvalue(), newline=""))) == [shown]


def test_a_name_that_starts_like_a_formula_is_inert_in_the_sheet(lib):
    lib.file("_Needs_Review/=Formula Title Here.pdf", answer("Formula Title Here"))
    assert "'=Formula Title Here.pdf" in lib.build()


def test_a_sheet_saved_in_the_windows_code_page_reads_back(lib):
    lib.file("_Needs_Review/Café Noir Stories.pdf", answer("Café Noir Stories"))
    line = lib.build()["Café Noir Stories.pdf"]
    lib.edit("Café Noir Stories.pdf", encoding="cp1252", decision="approve", name="Café Name")
    (got,) = sheet.read_sheet(lib.review / sheet.SHEET_FILE)
    assert (got["row_id"], got["token"]) == (line["row_id"], line["token"])
    assert (got["decision"], got["name"]) == ("approve", "Café Name")


def test_an_unimported_cell_stops_the_build(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    row_id = lib.build()["Winter Tale Here.pdf"]["row_id"]
    lib.edit("Winter Tale Here.pdf", decision="approve")
    typed = (lib.review / sheet.SHEET_FILE).read_bytes()
    capsys.readouterr()
    assert lib.go("sheet") == 2
    assert row_id in capsys.readouterr().out
    assert lib.go("sheet", "--discard-typed-cells", console=lambda: False) == 2
    assert lib.go("sheet", "--discard-typed-cells", console=lambda: True, ask=lambda prompt: "no") == 2
    assert (lib.review / sheet.SHEET_FILE).read_bytes() == typed
    assert lib.go("sheet", "--discard-typed-cells", console=lambda: True, ask=lambda prompt: "yes") == 0
    assert lib.lines()["Winter Tale Here.pdf"]["decision"] == ""


def test_a_sheet_that_is_open_elsewhere_stops_the_build(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.build()
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    files = (sheet.SHEET_FILE, sheet.LEGEND_FILE, sheet.MOVED_FILE, sheet.WRITTEN_FILE)
    before = [(lib.review / f).read_bytes() for f in files]
    with open(lib.review / sheet.SHEET_FILE, "rb"):
        assert lib.go("sheet") == 2
    assert "open in another program" in capsys.readouterr().out
    assert [(lib.review / f).read_bytes() for f in files] == before


def test_the_console_shows_counts_only_and_the_library_is_unchanged(lib, capsys):
    lib.file(f"_Needs_Review/{SENTINEL} Winter Tale.pdf", answer(f"{SENTINEL} Winter Tale"))
    lib.file(f"{LEGACY[0]}/{SENTINEL} Odd Volume.pdf", answer("Odd Volume", shelf=NO_FIT, category=SENTINEL))
    before = snapshot(lib.w.lib)
    capsys.readouterr()
    lib.build()
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and "sea was calm" not in seen.out + seen.err
    assert "sheet: rows=2 needs_own_decision=1 moved=0" in seen.out
    assert snapshot(lib.w.lib) == before


# --------------------------------------------------------------------------- review findings
@pytest.mark.parametrize("resave", [
    lambda text: text.replace(",", ";").encode("utf-8-sig"),
    lambda text: text.replace(",", "\t").encode("utf-16"),
    lambda text: text.replace("decision,shelf", "Verdict,shelf").encode("utf-8-sig"),
])
def test_a_sheet_that_cannot_be_read_back_is_never_overwritten(lib, capsys, resave):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.build()
    lib.edit("Winter Tale Here.pdf", decision="approve")
    path = lib.review / sheet.SHEET_FILE
    path.write_bytes(resave(path.read_bytes().decode("utf-8-sig")))
    before = path.read_bytes()
    capsys.readouterr()
    assert lib.go("sheet") == 2
    assert "cannot be read" in capsys.readouterr().out and path.read_bytes() == before


@pytest.mark.parametrize("part", ["section", "subcategory"])
def test_a_card_whose_shelf_was_renamed_is_dropped_and_asked_again(lib, tmp_path, part):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.build()
    text = (Path(cli.__file__).resolve().parent.parent / "config" / "books-taxonomy.json").read_text(encoding="utf-8")
    old = SECTION if part == "section" else SUB
    renamed = tmp_path / "taxonomy.json"
    renamed.write_text(text.replace(json.dumps(old), json.dumps(old + " Renamed")), encoding="utf-8")
    assert lib.go("--taxonomy", str(renamed), "sheet") == 0
    line = lib.lines()["Winter Tale Here.pdf"]
    assert (line["group"], line["suggested_shelf"], line["needs_its_own_decision"]) == ("not yet assessed", "", "yes")


def test_a_fragment_that_is_also_a_shelved_copy_is_only_a_fragment(lib):
    lib.file(f"{SECTION}/{SUB.replace('/', ' - ')}/A/Shelved Already.pdf", content=b"twin")
    lib.file("_Needs_Review/Split Work (1).pdf", answer("Split Work"), content=b"twin")
    for i in (2, 3):
        lib.file(f"_Needs_Review/Split Work ({i}).pdf", answer("Split Work"))
    line = lib.build()["Split Work (1).pdf"]
    assert (line["group"], line["needs_its_own_decision"]) == ("fragments", "yes")
    assert "only skip" in line["a_decision_would"]


def test_a_skipped_row_leaves_its_name_to_the_other(lib):
    lib.file("_Needs_Review/Summer Story One.pdf", answer("Summer Story"))
    lib.file("_Inbox/Summer Story Two.pdf", answer("Summer Story"))
    got = lib.build()
    lib.decide(got["Summer Story One.pdf"]["row_id"], st.ACTION_SKIP)
    assert lib.go("sheet") == 0
    assert lib.lines()["Summer Story Two.pdf"]["name_on_disk"] == "Writer, Ann - Summer Story.pdf"


def test_a_companion_file_held_open_is_named_and_the_written_cells_stay_in_step(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    row_id = lib.build()["Winter Tale Here.pdf"]["row_id"]
    lib.decide(row_id, st.ACTION_SKIP)
    capsys.readouterr()
    with open(lib.review / sheet.MOVED_FILE, "rb"):
        assert lib.go("sheet") == 2
    assert "moved rows list is open" in capsys.readouterr().out
    written = json.loads((lib.review / sheet.WRITTEN_FILE).read_text(encoding="utf-8"))
    assert written[row_id][0] == "skip"


def test_a_name_that_cannot_be_encoded_stops_nothing(lib, capsys):
    lib.file("_Needs_Review/Broken \udce9 Name By Somebody.pdf", content=b"broken")
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    assert lib.go("status") == 0
    assert lib.go("assess") == 0
    assert lib.go("sheet") == 0
    broken = next(v for k, v in lib.lines().items() if k.startswith("Broken"))
    assert broken["group"] == "no suggestion" and "name cannot be encoded" in flags(broken)


def test_a_file_that_is_locked_for_one_build_keeps_its_id(lib, monkeypatch):
    path = lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    first = lib.build()["Winter Tale Here.pdf"]
    os.utime(path, (NOW, NOW))  # the cached hash no longer matches, so the file has to be read

    def locked(p):
        if Path(p).name == path.name:
            raise PermissionError("locked")
        return sha256_file(p)

    monkeypatch.setattr(intake_rows, "sha256_file", locked)
    assert lib.go("sheet") == 0
    line = lib.lines()["Winter Tale Here.pdf"]
    assert line["row_id"] == first["row_id"] and line["group"] == "unreadable"
    assert "source cannot be read" in flags(line)


def test_a_hash_is_not_cached_without_a_modified_time(tmp_path):
    hashes = intake_rows._Hashes(tmp_path / "cache.json", sha256_file)  # noqa: SLF001
    path = put(tmp_path / "loose.pdf", b"one")
    entry = pf.Entry(pf.SRC_SHELF, path, size=3)
    first = hashes.of(entry)
    hashes.old = dict(hashes.new)
    path.write_bytes(b"two")
    assert hashes.of(entry) != first


def test_a_second_assess_has_nothing_to_ask_and_runs_no_opening_check(lib, capsys):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    assert lib.go("assess") == 0
    capsys.readouterr()

    class Silent(Model):
        def complete(self, *a, **k):
            raise AssertionError("asked")

    assert cli.main(
        ["--settings", str(lib.w.settings), "--registry", str(lib.registry), "assess"],
        client_factory=lambda cfg: Silent(lib.script), ignore_check=lambda p: True, now=lambda: NOW,
        probe=lib.script.probe) == 0
    assert "to_ask=0 asked=0 cached=0 finished_before=1" in capsys.readouterr().out


def test_a_review_folder_inside_the_library_is_refused(lib):
    settings = json.loads(Path(lib.w.settings).read_text(encoding="utf-8"))
    settings["library"]["intake"]["review_dir"] = str(lib.w.lib / "_Needs_Review" / "rv")
    Path(lib.w.settings).write_text(json.dumps(settings), encoding="utf-8")
    assert lib.go("status") == 2
    assert not (lib.w.lib / "_Needs_Review" / "rv").exists()


def test_each_card_set_is_opened_once(lib, monkeypatch):
    for n in ("Winter Tale", "Summer Story", "Autumn Note"):
        lib.file(f"_Needs_Review/{n} Here.pdf", answer(n))
    lib.build()
    opened = []
    real = sheet.CardStore
    monkeypatch.setattr(sheet, "CardStore", lambda *a, **k: opened.append(1) or real(*a, **k))
    assert lib.go("sheet") == 0
    assert len(opened) == 1


def test_a_row_whose_shelf_was_renamed_is_asked_again(lib, tmp_path, capsys):
    other = shelf_values(TAX)[1].split(" | ")[1]  # not the shelf the opening check answers with
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale", shelf=shelf_values(TAX)[1]))
    assert lib.go("assess") == 0
    text = (Path(cli.__file__).resolve().parent.parent / "config" / "books-taxonomy.json").read_text(encoding="utf-8")
    renamed = tmp_path / "taxonomy.json"
    renamed.write_text(text.replace(json.dumps(other), json.dumps(other + " Renamed")), encoding="utf-8")
    capsys.readouterr()
    lib.go("--taxonomy", str(renamed), "assess", "--ask-unmeasured")
    assert "to_ask=1 asked=1" in capsys.readouterr().out


# --------------------------------------------------------------------------- what would otherwise go unnoticed
SHELF_DIR = f"{SECTION}/{SUB.replace('/', ' - ')}"


def taken_by(lib, group):
    """(count, row ids) the legend says the group's code would take."""
    found = re.search(rf"^  {re.escape(group)}: code G-[0-9a-f]+ ; (\d+) rows:(.*)$", lib.legend(), re.M)
    return int(found[1]), found[2].split()


def test_a_token_and_its_groups_code_change_when_the_line_shows_something_else(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    first, codes = lib.build(), lib.codes()
    lib.file(f"{SHELF_DIR}/Writer, Ann/Writer, Ann - Winter Tale (1990).epub")  # the same work arrives on the shelf
    assert lib.go("sheet") == 0
    second = lib.lines()
    assert second["Winter Tale Here.pdf"]["token"] != first["Winter Tale Here.pdf"]["token"]
    assert second["Summer Story Here.pdf"]["token"] == first["Summer Story Here.pdf"]["token"]
    assert lib.codes()[SECTION] != codes[SECTION]


def test_a_groups_code_takes_only_rows_that_need_no_decision_and_have_none(lib):
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer("Winter Tale"))
    lib.file("_Needs_Review/Summer Story Here.pdf", answer("Summer Story"))
    lib.file("_Needs_Review/Some Source File.pdf", answer("Real Heading", quote="words that are not there"))
    got = lib.build()
    lib.decide(got["Summer Story Here.pdf"]["row_id"], folder=str(lib.w.lib), name="x.pdf", route="book")
    assert lib.go("sheet") == 0
    assert taken_by(lib, SECTION) == (1, [got["Winter Tale Here.pdf"]["row_id"]])


def assert_left_to_its_own_decision(lib, line, group):
    assert (line["group"], line["needs_its_own_decision"]) == (group, "yes"), line["flags"]
    assert line["row_id"] not in taken_by(lib, group)[1]


@pytest.mark.parametrize("case", ["legacy", "not measured", "twin", "name in use"])
def test_a_document_that_is_not_clean_is_left_out_of_the_group(lib, case):
    folder = LEGACY[0] if case == "legacy" else "_Needs_Review"
    body = answer("Private Letter", kind="non_library_document")
    lib.file(f"{folder}/Private Letter Here.pdf", body, content=b"letter")
    if case == "twin":
        lib.file("_Inbox/Private Letter Again.pdf", body, content=b"letter")
    if case == "name in use":
        put(lib.w.lib.parent / "docs" / "From_Book_Library" / "Private Letter Here.pdf")
    if case == "not measured":
        assert lib.go("assess", "--ask-unmeasured", ident=identity("Weights-B.gguf")) == 0
        assert lib.go("sheet") == 0
        line = lib.lines()["Private Letter Here.pdf"]
    else:
        line = lib.build()["Private Letter Here.pdf"]
    assert_left_to_its_own_decision(lib, line, "non-library documents")


@pytest.mark.parametrize("case", ["legacy", "twin", "name in use"])
def test_a_duplicate_that_is_not_clean_is_left_out_of_the_group(lib, case):
    folder = LEGACY[0] if case == "legacy" else "_Needs_Review"
    lib.file(f"{SHELF_DIR}/A/Shelved Already.pdf", content=b"twin")
    lib.file(f"{folder}/Copy Held Here.pdf", content=b"twin")
    if case == "twin":
        lib.file("_Inbox/Copy Held Again.pdf", content=b"twin")
    if case == "name in use":
        lib.file(f"_Duplicates_Pending/Copy Held Here.pdf", content=b"other")
    assert lib.go("sheet") == 0
    assert_left_to_its_own_decision(lib, lib.lines()["Copy Held Here.pdf"], "duplicates")


def set_path_limit(lib, limit):
    settings = json.loads(Path(lib.w.settings).read_text(encoding="utf-8"))
    settings["library"]["max_path_length"] = limit
    Path(lib.w.settings).write_text(json.dumps(settings), encoding="utf-8")


def test_a_shortened_name_and_a_refused_destination_need_their_own_decision(lib):
    title = "Very " * 30 + "Long Winter"
    lib.file("_Needs_Review/Winter Tale Here.pdf", answer(title))
    lib.file("_Needs_Review/A Private Letter With A Very Long Name Indeed Here.pdf",
             answer("Private Letter", kind="non_library_document"))
    set_path_limit(lib, len(str(lib.w.lib)) + len(SHELF_DIR) + 70)
    got = lib.build()
    book = got["Winter Tale Here.pdf"]
    assert dest.FLAG_SHORTENED in flags(book) and book["needs_its_own_decision"] == "yes"
    set_path_limit(lib, len(str(lib.w.lib.parent / "docs")) + 20)
    assert lib.go("sheet") == 0
    letter = lib.lines()["A Private Letter With A Very Long Name Indeed Here.pdf"]
    assert letter["a_decision_would"] == f"nothing: {dest.REFUSED_TOO_LONG}"
    assert letter["needs_its_own_decision"] == "yes"


def test_a_new_row_gets_a_mark_against_a_name_already_decided(lib):
    lib.file("_Needs_Review/Summer Story One.pdf", answer("Summer Story"))
    first = lib.build()["Summer Story One.pdf"]
    shelf_folder = lib.w.lib / SECTION / SUB.replace("/", " - ") / "Writer, Ann"
    lib.decide(first["row_id"], folder=str(shelf_folder), name=first["name_on_disk"], route="book")
    lib.file("_Inbox/Summer Story Two.pdf", answer("Summer Story"))
    second = lib.build()["Summer Story Two.pdf"]
    assert "[sha " in second["name_on_disk"] and dest.FLAG_IN_USE in flags(second)


def test_assess_stops_a_faulty_server_at_twenty_rows_after_a_large_backlog(lib, capsys):
    for i in range(25):
        lib.file(f"_Needs_Review/Winter Tale Number {i:02d} Here.pdf", "invalid")
    backlog = intake_assess.set_for(lib.review, pk.build_surface(TAX, taxonomy_path=None, limits=Limits()),
                                    identity().fingerprint).state_dir
    for i in range(100):
        pk.write_json(backlog / "rows" / f"old{i:03d}.json",
                      {"row_id": f"old{i:03d}", "state": pr.ST_ASSESSED, "attempts": 1})
    assert lib.go("assess") == 2
    assert f"asked={pr.LOUD_MIN_ROWS} " in capsys.readouterr().out
