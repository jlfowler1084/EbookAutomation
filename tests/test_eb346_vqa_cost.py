"""EB-346: batch QA reads the VQA cost from the report's token_usage block."""
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import batch_qa  # noqa: E402


def _run_with_report(tmp_path, name, report):
    """Run run_visual_qa_for_book with a fake VQA step that wrote `report`."""
    kfx = tmp_path / f"{name}.kfx"
    kfx.write_bytes(b"x")
    (tmp_path / f"{name}_visual_qa_report.json").write_text(
        json.dumps(report), encoding="utf-8")
    with mock.patch.object(
            batch_qa.subprocess, "run",
            return_value=mock.Mock(returncode=0, stdout="", stderr="")):
        return batch_qa.run_visual_qa_for_book(str(kfx))


def test_total_estimated_cost_is_read(tmp_path):
    report = {"overall_score": 90, "token_usage": {"total_estimated_cost_usd": 0.42}}
    score, _cats, cost, _dur = _run_with_report(tmp_path, "a", report)
    assert score == 90
    assert cost == 0.42


def test_legacy_estimated_cost_is_read(tmp_path):
    report = {"overall_score": 90, "token_usage": {"estimated_cost_usd": 0.10}}
    assert _run_with_report(tmp_path, "a", report)[2] == 0.10


def test_total_wins_over_estimated(tmp_path):
    report = {"overall_score": 90, "token_usage": {
        "estimated_cost_usd": 0.30, "total_estimated_cost_usd": 0.42}}
    assert _run_with_report(tmp_path, "a", report)[2] == 0.42


def test_local_provider_zero_cost(tmp_path):
    report = {"overall_score": 90, "token_usage": {
        "estimated_cost_usd": 0.0, "total_estimated_cost_usd": 0.0}}
    assert _run_with_report(tmp_path, "a", report)[2] == 0.0


def test_no_token_usage_block_is_zero(tmp_path):
    cost = _run_with_report(tmp_path, "a", {"overall_score": 90})[2]
    assert cost == 0


@pytest.mark.parametrize("usage", [None, [], "x", {"total_estimated_cost_usd": None},
                                   {"total_estimated_cost_usd": "0.5"}])
def test_malformed_token_usage_is_zero(usage):
    assert batch_qa.vqa_report_cost({"token_usage": usage}) == 0


def test_batch_cost_and_total_follow_the_report(tmp_path):
    """Two books each costing 0.25: book cost 0.25, batch total 0.50."""
    report = {"overall_score": 90, "token_usage": {"total_estimated_cost_usd": 0.25}}
    diagnostics = []
    for name in ("one", "two"):
        _score, _cats, cost, _dur = _run_with_report(tmp_path, name, report)
        diag = {"overall_status": "PASS", "visual_qa": {}}
        diag["visual_qa"]["api_cost_usd"] = round(cost, 4)  # as collect_diagnostics does
        diagnostics.append(diag)

    assert [d["visual_qa"]["api_cost_usd"] for d in diagnostics] == [0.25, 0.25]
    summed = round(sum(d["visual_qa"]["api_cost_usd"] for d in diagnostics), 4)
    assert summed == 0.50
