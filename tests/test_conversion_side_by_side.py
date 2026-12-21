"""EB-406 Unit 7: the conversion side-by-side (tools/conversion_side_by_side.py).

No real servers, no real extraction, no real pwsh: the child runner, the identity reader and the PDF text
reader are fakes (see ``FakeWorld``). The socket guard makes any accidental network access fail loudly.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import conversion_side_by_side as sbs  # noqa: E402
import llm_calllog  # noqa: E402
from llm_targets.identity import TargetConfig, TargetIdentity  # noqa: E402
from llm_targets.pins import CLOUD_PIN_VARS, TEXT_PIN_VARS, VISION_PIN_VARS  # noqa: E402

SECRET = "ZQXHEADINGTEXT7731"
RUN_ID = "u20261212-120000-deadbeef"


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


# --------------------------------------------------------------------------- fixtures
TARGETS = {
    "blackwell": TargetConfig("blackwell", "http://localhost:8000/v1", "sb-chat", props_url="http://localhost:8082/props",
                              timeouts={"text": 120}),
    "spark": TargetConfig("spark", "http://127.0.0.1:13000/v1", "sb-flash-unc", status_url="http://127.0.0.1:13000/tier-status",
                          timeouts={"text": 300}),
}
BASELINES = {
    "__metadata__": {"x": 1}, "__known_issues__": [],
    "Alpha Book": {"pdf_pattern": "*Alpha*"},
    "Beta Book": {"pdf_pattern": "*Beta*"},
}
NOW = datetime(2026, 12, 12, 20, 0, 0, tzinfo=timezone.utc)


def html_of(headings, paras=3) -> str:
    body = "".join(f'<h{lv} id="heading_{i}_x">{tx}</h{lv}>\n' for i, (lv, tx) in enumerate(headings))
    return "<html><body>" + body + "<p>one</p>" * paras + "</body></html>"


def log_of(sub=None, rejoin=None, quality=None, fixes=None) -> str:
    lines = ["extracting..."]
    if sub is not None:
        lines.append(f"  AI Sub-headings: {sub}/{sub + 4} headings promoted to h3 (4 skipped)")
    if rejoin is not None:
        lines.append(f"  AI Rejoin: {rejoin}/{rejoin + 1} fragments rejoined (1 skipped)")
    if quality is not None:
        lines.append(f"  AI Quality Pass: original score 88/100, {quality} issue(s)")
    if fixes is not None:
        lines.append(f"  Phase 2 sample fixes: {fixes} applied, 0 flagged for review")
    return "\n".join(lines)


def sig(headings, *, chapters=None, sub=None, rejoin=None, quality=None, fixes=None, paras=3) -> dict:
    ch = {"status": "returned", "items": chapters} if chapters is not None else {"status": "null", "items": []}
    return sbs.build_signals(html_of(headings, paras), log_of(sub, rejoin, quality, fixes), ch)


BASE_HEADINGS = [(1, "Part One"), (2, "Chapter A"), (2, "Chapter B")]


def runs_of(b1, b2, s1, s2) -> dict:
    return {"blackwell-1": b1, "blackwell-2": b2, "spark-1": s1, "spark-2": s2}


# --------------------------------------------------------------------------- log and html parsing
def test_ai_pass_formats_are_parsed():
    counts = sbs.parse_ai_counts(log_of(sub=7, rejoin=12, quality=5, fixes=3))
    assert counts["ai_subheadings"] == 7 and counts["ai_subheadings_candidates"] == 11
    assert counts["ai_rejoin"] == 12 and counts["ai_rejoin_candidates"] == 13
    assert counts["ai_quality_issues"] == 5 and counts["ai_quality_score"] == 88
    assert counts["ai_sample_fixes"] == 3


def test_a_pass_that_did_not_run_is_absent_not_zero():
    counts = sbs.parse_ai_counts("AI Sub-headings: skipped (book has PDF bookmarks)\nnothing else")
    assert all(counts[k] is None for k in ("ai_subheadings", "ai_rejoin", "ai_quality_issues", "ai_sample_fixes"))
    assert sbs.parse_ai_counts(log_of(sub=0))["ai_subheadings"] == 0  # a pass that applied nothing is 0


def test_the_last_log_line_wins():
    log = log_of(rejoin=2) + "\n" + log_of(rejoin=9)
    assert sbs.parse_ai_counts(log)["ai_rejoin"] == 9


def test_headings_use_the_baseline_regex_and_strip_inner_tags():
    html = ('<h1 id="heading_0_a">The <em>Start</em>  here</h1><h3>Sub  part</h3><h4>no</h4>'
            '<h2 class="x">Two</h2><h2>split\nacross lines</h2><p>x</p><p class="y">y</p><pre>z</pre>')
    s = sbs.build_signals(html, "", None)
    # Same regex as test_pipeline.extract_baseline_from_html: a heading spanning lines is not matched.
    assert s["headings"] == [[1, "The Start here"], [3, "Sub part"], [2, "Two"]]
    assert s["toc_entries"] == len(s["headings"])
    assert s["paragraphs"] == 2  # <p> and <p class>, not <pre>
    assert s["chapters"]["status"] == "skipped"


def test_epub_chapter_detection_rule_mirrors_convert_to_kindle():
    five = "".join(f"<h1>Chapter {i}</h1>" for i in range(5))
    assert not sbs.epub_needs_chapter_detection(five)
    assert sbs.epub_needs_chapter_detection(five.replace("Chapter 4", "notes"))  # back matter does not count


# --------------------------------------------------------------------------- comparison
def test_identical_runs_have_zero_differences_and_no_flag():
    s = sig(BASE_HEADINGS, chapters=[[1, "Part One"]], sub=5, rejoin=4)
    cmp = sbs.compare_book(runs_of(s, s, s, s))
    assert not cmp["flagged"] and cmp["flag_reasons"] == []
    assert cmp["noise_floor"] == {"blackwell": [], "spark": []}
    assert cmp["heading_differences"] == [] and cmp["cross_machine"] == {}


def test_a_renamed_heading_is_one_difference_with_both_texts_and_flags():
    b = sig(BASE_HEADINGS)
    s = sig([(1, "Part One"), (2, SECRET), (2, "Chapter B")])
    cmp = sbs.compare_book(runs_of(b, b, s, s))
    assert cmp["flagged"] and cmp["flag_reasons"] == [sbs.HEADING_FEATURE]
    assert len(cmp["heading_differences"]) == 1
    d = cmp["heading_differences"][0]
    assert d["kind"] == "changed" and d["what"] == "text"
    assert d["blackwell"] == [2, "Chapter A"] and d["spark"] == [2, SECRET]
    assert d["blackwell_pos"] == 2 and d["spark_pos"] == 2


def test_a_level_change_is_reported_as_a_level_difference():
    b = sig(BASE_HEADINGS)
    s = sig([(1, "Part One"), (3, "Chapter A"), (2, "Chapter B")])
    d = sbs.compare_book(runs_of(b, b, s, s))["heading_differences"][0]
    assert d["what"] == "level"


def test_a_difference_within_the_blackwells_own_run_to_run_difference_is_noise():
    b1 = sig(BASE_HEADINGS)
    b2 = sig([(1, "Part One"), (2, "Chapter A"), (2, "Chapter B"), (2, "Chapter C")])  # Blackwell disagrees with itself
    s = sig([(1, "Part One"), (2, "Chapter A"), (2, "Chapter B"), (2, SECRET)])  # one item off each: within it
    cmp = sbs.compare_book(runs_of(b1, b2, s, s))
    assert not cmp["flagged"]
    assert sbs.HEADING_FEATURE in cmp["within_blackwell_noise"]
    assert cmp["heading_differences"] == []
    assert sbs.HEADING_FEATURE in cmp["noise_floor"]["blackwell"]


def test_a_spark_difference_beyond_the_blackwells_own_wobble_still_flags():
    # One Blackwell heading wobbles between runs; the Spark loses two headings and renames one. That is
    # farther from each Blackwell run than they are from each other, so it is not noise (review finding).
    b1 = sig(BASE_HEADINGS)
    b2 = sig([(1, "Part One"), (2, "Chapter A"), (2, "Chapter B"), (2, "Chapter C")])
    s = sig([(1, "Part One"), (2, SECRET)])
    cmp = sbs.compare_book(runs_of(b1, b2, s, s))
    assert cmp["flagged"] and sbs.HEADING_FEATURE in cmp["flag_reasons"]
    assert cmp["cross_machine"][sbs.HEADING_FEATURE]["blackwell_runs_agree"] is False
    assert sbs.HEADING_FEATURE not in cmp["within_blackwell_noise"]
    assert cmp["heading_differences"]


def test_a_chapter_list_the_spark_drops_flags_even_when_the_blackwell_lists_differ():
    b1 = sig(BASE_HEADINGS, chapters=[[1, "P"], [2, "C"]])
    b2 = sig(BASE_HEADINGS, chapters=[[1, "P"], [2, "C"], [2, "D"]])
    s = sig(BASE_HEADINGS, chapters=None)
    assert sbs.compare_book(runs_of(b1, b2, s, s))["flag_reasons"] == [sbs.CHAPTER_FEATURE]
    # but a Blackwell that itself sometimes returns no list makes the list noise
    b3 = sig(BASE_HEADINGS, chapters=None)
    assert not sbs.compare_book(runs_of(b1, b3, s, s))["flagged"]


def test_a_spark_run_must_differ_from_both_blackwell_runs():
    # Spark run 1 matches Blackwell, run 2 differs: "a Spark run differs from both Blackwell runs" holds for run 2.
    b = sig(BASE_HEADINGS)
    s2 = sig(BASE_HEADINGS[:2])
    cmp = sbs.compare_book(runs_of(b, b, b, s2))
    assert cmp["flagged"]
    assert cmp["noise_floor"]["spark"] == [sbs.HEADING_FEATURE, sbs.TOC_FEATURE]


def test_toc_entry_count_and_chapter_list_flag():
    b = sig(BASE_HEADINGS, chapters=[[1, "P"], [2, "C"]])
    s = sig(BASE_HEADINGS, chapters=[[1, "P"], [2, "C"], [2, "D"]])
    cmp = sbs.compare_book(runs_of(b, b, s, s))
    assert cmp["flag_reasons"] == [sbs.CHAPTER_FEATURE]
    assert [d["kind"] for d in cmp["chapter_differences"]] == ["only_spark"]
    t = sig(BASE_HEADINGS + [(2, "Extra")], chapters=[[1, "P"], [2, "C"]])
    assert sbs.TOC_FEATURE in sbs.compare_book(runs_of(b, b, t, t))["flag_reasons"]


def test_chapter_list_null_on_both_sides_is_not_a_difference():
    b = sig(BASE_HEADINGS, chapters=None)
    assert not sbs.compare_book(runs_of(b, b, b, b))["flagged"]
    s = sig(BASE_HEADINGS, chapters=[[1, "P"]])
    assert sbs.compare_book(runs_of(b, b, s, s))["flag_reasons"] == [sbs.CHAPTER_FEATURE]


@pytest.mark.parametrize("base,spark,flagged", [
    (5, 7, False),    # off by 2 on a base of 5
    (5, 8, True),     # off by 3
    (5, 2, True),     # downwards too
    (5, 3, False),
    (40, 48, False),  # 20% of 40 is 8: not more than
    (40, 49, True),
    (40, 32, False),
    (40, 31, True),
    (0, 2, False),    # floor of 2
    (0, 3, True),
])
def test_ai_count_tolerance_is_max_2_or_20_percent(base, spark, flagged):
    b, s = sig(BASE_HEADINGS, rejoin=base), sig(BASE_HEADINGS, rejoin=spark)
    cmp = sbs.compare_book(runs_of(b, b, s, s))
    assert cmp["flagged"] is flagged
    assert (cmp["flag_reasons"] == ["ai_rejoin"]) is flagged


def test_a_pass_present_on_one_machine_only_flags():
    b, s = sig(BASE_HEADINGS, sub=3), sig(BASE_HEADINGS)
    assert sbs.compare_book(runs_of(b, b, s, s))["flag_reasons"] == ["ai_subheadings"]


def test_blackwell_counts_that_disagree_set_the_noise_for_that_pass():
    b1, b2 = sig(BASE_HEADINGS, rejoin=10), sig(BASE_HEADINGS, rejoin=20)
    within = sig(BASE_HEADINGS, rejoin=25)  # 5 from the nearer Blackwell run; they are 10 apart
    cmp = sbs.compare_book(runs_of(b1, b2, within, within))
    assert not cmp["flagged"] and "ai_rejoin" in cmp["within_blackwell_noise"]
    beyond = sig(BASE_HEADINGS, rejoin=40)  # 20 from the nearer one: beyond the Blackwell's own difference
    cmp = sbs.compare_book(runs_of(b1, b2, beyond, beyond))
    assert cmp["flag_reasons"] == ["ai_rejoin"]
    assert cmp["count_differences"]["ai_rejoin"] == {"blackwell": [10, 20], "spark": [40, 40]}


# --------------------------------------------------------------------------- environment and commands
def test_arm_env_pins_every_other_routing_variable(monkeypatch):
    base = {name: "leaked" for name in (*TEXT_PIN_VARS, *VISION_PIN_VARS, *CLOUD_PIN_VARS)}
    base["PATH"] = "keep"
    spark = sbs.arm_env("spark", TARGETS["spark"], base)
    assert spark["LOCAL_LLM_TEXT_BASE_URL"] == "http://127.0.0.1:13000/v1"
    assert spark["LOCAL_LLM_TEXT_MODEL"] == "sb-flash-unc"
    assert spark["LOCAL_LLM_TEXT_TIMEOUT_S"] == "300"
    bw = sbs.arm_env("blackwell", TARGETS["blackwell"], base)
    assert bw["LOCAL_LLM_TEXT_BASE_URL"] == "http://localhost:8000/v1" and bw["LOCAL_LLM_TEXT_MODEL"] == "sb-chat"
    for env in (spark, bw):
        assert env["EBOOK_LLM_JOB_KIND"] == "measurement" and env["PATH"] == "keep"
        for name in (*VISION_PIN_VARS, *CLOUD_PIN_VARS):
            assert env[name] == ""
    assert bw["LOCAL_LLM_TEXT_TIMEOUT_S"] == ""
    assert base["LOCAL_LLM_TEXT_BASE_URL"] == "leaked"  # the parent is untouched


def test_extraction_command_matches_test_pipeline_run_extraction(tmp_path, monkeypatch):
    import test_pipeline as tp

    seen = {}

    def fake_captured(cmd, timeout, env=None):
        seen.update(cmd=cmd, timeout=timeout)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(tp, "run_captured", fake_captured)
    monkeypatch.setattr(tp, "OUTPUT_DIR", tmp_path / "out")
    for name in ("a.pdf", "b.epub"):
        src = tmp_path / name
        src.write_bytes(b"x" * 10)
        tp.run_extraction(str(src), True, "t")
        mine = sbs.build_extraction_cmd(src, tmp_path / "out", "_test_t.txt")
        # the regression harness's command, plus --no-cache: every arm extracts fresh and stores nothing
        assert mine[:-1] == seen["cmd"] and mine[-1] == "--no-cache"
        assert sbs.extraction_timeout(src) == seen["timeout"]
    big = tmp_path / "big.pdf"
    with open(big, "wb") as fh:
        fh.truncate(60 * 1024 * 1024)
    tp.run_extraction(str(big), True, "t")
    assert sbs.extraction_timeout(big) == seen["timeout"] == 900 + 40 * 15


def test_chapter_command_is_an_argument_list_with_the_path_as_one_item(tmp_path):
    book = tmp_path / "evil; Remove-Item $x & 'quote.pdf"
    cmd = sbs.build_chapter_cmd("pwsh", tmp_path / "s.ps1", Path("m.psd1"), tmp_path / "t.txt", book, tmp_path / "o.json")
    assert cmd[:3] == ["pwsh", "-NoProfile", "-NonInteractive"]
    assert cmd[cmd.index("-InputFile") + 1] == str(book)
    assert "$InputFile" not in sbs.CHAPTER_SCRIPT.replace("[string]$InputFile", "").replace("-InputFile $InputFile", "")


def test_pass_two_input_mirrors_convert_to_kindle():
    assert sbs.chapter_input(True, "CLEAN", "RAW") == "RAW\n\n--- CLEANED BODY TEXT FOLLOWS ---\n\nCLEAN"
    assert sbs.chapter_input(True, "CLEAN", None) == "CLEAN"
    assert sbs.chapter_input(False, "CLEAN", "RAW") == "CLEAN"


# --------------------------------------------------------------------------- the fake world
class FakeWorld:
    """Fakes the child runner, the identity reader and the PDF reader for a whole run."""

    def __init__(self, tmp_path: Path, per_book=None):
        self.tmp = tmp_path
        self.calls: list[tuple[str, str, dict]] = []  # (kind, machine, env)
        self.reads: list[str] = []
        self.counts: dict[tuple[str, str], int] = {}
        self.fail: set[tuple[str, str, int, str]] = set()  # (book key, machine, n, kind)
        self.identities = {"blackwell": ("bwhash", None), "spark": ("sphash", RUN_ID)}
        self.change_on_read: dict[str, tuple[int, tuple[str, str | None]]] = {}
        self.unavailable: set[str] = set()
        self.reads_by_machine = {"blackwell": 0, "spark": 0}
        self.sources = {"Alpha Book": tmp_path / "alpha.pdf", "Beta Book": tmp_path / "beta.pdf"}
        for p in self.sources.values():
            p.write_bytes(b"%PDF")
        self.headings = {"blackwell": BASE_HEADINGS, "spark": BASE_HEADINGS}
        self.chapters = {"blackwell": [[1, "P"]], "spark": [[1, "P"]]}
        # The call log the chapter child writes, as Write-EbookLlmCall would: one line per attempt.
        self.call_log = tmp_path / "calls" / "llm-calls.jsonl"
        self.call_outcomes: dict[tuple[str, str, int], list[str]] = {}  # (book, machine, n) -> outcomes
        self.null_chapters: set[tuple[str, str, int]] = set()  # (book, machine, n): the answer was null

    def log_call(self, env, outcome: str, status=None) -> None:
        line = llm_calllog.build_line("chapter_structure", env["LOCAL_LLM_TEXT_BASE_URL"], outcome,
                                      1.0, 10, 5, status, env=env)
        llm_calllog.append_line(self.call_log, line)

    def machine_of(self, env) -> str:
        return "spark" if env["LOCAL_LLM_TEXT_MODEL"] == "sb-flash-unc" else "blackwell"

    def book_of(self, cmd) -> str:
        text = " ".join(cmd)
        return "Beta Book" if "beta" in text else "Alpha Book"

    def run_child(self, cmd, timeout, env):
        machine = self.machine_of(env)
        book = self.book_of(cmd)
        if cmd[0] == "pwsh":
            kind = "chapters"
        else:
            kind = "extraction"
        key = (book, machine, kind)
        n = self.counts[key] = self.counts.get(key, 0) + 1
        self.calls.append((kind, machine, dict(env)))
        if (book, machine, n, kind) in self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        if kind == "extraction":
            out_dir = Path(cmd[cmd.index("--output-dir") + 1])
            out_dir.mkdir(parents=True, exist_ok=True)
            html = out_dir / "book_sbs.html"
            html.write_text(html_of(self.headings[machine]), encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"html_path": str(html)}) + "\n", log_of(rejoin=4))
        for outcome in self.call_outcomes.get((book, machine, n), ["ok"]):
            self.log_call(env, outcome, "OutputTruncatedError" if outcome == "failed" else 200)
        out = Path(cmd[cmd.index("-OutFile") + 1])
        if (book, machine, n) in self.null_chapters:
            out.write_text(json.dumps({"returned": False, "chapters": []}), encoding="utf-8")
        else:
            items = [{"title": t, "level": lv} for lv, t in self.chapters[machine]]
            out.write_text(json.dumps({"returned": True, "chapters": items}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def read_identity(self, machine):
        self.reads.append(machine)
        self.reads_by_machine[machine] += 1
        if machine in self.unavailable:
            return TargetIdentity.unavailable(machine, "tunnel_down")
        sha, run_id = self.identities[machine]
        change = self.change_on_read.get(machine)
        if change and self.reads_by_machine[machine] >= change[0]:
            sha, run_id = change[1]
        fields = {"tier": "flash", "backend_model": "m"} if machine == "blackwell" else {}
        return TargetIdentity(machine, True, "", fields, sha, run_id, 1.0)

    def deps(self) -> sbs.Deps:
        return sbs.Deps(
            read_identity=self.read_identity, run_child=self.run_child,
            raw_pdf_text=lambda p: "RAW TEXT", find_source=lambda e: self.sources[
                "Beta Book" if "Beta" in e["pdf_pattern"] else "Alpha Book"],
            now=lambda: NOW, pwsh=lambda: "pwsh", base_env={"PATH": "x", "ANTHROPIC_API_KEY": "sk-leak"},
            call_log=lambda env: self.call_log,
        )


def do_run(world: FakeWorld, tmp_path: Path, **kw):
    out = tmp_path / "tracked"
    events: list[dict] = []
    result = sbs.run_side_by_side(
        targets=TARGETS, baselines=BASELINES, deps=world.deps(), out_dir=out, root=tmp_path / "local",
        quiet_attested_by=kw.pop("quiet_attested_by", "Tester"), emit=events.append, **kw)
    return result, events


# --------------------------------------------------------------------------- run behaviour
def test_run_order_and_child_environments(tmp_path):
    world = FakeWorld(tmp_path)
    result, events = do_run(world, tmp_path, books=["Alpha Book"])
    assert result.exit_code == sbs.EXIT_INCOMPLETE  # one book of two: a subset is never a clearing run
    assert result.tracked["totals"]["assessed"] == 1 and result.tracked["totals"]["could_not_assess"] == 0
    order = [(kind, machine) for kind, machine, _ in world.calls]
    expected = []
    for m in ("blackwell", "spark", "blackwell", "spark"):
        expected += [("extraction", m), ("chapters", m)]
    assert order == expected
    for kind, machine, env in world.calls:
        want = TARGETS[machine]
        assert env["LOCAL_LLM_TEXT_BASE_URL"] == want.base_url and env["LOCAL_LLM_TEXT_MODEL"] == want.model
        assert env["EBOOK_LLM_JOB_KIND"] == "measurement"
        for name in (*VISION_PIN_VARS, *CLOUD_PIN_VARS):
            assert env[name] == ""
        assert env["LOCAL_LLM_TEXT_TIMEOUT_S"] == ("300" if machine == "spark" else "")
    assert [e["event"] for e in events] == ["run_started", "run_finished"]
    assert events[-1]["status_counts"] == {"assessed": 1, "could_not_assess": 0}


def test_identity_is_read_before_and_after_each_run(tmp_path):
    world = FakeWorld(tmp_path)
    do_run(world, tmp_path, books=["Alpha Book"])
    assert world.reads == ["blackwell", "blackwell", "spark", "spark", "blackwell", "blackwell", "spark", "spark"]


def test_each_run_has_its_own_output_directory_and_log(tmp_path):
    world = FakeWorld(tmp_path)
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book_dir = tmp_path / "local" / result.stamp / "alpha-book"
    labels = ["blackwell-1", "spark-1", "blackwell-2", "spark-2"]
    for label in labels:
        assert (book_dir / label / "extraction.log").is_file()
        assert (book_dir / label / "book_sbs.html").is_file()
        assert (book_dir / label / "chapter-input.txt").read_text(encoding="utf-8").startswith("RAW TEXT")
        assert (book_dir / label / "signals.json").is_file()


def test_clean_run_is_not_flagged_and_reports_both_identities(tmp_path):
    world = FakeWorld(tmp_path)
    result, _ = do_run(world, tmp_path)
    t = result.tracked
    assert t["totals"]["books"] == 2 and t["totals"]["flagged"] == 0 and t["totals"]["assessed"] == 2
    book = t["books"][0]
    assert book["identities"]["blackwell"]["identity_sha"] == "bwhash"
    assert book["identities"]["spark"]["run_id"] == RUN_ID
    assert t["quiet_attested_by"] == "Tester" and t["quiet_attested_at"]
    md = result.md_path.read_text(encoding="utf-8")
    assert "Confound" in md and "at most 3 flagged books of 10" in md and "noise floor" in md


def test_a_renamed_heading_flags_the_book_and_the_detail_report_has_both_texts(tmp_path):
    world = FakeWorld(tmp_path)
    world.headings["spark"] = [(1, "Part One"), (2, SECRET), (2, "Chapter B")]
    result, _ = do_run(world, tmp_path)
    assert result.tracked["totals"]["flagged"] == 2 and result.exit_code == sbs.EXIT_OK
    assert result.tracked["totals"]["clearing"].startswith("open:")
    detail = result.detail_path.read_text(encoding="utf-8")
    assert SECRET in detail and "Chapter A" in detail
    assert str(result.detail_path).startswith(str(tmp_path / "local"))


def test_the_tracked_report_contains_no_heading_or_chapter_text(tmp_path):
    world = FakeWorld(tmp_path)
    world.headings["spark"] = [(1, "Part One"), (2, SECRET), (2, "Chapter B")]
    world.chapters["spark"] = [[1, SECRET + "CH"]]
    result, _ = do_run(world, tmp_path)
    for path in (result.json_path, result.md_path):
        text = path.read_text(encoding="utf-8")
        for needle in (SECRET, "Chapter A", "Chapter B", "Part One", "SECRET"):
            assert needle not in text, (path.name, needle)
    data = json.loads(result.json_path.read_text(encoding="utf-8"))
    assert data["books"][0]["heading_differences"][0]["blackwell_pos"] == 2
    assert data["books"][0]["chapter_differences"]


def test_a_failed_run_makes_that_book_could_not_assess_and_the_others_continue(tmp_path):
    world = FakeWorld(tmp_path)
    world.fail.add(("Alpha Book", "spark", 1, "extraction"))
    result, _ = do_run(world, tmp_path)
    alpha, beta = result.tracked["books"]
    assert alpha["status"] == "could_not_assess" and alpha["flagged"] is None
    assert any("run_failed:spark-1:extraction_exit_nonzero" in r for r in alpha["reasons"])
    assert beta["status"] == "assessed"
    assert result.exit_code == sbs.EXIT_INCOMPLETE
    assert "incomplete" in result.tracked["totals"]["clearing"]


def test_every_arm_extracts_fresh_and_a_cached_extraction_cannot_count(tmp_path):
    world = FakeWorld(tmp_path)
    seen_cmds: list[list[str]] = []
    plain = world.run_child

    def run_child(cmd, timeout, env):
        result = plain(cmd, timeout, env)
        if cmd[0] != "pwsh":
            seen_cmds.append(list(cmd))
            if world.machine_of(env) == "spark" and world.book_of(cmd) == "Alpha Book":
                # as if the cache had served this arm: its AI passes never reached the Spark
                result = subprocess.CompletedProcess(
                    cmd, 0, result.stdout, "EXTRACTION CACHE HIT: tier 1, method pdfminer\n" + result.stderr)
        return result

    world.run_child = run_child
    result, _ = do_run(world, tmp_path)
    assert seen_cmds and all("--no-cache" in cmd for cmd in seen_cmds)
    alpha, beta = result.tracked["books"]
    assert alpha["status"] == "could_not_assess"
    assert any("extraction_cache_hit" in r for r in alpha["reasons"])
    assert beta["status"] == "assessed"
    assert result.exit_code == sbs.EXIT_INCOMPLETE


def test_a_failed_chapter_stage_fails_the_run(tmp_path):
    world = FakeWorld(tmp_path)
    world.fail.add(("Beta Book", "blackwell", 2, "chapters"))
    result, _ = do_run(world, tmp_path)
    assert result.tracked["books"][1]["status"] == "could_not_assess"
    assert result.tracked["books"][0]["status"] == "assessed"


# --------------------------------------------------------------------------- the arm's model calls (EB-418)
def test_an_arm_with_one_failed_model_call_could_not_assess_and_names_machine_and_count(tmp_path):
    world = FakeWorld(tmp_path)
    # the chapter call failed (a truncated answer), yet the stage still produced a list, as a fallback would
    world.call_outcomes[("Alpha Book", "spark", 1)] = ["failed"]
    result, _ = do_run(world, tmp_path)
    alpha, beta = result.tracked["books"]
    assert alpha["status"] == "could_not_assess" and alpha["flagged"] is None
    assert alpha["reasons"] == ["model_call_failed:spark:1"]
    assert alpha["runs"]["spark-1"] == {"ok": False, "reason": "model_call_failed",
                                        "calls": {"ok": 0, "waited": 0, "skipped": 0, "failed": 1}}
    assert alpha["runs"]["blackwell-1"]["calls"] == {"ok": 1, "waited": 0, "skipped": 0, "failed": 0}
    assert beta["status"] == "assessed"
    assert result.exit_code == sbs.EXIT_INCOMPLETE
    for path in (result.json_path, result.md_path):  # counts only: the logged status never reaches the report
        assert "OutputTruncatedError" not in path.read_text(encoding="utf-8")


def test_a_skipped_call_is_a_failed_call(tmp_path):
    world = FakeWorld(tmp_path)
    world.call_outcomes[("Alpha Book", "blackwell", 2)] = ["waited", "skipped"]
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    assert result.tracked["books"][0]["reasons"] == ["model_call_failed:blackwell:1"]


def test_a_wait_then_an_answer_is_not_a_failure(tmp_path):
    world = FakeWorld(tmp_path)
    world.call_outcomes[("Alpha Book", "spark", 2)] = ["waited", "ok"]
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["status"] == "assessed"
    assert book["runs"]["spark-2"]["calls"] == {"ok": 1, "waited": 1, "skipped": 0, "failed": 0}


def test_a_null_chapter_list_on_both_machines_could_not_assess_not_agreement(tmp_path):
    """The R4 smoke run: every arm's chapter list was null, and null == null counted as agreement."""
    world = FakeWorld(tmp_path)
    for machine in ("blackwell", "spark"):
        for n in (1, 2):
            world.null_chapters.add(("Alpha Book", machine, n))
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["status"] == "could_not_assess" and book["flagged"] is None
    assert book["reasons"] == ["chapters_null:blackwell"]
    assert result.tracked["totals"]["assessed"] == 0


