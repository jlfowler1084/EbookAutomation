"""EB-403 hands-off guard: EA never starts, stops or repairs the Spark tunnel or parks a machine.

The only SecondBrain script EA may run is the read-only ``Test-PilotTunnel.ps1``. No file under
``tools/``, ``module/`` or ``scripts/`` may name a lifecycle entry point.
"""
from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ("tools", "module", "scripts")
FORBIDDEN = (
    re.compile(r"\b(Start|Stop)-PilotTunnel\b"),
    re.compile(r"Ensure-SparkOperatorTunnel"),
    re.compile(r"Invoke-SparkLLMStack"),
    re.compile(r"\b(Invoke-)?(Un)?[Pp]ark(Spark|Blackwell|Tier)\w*"),
)
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".pytest_cache"}


def scan_for_lifecycle_calls(roots: list[Path]) -> list[tuple[str, int, str]]:
    """Return ``(file, line number, matched text)`` for every forbidden name in any text file under ``roots``."""
    hits: list[tuple[str, int, str]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or SKIP_DIRS.intersection(path.parts):
                continue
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
    hits = scan_for_lifecycle_calls([REPO / d for d in SCANNED_DIRS])
    assert hits == [], f"EA code must not name tunnel/park lifecycle entry points: {hits}"


def test_scanner_flags_a_planted_call(tmp_path):
    scratch = tmp_path / "tools"
    scratch.mkdir()
    (scratch / "module_copy.ps1").write_text("function X { Start-PilotTunnel -Force }\n", encoding="utf-8")
    hits = scan_for_lifecycle_calls([scratch])
    assert [h[2] for h in hits] == ["Start-PilotTunnel"]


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
