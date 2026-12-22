"""EB-405 Unit 3: the call log reporter, and Python/PowerShell writer parity."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import llm_call_report as rep  # noqa: E402
import llm_calllog as cl  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


def line(**over) -> dict:
    base = {"schema": 1, "ts": "2026-12-01T03:04:05Z", "task": "intake", "endpoint": "127.0.0.1:8000",
            "outcome": "ok", "seconds": 1.5, "prompt_tokens": 10, "completion_tokens": 5, "status": None,
            "job_kind": "production"}
    base.update(over)
    return base


def write(path: Path, *records, raw: list[str] | None = None) -> Path:
    text = "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in records)
    path.write_text(text + "".join(raw or []), encoding="utf-8")
    return path


def config_file(tmp_path) -> Path:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"llm": {"targets": {
        "flash_pc": {"base_url": "http://localhost:8000/v1"},
        "spark": {"base_url": "http://spark.test:8000/v1"},
    }}}), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- validation
def test_valid_line_passes_and_every_defect_is_rejected():
    assert rep.validate_line(json.dumps(line())) is not None
    bad = [
        json.dumps({**line(), "extra": 1}),
        json.dumps({k: v for k, v in line().items() if k != "status"}),
        json.dumps(line(schema=2)),
        json.dumps(line(ts="2026-12-01 03:04:05")),
        json.dumps(line(ts="2026-13-45T03:04:05Z")),
        json.dumps(line(task="Bad")),
        json.dumps(line(endpoint="host/path:80")),
        json.dumps(line(outcome="great")),
        json.dumps(line(job_kind="other")),
        json.dumps(line(seconds=-1)),
        json.dumps(line(seconds="2")),
        json.dumps(line(prompt_tokens=-1)),
        json.dumps(line(prompt_tokens=True)),
        json.dumps(line(status="two words")),
        json.dumps(line(status=503)),
        json.dumps(line(task="intake\n")),
        json.dumps(line(endpoint="127.0.0.1:8000\n")),
        json.dumps(line(status="503\n")),
        json.dumps(line(status="Boom\n")),
        json.dumps(line(ts="2026-12-01T03:04:05Z\n")),
        '{"schema":1,"ts":"2026-12-01T03:04',
        "not json",
        "[]",
    ]
    for raw in bad:
        assert rep.validate_line(raw) is None, raw


def test_torn_final_line_and_unknown_key_are_skipped_and_counted(tmp_path):
    path = write(tmp_path / "log.jsonl", line(), line(outcome="waited"),
                 raw=[json.dumps({**line(), "prompt": "x"}) + "\n", '{"schema":1,"ts":"2026-12-01T0'])
    records, skipped = rep.read_log(path)
    assert len(records) == 2 and skipped == 2


def test_missing_log_is_an_empty_report(tmp_path):
    assert rep.read_log(tmp_path / "none.jsonl") == ([], 0)


def test_since_filters_by_utc_date_without_counting_skips(tmp_path):
    path = write(tmp_path / "log.jsonl", line(ts="2026-11-30T23:59:59Z"), line(ts="2026-12-01T00:00:00Z"))
    records, skipped = rep.read_log(path, rep._since("2026-12-01"))
    assert len(records) == 1 and skipped == 0


# --------------------------------------------------------------------------- summary
def test_summary_groups_by_target_and_separates_job_kinds(tmp_path):
    records = [
        line(),
        line(outcome="waited", seconds=5, ts="2026-12-01T14:00:00Z"),
        line(outcome="skipped", seconds=10, ts="2026-12-02T14:30:00Z", task="text"),
        line(endpoint="spark.test:8000", job_kind="measurement", seconds=30),
        line(endpoint="203.0.113.9:9000"),
    ]
    summary = rep.summarize(records, rep.load_targets(config_file(tmp_path)))
    prod, meas = summary["production"], summary["measurement"]
    assert prod["calls"] == 4 and meas["calls"] == 1
    assert prod["by_target"]["flash_pc"]["calls"] == 3  # localhost:8000 and 127.0.0.1:8000 are the same endpoint
    assert prod["by_target"]["203.0.113.9:9000"]["calls"] == 1
    assert meas["by_target"]["spark"]["calls"] == 1
    assert prod["outcomes"] == {"ok": 2, "waited": 1, "skipped": 1, "failed": 0}
    assert prod["wait_skip_by_hour_utc"][14] == 2 and sum(prod["wait_skip_by_hour_utc"]) == 2
    assert sum(meas["wait_skip_by_hour_utc"]) == 0
    assert set(prod["by_day"]) == {"2026-12-01", "2026-12-02"}
    assert set(prod["by_task"]) == {"intake", "text"}
    assert prod["seconds_total"] == 18.0


def test_p95_is_nearest_rank():
    assert rep.percentile95([]) == 0.0
    assert rep.percentile95([7]) == 7
    assert rep.percentile95(list(range(1, 101))) == 95
    assert rep.percentile95(list(range(1, 21))) == 19


def test_unknown_endpoints_show_as_host_port_when_there_is_no_targets_block(tmp_path):
    cfg = tmp_path / "s.json"
    cfg.write_text("{}", encoding="utf-8")
    assert rep.load_targets(cfg) == {}
    assert rep.load_targets(tmp_path / "missing.json") == {}
    assert rep.target_name("h.test:80", {}) == "h.test:80"


def test_bench_calls_get_their_own_row(tmp_path):
    """EB-420: a bench run's calls are counted apart from production and measurement."""
    records = [line(), line(job_kind="measurement"), line(job_kind="bench", endpoint="127.0.0.1:13000", seconds=12)]
    summary = rep.summarize(records, rep.load_targets(config_file(tmp_path)))
    assert summary["production"]["calls"] == 1 and summary["measurement"]["calls"] == 1
    assert summary["bench"]["calls"] == 1 and summary["bench"]["seconds_total"] == 12.0
    path = write(tmp_path / "log.jsonl", *records)
    records_read, skipped = rep.read_log(path)
    assert skipped == 0 and len(records_read) == 3