def test_a_failed_call_and_a_null_list_name_the_failed_call(tmp_path):
    world = FakeWorld(tmp_path)
    world.call_outcomes[("Alpha Book", "spark", 1)] = ["failed"]
    world.null_chapters.add(("Alpha Book", "spark", 1))
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    assert result.tracked["books"][0]["reasons"] == ["model_call_failed:spark:1"]


def test_a_chapter_list_with_no_logged_call_on_the_arm_could_not_assess(tmp_path):
    """Get-ChapterStructure returns a list only after the model answers: no call on this arm's endpoint
    means the answer came from somewhere else, or the call was not logged."""
    world = FakeWorld(tmp_path)
    world.call_outcomes[("Alpha Book", "spark", 1)] = []
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    assert result.tracked["books"][0]["reasons"] == ["no_model_call:spark"]


def test_a_skipped_chapter_stage_needs_no_model_call(tmp_path):
    world = FakeWorld(tmp_path)
    epub = tmp_path / "alpha.epub"
    epub.write_bytes(b"PK")
    world.sources["Alpha Book"] = epub
    h1s = [(1, "One"), (1, "Two"), (1, "Three"), (1, "Four"), (1, "Five")]
    world.headings = {"blackwell": h1s, "spark": h1s}
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert [kind for kind, _, _ in world.calls] == ["extraction"] * 4  # no chapter child at all
    assert book["status"] == "assessed"
    assert book["runs"]["spark-1"]["calls"] == {"ok": 0, "waited": 0, "skipped": 0, "failed": 0}


