"""EB-366: the pilot harness CLI (tools/book_intake_pilot.py). Unit 5 covers preflight, draw, prescreen, status."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import book_intake_pilot as cli  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from pilot_fixtures import (  # noqa: E402
    NOW, SENTINEL, FakeClient, identity, make_world, names, populate_review, put, snapshot,
)


@pytest.fixture
def world(tmp_path):
    w = make_world(tmp_path)
    populate_review(w, pdf_named=24, pdf_opaque=14, epub_named=6)
    put(w.review / f"{SENTINEL} Quartz Chronicle.pdf")
    put(w.review / SENTINEL / "inner folder file.pdf")
    for i in range(3):
        put(w.downloads / f"{SENTINEL} Download Title {'ABC'[i]}.pdf")
    put(w.shelf_dir(0, 0, f"{SENTINEL} Author") / f"{SENTINEL} Shelved Book.pdf")
    return w


def run(w, *argv, ident=None, ignore=lambda p: True, client=None, pages=lambda p: 9, probe=None):
    return cli.main(
        ["--settings", str(w.settings), *argv],
        client_factory=lambda cfg: client or FakeClient(ident),
        ignore_check=ignore,
        now=lambda: NOW,
        pages_fn=pages,
        probe=probe,
    )


def read_sheet(w):
    with open(w.work / cli.SHEET_FILE, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write_sheet(w, rows):
    with open(w.work / cli.SHEET_FILE, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=pf.SHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def manifest(w):
    return json.loads((w.work / cli.MANIFEST_FILE).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- usage and exit codes
@pytest.mark.parametrize("argv", [["bogus"], [], ["draw", "--seed", "notanumber"], ["--nope"]])
def test_a_usage_error_exits_3_not_2(argv, capsys):
    assert cli.main(argv) == cli.ExitCode.ERROR == 3


def test_exit_code_convention():
    assert (cli.ExitCode.OK, cli.ExitCode.WARN, cli.ExitCode.FAIL, cli.ExitCode.ERROR) == (0, 1, 2, 3)


def test_the_cli_does_not_import_scan_bench_or_llm_providers():
    source = (Path(cli.__file__)).read_text(encoding="utf-8")
    for module in ("book_filer/pilot_frame.py", "book_filer/local_model.py", "book_filer/cardstore.py", "book_filer/card.py"):
        text = (Path(cli.__file__).parent / module).read_text(encoding="utf-8")
        assert "import scan_bench" not in text and "from scan_bench" not in text, module
        assert "llm_providers" not in text.replace('"llm_providers"', ""), module
    assert "import scan_bench" not in source and "from scan_bench" not in source
    assert "from llm_providers" not in source and "import llm_providers" not in source


# --------------------------------------------------------------------------- preflight
def test_preflight_ok_prints_identity_without_file_names(world, capsys):
    assert run(world, "preflight") == 0
    out = capsys.readouterr().out
    assert out.startswith("preflight: ok") and "tier=flash" in out


def test_preflight_refuses_when_the_working_root_is_not_git_ignored(world, capsys):
    assert run(world, "preflight", ignore=lambda p: False) == cli.ExitCode.FAIL
    assert "working_root" in capsys.readouterr().out


def test_preflight_refuses_when_the_model_identity_is_unknown(world, capsys):
    assert run(world, "preflight", ident=identity(known=False)) == cli.ExitCode.FAIL
    assert "identity" in capsys.readouterr().out


def test_preflight_refuses_a_working_root_inside_the_library(tmp_path, capsys):
    w = make_world(tmp_path)
    settings = json.loads(w.settings.read_text(encoding="utf-8"))
    settings["library"]["intake"]["working_root"] = str(w.lib / "inside_library")
    w.settings.write_text(json.dumps(settings), encoding="utf-8")
    assert run(w, "preflight") == cli.ExitCode.FAIL
    assert "working_root" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["draw", "prescreen", "status", "freeze", "key"])
def test_every_subcommand_checks_the_working_root_first_and_writes_nothing_when_it_fails(world, command, capsys):
    argv = {"freeze": ["freeze", "--tolerable-misfile-rate", "0.05"], "key": ["key", "packets"]}.get(command, [command])
    assert run(world, *argv, ignore=lambda p: False) == cli.ExitCode.FAIL
    assert not world.work.exists()
    assert "preflight: FAIL" in capsys.readouterr().out


class DownClient:
    """The gateway is down: any identity probe fails."""

    def __init__(self):
        self.probes = 0

    def probe_identity(self):
        self.probes += 1
        raise ConnectionError("gateway down")


def test_commands_other_than_draw_work_with_the_gateway_down_or_on_another_tier(world):
    assert run(world, "draw", "--pilot-size", "10", "--dev-size", "3") == 0
    down = DownClient()
    for client in (down, FakeClient(identity(known=False))):
        assert run(world, "status", client=client) == 0
        assert run(world, "prescreen", client=client) in (0, 1)
        assert run(world, "freeze", "--tolerable-misfile-rate", "0.05", "--report-dir", str(world.root / "rep"),
                   client=client) == 0
    assert run(world, "key", "packets", client=down) in (0, 1)
    assert run(world, "status", client=down) == 0
    assert down.probes == 0  # these commands never call the gateway


def test_draw_refuses_an_unknown_identity_or_a_dead_gateway_and_writes_nothing(world, capsys):
    assert run(world, "draw", client=FakeClient(identity(known=False))) == cli.ExitCode.FAIL
    assert "identity" in capsys.readouterr().out
    assert run(world, "draw", client=DownClient()) == cli.ExitCode.FAIL
    assert "identity" in capsys.readouterr().out
    assert not world.work.exists()


# --------------------------------------------------------------------------- draw
def test_draw_writes_the_manifest_and_sheet_and_reports_reconciling_counts(world, capsys):
    assert run(world, "draw", "--pilot-size", "10", "--dev-size", "4") == 0
    out = capsys.readouterr().out
    m = manifest(world)
    assert m["listing_total"] == len(m["entries"])
    assert sum(sum(c.values()) for c in m["counts"].values()) == m["listing_total"]
    assert f"listed={m['listing_total']}" in out
    assert len(read_sheet(world)) == len(pf.sheet_rows(m))
    roles = {}
    for r in m["rows"]:
        roles[r["role"]] = roles.get(r["role"], 0) + 1
    assert roles[pf.ROLE_PILOT] == 10 and roles[pf.ROLE_DEV] == 4
    assert roles[pf.ROLE_KEY] == 3 and roles[pf.ROLE_SHELVED] == 1
    assert m["provenance"]["identity_fingerprint"] == identity().fingerprint


def test_a_second_draw_is_refused_the_draw_is_recorded_once(world, capsys):
    assert run(world, "draw") == 0
    first = (world.work / cli.MANIFEST_FILE).read_bytes()
    capsys.readouterr()
    assert run(world, "draw", "--seed", "999") == cli.ExitCode.FAIL
    assert (world.work / cli.MANIFEST_FILE).read_bytes() == first


def test_the_same_seed_reproduces_the_draw_byte_for_byte(world, tmp_path):
    assert run(world, "draw", "--seed", "11") == 0
    first = pf.manifest_digest(manifest(world))
    (world.work / cli.MANIFEST_FILE).unlink()
    assert run(world, "draw", "--seed", "11") == 0
    assert pf.manifest_digest(manifest(world)) == first


@pytest.mark.parametrize("missing", ["review", "downloads"])
def test_a_missing_source_exits_with_the_infrastructure_code_and_writes_no_manifest(tmp_path, missing, capsys):
    w = make_world(tmp_path, with_review=missing != "review", with_downloads=missing != "downloads")
    assert run(w, "draw") == cli.ExitCode.ERROR
    assert not (w.work / cli.MANIFEST_FILE).exists()
    assert not (w.work / cli.SHEET_FILE).exists()
    assert f"source {missing}" in capsys.readouterr().err


def test_draw_changes_no_source_file_and_writes_nothing_outside_the_working_root(world):
    before = snapshot(world.root)
    before_names = names(world.root)
    assert run(world, "draw") == 0
    assert run(world, "status") == 0
    after = snapshot(world.root)
    new_files = {k for k in after if k not in before}
    assert all(k.startswith("work" + "\\") or k.startswith("work/") for k in new_files), new_files
    assert {k: v for k, v in after.items() if k in before} == before  # every source file: bytes and mtime unchanged
    outside = {n for n in names(world.root) - before_names if not (n == "work" or n.startswith(("work\\", "work/")))}
    assert outside == set()


def test_draw_reads_downloads_at_the_top_level_only_unless_told(world, capsys):
    put(world.downloads / "One Download Folder" / "Nested Book Download.pdf")
    assert run(world, "draw") == 0
    m = manifest(world)
    assert m["downloads"]["depth"] == pf.DEPTH_TOP
    assert not any("Nested Book Download" in r["path"] for r in m["rows"])
    assert "draw: downloads depth=top in_frame=3 key=3 reserve=0" in capsys.readouterr().out


def test_draw_can_read_downloads_below_the_top_level(world, capsys):
    put(world.downloads / "One Download Folder" / "Nested Book Download.pdf")
    assert run(world, "draw", "--downloads-depth", "all") == 0
    m = manifest(world)
    assert m["downloads"]["depth"] == pf.DEPTH_ALL
    assert any("Nested Book Download" in r["path"] for r in pf.key_rows(m))
    assert "draw: downloads depth=all in_frame=4 key=4 reserve=0" in capsys.readouterr().out


def test_draw_can_sample_downloads_and_says_how_many_rows_it_kept(world, capsys):
    assert run(world, "draw", "--downloads-sample", "2") == 0
    m = manifest(world)
    rows = [r for r in m["rows"] if r["source"] == pf.SRC_DOWNLOADS]
    assert sorted(r["role"] for r in rows) == [pf.ROLE_KEY, pf.ROLE_KEY, pf.ROLE_RESERVE]
    assert m["downloads"]["sample_size"] == 2
    left_out = {r["row_id"] for r in rows if r["role"] == pf.ROLE_RESERVE}
    assert not left_out & {line["row_id"] for line in read_sheet(world)}  # a row left out is not on Joe's sheet
    assert "draw: downloads depth=top in_frame=3 key=2 reserve=1" in capsys.readouterr().out


@pytest.mark.parametrize("flag,bad", [("--downloads-sample", "0"), ("--downloads-sample", "-4"), ("--downloads-depth", "deeper")])
def test_a_bad_downloads_option_is_a_usage_error_before_anything_is_read(world, flag, bad, monkeypatch):
    listed = []
    monkeypatch.setattr(pf, "list_sources", lambda *a, **k: listed.append(1) or [])
    client = FakeClient()
    assert run(world, "draw", flag, bad, client=client) == cli.ExitCode.ERROR
    assert not listed and client.probes == 0  # refused while reading the command line, not after hashing a library
    assert not (world.work / cli.MANIFEST_FILE).exists()


def test_downloads_file_still_arriving_is_not_in_the_draw(world):
    put(world.downloads / "just arrived book download.pdf", age_s=2)
    assert run(world, "draw") == 0
    assert any(e["reason"] == "modified_recently" for e in manifest(world)["entries"])
    assert not any("just arrived" in r["path"] for r in manifest(world)["rows"])


# --------------------------------------------------------------------------- the console is counts and ids only
ALL_COMMANDS = [["preflight"], ["draw"], ["prescreen"], ["status"]]


def test_no_sentinel_from_a_name_reaches_the_console_in_any_command(world, capfd):
    for argv in ALL_COMMANDS:
        run(world, *argv)
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out and SENTINEL not in cap.err
    assert str(world.root).lower() not in (cap.out + cap.err).lower()  # not even a path prefix


def test_sentinel_stays_off_the_console_when_an_exception_is_forced(world, capfd, monkeypatch):
    def boom(*a, **k):
        raise OSError(f"cannot open {world.review / (SENTINEL + ' Quartz Chronicle.pdf')}")

    monkeypatch.setattr(pf, "list_sources", boom)
    assert run(world, "draw") == cli.ExitCode.ERROR
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out + cap.err
    assert "OSError" in cap.err  # the class name, and nothing else


def test_a_row_failure_prints_the_class_and_the_row_id_only(world, capfd, monkeypatch):
    def boom(ctx):
        raise cli.RowFault("P-0123456789", PermissionError(f"denied: {SENTINEL}"))

    monkeypatch.setitem(cli.COMMANDS, "status", boom)
    assert run(world, "status") == cli.ExitCode.ERROR
    cap = capfd.readouterr()
    assert "PermissionError" in cap.err and "P-0123456789" in cap.err
    assert SENTINEL not in cap.out + cap.err


def test_a_forced_failure_while_importing_the_sheet_keeps_the_console_clean(world, capfd, monkeypatch):
    run(world, "draw")
    capfd.readouterr()
    monkeypatch.setattr(pf, "read_prescreen_sheet", lambda p: (_ for _ in ()).throw(ValueError(f"bad {SENTINEL}")))
    assert run(world, "prescreen") == cli.ExitCode.ERROR
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out + cap.err and "ValueError" in cap.err


# --------------------------------------------------------------------------- prescreen
def fill(w, **decisions_by_predicate):
    """Rewrite the sheet: ``cleared_if`` is a predicate on a sheet line; others stay blank."""
    rows = read_sheet(w)
    predicate = decisions_by_predicate.get("cleared_if", lambda r: False)
    for r in rows:
        if predicate(r):
            r["decision"] = "cleared"
    write_sheet(w, rows)
    return rows


def test_prescreen_requires_a_manifest(world, capsys):
    assert run(world, "prescreen") == cli.ExitCode.FAIL
    assert "no manifest" in capsys.readouterr().out


def test_a_blank_sheet_imports_as_all_private_and_pending_with_the_warning_code(world, capsys):
    run(world, "draw")
    capsys.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.WARN
    out = capsys.readouterr().out
    decisions = json.loads((world.work / cli.PRESCREEN_FILE).read_text(encoding="utf-8"))["rows"]
    assert all(d["decision"] == "private" and d["pending"] for d in decisions.values())
    assert json.loads((world.work / cli.CLEARED_FILE).read_text(encoding="utf-8")) == []
    assert "cleared=0" in out


def test_cleared_rows_flow_to_the_reader_list_and_blind_picks(world, capsys):
    run(world, "draw", "--pilot-size", "20", "--dev-size", "4")
    rows = fill(world, cleared_if=lambda r: True)  # clear every row, explicitly, one decision per line
    for r in read_sheet(world):
        assert r["decision"] == "cleared"
    capsys.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.OK
    out = capsys.readouterr().out
    cleared = json.loads((world.work / cli.CLEARED_FILE).read_text(encoding="utf-8"))
    assert len(cleared) == len(rows) and all(set(c) == {"row_id", "path"} for c in cleared)
    blind = json.loads((world.work / cli.BLIND_FILE).read_text(encoding="utf-8"))
    by_id = {r["row_id"]: r for r in manifest(world)["rows"]}
    assert 0 < len(blind) <= 15 and all(by_id[b]["role"] in (pf.ROLE_PILOT, pf.ROLE_KEY) for b in blind)
    assert sum(1 for b in blind if by_id[b]["name_class"] == pf.NAME_OPAQUE) >= 5
    assert "pending=0" in out


def test_only_the_rows_marked_cleared_reach_the_reader(world, capsys):
    run(world, "draw", "--pilot-size", "20", "--dev-size", "4")
    first = read_sheet(world)[0]["row_id"]
    fill(world, cleared_if=lambda r: r["row_id"] == first)
    assert run(world, "prescreen") == cli.ExitCode.WARN  # the rest are blank: private and pending
    cleared = json.loads((world.work / cli.CLEARED_FILE).read_text(encoding="utf-8"))
    assert [c["row_id"] for c in cleared] == [first]


def test_an_unknown_decision_rejects_the_import_names_the_row_and_writes_nothing(world, capsys):
    run(world, "draw")
    rows = read_sheet(world)
    rows[0]["decision"] = "approved-for-everyone"
    bad_id = rows[0]["row_id"]
    write_sheet(world, rows)
    capsys.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.FAIL
    out = capsys.readouterr().out
    assert f"row {bad_id} unknown_decision" in out
    assert not (world.work / cli.PRESCREEN_FILE).exists()
    assert not (world.work / cli.CLEARED_FILE).exists()


def test_a_private_library_row_without_a_shelf_is_rejected(world, capsys):
    run(world, "draw")
    rows = read_sheet(world)
    rows[0].update(decision="private", kind="book", shelf="")
    write_sheet(world, rows)
    capsys.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.FAIL
    assert f"row {rows[0]['row_id']} shelf_required" in capsys.readouterr().out


def test_the_personal_name_pattern_premarks_but_a_confirmed_clear_is_honoured(tmp_path, capsys):
    w = make_world(tmp_path)
    put(w.review / "Tax Return Collected Papers.pdf")
    put(w.review / "Plato - Republic Dialogues.pdf")
    run(w, "draw")
    rows = read_sheet(w)
    tax = next(r for r in rows if "Tax Return" in r["path"])
    assert tax["decision"] == "private" and tax["premarked"] == "name-pattern"
    tax["decision"] = "cleared"  # Joe looked: it is a book about taxes
    write_sheet(w, rows)
    capsys.readouterr()
    run(w, "prescreen")
    decisions = json.loads((w.work / cli.PRESCREEN_FILE).read_text(encoding="utf-8"))["rows"]
    assert decisions[tax["row_id"]]["decision"] == "cleared"


# --------------------------------------------------------------------------- status
def test_status_reports_counts_for_the_records_that_exist(world, capsys):
    assert run(world, "status") == 0
    out = capsys.readouterr().out
    assert "manifest absent" in out and "prescreen absent" in out and "answers records=0" in out
    run(world, "draw")
    run(world, "prescreen")
    capsys.readouterr()
    assert run(world, "status") == 0
    out = capsys.readouterr().out
    assert "manifest present" in out and "prescreen present" in out
    assert "cleared_rows count=0" in out and "blind_labels count=0" in out


def test_default_pages_counts_pages_through_the_bounded_reader(tmp_path):
    import fitz

    pdf = tmp_path / "two pages.pdf"
    doc = fitz.open()
    for _ in range(2):
        doc.new_page().insert_text((72, 72), "A page of invented text for counting. " * 3)
    doc.save(str(pdf))
    doc.close()
    assert cli.default_pages(pdf) == 2
    assert cli.default_pages(tmp_path / "missing.pdf") == 0


def test_a_path_in_the_row_id_column_is_never_printed_the_sheet_line_is(world, capfd):
    run(world, "draw")
    rows = read_sheet(world)
    rows[0]["row_id"] = f"C:/private/{SENTINEL}/file.pdf"
    write_sheet(world, rows)
    capfd.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.FAIL
    cap = capfd.readouterr()
    assert SENTINEL not in cap.out + cap.err and "private" not in cap.out
    assert "prescreen: line 2 unknown_row" in cap.out


def test_a_blank_row_id_is_reported_by_line_number(world, capsys):
    run(world, "draw")
    rows = read_sheet(world)
    rows[1]["row_id"] = ""
    write_sheet(world, rows)
    capsys.readouterr()
    assert run(world, "prescreen") == cli.ExitCode.FAIL
    assert "prescreen: line 3 unknown_row" in capsys.readouterr().out


def test_a_sheet_saved_as_ansi_still_imports(world, capsys):
    run(world, "draw")
    rows = read_sheet(world)
    rows[0]["path"] = "C:/books/caf" + chr(0xE9) + " " + chr(0xFC) + "ber/x.pdf"  # non-ASCII in the path column
    first = rows[0]["row_id"]
    path = world.work / cli.SHEET_FILE
    with open(path, "w", encoding="cp1252", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=pf.SHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(UnicodeDecodeError):
        path.read_text(encoding="utf-8")  # it really is not UTF-8
    capsys.readouterr()
    assert run(world, "prescreen") in (0, 1)
    decisions = json.loads((world.work / cli.PRESCREEN_FILE).read_text(encoding="utf-8"))["rows"]
    assert first in decisions and len(decisions) == len(rows)
