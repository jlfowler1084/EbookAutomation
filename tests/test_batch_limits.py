"""EB-510: batch jobs leave RAM and CPU to the local Flash model (tools/batch_limits.py and the two places that use it).

Real process priorities are read, of this process and of children it starts; no voice model and no real book is touched.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import batch_limits as bl  # noqa: E402
import hidden_layer_bench as hlb  # noqa: E402
import kokoro_synth as ks  # noqa: E402

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="priority classes are a Windows setting")
NORMAL, BELOW_NORMAL, IDLE = 0x20, 0x4000, 0x40
CHILD = "import sys; sys.path.insert(0, sys.argv[1]); import batch_limits; print(batch_limits.priority_class())"


def child_priority() -> int:
    """The priority class of a process started now, as the process itself sees it."""
    done = subprocess.run([sys.executable, "-c", CHILD, str(TOOLS)], capture_output=True, text=True, check=True, timeout=60)
    return int(done.stdout)


@pytest.fixture
def at_normal():
    """Start from normal priority, whatever the test run itself was given, and put that back."""
    before = bl.priority_class()
    bl.set_priority_class(NORMAL)
    yield
    bl.set_priority_class(before)


# =========================================================================== how many workers
@pytest.mark.parametrize(("free_gb", "workers"), [
    (75.0, 8), (32.0, 8), (31.9, 7), (22.0, 3), (18.0, 1), (17.9, 1), (7.0, 1), (0.0, 1), (None, 8)])
def test_the_limit_follows_free_ram(free_gb, workers, monkeypatch):
    monkeypatch.setattr(bl, "free_ram_gb", lambda: free_gb)
    assert bl.worker_limit() == workers
    assert free_gb is None or bl.worker_limit(free_gb) == workers


@windows_only
def test_free_ram_is_read_from_the_machine():
    free = bl.free_ram_gb()
    assert free is not None and 0 < free < 4096


@pytest.mark.parametrize(("free_gb", "argv", "workers"), [
    (75.0, [], 8), (20.0, [], 2), (20.0, ["--workers", "12"], 12), (75.0, ["--workers", "0"], 0)])
def test_the_bench_takes_its_workers_from_free_ram(free_gb, argv, workers, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(bl, "free_ram_gb", lambda: free_gb)
    monkeypatch.setattr(hlb, "build_pool", lambda paths, used, deps, n: asked.append(n) or [])
    monkeypatch.setattr(hlb.tlb, "_main_tree_only", lambda deps: None)
    used = tmp_path / "used.json"
    used.write_text("[]", encoding="utf-8")
    code = hlb.main(["--work-dir", str(tmp_path / "work"), "pool", "--library-root", str(tmp_path), "--used", str(used), *argv])
    assert (code, asked) == (0, [workers])


# =========================================================================== CPU priority
@windows_only
def test_a_block_runs_below_normal_with_its_children_and_then_as_before(at_normal):
    with bl.below_normal_priority():
        assert (bl.priority_class(), child_priority()) == (BELOW_NORMAL, BELOW_NORMAL)
    assert (bl.priority_class(), child_priority()) == (NORMAL, NORMAL)


@windows_only
def test_the_priority_comes_back_after_an_error(at_normal):
    with pytest.raises(RuntimeError), bl.below_normal_priority():
        raise RuntimeError
    assert bl.priority_class() == NORMAL


@windows_only
def test_a_process_that_is_already_lower_is_left_alone(at_normal):
    bl.set_priority_class(IDLE)
    with bl.below_normal_priority():
        assert bl.priority_class() == IDLE
    assert bl.priority_class() == IDLE


def test_nothing_happens_where_there_are_no_priority_classes(monkeypatch):
    monkeypatch.setattr(bl, "_IS_WINDOWS", False)
    assert bl.priority_class() is None and bl.free_ram_gb() is None
    with bl.below_normal_priority():
        pass


@windows_only
def test_a_render_and_its_children_run_below_normal(at_normal, tmp_path):
    seen = []

    class Voice:
        class tokenizer:  # noqa: N801 - the attribute kokoro-onnx has
            @staticmethod
            def phonemize(text, lang="en-us", norm=True):
                return text

        def create(self, text, voice, speed=1.0, lang="en-us"):
            seen.append((bl.priority_class(), child_priority()))
            return np.full(2400, 0.3, dtype=np.float32), 24000

    script = tmp_path / "Book_balabolka.txt"
    script.write_text("CHAPTER ONE\n\nOne short paragraph.\n", encoding="utf-8")
    assert ks.render_book(Voice(), script, tmp_path / "out", "af_heart", 1.0) == 0
    assert seen and set(seen) == {(BELOW_NORMAL, BELOW_NORMAL)}
    assert bl.priority_class() == NORMAL


@windows_only
def test_the_bench_starts_its_workers_below_normal(at_normal, monkeypatch):
    seen = []

    class Pool:
        def __init__(self, workers):
            seen.append(bl.priority_class())

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def map(self, function, paths, chunksize=1):
            seen.append(bl.priority_class())
            return []

    monkeypatch.setattr(hlb, "ProcessPoolExecutor", Pool)
    assert hlb.build_pool([], set(), None, 4) == []
    assert seen == [BELOW_NORMAL, BELOW_NORMAL] and bl.priority_class() == NORMAL


@windows_only
def test_a_single_conversion_keeps_normal_priority(tmp_path):
    psutil = pytest.importorskip("psutil")
    pymupdf = pytest.importorskip("pymupdf")
    with pymupdf.open() as doc:
        for number in range(6):
            doc.new_page().insert_text((72, 72), f"Page {number}. A line of plain text for the extractor.")
        doc.save(tmp_path / "book.pdf")
    job = subprocess.Popen([sys.executable, str(TOOLS / "extract_tts_text.py"), "--input", str(tmp_path / "book.pdf"),
                            "--output-dir", str(tmp_path), "--no-ocr", "--no-cache", "--quiet"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NORMAL)
    seen = set()
    while job.poll() is None:
        try:
            seen.add(int(psutil.Process(job.pid).nice()))
        except psutil.NoSuchProcess:
            break
        try:
            job.wait(0.02)
        except subprocess.TimeoutExpired:
            pass
    assert job.wait(60) == 0 and seen == {NORMAL}