def test_other_endpoints_production_lines_and_earlier_lines_do_not_count(tmp_path):
    world = FakeWorld(tmp_path)
    spark_env = sbs.arm_env("spark", TARGETS["spark"], {})
    world.log_call(spark_env, "failed")  # before the run: an earlier failure is not this arm's
    plain = world.run_child

    def run_child(cmd, timeout, env):
        if world.machine_of(env) == "spark" and cmd[0] == "pwsh":
            world.log_call({**env, "EBOOK_LLM_JOB_KIND": "production"}, "failed")  # a conversion running alongside
            world.log_call({**env, "LOCAL_LLM_TEXT_BASE_URL": "http://192.168.1.33:8080/v1"}, "failed")
        return plain(cmd, timeout, env)

    world.run_child = run_child
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["status"] == "assessed", book["reasons"]
    assert book["runs"]["spark-1"]["calls"] == {"ok": 1, "waited": 0, "skipped": 0, "failed": 0}


def test_arm_calls_reads_only_the_window_and_skips_unreadable_lines(tmp_path):
    log = tmp_path / "llm-calls.jsonl"
    env = sbs.arm_env("spark", TARGETS["spark"], {})
    line = llm_calllog.build_line("chapter_structure", TARGETS["spark"].base_url, "failed", env=env)
    llm_calllog.append_line(log, line)
    start = sbs.call_log_mark(log)
    llm_calllog.append_line(log, {**line, "outcome": "ok"})
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("not json\n[1, 2]\n")
    assert sbs.arm_calls(log, start, "127.0.0.1:13000") == {"ok": 1, "waited": 0, "skipped": 0, "failed": 0}
    assert sbs.arm_calls(log, 0, "127.0.0.1:13000")["failed"] == 1
    # a log that shrank under the mark (rotated or cleared) is read from its start
    assert sbs.arm_calls(log, 10 ** 9, "127.0.0.1:13000") == {"ok": 1, "waited": 0, "skipped": 0, "failed": 1}
    assert sbs.call_log_mark(tmp_path / "missing.jsonl") == 0
    assert sbs.arm_calls(tmp_path / "missing.jsonl", 0, "127.0.0.1:13000")["ok"] == 0


