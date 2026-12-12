"""EB-403 hands-off guard: EA never starts, stops or repairs the Spark tunnel or parks a machine.

The only SecondBrain script EA may run is the read-only ``Test-PilotTunnel.ps1``. No file under
``tools/``, ``module/`` or ``scripts/`` may name a lifecycle entry point.
"""
from __future__ import annotations

import re
import socket
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ("tools", "module", "scripts")
FORBIDDEN = (
    re.compile(r"\b(Start|Stop)-PilotTunnel\b", re.IGNORECASE),
    re.compile(r"Ensure-SparkOperatorTunnel", re.IGNORECASE),
    re.compile(r"Invoke-SparkLLMStack", re.IGNORECASE),
    re.compile(r"\b(Invoke-)?(Un)?[Pp]ark(Spark|Blackwell|Tier)\w*", re.IGNORECASE),
)
TRACKED_SUFFIXES = (".py", ".ps1", ".psm1", ".psd1")
EXCLUDED_TOP_DIRS = ("tests", "docs")


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


def tracked_code_files() -> list[Path]:
    """Every git-tracked .py/.ps1/.psm1/.psd1 file outside tests/ and docs/ (falls back to a directory scan)."""
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, timeout=60, check=True).stdout
        names = [n for n in out.decode("utf-8", errors="replace").split("\0") if n]
    except (OSError, subprocess.SubprocessError):
        names = [str(p.relative_to(REPO)) for p in REPO.rglob("*") if p.is_file() and not SKIP_DIRS.intersection(p.parts)]
    files = []
    for name in names:
        rel = Path(name)
        if rel.suffix.lower() not in TRACKED_SUFFIXES or (rel.parts and rel.parts[0] in EXCLUDED_TOP_DIRS):
            continue
        path = REPO / rel
        if path.is_file():
            files.append(path)
    return files
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache"}


def scan_for_lifecycle_calls(roots: list[Path], files: list[Path] | None = None) -> list[tuple[str, int, str]]:
    """Return ``(file, line number, matched text)`` for every forbidden name in any text file under ``roots``
    plus the explicit ``files``."""
    hits: list[tuple[str, int, str]] = []
    candidates: list[Path] = []
    for root in roots:
        if root.is_dir():
            candidates.extend(sorted(root.rglob("*")))
    candidates.extend(files or [])
    seen: set[Path] = set()
    for path in candidates:
        if path in seen or not path.is_file() or SKIP_DIRS.intersection(path.parts):
            continue
        seen.add(path)
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:8192]:  # binary
            continue
        text = raw.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for pattern in FORBIDDEN:
                match = pattern.search(line)
                if match:
                    hits.append((str(path), lineno, match.group(0)))
    return hits


def test_no_lifecycle_entry_points_in_repo_code():
    hits = scan_for_lifecycle_calls([REPO / d for d in SCANNED_DIRS], tracked_code_files())
    assert hits == [], f"EA code must not name tunnel/park lifecycle entry points: {hits}"


def test_scanner_flags_a_planted_call(tmp_path):
    scratch = tmp_path / "tools"
    scratch.mkdir()
    (scratch / "module_copy.ps1").write_text("function X { Start-PilotTunnel -Force }\n", encoding="utf-8")
    hits = scan_for_lifecycle_calls([scratch])
    assert [h[2] for h in hits] == ["Start-PilotTunnel"]


def test_scanner_flags_a_lower_case_variant(tmp_path):
    (tmp_path / "x.ps1").write_text("function X { start-pilottunnel }\n", encoding="utf-8")
    assert [h[2] for h in scan_for_lifecycle_calls([tmp_path])] == ["start-pilottunnel"]


def test_scanner_flags_each_forbidden_name(tmp_path):
    names = ["Stop-PilotTunnel", "Ensure-SparkOperatorTunnel", "Invoke-SparkLLMStack", "Invoke-ParkSpark",
             "UnparkBlackwell", "parkTier"]
    for i, name in enumerate(names):
        (tmp_path / f"f{i}.py").write_text(f"x = '{name}'\n", encoding="utf-8")
    hits = scan_for_lifecycle_calls([tmp_path])
    assert len(hits) == len(names)


def test_scanner_allows_the_read_only_check_and_skips_binary(tmp_path):
    (tmp_path / "ok.py").write_text("script = 'Test-PilotTunnel.ps1'\n", encoding="utf-8")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01Start-PilotTunnel\x00")
    assert scan_for_lifecycle_calls([tmp_path]) == []
