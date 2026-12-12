"""EB-402: the Stage 1 command line's frame: exit codes, counts-only output, the console test."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import LEGACY, SENTINEL, make_intake_world, put  # noqa: E402
from pilot_fixtures import FakeClient  # noqa: E402

import book_intake as cli  # noqa: E402
from book_filer import cli_common  # noqa: E402

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def go(world, *argv, ignore=lambda p: True, **kwargs):
    kwargs.setdefault("client_factory", lambda cfg: FakeClient())  # no test talks to a server
    return cli.main(["--settings", str(world.settings), *argv], ignore_check=ignore, **kwargs)


def populate(world):
    put(world.review / f"{SENTINEL} review.pdf")
    put(world.lib / "_Inbox" / "BookFinder" / f"{SENTINEL} arrival.epub")
    put(world.lib / LEGACY[0] / f"{SENTINEL} legacy.mobi")
    put(world.lib / LEGACY[0] / f"{SENTINEL} notes.txt")


def test_status_prints_counts_and_no_file_name(tmp_path, capsys):
    world = make_intake_world(tmp_path)
    populate(world)
    assert go(world, "status") == 0
    out = capsys.readouterr()
    assert "inbox=1 review=1 legacy=2" in out.out
    assert "other=1" in out.out and "rows=3 inbox=1 review=1 legacy=1" in out.out
    assert SENTINEL not in out.out + out.err


def test_an_unknown_subcommand_exits_3(tmp_path):
    assert go(make_intake_world(tmp_path), "frobnicate") == 3


def test_a_working_root_git_tracks_is_refused(tmp_path, capsys):
    world = make_intake_world(tmp_path)
    assert go(world, "status", ignore=lambda p: False) == 2
    assert "working_root" in capsys.readouterr().out


def test_a_missing_review_pile_exits_2_and_names_the_role(tmp_path, capsys):
    world = make_intake_world(tmp_path)
    world.review.rmdir()
    assert go(world, "status") == 2
    out = capsys.readouterr()
    assert "source review: missing" in out.err
    assert str(world.lib) not in out.out + out.err


def test_a_forced_exception_prints_the_class_only(tmp_path, capsys, monkeypatch):
    world = make_intake_world(tmp_path)

    def boom(*args, **kwargs):
        raise OSError(f"cannot open {SENTINEL}")

    monkeypatch.setattr(cli.intake_sources, "find_sources", boom)
    assert go(world, "status") == 3
    out = capsys.readouterr()
    assert "OSError" in out.err
    assert SENTINEL not in out.out + out.err


# --------------------------------------------------------------------------- the console test
_PROBE = (
    "import sys; sys.path.insert(0, sys.argv[1]); from book_filer import cli_common as c; "
    "text = f'{c.is_console_handle(c.STD_INPUT)} {c.is_console_handle(c.STD_OUTPUT)} {c.has_console()}'; "
    "open(sys.argv[2], 'w').write(text) if len(sys.argv) > 2 else print(text)"
)


@pytest.mark.parametrize("stdin", [subprocess.DEVNULL, subprocess.PIPE], ids=["null_device", "pipe"])
def test_input_that_is_not_a_console_is_false(stdin):
    done = subprocess.run([sys.executable, "-c", _PROBE, str(TOOLS)], stdin=stdin, capture_output=True, text=True,
                          check=True, timeout=60)
    assert done.stdout.split() == ["False", "False", "False"]


@pytest.mark.skipif(os.name != "nt", reason="the console test is Windows only")
def test_a_real_console_is_true(tmp_path):
    """The positive control: without it a function that always says False would pass the tests above."""
    result = tmp_path / "result.txt"
    subprocess.run([sys.executable, "-c", _PROBE, str(TOOLS), str(result)], creationflags=subprocess.CREATE_NEW_CONSOLE,
                   startupinfo=_hidden(), check=True, timeout=60)
    assert result.read_text().split() == ["True", "True", "True"]


def _hidden():
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0  # SW_HIDE
    return info


def test_nothing_turns_the_console_test_off():
    source = (TOOLS / "book_filer" / "cli_common.py").read_text(encoding="utf-8")
    assert "environ" not in source and "getenv" not in source
    assert "isatty" not in source.replace("``isatty``", "")


def test_the_two_clis_share_the_parser_and_the_handler():
    import book_intake_pilot as pilot

    assert pilot.ExitCode is cli.ExitCode is cli_common.ExitCode
    assert pilot._ExitCodeParser is cli_common.ExitCodeParser


# --------------------------------------------------------------------------- EB-406: the registry refuses a Spark run
def test_register_build_refuses_a_run_whose_summary_says_spark(tmp_path, capsys):
    import json

    world = make_intake_world(tmp_path)
    run = tmp_path / "run" / "d" / "f"
    run.mkdir(parents=True)
    (run / "run_summary.json").write_text(json.dumps({"machine": "spark", "population": "private_withheld"}), encoding="utf-8")
    assert go(world, "register-build", "--design", str(tmp_path / "design_freeze.json"), "--run", str(run)) == cli.ExitCode.FAIL
    assert "another machine than the Blackwell" in capsys.readouterr().out
    assert not (world.work / "review" / "proposed_set.json").exists() and not list(world.work.rglob("proposed*"))


def test_register_build_does_not_read_a_summary_without_a_machine_as_spark(tmp_path, capsys):
    """An old summary (no machine field) is a Blackwell run, so the next refusal is the ordinary one."""
    import json

    world = make_intake_world(tmp_path)
    run = tmp_path / "run" / "d" / "f"
    run.mkdir(parents=True)
    (run / "run_summary.json").write_text(json.dumps({"void": True}), encoding="utf-8")
    assert go(world, "register-build", "--design", str(tmp_path / "missing.json"), "--run", str(run)) == cli.ExitCode.FAIL
    assert "another machine" not in capsys.readouterr().out


def test_the_import_scan_proves_book_intake_never_reaches_the_spark_measurement_module():
    """Reachability guard: ``tools/book_intake.py`` and every module it imports, transitively, never import
    ``book_filer.spark_measurement`` (or ``llm_targets``, which only the measurement path reads)."""
    import ast

    tools = TOOLS

    def resolve(module: str) -> Path | None:
        rel = Path(*module.split("."))
        for candidate in (tools / rel.with_suffix(".py"), tools / rel / "__init__.py"):
            if candidate.is_file():
                return candidate
        return None

    def imports_of(path: Path, package: str) -> set[str]:
        found: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                    prefix = ".".join(base + ([node.module] if node.module else []))
                else:
                    prefix = node.module or ""
                found.add(prefix)
                found.update(f"{prefix}.{a.name}" for a in node.names)
        return {f for f in found if f}

    seen: dict[str, Path] = {}
    queue = ["book_intake"]
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        path = resolve(name)
        if path is None:
            continue  # standard library or third party
        seen[name] = path
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        queue.extend(imports_of(path, package))
    assert "book_filer.pilot_run" in seen and "book_filer.local_model" in seen  # the scan really walked the package
    assert "book_filer.spark_measurement" not in seen
    assert not [n for n in seen if n == "llm_targets" or n.startswith("llm_targets.")]
    for name, path in seen.items():
        assert "spark_measurement" not in path.read_text(encoding="utf-8"), name