def test_arm_calls_counts_the_job_kind_it_is_given(tmp_path):
    """EB-420: a bench run counts its own ``bench`` lines; with no kind given, only measurement lines count."""
    log = tmp_path / "llm-calls.jsonl"
    endpoint = "127.0.0.1:13000"
    for kind, outcome in (("measurement", "ok"), ("bench", "failed"), ("bench", "ok"), ("production", "waited")):
        llm_calllog.append_line(log, llm_calllog.build_line("ocr", endpoint, outcome,
                                                            env={"EBOOK_LLM_JOB_KIND": kind}))
    assert sbs.arm_calls(log, 0, endpoint) == {"ok": 1, "waited": 0, "skipped": 0, "failed": 0}
    assert sbs.arm_calls(log, 0, endpoint, job_kind="bench") == {"ok": 1, "waited": 0, "skipped": 0, "failed": 1}
    assert sbs.arm_calls(log, 0, endpoint, job_kind="production")["waited"] == 1


def test_a_disabled_call_log_refuses_the_run_before_any_request(tmp_path):
    world = FakeWorld(tmp_path)
    deps = world.deps()
    deps.call_log = lambda env: None
    result = sbs.run_side_by_side(targets=TARGETS, baselines=BASELINES, deps=deps, out_dir=tmp_path / "tracked",
                                  root=tmp_path / "local", quiet_attested_by="Tester", emit=lambda e: None)
    assert result.exit_code == sbs.EXIT_CONFIG and result.reason == "call_log_disabled"
    assert world.calls == [] and world.reads == []


