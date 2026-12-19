"""EB-418 (local todo 007): a timed-out run leaves no live grandchild, even after the direct child exited.

``taskkill /T`` and psutil's ``children(recursive=True)`` walk the tree from the child's PID, so once the child
has exited its grandchildren (Calibre, Kindle Previewer, ebook-convert workers) are out of reach: they keep the
inherited pipes open and survive. ``tools/proc_tree.py`` puts each child in a Windows Job Object, which every
process it starts joins, so terminating the job reaches them whoever exited first.

The behaviour tests start real processes (Windows only): a child that starts a grandchild holding the child's
stdout, our pipe, and exits at once.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

psutil = pytest.importorskip("psutil")

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Job Objects are Windows-only")


def orphan_cmd(pid_file: Path) -> list[str]:
    """A child that starts a grandchild holding the child's stdout (our pipe), then exits at once."""
    grandchild = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    child = ("import subprocess, sys; "
             f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], stdout=sys.stdout, stderr=sys.stderr); "
             "print('child done', flush=True)")
    return [sys.executable, "-c", child]


def read_pid(pid_file: Path, wait_s: float = 15.0) -> int | None:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            text = pid_file.read_text().strip()
            if text:
                return int(text)
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    return None


def gone(pid: int, wait_s: float = 5.0) -> bool:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not psutil.pid_exists(pid):
            return True
        time.sleep(0.05)
    return not psutil.pid_exists(pid)


@pytest.fixture
def orphan(tmp_path):
    """The command and the grandchild's PID file; kills a surviving grandchild afterwards."""
    pid_file = tmp_path / "grandchild.pid"
    yield orphan_cmd(pid_file), pid_file
    pid = read_pid(pid_file, wait_s=0.1)
    if pid and psutil.pid_exists(pid):
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass


# --------------------------------------------------------------------------- the two harness runners
@windows_only
def test_run_captured_leaves_no_grandchild_after_the_child_exited(orphan, monkeypatch):
    import test_pipeline

    monkeypatch.setattr(test_pipeline, "DRAIN_TIMEOUT_S", 2)
    cmd, pid_file = orphan
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        test_pipeline.run_captured(cmd, timeout=3)
    grandchild = read_pid(pid_file)
    assert grandchild is not None, "the grandchild never started"
    assert gone(grandchild), "the grandchild survived the timeout kill"
    assert time.monotonic() - started < 20


@windows_only
def test_scan_bench_run_leaves_no_grandchild_after_the_child_exited(orphan, monkeypatch):
    import scan_bench

    monkeypatch.setattr(scan_bench, "DRAIN_TIMEOUT_S", 2)
    cmd, pid_file = orphan
    result = scan_bench.run_with_tree_kill(cmd, timeout=3)
    assert result.timed_out is True
    grandchild = read_pid(pid_file)
    assert grandchild is not None, "the grandchild never started"
    assert gone(grandchild), "the grandchild survived the timeout kill"
    assert "child done" in result.stdout  # the drain still returns what the child wrote


@windows_only
def test_a_run_that_finishes_is_not_killed(tmp_path):
    import test_pipeline

    result = test_pipeline.run_captured([sys.executable, "-c", "print('hello')"], timeout=30)
    assert result.returncode == 0 and result.stdout.strip() == "hello"


# --------------------------------------------------------------------------- the shared helper
def test_both_runners_share_one_tree_kill():
    import proc_tree
    import scan_bench
    import test_pipeline

    assert test_pipeline._kill_process_tree is proc_tree.kill_process_tree
    assert scan_bench._kill_process_tree is proc_tree.kill_process_tree


@windows_only
def test_the_pid_walk_cannot_reach_the_grandchild_but_the_job_can(orphan):
    """Why the job is needed: after the child exits, the old kill misses the grandchild."""
    import proc_tree

    cmd, pid_file = orphan
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    job = proc_tree.ProcessJob.attach(proc)
    try:
        assert job.attached
        proc.wait(timeout=20)
        grandchild = read_pid(pid_file)
        assert grandchild is not None and psutil.pid_exists(grandchild)
        proc_tree.kill_process_tree(proc.pid)  # the child is gone: nothing to walk from
        time.sleep(0.5)
        assert psutil.pid_exists(grandchild)
        assert job.terminate() is True
        assert gone(grandchild)
    finally:
        job.close()
        for stream in (proc.stdout, proc.stderr):
            stream.close()


def test_a_job_needs_a_process_this_code_started():
    """A stand-in (the scan-bench tests' fake Popen) has no handle: nothing is attached, and nothing can
    be terminated by mistake, whatever its pid."""
    import proc_tree

    class Fake:
        pid = 4321

    job = proc_tree.ProcessJob.attach(Fake())
    assert job.attached is False
    assert job.terminate() is False
    job.close()
    job.close()  # closing twice is harmless


def test_no_job_off_windows(monkeypatch):
    """A real child, which would join a job on Windows, gets none when the platform has no Job Objects."""
    import proc_tree

    monkeypatch.setattr(proc_tree, "_IS_WINDOWS", False)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        job = proc_tree.ProcessJob.attach(proc)
        assert job.attached is False and job.terminate() is False
        assert proc.poll() is None  # untouched
    finally:
        proc.kill()
        proc.wait(timeout=20)


@windows_only
def test_a_job_that_cannot_be_assigned_falls_back_to_the_pid_walk():
    """An exited child cannot join a job; the caller then relies on the PID walk, as before."""
    import proc_tree

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=20)
    job = proc_tree.ProcessJob.attach(proc)
    try:
        assert job.attached is False and job.terminate() is False
    finally:
        job.close()


