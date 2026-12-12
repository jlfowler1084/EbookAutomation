"""EB-402 Unit 2: is a card measured, withheld or not measured?"""
from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import SENTINEL, make_intake_world  # noqa: E402
from test_book_intake_run import go as pilot_go, run_args, run_dirs, sealed, world  # noqa: E402,F401 - world is a fixture

import book_intake as cli  # noqa: E402
from book_filer import intake_registry as reg  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer.taxonomy import _DEFAULT_TAXONOMY, load_taxonomy  # noqa: E402
from book_filer.textprobe import Limits  # noqa: E402
from pilot_fixtures import NOW, FakeClient, identity  # noqa: E402

FP = identity().fingerprint
TAX = load_taxonomy()


def surface(limits=None, taxonomy_path=None):
    return pk.build_surface(TAX, taxonomy_path=taxonomy_path, limits=limits or Limits())


def entry(review="show", downloads="show", *, fingerprint=FP, parts=None):
    parts = parts or surface()
    return {"surface": parts, "surface_digest": reg.surface_digest(parts), "fingerprint": fingerprint,
            "date": "2026-12-12", "decisions": {"review": review, "downloads": downloads},
            "design_digest": "d" * 64, "key_digest": "k" * 64}


def write(tmp_path, *entries) -> Path:
    path = tmp_path / "measured.json"
    path.write_text(json.dumps({"schema": 1, "sets": list(entries)}), encoding="utf-8")
    return path


def standing(tmp_path, role, *entries, parts=None, fingerprint=FP):
    return reg.standing_for(reg.load_registry(write(tmp_path, *entries)), parts or surface(), fingerprint, role)


@pytest.mark.parametrize("role, flags", [("review", ()), ("inbox", ()), ("legacy", ("source not measured",))])
def test_a_card_from_the_measured_set_is_shown(tmp_path, role, flags):
    got = standing(tmp_path, role, entry())
    assert (got.status, got.differs, got.flags) == (reg.SHOW, (), flags)


def test_another_build_is_not_measured_and_says_so(tmp_path):
    got = standing(tmp_path, "review", entry(), fingerprint=identity("Other.gguf").fingerprint)
    assert (got.status, got.differs) == (reg.NOT_MEASURED, ("build",))


@pytest.mark.parametrize("change, part", [
    ({"front_pages": 3}, "limits.front_pages"),
    ({"time_limit_s": 5}, "limits.time_limit_s"),
])
def test_a_changed_limit_is_not_measured_and_is_named(tmp_path, change, part):
    got = standing(tmp_path, "review", entry(), parts=surface(replace(Limits(), **change)))
    assert (got.status, got.differs) == (reg.NOT_MEASURED, (part,))


def test_a_changed_request_setting_is_named(tmp_path):
    parts = surface()
    parts["request"] = {**parts["request"], "temperature": 0.5}
    got = standing(tmp_path, "review", entry(), parts=parts)
    assert got.differs == ("request.temperature",)


def test_one_byte_in_the_taxonomy_file_is_not_measured_and_names_the_taxonomy(tmp_path):
    other = tmp_path / "taxonomy.json"
    shutil.copy(_DEFAULT_TAXONOMY, other)
    with open(other, "ab") as fh:
        fh.write(b"\n")
    got = standing(tmp_path, "review", entry(), parts=surface(taxonomy_path=other))
    assert (got.status, got.differs) == (reg.NOT_MEASURED, ("taxonomy_digest",))


def test_a_changed_build_and_limit_names_both(tmp_path):
    got = standing(tmp_path, "review", entry(), parts=surface(replace(Limits(), front_pages=3)), fingerprint="f" * 64)
    assert got.differs == ("build", "limits.front_pages")


@pytest.mark.parametrize("review, downloads, expected", [
    ("do not show", "do not show", {"review": reg.DO_NOT_SHOW, "inbox": reg.DO_NOT_SHOW, "legacy": reg.DO_NOT_SHOW}),
    ("show", "do not show", {"review": reg.SHOW, "inbox": reg.DO_NOT_SHOW, "legacy": reg.SHOW}),
    ("do not show", "show", {"review": reg.DO_NOT_SHOW, "inbox": reg.DO_NOT_SHOW, "legacy": reg.DO_NOT_SHOW}),
])
def test_the_decision_is_taken_by_source(tmp_path, review, downloads, expected):
    got = {role: standing(tmp_path, role, entry(review, downloads)).status for role in expected}
    assert got == expected


def test_a_missing_registry_makes_every_card_not_measured(tmp_path):
    entries = reg.load_registry(tmp_path / "absent.json")
    got = reg.standing_for(entries, surface(), FP, "review")
    assert (got.status, got.differs) == (reg.NOT_MEASURED, ("no measured set",))


@pytest.mark.parametrize("bad", [
    "not json",
    json.dumps({"schema": 2, "sets": []}),
    json.dumps({"schema": 1, "sets": [{"surface": {}}]}),
    json.dumps({"schema": 1, "sets": [entry(review="maybe")]}),
    json.dumps({"schema": 1, "sets": [{**entry(), "surface_digest": "0" * 64}]}),
    json.dumps({"schema": 1, "sets": [entry(), entry()]}),
])
def test_a_malformed_registry_is_refused(tmp_path, bad):
    path = tmp_path / "measured.json"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(reg.RegistryError):
        reg.load_registry(path)