def test_the_default_call_log_follows_the_arm_environment_and_the_config(tmp_path, monkeypatch):
    path = tmp_path / "x.jsonl"
    monkeypatch.setattr(sbs.llm_calllog, "load_config", lambda *a, **k: {})
    assert sbs.default_call_log({"EBOOK_LLM_CALL_LOG": str(path)}) == path
    monkeypatch.setattr(sbs.llm_calllog, "load_config", lambda *a, **k: {"enabled": False})
    assert sbs.default_call_log({"EBOOK_LLM_CALL_LOG": str(path)}) is None


@pytest.mark.parametrize("changed", [("otherhash", RUN_ID), ("sphash", "u20261212-130000-cafef00d")])
def test_a_changed_hash_or_run_id_makes_the_book_could_not_assess(tmp_path, changed):
    world = FakeWorld(tmp_path)
    world.change_on_read["spark"] = (2, changed)  # the reading after spark run 1 sees a relaunch
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["status"] == "could_not_assess"
    assert "identity_changed:spark" in book["reasons"]


def test_an_unavailable_target_is_could_not_assess_and_skips_the_runs(tmp_path):
    world = FakeWorld(tmp_path)
    world.unavailable.add("spark")
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["status"] == "could_not_assess"
    assert book["reasons"] == ["target_unavailable:spark:tunnel_down"]
    assert [m for _, m, _ in world.calls] == ["blackwell", "blackwell"]  # nothing sent to the Spark


