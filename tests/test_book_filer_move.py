import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from book_filer.move import MoveDecision, execute_move, plan_move


def _file(p: Path, content: bytes = b"data") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def _mk_junction(link: Path, target: Path) -> bool:
    return subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True, text=True,
    ).returncode == 0


def _rm_junction(link: Path) -> None:
    if link.exists() or link.is_symlink():
        try:
            os.rmdir(link)  # removes the junction LINK only, never the target (SCRUM-301)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Happy path
# --------------------------------------------------------------------------- #

def test_clean_move_relocates_file_and_creates_dirs(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"hello")
    dst = tmp_path / "dst" / "sub" / "a.epub"
    decision = plan_move(src, dst)
    assert decision.action == "move" and decision.dst == dst
    outcome = execute_move(decision)
    assert outcome.moved is True
    assert dst.is_file() and dst.read_bytes() == b"hello"
    assert not src.exists()


# --------------------------------------------------------------------------- #
# Collision handling — never overwrite
# --------------------------------------------------------------------------- #

def test_dest_exists_routes_to_unique_when_allowed(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = _file(tmp_path / "dst" / "a.epub", b"ORIGINAL")
    decision = plan_move(src, dst, allow_unique=True)
    assert decision.action == "move" and decision.dst != dst
    outcome = execute_move(decision)
    assert outcome.moved is True
    assert dst.read_bytes() == b"ORIGINAL"          # original never overwritten
    assert decision.dst.read_bytes() == b"NEW"      # moved alongside as "a (2).epub"


def test_dest_exists_skips_when_unique_disallowed(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = _file(tmp_path / "dst" / "a.epub", b"ORIGINAL")
    decision = plan_move(src, dst, allow_unique=False)
    assert decision.action == "skip"
    outcome = execute_move(decision)
    assert outcome.moved is False
    assert dst.read_bytes() == b"ORIGINAL" and src.read_bytes() == b"NEW"  # nothing moved


def test_execute_refuses_to_overwrite_dst_created_after_plan(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst)          # planned clean (dst was free)
    assert decision.action == "move"
    _file(dst, b"RACE")                     # dst appears between plan and execute
    outcome = execute_move(decision)
    assert outcome.moved is False
    assert dst.read_bytes() == b"RACE"      # never overwritten
    assert src.read_bytes() == b"NEW"       # src untouched


# --------------------------------------------------------------------------- #
# Missing / irregular source
# --------------------------------------------------------------------------- #

def test_missing_source_skips(tmp_path):
    decision = plan_move(tmp_path / "src" / "ghost.epub", tmp_path / "dst" / "ghost.epub")
    assert decision.action == "skip" and "source" in decision.reason.lower()


# --------------------------------------------------------------------------- #
# Reparse-point / junction safety (Windows) — never traverse, never touch target
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions are Windows-only")
def test_reparse_in_source_ancestry_skips_and_never_touches_target(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    protected = _file(target / "book.epub", b"PROTECTED")
    link = tmp_path / "link"
    if not _mk_junction(link, target):
        pytest.skip("could not create NTFS junction")
    try:
        src_through_junction = link / "book.epub"   # path traverses the junction
        dst = tmp_path / "dst" / "book.epub"
        decision = plan_move(src_through_junction, dst)
        assert decision.action == "skip" and "reparse" in decision.reason.lower()
        assert protected.read_bytes() == b"PROTECTED" and not dst.exists()
        # Even a forced execute must re-check and refuse (TOCTOU defense).
        forced = execute_move(MoveDecision("move", src_through_junction, dst, "forced"))
        assert forced.moved is False
        assert protected.read_bytes() == b"PROTECTED" and not dst.exists()
    finally:
        _rm_junction(link)


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions are Windows-only")
def test_reparse_in_destination_ancestry_skips(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"data")
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "destlink"
    if not _mk_junction(link, target):
        pytest.skip("could not create NTFS junction")
    try:
        dst_through_junction = link / "sub" / "a.epub"   # dst parent traverses the junction
        decision = plan_move(src, dst_through_junction)
        assert decision.action == "skip" and "reparse" in decision.reason.lower()
        assert src.read_bytes() == b"data"               # src untouched
    finally:
        _rm_junction(link)


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions are Windows-only")
def test_dangling_junction_in_source_path_skips(tmp_path):
    link = tmp_path / "dangling"
    if not _mk_junction(link, tmp_path / "does_not_exist"):
        pytest.skip("could not create NTFS junction")
    try:
        # A dangling junction reports exists()==False yet still carries the reparse bit (EB-360).
        decision = plan_move(link / "a.epub", tmp_path / "dst" / "a.epub")
        assert decision.action == "skip"
    finally:
        _rm_junction(link)


# --------------------------------------------------------------------------- #
# Unit 7 safety contracts — lock the fail-closed branches (EB-353)
# --------------------------------------------------------------------------- #

def test_every_unsafe_condition_skips_contract(tmp_path):
    """Regression lock: each fail-closed branch of plan_move yields action='skip'."""
    assert plan_move(tmp_path / "missing.epub", tmp_path / "d.epub").action == "skip"   # missing src
    a_dir = tmp_path / "adir"
    a_dir.mkdir()
    assert plan_move(a_dir, tmp_path / "d.epub").action == "skip"                        # src is a dir
    src = _file(tmp_path / "s" / "a.epub", b"x")
    _file(tmp_path / "d" / "a.epub", b"y")
    assert plan_move(src, tmp_path / "d" / "a.epub", allow_unique=False).action == "skip"  # dest collision


def test_move_module_relocates_via_atomic_replace_only():
    """Contract: move.py relocates via os.replace (atomic same-volume rename) and is
    delete-free / copy-free -- it never shutil-copies or deletes a library file."""
    src = (Path(__file__).resolve().parents[1] / "tools" / "book_filer" / "move.py").read_text(encoding="utf-8")
    assert "os.replace(" in src
    for forbidden in ("shutil", "os.remove", "os.unlink", ".unlink(", ".rmdir(", "rmtree"):
        assert forbidden not in src, f"move.py must be delete-free; found {forbidden!r}"


# --------------------------------------------------------------------------- #
# EB-402 Unit 7: strict mode -- the plain rename, which cannot overwrite
# --------------------------------------------------------------------------- #

import builtins  # noqa: E402

from book_filer import move as move_mod  # noqa: E402
from book_filer.move import (  # noqa: E402
    CODE_DEST_EXISTS, CODE_IN_USE, CODE_MOVED, CODE_OTHER, CODE_REFUSED, CODE_SOURCE_MISSING,
)

_SENTINEL = "SENTINEL-NAME-7f3a"


def test_strict_move_relocates_and_keeps_content(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"hello")
    dst = tmp_path / "dst" / "sub" / "a.epub"
    decision = plan_move(src, dst, strict=True)
    assert decision.action == "move" and decision.dst == dst
    outcome = execute_move(decision, strict=True)
    assert outcome.moved is True and outcome.code == CODE_MOVED
    assert dst.read_bytes() == b"hello" and not src.exists()


def test_strict_plan_never_adds_a_suffix(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = _file(tmp_path / "dst" / "a.epub", b"ORIGINAL")
    decision = plan_move(src, dst, strict=True)          # allow_unique defaults to True
    assert decision.action == "skip" and decision.dst == dst
    assert decision.code == CODE_DEST_EXISTS
    assert list((tmp_path / "dst").iterdir()) == [dst]   # no "(2)" copy and nothing created


def test_default_plan_still_routes_to_unique(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = _file(tmp_path / "dst" / "a.epub", b"ORIGINAL")
    assert plan_move(src, dst).dst != dst                # the June actuator's behaviour is unchanged


def test_strict_file_appearing_after_the_check_survives(tmp_path, monkeypatch):
    """The destination appears after execute_move's own existence check and before the rename."""
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst, strict=True)
    real_rename = os.rename

    def racing_rename(a, b):
        _file(Path(b), b"RACE")                          # lands between the check and the act
        return real_rename(a, b)

    monkeypatch.setattr(move_mod.os, "rename", racing_rename)
    outcome = execute_move(decision, strict=True)
    assert outcome.moved is False and outcome.code == CODE_DEST_EXISTS
    assert dst.read_bytes() == b"RACE" and src.read_bytes() == b"NEW"


def test_strict_destination_planted_before_execute_is_destination_exists(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst, strict=True)
    _file(dst, b"RACE")
    outcome = execute_move(decision, strict=True)
    assert outcome.code == CODE_DEST_EXISTS and dst.read_bytes() == b"RACE" and src.exists()


@pytest.mark.skipif(os.name != "nt", reason="the share lock is a Windows behaviour")
def test_strict_source_held_open_is_file_in_use(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst, strict=True)
    with builtins.open(src, "rb"):                       # Python's open does not share delete access
        outcome = execute_move(decision, strict=True)
    assert outcome.moved is False and outcome.code == CODE_IN_USE
    assert src.read_bytes() == b"NEW" and not dst.exists()


@pytest.mark.skipif(os.name != "nt", reason="NTFS compares names without regard to case")
def test_strict_destination_differing_only_in_case_exists(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    _file(tmp_path / "dst" / "Book.EPUB", b"ORIGINAL")
    decision = plan_move(src, tmp_path / "dst" / "book.epub", strict=True)
    assert decision.action == "skip" and decision.code == CODE_DEST_EXISTS
    forced = execute_move(MoveDecision("move", src, tmp_path / "dst" / "book.epub", "forced"), strict=True)
    assert forced.code == CODE_DEST_EXISTS
    assert (tmp_path / "dst" / "Book.EPUB").read_bytes() == b"ORIGINAL" and src.read_bytes() == b"NEW"


def test_strict_other_failure_is_its_own_code(tmp_path, monkeypatch):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst, strict=True)

    def broken(a, b):
        raise OSError(22, f"{_SENTINEL} invalid")

    monkeypatch.setattr(move_mod.os, "rename", broken)
    outcome = execute_move(decision, strict=True)
    assert outcome.code == CODE_OTHER and not outcome.moved
    assert _SENTINEL not in outcome.reason               # free text of the OS never travels in the outcome


def test_strict_missing_source_and_reparse_have_codes(tmp_path):
    ghost = execute_move(MoveDecision("move", tmp_path / "x.epub", tmp_path / "d" / "x.epub", "forced"), strict=True)
    assert ghost.code == CODE_SOURCE_MISSING
    assert plan_move(tmp_path / "x.epub", tmp_path / "d" / "x.epub", strict=True).code == CODE_SOURCE_MISSING


@pytest.mark.skipif(os.name != "nt", reason="NTFS junctions are Windows-only")
def test_strict_reparse_in_ancestry_is_refused(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    if not _mk_junction(link, target):
        pytest.skip("could not create NTFS junction")
    try:
        src = _file(tmp_path / "src" / "a.epub", b"x")
        decision = plan_move(src, link / "a.epub", strict=True)
        assert decision.action == "skip" and decision.code == CODE_REFUSED
        forced = execute_move(MoveDecision("move", src, link / "a.epub", "forced"), strict=True)
        assert forced.code == CODE_REFUSED and not (target / "a.epub").exists()
    finally:
        _rm_junction(link)


def test_strict_mode_is_a_plain_rename_with_no_fallback():
    """Strict mode uses os.rename and nothing else: no replace, no copy, no retry with another name."""
    text = (Path(__file__).resolve().parents[1] / "tools" / "book_filer" / "move.py").read_text(encoding="utf-8")
    strict_body = text.split("def _strict_rename", 1)[1].split("\ndef ", 1)[0]
    assert "os.rename(" in strict_body
    for forbidden in ("os.replace", "shutil", "unique_path", "copy"):
        assert forbidden not in strict_body


class _Denied(PermissionError):
    def __init__(self, winerror):
        super().__init__(13, "denied")
        self.winerror = winerror


@pytest.mark.skipif(os.name != "nt", reason="the strict rename is a Windows rename")
def test_strict_failures_that_will_not_pass_by_waiting_are_not_file_in_use(tmp_path, monkeypatch):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    decision = plan_move(src, tmp_path / "dst" / "a.epub", strict=True)
    monkeypatch.setattr(move_mod.os, "rename", lambda a, b: (_ for _ in ()).throw(_Denied(5)))
    assert execute_move(decision, strict=True).code == CODE_OTHER            # access denied is not a lock
    monkeypatch.setattr(move_mod.os, "rename", lambda a, b: (_ for _ in ()).throw(_Denied(32)))
    assert execute_move(decision, strict=True).code == CODE_IN_USE


@pytest.mark.skipif(os.name != "nt", reason="the strict rename is a Windows rename")
def test_strict_destination_that_is_held_open_is_destination_exists_not_a_retry(tmp_path, monkeypatch):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = tmp_path / "dst" / "a.epub"
    decision = plan_move(src, dst, strict=True)

    def planted_and_denied(a, b):
        _file(Path(b), b"HELD")
        raise _Denied(32)

    monkeypatch.setattr(move_mod.os, "rename", planted_and_denied)
    outcome = execute_move(decision, strict=True)
    assert outcome.code == CODE_DEST_EXISTS and dst.read_bytes() == b"HELD" and src.exists()


@pytest.mark.skipif(os.name != "nt", reason="the strict rename is a Windows rename")
def test_strict_source_that_vanishes_before_the_rename_is_source_missing(tmp_path, monkeypatch):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    decision = plan_move(src, tmp_path / "dst" / "a.epub", strict=True)

    def gone(a, b):
        Path(a).unlink()
        raise FileNotFoundError(2, "gone")

    monkeypatch.setattr(move_mod.os, "rename", gone)
    assert execute_move(decision, strict=True).code == CODE_SOURCE_MISSING


def test_strict_refuses_where_the_rename_would_overwrite(tmp_path, monkeypatch):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    decision = plan_move(src, tmp_path / "dst" / "a.epub", strict=True)
    import types
    monkeypatch.setattr(move_mod, "os", types.SimpleNamespace(name="posix", rename=os.rename))
    assert execute_move(decision, strict=True).code == CODE_REFUSED and src.exists()


def test_strict_skip_decision_keeps_its_code_and_default_outcomes_have_no_code(tmp_path):
    src = _file(tmp_path / "src" / "a.epub", b"NEW")
    dst = _file(tmp_path / "dst" / "a.epub", b"OLD")
    skipped = execute_move(plan_move(src, dst, strict=True), strict=True)
    assert skipped.code == CODE_DEST_EXISTS and not skipped.moved
    assert execute_move(plan_move(src, tmp_path / "other" / "a.epub")).code == ""      # the default has no code