def test_a_malformed_registry_exits_2(tmp_path, capsys):
    w = make_intake_world(tmp_path)
    path = tmp_path / "measured.json"
    path.write_text("{", encoding="utf-8")
    code = cli.main(["--settings", str(w.settings), "--registry", str(path), "status"],
                    ignore_check=lambda p: True, client_factory=lambda cfg: FakeClient())
    assert code == 2
    assert "registry" in capsys.readouterr().out


def test_status_names_the_part_that_differs(tmp_path, capsys):
    w = make_intake_world(tmp_path)
    path = write(tmp_path, entry(fingerprint="f" * 64))
    assert cli.main(["--settings", str(w.settings), "--registry", str(path), "status"],
                    ignore_check=lambda p: True, client_factory=lambda cfg: FakeClient()) == 0
    assert "status: set=not measured differs=build" in capsys.readouterr().out


def test_the_tracked_registry_loads():
    assert reg.load_registry(cli.REGISTRY_PATH)


# --------------------------------------------------------------------------- register-build
def scored(w):
    digest = sealed(w)
    assert pilot_go(w, *run_args(w)) == 0
    assert pilot_go(w, "score", "--design-digest", digest, "--report-dir", str(w.root / "tr")) in (0, 1)
    (folder,) = run_dirs(w)
    return folder


def register(w, design, run, capsys):
    capsys.readouterr()
    code = cli.main(["--settings", str(w.settings), "register-build", "--design", str(design), "--run", str(run)],
                    ignore_check=lambda p: True, now=lambda: NOW)
    return code, capsys.readouterr()


def test_register_build_proposes_an_entry_with_digests_and_decisions_only(world, capsys):
    folder = scored(world)
    code, seen = register(world, world.work / pk.DESIGN_FILE, folder, capsys)
    assert code == 0
    proposed = world.work / "review" / reg.PROPOSED_FILE
    text = proposed.read_text(encoding="utf-8")
    assert SENTINEL not in text + seen.out + seen.err and "Lighthouse" not in text
    (made,) = reg.load_registry(proposed)
    assert made.fingerprint == FP and set(made.decisions) == {"review", "downloads"}
    assert made.design_digest == json.loads((world.work / pk.DESIGN_FILE).read_text(encoding="utf-8"))["digest"]
    assert len(made.key_digest) == 64
    assert "matches current code=yes" in seen.out


def test_register_build_refuses_a_void_run(world, capsys):
    folder = scored(world)
    summary = json.loads((folder / "run_summary.json").read_text(encoding="utf-8"))
    (folder / "run_summary.json").write_text(json.dumps({**summary, "void": True}), encoding="utf-8")
    code, seen = register(world, world.work / pk.DESIGN_FILE, folder, capsys)
    assert code == 2 and "void" in seen.out
    assert not (world.work / "review" / reg.PROPOSED_FILE).exists()


def test_register_build_refuses_a_run_of_another_design(world, tmp_path, capsys):
    folder = scored(world)
    frozen = json.loads((world.work / pk.DESIGN_FILE).read_text(encoding="utf-8"))
    frozen["design"]["limits"]["front_pages"] += 1
    frozen["digest"] = pk.design_digest(frozen["design"])
    other = tmp_path / "other_design.json"
    other.write_text(json.dumps(frozen), encoding="utf-8")
    code, seen = register(world, other, folder, capsys)
    assert code == 2 and "design" in seen.out


def test_register_build_refuses_a_run_that_was_not_scored(world, capsys):
    folder = scored(world)
    (folder / "report.json").unlink()
    code, seen = register(world, world.work / pk.DESIGN_FILE, folder, capsys)
    assert code == 2 and "scored" in seen.out


@pytest.mark.parametrize("said, written", [
    ("show", reg.SHOW), ("do not show", reg.DO_NOT_SHOW), ("inconclusive: too few", reg.DO_NOT_SHOW),
])
def test_register_build_writes_the_scorers_decision(world, capsys, said, written):
    folder = scored(world)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    report["result"].update(provisional=False, key_check_passed=True)
    report["result"]["decisions"] = {"review": {"show": said}, "downloads": {"show": "show"}}
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    assert register(world, world.work / pk.DESIGN_FILE, folder, capsys)[0] == 0
    (made,) = reg.load_registry(world.work / "review" / reg.PROPOSED_FILE)
    assert made.decisions == {"review": written, "downloads": reg.SHOW}


@pytest.mark.parametrize("field, value", [("provisional", True), ("key_check_passed", False)])
def test_register_build_refuses_a_score_that_cannot_be_trusted(world, capsys, field, value):
    folder = scored(world)
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    report["result"].update({"provisional": False, "key_check_passed": True, field: value})
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    code, seen = register(world, world.work / pk.DESIGN_FILE, folder, capsys)
    assert code == 2 and "provisional" in seen.out
    assert not (world.work / "review" / reg.PROPOSED_FILE).exists()


def test_the_tracked_entry_still_gives_show_for_the_code_in_this_tree():
    """A change to the prompt, the limits, the request settings or the taxonomy makes every card "not
    measured". That has to be a decision, so it fails here first."""
    entries = reg.load_registry(cli.REGISTRY_PATH)
    assert reg.set_standing(entries, surface(), entries[0].fingerprint).status == reg.SHOW