def test_a_missing_source_is_could_not_assess(tmp_path):
    world = FakeWorld(tmp_path)
    world.sources["Alpha Book"].unlink()
    result, _ = do_run(world, tmp_path)
    assert result.tracked["books"][0]["reasons"] == ["source_missing"]
    assert result.tracked["books"][1]["status"] == "assessed"


def test_more_than_three_flagged_closes_conversion_text(tmp_path):
    base = {"__metadata__": {}}
    for i in range(5):
        base[f"Book {i}"] = {"pdf_pattern": "*Alpha*"}
    world = FakeWorld(tmp_path)
    world.headings["spark"] = [(1, "Part One")]
    out, events = tmp_path / "t", []
    result = sbs.run_side_by_side(targets=TARGETS, baselines=base, deps=world.deps(), out_dir=out,
                                  root=tmp_path / "l", quiet_attested_by="J", emit=events.append)
    assert result.tracked["totals"]["flagged"] == 5
    assert result.exit_code == sbs.EXIT_CLOSED and "closed" in result.tracked["totals"]["clearing"]


def _assessed_book(name: str, flagged: bool) -> dict:
    b = sig(BASE_HEADINGS)
    s = sig([(1, "Part One")]) if flagged else b
    return {"result": {"name": name, "slug": sbs.book_slug(name), "status": "assessed", "reasons": [],
                       "readings": [], "runs": {}}, "signals": runs_of(b, b, s, s)}