# --------------------------------------------------------------------------- command line
def test_main_prints_text_and_json(tmp_path, capsys):
    path = write(tmp_path / "log.jsonl", line(), line(outcome="waited", seconds=5), raw=["garbage\n"])
    cfg = config_file(tmp_path)
    assert rep.main(["--log", str(path), "--config", str(cfg)]) == 0
    text = capsys.readouterr().out
    assert "skipped as invalid: 1" in text and "flash_pc" in text and "== measurement ==" in text
    assert "== bench ==" in text
    assert rep.main(["--log", str(path), "--config", str(cfg), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["lines_skipped"] == 1 and data["job_kinds"]["production"]["calls"] == 2


def test_main_defaults_to_the_writers_resolved_path(tmp_path, monkeypatch, capsys):
    path = write(tmp_path / "env.jsonl", line())
    monkeypatch.setenv(cl.ENV_PATH, str(path))
    assert rep.main(["--config", str(config_file(tmp_path)), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lines_valid"] == 1


def test_explicit_missing_log_is_exit_3_but_default_missing_log_is_empty(tmp_path, monkeypatch, capsys):
    cfg = config_file(tmp_path)
    assert rep.main(["--log", str(tmp_path / "none.jsonl"), "--config", str(cfg)]) == 3
    captured = capsys.readouterr()
    assert "not found" in captured.err and captured.out == ""
    monkeypatch.setenv(cl.ENV_PATH, str(tmp_path / "default-none.jsonl"))
    assert rep.main(["--config", str(cfg), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["lines_valid"] == 0 and data["log_exists"] is False


def test_unreadable_log_is_exit_3(tmp_path, capsys):
    assert rep.main(["--log", str(tmp_path), "--config", str(config_file(tmp_path))]) == 3  # a directory
    assert "cannot read log" in capsys.readouterr().err


def test_read_error_of_any_oserror_is_exit_3(tmp_path, monkeypatch, capsys):
    path = write(tmp_path / "log.jsonl", line())

    def _deny(*a, **k):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "read_text", _deny)
    assert rep.main(["--log", str(path), "--config", str(tmp_path / "x.json")]) == 3
    assert "PermissionError" in capsys.readouterr().err


def test_explicit_config_unreadable_or_invalid_is_exit_3(tmp_path, capsys):
    path = write(tmp_path / "log.jsonl", line())
    assert rep.main(["--log", str(path), "--config", str(tmp_path / "none.json")]) == 3
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert rep.main(["--log", str(path), "--config", str(bad)]) == 3
    assert "cannot read config" in capsys.readouterr().err


def test_json_payload_has_schema_and_log_exists(tmp_path, capsys):
    path = write(tmp_path / "log.jsonl", line())
    assert rep.main(["--log", str(path), "--config", str(config_file(tmp_path)), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema"] == 1 and data["log_exists"] is True


def test_since_help_names_utc(capsys):
    with pytest.raises(SystemExit):
        rep.main(["--help"])
    assert "UTC" in capsys.readouterr().out


def test_bad_since_is_a_usage_error():
    with pytest.raises(SystemExit) as exc:
        rep.main(["--since", "yesterday"])
    assert exc.value.code == 3


# --------------------------------------------------------------------------- the sentinel never reaches the log
def test_sentinel_prompt_never_appears_in_any_written_line(tmp_path, monkeypatch):
    sentinel = "ZQX-SENTINEL-LOG-7731"
    path = tmp_path / "s.jsonl"
    monkeypatch.setenv(cl.ENV_PATH, str(path))
    monkeypatch.setattr(cl, "load_config", lambda path=None: {})
    cl.record(f"task_{sentinel}", f"http://h.test:80/{sentinel}", "ok", 1, status=f"{sentinel} text")
    cl.record("text", f"http://h.test:80/{sentinel}", "failed", 1, status=sentinel)
    assert sentinel not in path.read_text(encoding="utf-8")
    records, skipped = rep.read_log(path)
    # the first call was dropped (invalid task); the second keeps only the class-name-shaped status
    assert len(records) == 1 and records[0]["endpoint"] == "h.test:80"


# --------------------------------------------------------------------------- Python and PowerShell parity
PWSH = shutil.which("pwsh")


@pytest.mark.skipif(PWSH is None, reason="pwsh not available")
def test_python_and_powershell_lines_parse_with_one_reader_into_the_same_rows(tmp_path, monkeypatch):
    path = tmp_path / "both.jsonl"
    env = {**os.environ, "EBOOK_LLM_CALL_LOG": str(path)}
    env.pop("EBOOK_LLM_JOB_KIND", None)
    script = (
        "$ErrorActionPreference='Stop';"
        f"Import-Module '{REPO / 'module' / 'EbookAutomation.psm1'}' -Force;"
        "Write-EbookLlmCall -Task text -Endpoint 'http://localhost:8000/v1/chat/completions' -Outcome ok -Seconds 2.5 "
        "-PromptTokens 12 -CompletionTokens 3;"
        "Write-EbookLlmCall -Task text -Endpoint 'http://localhost:8000/v1' -Outcome failed -Seconds 0.25 -Status 'HttpRequestException';"
        "Write-EbookLlmCall -Task text -Endpoint 'localhost:8000' -Outcome failed -Status 'Boom: secret text'"
    )
    done = subprocess.run([PWSH, "-NoProfile", "-Command", script], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    ps_text = path.read_text(encoding="utf-8")
    assert not ps_text.startswith("﻿") and "\r" not in ps_text

    monkeypatch.setenv(cl.ENV_PATH, str(path))
    monkeypatch.setattr(cl, "load_config", lambda path=None: {})
    cl.record("text", "http://localhost:8000/v1", "ok", 2.5, 12, 3)
    cl.record("text", "http://localhost:8000/v1", "failed", 0.25, status="HttpRequestException")
    cl.record("text", "localhost:8000", "failed", 0, status="Boom: secret text")

    records, skipped = rep.read_log(path)
    assert skipped == 0 and len(records) == 6
    ps_rows, py_rows = records[:3], records[3:]
    for ps, py in zip(ps_rows, py_rows):
        assert set(ps) == set(py) == set(cl.KEYS)
        assert {k: v for k, v in ps.items() if k != "ts"} == {k: v for k, v in py.items() if k != "ts"}
    assert rep.summarize(ps_rows, {})["production"]["by_task"] == rep.summarize(py_rows, {})["production"]["by_task"]
    # key order and separators match byte for byte, apart from the timestamp
    raw = ps_text.splitlines()[0]
    assert list(json.loads(raw)) == sorted(json.loads(raw))
    assert ", " not in raw and ": " not in raw


@pytest.mark.skipif(PWSH is None, reason="pwsh not available")
@pytest.mark.parametrize("kind,expected", [("bench", "bench"), ("measurement", "measurement"), ("bogus", "production")])
def test_powershell_writer_keeps_the_job_kinds_python_keeps(tmp_path, kind, expected):
    """EB-420: Write-EbookLlmCall (chapter structure in Convert-ToKindle) writes ``bench`` as Python does."""
    path = tmp_path / "kind.jsonl"
    env = {**os.environ, "EBOOK_LLM_CALL_LOG": str(path), "EBOOK_LLM_JOB_KIND": kind}
    script = (
        "$ErrorActionPreference='Stop';"
        f"Import-Module '{REPO / 'module' / 'EbookAutomation.psm1'}' -Force;"
        "Write-EbookLlmCall -Task chapter_structure -Endpoint 'localhost:8000' -Outcome ok -Seconds 1"
    )
    done = subprocess.run([PWSH, "-NoProfile", "-Command", script], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    records, skipped = rep.read_log(path)
    assert skipped == 0 and [r["job_kind"] for r in records] == [expected]
    assert cl.build_line("text", "h:80", "ok", env={"EBOOK_LLM_JOB_KIND": kind})["job_kind"] == expected