# --------------------------------------------------------------------------- kill on close (EB-392, local todo 002)
# A scan-bench run that dies (killed, crashed, Ctrl-C) must not leave a conversion writing into its run folder:
# a later `run --resume` would start the same book again beside it. Its jobs kill everything in them when the
# last handle closes, which Windows does for a process that dies however it dies.

def sleeper_cmd(child_pid: Path, grandchild_pid: Path) -> list[str]:
    """A child that starts a grandchild (no pipes of ours), records both PIDs and sleeps."""
    grandchild = f"import os, time; open({str(grandchild_pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    child = ("import os, subprocess, sys, time; "
             f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], stdout=subprocess.DEVNULL, "
             "stderr=subprocess.DEVNULL); "
             f"open({str(child_pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)")
    return [sys.executable, "-c", child]


def kill_if_alive(*pids):
    for pid in pids:
        if pid and psutil.pid_exists(pid):
            try:
                psutil.Process(pid).kill()
            except psutil.Error:
                pass


@windows_only
def test_a_scan_bench_run_that_dies_takes_its_conversion_with_it(tmp_path):
    """The todo 002 case: the parent dies mid-conversion; nothing it started is left running."""
    child_pid, grandchild_pid = tmp_path / "child.pid", tmp_path / "grandchild.pid"
    parent_script = tmp_path / "parent.py"
    parent_script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'tools')!r})\n"
        "import scan_bench\n"
        f"scan_bench.run_with_tree_kill({sleeper_cmd(child_pid, grandchild_pid)!r}, timeout=120)\n",
        encoding="utf-8",
    )
    parent = subprocess.Popen([sys.executable, str(parent_script)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    child = grandchild = None
    try:
        child, grandchild = read_pid(child_pid, 60), read_pid(grandchild_pid, 60)
        assert child and grandchild, "the conversion stand-in never started"
        parent.kill()  # TerminateProcess: no cleanup code of the parent runs
        parent.wait(timeout=20)
        assert gone(child), "the child outlived the run that started it"
        assert gone(grandchild), "the grandchild outlived the run that started it"
    finally:
        kill_if_alive(child, grandchild)
        if parent.poll() is None:
            parent.kill()


@windows_only
def test_a_finished_scan_bench_run_leaves_nothing_behind(tmp_path):
    """A grandchild that holds none of our pipes does not hold up the run, and does not outlive it."""
    import scan_bench

    pid_file = tmp_path / "grandchild.pid"
    grandchild = f"import os, time; open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    child = ("import os, subprocess, sys, time; "
             f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], stdout=subprocess.DEVNULL, "
             "stderr=subprocess.DEVNULL); "
             f"deadline = time.monotonic() + 30\n"
             f"while not os.path.exists({str(pid_file)!r}) and time.monotonic() < deadline: time.sleep(0.05)\n"
             "print('child done', flush=True)")
    started = time.monotonic()
    pid = None
    try:
        result = scan_bench.run_with_tree_kill([sys.executable, "-c", child], timeout=60)
        pid = read_pid(pid_file)
        assert result.timed_out is False and result.returncode == 0
        assert "child done" in result.stdout
        assert pid is not None, "the grandchild never started"
        assert gone(pid), "the grandchild outlived the finished run"
        assert time.monotonic() - started < 30
    finally:
        kill_if_alive(pid)


@windows_only
def test_closing_a_kill_on_close_job_kills_its_processes(tmp_path):
    import proc_tree

    child_pid, grandchild_pid = tmp_path / "child.pid", tmp_path / "grandchild.pid"
    proc = subprocess.Popen(sleeper_cmd(child_pid, grandchild_pid))
    grandchild = None
    try:
        job = proc_tree.ProcessJob.attach(proc, kill_on_close=True)
        assert job.attached and job.kills_on_close
        grandchild = read_pid(grandchild_pid, 60)
        assert grandchild is not None
        job.close()
        proc.wait(timeout=20)
        assert gone(grandchild)
    finally:
        kill_if_alive(grandchild)
        if proc.poll() is None:
            proc.kill()


@windows_only
def test_closing_a_plain_job_leaves_its_processes_alone():
    """test_pipeline's jobs are plain: a run that finishes is left exactly as before EB-418."""
    import proc_tree

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        job = proc_tree.ProcessJob.attach(proc)
        assert job.attached and job.kills_on_close is False
        job.close()
        time.sleep(0.5)
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=20)


@windows_only
def test_a_job_whose_limit_cannot_be_set_still_terminates_and_says_so(monkeypatch, caplog):
    import proc_tree

    monkeypatch.setattr(proc_tree, "_set_kill_on_close", lambda job: False)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with caplog.at_level("WARNING", logger="proc_tree"):
            job = proc_tree.ProcessJob.attach(proc, kill_on_close=True)
        assert job.attached and job.kills_on_close is False
        assert any("keeps running" in r.getMessage() for r in caplog.records)
        job.close()
        assert proc.poll() is None  # no kill on close was set
        assert proc_tree.ProcessJob.attach(proc).terminate() is True
        proc.wait(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()


def test_a_stand_in_gets_no_kill_on_close_and_no_warning(caplog):
    """The scan-bench tests' fake Popen has no handle: nothing to tie, nothing to warn about."""
    import proc_tree

    class Fake:
        pid = 4321

    with caplog.at_level("WARNING", logger="proc_tree"):
        job = proc_tree.ProcessJob.attach(Fake(), kill_on_close=True)
    assert job.attached is False and job.kills_on_close is False
    assert not caplog.records