@pytest.mark.parametrize("n_flagged, closed", [(3, False), (4, True)])
def test_three_flagged_books_of_ten_stay_open_and_four_close(n_flagged, closed):
    books = [_assessed_book(f"Book {i}", i < n_flagged) for i in range(10)]
    tracked, _ = sbs.build_report({"stamp": "20261212T200000Z", "corpus_books": 10}, books)
    totals = tracked["totals"]
    assert totals["flagged"] == n_flagged and totals["assessed"] == 10
    assert totals["clearing"].startswith("closed:" if closed else "open:")


def test_a_subset_run_is_incomplete_even_with_nothing_flagged(tmp_path):
    world = FakeWorld(tmp_path)
    result, events = do_run(world, tmp_path, books=["Beta Book"])
    totals = result.tracked["totals"]
    assert (totals["books"], totals["corpus_books"], totals["flagged"]) == (1, 2, 0)
    assert totals["clearing"].startswith("incomplete:") and "subset" in totals["clearing"]
    assert result.exit_code == sbs.EXIT_INCOMPLETE
    assert events[-1]["exit_code"] == sbs.EXIT_INCOMPLETE


def test_a_build_change_between_books_makes_the_later_book_could_not_assess(tmp_path):
    world = FakeWorld(tmp_path)
    # Each book reads the Spark four times. From the 5th read (the second book) the Spark serves another
    # build, consistently: the second book agrees with itself, but not with the run's first book.
    world.change_on_read["spark"] = (5, ("otherhash", RUN_ID))
    result, _ = do_run(world, tmp_path)
    alpha, beta = result.tracked["books"]
    assert alpha["status"] == "assessed"
    assert beta["status"] == "could_not_assess"
    assert "identity_changed_between_books:spark" in beta["reasons"]
    assert result.exit_code == sbs.EXIT_INCOMPLETE


def test_run_refuses_spark_arms_without_attestation(tmp_path):
    world = FakeWorld(tmp_path)
    for value in (None, "", "   ", "x\ny"):
        result, events = do_run(world, tmp_path, quiet_attested_by=value)
        assert result.exit_code == sbs.EXIT_CONFIG and result.reason == "quiet_attestation_required"
        assert events == [] and world.calls == []


def test_cli_refuses_without_attestation_and_from_a_worktree(tmp_path, monkeypatch, capsys):
    world = FakeWorld(tmp_path)
    assert sbs.main(["run"], deps=world.deps(), root=tmp_path / "l") == sbs.EXIT_CONFIG
    assert world.calls == []
    # Without injected deps, the real worktree guard applies: this checkout is under .worktrees or has no archive/.
    monkeypatch.setattr(sbs, "worktree_refusal", lambda root=sbs.REPO_ROOT: "this is a worktree")
    assert sbs.main(["run", "--quiet-attested-by", "J"]) == sbs.EXIT_CONFIG
    assert "worktree_refused" in capsys.readouterr().out


def test_worktree_refusal_detects_the_worktree_path_and_a_missing_archive(tmp_path):
    wt = tmp_path / ".worktrees" / "feat-x"
    (wt / "archive").mkdir(parents=True)
    assert "worktree" in sbs.worktree_refusal(wt)
    main_tree = tmp_path / "main"
    main_tree.mkdir()
    assert "archive" in sbs.worktree_refusal(main_tree)
    (main_tree / "archive").mkdir()
    assert sbs.worktree_refusal(main_tree) is None


def test_unknown_book_is_a_config_error(tmp_path):
    world = FakeWorld(tmp_path)
    result, _ = do_run(world, tmp_path, books=["Nope"])
    assert result.exit_code == sbs.EXIT_CONFIG and world.calls == []


# --------------------------------------------------------------------------- report and clean
def _events(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]


def test_report_is_rebuilt_from_the_local_folder_and_clean_deletes_it(tmp_path, capsys):
    world = FakeWorld(tmp_path)
    result, _ = do_run(world, tmp_path)
    root = tmp_path / "local"
    again = tmp_path / "again"
    capsys.readouterr()
    assert sbs.main(["report", "--out-dir", str(again)], root=root) == 0
    (event,) = _events(capsys)
    assert event["event"] == "report_finished" and event["exit_code"] == 0 and event["stamp"] == result.stamp
    rebuilt = json.loads((again / f"side-by-side-{result.stamp}.json").read_text(encoding="utf-8"))
    assert rebuilt == json.loads(result.json_path.read_text(encoding="utf-8"))
    assert sbs.main(["report", "--stamp", "20000101T000000Z", "--out-dir", str(again)], root=root) == sbs.EXIT_CONFIG
    assert _events(capsys) == [{"event": "report_finished", "exit_code": sbs.EXIT_CONFIG, "reason": "no_such_run"}]
    assert sbs.main(["clean", "--stamp", "../x"], root=root) == sbs.EXIT_CONFIG
    assert _events(capsys) == [{"event": "clean_finished", "exit_code": sbs.EXIT_CONFIG, "reason": "bad_stamp"}]
    assert sbs.main(["clean", "--stamp", result.stamp], root=root) == 0
    assert _events(capsys) == [{"event": "clean_finished", "exit_code": 0, "stamp": result.stamp}]
    assert not (root / result.stamp).exists()
    assert sbs.main(["clean", "--stamp", result.stamp], root=root) == sbs.EXIT_CONFIG
    assert _events(capsys)[0]["exit_code"] == sbs.EXIT_CONFIG


def test_an_unexpected_error_exits_3_not_the_closed_verdict(tmp_path, capsys, monkeypatch):
    world = FakeWorld(tmp_path)

    def boom(**kwargs):
        raise RuntimeError(SECRET)  # the message must never reach the console

    monkeypatch.setattr(sbs, "run_side_by_side", boom)
    code = sbs.main(["run", "--quiet-attested-by", "J"], deps=world.deps(), root=tmp_path / "l")
    captured = capsys.readouterr()
    assert code == sbs.EXIT_CONFIG != sbs.EXIT_CLOSED
    events = [json.loads(line) for line in captured.out.splitlines() if line.startswith("{")]
    assert events == [{"event": "run_finished", "exit_code": sbs.EXIT_CONFIG, "reason": "exception:runtimeerror"}]
    assert SECRET not in captured.out and SECRET not in captured.err


def test_the_report_names_the_noise_floor_per_machine(tmp_path):
    world = FakeWorld(tmp_path)
    result, _ = do_run(world, tmp_path, books=["Alpha Book"])
    book = result.tracked["books"][0]
    assert book["noise_floor"] == {"blackwell": [], "spark": []}
    assert set(book["signals"]) == {"blackwell-1", "spark-1", "blackwell-2", "spark-2"}
    assert book["signals"]["spark-2"]["ai_rejoin"] == 4 and book["signals"]["spark-2"]["ai_subheadings"] is None


def test_the_tool_never_touches_dotenv_or_book_intake():
    source = Path(sbs.__file__).read_text(encoding="utf-8")
    assert "dotenv" not in source and "data/book_intake" not in source and "data\\book_intake" not in source
    assert not re.search(r"^\s*(?:from|import)\s+(?:book_intake|book_filer)", source, re.MULTILINE)
