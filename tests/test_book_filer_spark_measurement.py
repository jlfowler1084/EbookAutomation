"""EB-406 Unit 4: measuring the DGX Spark through the EB-366 pilot (R2) and keeping production intake off it.

Covers ``tools/book_filer/spark_measurement.py`` and the ``--machine spark`` / ``compare`` parts of
``tools/book_intake_pilot.py``. The refusal tests for production intake sit in the files they belong to
(``test_book_filer_config.py``, ``test_book_filer_local_model.py``, ``test_book_intake_cli.py``).

No test opens a socket: the client talks to a fake transport and the identity comes from a fake reader.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
from pathlib import Path

import pytest
import requests
from requests.adapters import BaseAdapter

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import book_intake_pilot as cli  # noqa: E402
from book_filer import local_model as lm  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer import pilot_score as ps  # noqa: E402
from book_filer import spark_measurement as sm  # noqa: E402
from book_filer.local_model import HarnessFault, Identity, LocalModelClient  # noqa: E402
from llm_targets.identity import SPARK_IDENTITY_FIELDS, TargetConfig, TargetIdentity, spark_identity_sha  # noqa: E402
from pilot_fixtures import NOW, SENTINEL, identity  # noqa: E402
from test_book_filer_pilot_key import (  # noqa: E402
    blind_picks, enter, freeze_args, key_ids, manifest, report_dir, run as key_run, sheet, truth_record, write_sheet,
)
from test_book_intake_run import (  # noqa: E402,F401 - ``world`` is a fixture
    SHELVES, ModelClient, TextProbe, digest_of, go, run_dirs, world,
)

PRIV = "PRIVTOKEN"
SCHEMA = {"type": "object", "properties": {"kind": {"type": "string"}}, "required": ["kind"]}


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


# =========================================================================== fakes
SPARK_FIELDS = {
    "checkpoint": "vendor/Flash-Test-FP8", "revision": "e6b9e4541bb6", "precision": "fp8", "kv_precision": "bfloat16",
    "context": 131072, "alias": "sb-flash-unc", "image_id": "sha256:07c25a2f87be", "source_revision": "4ccff141dbe9",
}
RUN_ID = "u20261212-100000-aaaaaaaa"


def target(base="http://127.0.0.1:13000/v1") -> TargetConfig:
    return TargetConfig(
        name="spark", base_url=base, model="sb-flash-unc", status_url="http://127.0.0.1:13000/tier-status",
        timeouts={"intake": 100}, accepted_checkpoints=("vendor/Flash-Test-FP8@e6b9e4541bb6",),
    )


class Reader:
    """The Spark identity as the tunnel check and /tier-status would give it; ``on_call`` can change it mid-run."""

    def __init__(self, on_call=None, available=True, reason="") -> None:
        self.fields = dict(SPARK_FIELDS)
        self.run_id = RUN_ID
        self.calls = 0
        self.on_call = on_call
        self.available, self.reason = available, reason

    def __call__(self) -> TargetIdentity:
        self.calls += 1
        if self.on_call:
            self.on_call(self)
        if not self.available:
            return TargetIdentity.unavailable("spark", self.reason or "tunnel:down")
        return TargetIdentity("spark", True, "", dict(self.fields), spark_identity_sha(self.fields), self.run_id, 3.0)

    @property
    def sha(self) -> str:
        return spark_identity_sha(self.fields)


class Gateway(BaseAdapter):
    """Answers the Spark's chat completions with an EB-366 card and records every request body it was sent."""

    def __init__(self, shift: int = 0, title="The Lighthouse Keeper") -> None:
        super().__init__()
        self.bodies: list[dict] = []
        self.shift, self.title = shift, title

    def send(self, request, **kwargs):
        body = json.loads(request.body)
        self.bodies.append(body)
        user = body["messages"][1]["content"]
        idx = 0 if "CANARYMARK" in user else (int(hashlib.sha256(user.encode()).hexdigest(), 16) + self.shift) % len(SHELVES)
        card = {"kind": "book", "title": self.title, "authors": ["Jane Q. Author"], "year": "", "series": "",
                "shelf": SHELVES[idx], "suggested_category": "", "quote": ""}
        resp = requests.Response()
        resp.status_code = 200
        resp._content = json.dumps({"choices": [{"message": {"content": json.dumps(card)}, "finish_reason": "stop"}],
                                    "usage": {"prompt_tokens": 20, "completion_tokens": 10}}).encode("utf-8")
        resp.request, resp.url = request, request.url
        return resp

    def close(self) -> None:  # pragma: no cover
        pass

    def text(self) -> str:
        return json.dumps(self.bodies)


def spark_client(reader=None, gateway=None, **kw) -> sm.SparkMeasurementClient:
    return sm.SparkMeasurementClient(target(), identity_reader=reader or Reader(), transport=gateway or Gateway(),
                                     sleep=lambda s: None, **kw)


class PrivateMarkProbe(TextProbe):
    """Plants a token in the text of the named files, so a body that carried one can be seen."""

    def __init__(self, marked_names=(), **kw) -> None:
        super().__init__(**kw)
        self.marked = set(marked_names)

    def __call__(self, path, limits=None, error_log=None):
        result = super().__call__(path, limits, error_log)
        if Path(path).name in self.marked and result.readable:
            text = f"{PRIV} {result.front_text}"
            result = type(result)(**{**result.__dict__, "front_text": text, "evidence_text": text,
                                     "text_digest": hashlib.sha256(text.encode()).hexdigest()})
        return result


# =========================================================================== a sealed world with private rows
def sgo(w, *argv, spark=None, client=None, probe=None, spark_dir=None, now=NOW):
    return cli.main(
        ["--settings", str(w.settings), "--spark-report-dir", str(spark_dir or (w.root / "spark")), *argv],
        client_factory=lambda cfg: client or ModelClient(),
        spark_client_factory=lambda: spark if spark is not None else spark_client(),
        ignore_check=lambda p: True, now=lambda: now, pages_fn=lambda p: 9, probe=probe or TextProbe(),
    )


def stage(w, *, n_downloads=1, n_review=3) -> set[str]:
    """Draw, pre-screen (the first ``n`` downloads and review key rows private, the rest of the key cleared),
    freeze, packets, truth, blind labels and the seal. Returns the private row ids.

    One cleared review row is a non-library document, so the comparison has a non-library row to test (as
    the real population does: it keeps 19 of the key's 35)."""
    assert go(w, "draw", "--pilot-size", "20", "--dev-size", "3") == 0
    m = manifest(w)
    key = pf.key_rows(m)
    dl = sorted(r["row_id"] for r in key if r["role"] == pf.ROLE_KEY)
    rv = sorted(r["row_id"] for r in key if r["role"] == pf.ROLE_PILOT)
    private = set(dl[:n_downloads]) | set(rv[:n_review])
    everything = {r["row_id"] for r in key}
    rows = sheet(w)
    for r in rows:
        if r["row_id"] in private:
            r.update(decision="private", kind="non_library_document")
        elif r["row_id"] in everything:
            r["decision"] = "cleared"
    write_sheet(w, rows)
    assert key_run(w, "prescreen") in (0, 1)
    assert key_run(w, *freeze_args(w)) == 0
    assert key_run(w, "key", "packets") in (0, 1)
    blind = set(blind_picks(w))
    cleared_non_library = next(r for r in rv[n_review:] if r not in blind)
    for rid in key_ids(w):
        if rid in private or rid == cleared_non_library:
            assert enter(w, rid, {"kind": "non_library_document", "name_quality": "opaque"}, by="joe") == 0
        else:
            assert enter(w, rid, truth_record(title="The Lighthouse Keeper")) == 0
    for rid in blind_picks(w):
        assert enter(w, rid, truth_record(title="The Lighthouse Keeper"), blind=True) == 0
    assert key_run(w, "key", "seal", "--report-dir", str(report_dir(w))) == 0
    return private


def names_of(w, ids) -> set[str]:
    by_id = {r["row_id"]: r for r in manifest(w)["rows"]}
    return {Path(by_id[i]["path"]).name for i in ids}


def attest(*extra):
    return ("--machine", "spark", "--quiet-attested-by", "Tester", *extra)


def summary_of(folder: Path) -> dict:
    return json.loads((folder / "run_summary.json").read_text(encoding="utf-8"))


def write_probe_record(folder: Path, sha: str, *, verdict="pass", last_sha=None, could_not=None, shape=sm.PROBE_SHAPE,
                       stamp="20261212T180521Z") -> str:
    folder.mkdir(parents=True, exist_ok=True)
    pid = f"probe-spark-{stamp}"
    record = {"schema": "eb403-probe-v1", "probe_id": pid, "target": "spark", "could_not_assess": could_not,
              "identity_before": {"identity_sha": sha}, "identity_last": {"identity_sha": last_sha or sha},
              "verdicts": [{"shape": shape, "verdict": verdict, "reasons": [], "requests": 2, "repeat_identical": True}]}
    (folder / f"{pid}.json").write_text(json.dumps(record), encoding="utf-8")
    return pid


# =========================================================================== the client
def test_the_client_maps_the_spark_identity_and_never_builds_an_intake_config():
    reader = Reader()
    client = spark_client(reader)
    ident = client.probe_identity()
    assert ident.known
    assert ident.fingerprint == reader.sha == spark_identity_sha(SPARK_FIELDS)
    assert ident.weights_file == "vendor/Flash-Test-FP8@e6b9e4541bb6"
    assert (ident.quantisation, ident.n_ctx, ident.build) == ("fp8", 131072, "sha256:07c25a2f87be")
    assert (ident.tier, ident.selection_id, ident.backend_model) == ("", "", "")  # nothing for _headers_match to compare
    assert client._config is None
    assert isinstance(client, LocalModelClient)


def test_the_client_sends_the_frozen_request_unchanged_to_the_spark_alias(monkeypatch):
    gw = Gateway()
    client = spark_client(gateway=gw)
    ident = client.probe_identity()
    answer = client.complete("sys", "user", SCHEMA, max_tokens=lm.MAX_TOKENS, expected_identity=ident)
    assert answer.status == lm.STATUS_COMPLETED  # a Spark answer carries no X-SB headers, and none are required
    (body,) = gw.bodies
    reference = LocalModelClient.__new__(LocalModelClient)
    reference._alias, reference._seed = "sb-flash-unc", lm.SEED
    assert body == reference._body("sys", "user", SCHEMA, lm.MAX_TOKENS)  # byte for byte the EB-366 request body
    assert (body["temperature"], body["seed"], body["chat_template_kwargs"]) == (0, 366, {"enable_thinking": False})
    assert body["response_format"]["type"] == "json_schema" and body["model"] == "sb-flash-unc"
    assert lm.request_settings() == {"max_tokens": 1024, "temperature": 0, "seed": 366, "thinking": False, "attempt_cap": 3}


def test_the_client_session_is_locked_down_and_the_url_is_loopback_only():
    client = spark_client()
    assert client._session.trust_env is False and client._session.max_redirects == 0 and client._session.proxies == {}
    assert client._base == "http://127.0.0.1:13000/v1"
    with pytest.raises(ValueError):
        sm.SparkMeasurementClient(target("http://192.168.1.33:13000/v1"), identity_reader=Reader())
    other = target()
    with pytest.raises(ValueError):
        sm.SparkMeasurementClient(TargetConfig(**{**other.__dict__, "name": "blackwell"}), identity_reader=Reader())


@pytest.mark.parametrize("reader", [Reader(available=False, reason="tunnel:not_running"), Reader(on_call=lambda r: 1 / 0)])
def test_an_unavailable_or_failing_spark_has_an_unknown_identity_and_the_client_refuses_to_ask(reader):
    gw = Gateway()
    client = spark_client(reader, gw)
    ident = client.probe_identity()
    assert not ident.known and ident.reason.startswith("spark_unavailable:")
    with pytest.raises(HarnessFault):
        client.complete("s", "u", SCHEMA, max_tokens=10, expected_identity=ident)
    assert gw.bodies == []


def test_the_snapshot_records_the_hash_and_every_run_id_and_flags_a_relaunch():
    reader = Reader()
    client = spark_client(reader)
    client.probe_identity()
    assert client.snapshot()["run_id_changed"] is False
    reader.run_id = "u20261212-110000-bbbbbbbb"  # relaunched, same build
    client.probe_identity()
    snap = client.snapshot()
    assert snap["run_id_changed"] and snap["run_ids"] == [RUN_ID, "u20261212-110000-bbbbbbbb"]
    assert snap["identity_shas_seen"] == [reader.sha] and snap["fields"] == SPARK_FIELDS and snap["probes"] == 2
    merged = sm.merge_snapshots({**snap, "run_ids": ["u20261212-090000-cccccccc"], "run_id_changed": False,
                                 "identity_shas_seen": ["x"], "probes": 5, "probes_unavailable": 1}, snap)
    assert merged["run_ids"][0] == "u20261212-090000-cccccccc" and merged["run_id_changed"] and merged["probes"] == 7
    assert merged["identity_shas_seen"] == ["x", reader.sha]
    assert sm.merge_snapshots(None, snap) is snap


def test_an_unavailable_target_stands_in_with_an_unknown_identity():
    stand_in = sm.UnavailableSparkClient("target_config")
    assert stand_in.probe_identity().reason == "spark_unavailable:target_config"
    assert stand_in.snapshot()["run_ids"] == []


# =========================================================================== preflight checks (units)
def test_a_passing_probe_record_must_match_the_hash_before_and_after_and_pass_the_shape(tmp_path):
    sha = Reader().sha
    folder = tmp_path / "eb403"
    assert sm.find_passing_probe_record(folder, sha) is None  # no folder
    write_probe_record(folder, "f" * 64, stamp="1")  # another build
    write_probe_record(folder, sha, verdict="fail", stamp="2")
    write_probe_record(folder, sha, last_sha="e" * 64, stamp="3")  # the build drifted inside the record
    write_probe_record(folder, sha, could_not={"field": "x"}, stamp="4")
    write_probe_record(folder, sha, shape="ocr_page", stamp="5")  # another shape passed, not this one
    (folder / "probe-spark-6.json").write_text("not json", encoding="utf-8")
    assert sm.find_passing_probe_record(folder, sha) is None
    good = write_probe_record(folder, sha, stamp="0")
    assert sm.find_passing_probe_record(folder, sha) == good
    assert sm.find_passing_probe_record(folder, "") is None


def test_a_key_row_has_moved_when_its_file_is_gone_or_its_bytes_differ(tmp_path):
    rows = []
    for i, role in enumerate((pf.ROLE_KEY, pf.ROLE_PILOT, pf.ROLE_SHELVED, pf.ROLE_DEV)):
        f = tmp_path / f"f{i}.bin"
        f.write_bytes(f"bytes {i}".encode())
        rows.append({"row_id": f"R{i}", "role": role, "path": str(f), "content_hash": hashlib.sha256(f"bytes {i}".encode()).hexdigest()})
    assert sm.moved_key_rows({"rows": rows}) == []
    (tmp_path / "f0.bin").unlink()
    (tmp_path / "f1.bin").write_bytes(b"changed")
    (tmp_path / "f2.bin").unlink()  # a shelved library book is not a key row
    (tmp_path / "f3.bin").unlink()  # nor is a development row
    assert sm.moved_key_rows({"rows": rows}) == ["R0", "R1"]


# =========================================================================== the paired comparison (units)
LIB_TRUTH = {"kind": "book", "title": "T", "authors": ["Alice Brown"], "acceptable_years": [], "acceptable_shelves": ["S | x"],
             "best_shelf": "S | x", "name_quality": "well_formed"}
NON_TRUTH = {"kind": "non_library_document", "name_quality": "opaque"}
RIGHT = {"valid": True, "kind": "book", "shelf": ["S", "x"], "title": "T", "authors": ["Alice Brown"], "year": None}
WRONG = {**RIGHT, "shelf": ["S", "y"]}
NOT_SHOWN = {**RIGHT, "kind": "non_library_document", "shelf": None}


def mk(rid, source, truth, card, state="assessed", shelved=False):
    return {"row_id": rid, "source": source, "format": "pdf", "content_hash": f"h-{rid}", "state": state, "attempts": 1,
            "card": card, "truth": truth, "shelved": shelved}


def lib_rows(source, prefix, cards):
    return [mk(f"{prefix}{i}", source, LIB_TRUTH, c) for i, c in enumerate(cards)]


def cover(*sources):
    """Rows, the same on both sides, that make the named sources tested and put one non-library row in the
    comparison, so a test of one clause is not left unassessed by the coverage rule."""
    rows = [mk(f"cov-{src}", src, LIB_TRUTH, RIGHT) for src in sources]
    return rows + [mk("cov-nl", "review", NON_TRUTH, NOT_SHOWN)]


def compare(b_rows, s_rows, withheld=()):
    ids_b, ids_s = {r["row_id"] for r in b_rows}, {r["row_id"] for r in s_rows}
    return sm.compare_builds(b_rows, s_rows, asked_blackwell=ids_b, asked_spark=ids_s - set(withheld), withheld=set(withheld))


@pytest.mark.parametrize("spark_right, ok", [(6, True), (5, True), (4, True), (3, False), (0, False)])
def test_per_source_the_spark_may_get_two_fewer_right_but_not_three(spark_right, ok):
    b = lib_rows("downloads", "d", [RIGHT] * 6) + cover("review", "shelf")
    s = lib_rows("downloads", "d", [RIGHT] * spark_right + [WRONG] * (6 - spark_right)) + cover("review", "shelf")
    got = compare(b, s)
    block = got["sources"]["downloads"]
    assert (block["blackwell"]["right_as_shown"], block["spark"]["right_as_shown"]) == (6, spark_right)
    assert block["right_clause_ok"] is ok
    assert got["gate"] == (sm.GATE_PASS if ok else sm.GATE_FAIL)


@pytest.mark.parametrize("extra, ok", [(0, True), (1, True), (2, False)])
def test_in_total_the_spark_may_show_one_more_non_library_row_as_library_but_not_two(extra, ok):
    # one non-library row the Blackwell did not show in review, and two in downloads; the Spark shows more of them
    b = (lib_rows("downloads", "d", [RIGHT] * 4) + [mk("n1", "review", NON_TRUTH, NOT_SHOWN), mk("n2", "review", NON_TRUTH, NOT_SHOWN),
                                                  mk("n3", "downloads", NON_TRUTH, RIGHT)])
    s_cards = [RIGHT, NOT_SHOWN, NOT_SHOWN]
    for i in range(extra):
        s_cards[1 + i] = RIGHT
    s = (lib_rows("downloads", "d", [RIGHT] * 4) + [mk("n1", "review", NON_TRUTH, s_cards[1]), mk("n2", "review", NON_TRUTH, s_cards[2]),
                                                  mk("n3", "downloads", NON_TRUTH, RIGHT)])
    b, s = b + cover("shelf"), s + cover("shelf")
    whole = compare(b, s)
    got = whole["total"]
    assert (got["blackwell_non_library_shown_as_library"], got["spark_non_library_shown_as_library"]) == (1, 1 + extra)
    assert got["non_library_clause_ok"] is ok
    # the clause decides the gate on its own: every source passes its right-as-shown clause here
    assert all(v["right_clause_ok"] for v in whole["sources"].values())
    assert whole["gate"] == (sm.GATE_PASS if ok else sm.GATE_FAIL)


def test_each_source_is_judged_alone_and_one_failing_source_fails_the_gate():
    b = lib_rows("downloads", "d", [RIGHT] * 5) + lib_rows("review", "r", [RIGHT] * 5)
    s = lib_rows("downloads", "d", [RIGHT] * 5) + lib_rows("review", "r", [RIGHT] * 2 + [WRONG] * 3)
    got = compare(b, s)
    assert got["sources"]["downloads"]["right_clause_ok"] is True and got["sources"]["review"]["right_clause_ok"] is False
    assert got["sources"]["shelf"]["tested"] is False and got["sources"]["shelf"]["right_clause_ok"] is None
    assert got["gate"] == sm.GATE_FAIL


def test_a_row_left_out_in_the_spark_run_only_is_excluded_from_both_sides():
    b = lib_rows("downloads", "d", [RIGHT] * 4) + cover("review", "shelf")
    s = (lib_rows("downloads", "d", [RIGHT] * 3) + [mk("d3", "downloads", LIB_TRUTH, None, state="source_missing")]
         + cover("review", "shelf"))
    got = compare(b, s)
    block = got["sources"]["downloads"]
    assert got["excluded"]["left_out"] == 1 and got["paired"] == 3 + 3
    assert (block["blackwell"]["right_as_shown"], block["spark"]["right_as_shown"]) == (3, 3)  # the Blackwell's 4th is out too
    assert block["blackwell"]["paired_key_rows"] == block["spark"]["paired_key_rows"] == 3
    assert got["gate"] == sm.GATE_PASS


def test_withheld_and_never_asked_rows_are_excluded_and_counted_apart():
    b = lib_rows("downloads", "d", [RIGHT] * 4) + [mk("n1", "review", NON_TRUTH, RIGHT)]
    s = lib_rows("downloads", "d", [RIGHT] * 3) + [mk("d3", "downloads", LIB_TRUTH, None, state="not_assessed"),
                                                  mk("n1", "review", NON_TRUTH, None, state="not_assessed")]
    ids_b = {r["row_id"] for r in b}
    got = sm.compare_builds(b, s, asked_blackwell=ids_b, asked_spark={"d0", "d1", "d2"}, withheld={"n1"})
    assert got["excluded"] == {"withheld": 1, "left_out": 0, "not_asked": 1}  # d3 was never asked of the Spark
    assert got["paired"] == 3 and got["total"]["blackwell_non_library_shown_as_library"] == 0


def test_a_row_asked_but_not_answered_counts_against_the_spark_it_is_not_hidden():
    b = lib_rows("downloads", "d", [RIGHT] * 6)
    s = lib_rows("downloads", "d", [RIGHT] * 3) + [mk(f"d{i}", "downloads", LIB_TRUTH, None, state="not_assessed") for i in (3, 4, 5)]
    got = compare(b, s)  # asked of both (a record exists), no answer came back
    assert got["sources"]["downloads"]["spark"]["right_as_shown"] == 3 and got["gate"] == sm.GATE_FAIL


def test_the_same_content_twice_is_scored_once_on_both_sides():
    dup = mk("d1", "downloads", LIB_TRUTH, RIGHT)
    dup["content_hash"] = "h-d0"
    b = [mk("d0", "downloads", LIB_TRUTH, RIGHT), dup]
    got = compare(b, [dict(r) for r in b])
    assert got["sources"]["downloads"]["blackwell"]["paired_key_rows"] == 1 and got["sources"]["downloads"]["spark"]["paired_key_rows"] == 1


def test_with_no_paired_row_the_comparison_could_not_assess():
    got = compare(lib_rows("downloads", "d", [RIGHT]), lib_rows("downloads", "d", [RIGHT]), withheld={"d0"})
    assert got["paired"] == 0 and got["gate"] == sm.GATE_COULD_NOT_ASSESS


def test_a_source_whose_key_rows_were_all_withheld_leaves_a_passing_gate_unassessed():
    # review has key rows, but every one was withheld from the Spark: its clause was never tested
    b = (lib_rows("downloads", "d", [RIGHT] * 5) + [mk("n1", "downloads", NON_TRUTH, NOT_SHOWN)]
         + lib_rows("review", "r", [RIGHT] * 2))
    got = compare(b, [dict(r) for r in b], withheld={"r0", "r1"})
    assert got["untested_sources"] == ["review"]  # shelf has no key rows at all: not a gap
    assert got["gate"] == sm.GATE_COULD_NOT_ASSESS
    assert got["could_not_assess_reasons"] == ["review: no paired key row, so its right-as-shown clause was not tested"]


def test_a_source_with_no_key_rows_is_not_a_gap():
    b = lib_rows("downloads", "d", [RIGHT] * 5) + [mk("n1", "downloads", NON_TRUTH, NOT_SHOWN)]
    got = compare(b, [dict(r) for r in b])
    assert got["untested_sources"] == [] and got["gate"] == sm.GATE_PASS


def test_non_library_rows_all_withheld_leaves_a_passing_gate_unassessed():
    b = lib_rows("downloads", "d", [RIGHT] * 3) + [mk("n1", "downloads", NON_TRUTH, NOT_SHOWN)]
    got = compare(b, [dict(r) for r in b], withheld={"n1"})
    assert got["total"]["non_library_clause_ok"] is True  # vacuously: nothing was compared
    assert got["gate"] == sm.GATE_COULD_NOT_ASSESS
    assert got["could_not_assess_reasons"] == [
        "no non-library key row was compared, so the non-library clause was not tested"]
    # with no non-library key row in the population at all there is nothing to test, and no gap
    plain = lib_rows("downloads", "d", [RIGHT] * 3)
    assert compare(plain, [dict(r) for r in plain])["gate"] == sm.GATE_PASS


def test_a_failed_clause_still_fails_the_gate_when_coverage_is_thin():
    b = lib_rows("downloads", "d", [RIGHT] * 5) + lib_rows("review", "r", [RIGHT] * 2)
    s = lib_rows("downloads", "d", [WRONG] * 5) + lib_rows("review", "r", [RIGHT] * 2)
    got = compare(b, s, withheld={"r0", "r1"})
    assert got["untested_sources"] == ["review"] and got["gate"] == sm.GATE_FAIL
    assert got["could_not_assess_reasons"] == []


def test_the_frozen_margin_constants_are_the_planned_ones():
    assert (sm.R2_RIGHT_MARGIN, sm.R2_NONLIB_MARGIN) == (2, 1)
    assert "no more than 2 below" in sm.MARGIN_TEXT and "no more than 1 above" in sm.MARGIN_TEXT


# =========================================================================== run --machine spark
@pytest.fixture
def staged(world):
    private = stage(world)
    return world, private


def test_the_spark_run_never_sends_a_private_row_and_the_summary_names_who_was_withheld(staged):
    w, private = staged
    marked = names_of(w, private)
    gw, reader = Gateway(), Reader()
    client = spark_client(reader, gw)
    assert sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=client, probe=PrivateMarkProbe(marked)) == 0
    assert PRIV not in gw.text()  # no private row's text was in any request body
    assert not any(n.rsplit(".", 1)[0] in gw.text() for n in marked)  # nor a private file's name
    (folder,) = run_dirs(w)
    assert folder.name == f"{digest_of(w)[:12]}-{reader.sha[:12]}"
    summary = summary_of(folder)
    assert summary["machine"] == "spark" and summary["population"] == "private_withheld"
    assert summary["withheld_rows"] == sorted(private)
    states = pr.all_states(folder)
    assert not private & set(states)  # a withheld row has no record at all
    expected = [r for r in manifest(w)["rows"] if r["role"] in (pf.ROLE_PILOT, pf.ROLE_KEY, pf.ROLE_SHELVED)]
    assert len(states) == len(expected) - len(private)
    assert any(r["role"] == pf.ROLE_SHELVED for r in expected) and any(
        pf.ROLE_SHELVED == next(m["role"] for m in expected if m["row_id"] == rid) for rid in states)  # shelved books stay
    assert summary["spark_identity"]["identity_sha"] == reader.sha and summary["spark_identity"]["run_ids"] == [RUN_ID]
    assert summary["quiet_attestations"] == [{"by": "Tester", "at": "2027-01-15T08:00:00Z"}]
    assert summary["identity_fingerprint"] == reader.sha
    assert gw.bodies and all(b["model"] == "sb-flash-unc" for b in gw.bodies)
    assert len(gw.bodies) == len(states) + 1  # every kept row once, plus the opening canary on the cleared path


def test_the_control_case_the_blackwell_run_does_send_private_rows(staged):
    """If this stopped being true the test above would prove nothing."""
    w, private = staged
    client = ModelClient()
    assert go(w, "run", "--design-digest", digest_of(w), client=client, probe=PrivateMarkProbe(names_of(w, private))) == 0
    assert any(PRIV in user for _, user in client.calls)


def test_the_blackwell_summary_is_unchanged_and_an_old_summary_without_population_is_full(staged):
    w, _ = staged
    assert go(w, "run", "--design-digest", digest_of(w), client=ModelClient()) == 0
    (folder,) = run_dirs(w)
    summary = summary_of(folder)
    assert set(summary) == {"design_digest", "identity_fingerprint", "rows", "states", "projection_digest", "stopped", "loud", "void"}
    assert pr.summary_population(summary) == pr.POPULATION_FULL and pr.summary_machine(summary) == pr.MACHINE_BLACKWELL
    assert pr.summary_population({"population": ""}) == "full"


def test_the_spark_run_needs_the_quiet_window_attested_and_asks_nothing_without_it(staged, capsys):
    w, _ = staged
    gw = Gateway()
    capsys.readouterr()
    assert sgo(w, "run", "--design-digest", digest_of(w), "--machine", "spark", spark=spark_client(gateway=gw)) == cli.ExitCode.FAIL
    assert "--quiet-attested-by" in capsys.readouterr().out and gw.bodies == [] and run_dirs(w) == []
    assert sgo(w, "run", "--design-digest", digest_of(w), "--machine", "spark", "--quiet-attested-by", "  ",
               spark=spark_client(gateway=gw)) == cli.ExitCode.FAIL
    assert sgo(w, "repeat-check", "--design-digest", digest_of(w), "--machine", "spark", spark=spark_client(gateway=gw)) == cli.ExitCode.FAIL
    assert gw.bodies == []
    # the flag means nothing on the Blackwell, so it is refused rather than silently not recorded
    assert go(w, "run", "--design-digest", digest_of(w), "--quiet-attested-by", "Tester") == cli.ExitCode.FAIL


def test_a_hash_change_during_the_spark_run_stops_it_with_identity_changed_and_stores_nothing_more(staged, capsys):
    w, _ = staged

    def swap(reader):
        if reader.calls == 6:  # the probe after the fourth row's answer
            reader.fields["checkpoint"] = "vendor/Another-Checkpoint"

    reader = Reader(on_call=swap)
    capsys.readouterr()
    assert sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=spark_client(reader)) == cli.ExitCode.FAIL
    assert "STOPPED identity_changed" in capsys.readouterr().out
    (folder,) = run_dirs(w)
    summary = summary_of(folder)
    assert summary["stop_reason"] == "identity_changed" and summary["stopped"] == "weights"
    assert len(summary["spark_identity"]["identity_shas_seen"]) == 2
    assert len(pr.all_states(folder)) < 10  # the run did not go on


def test_a_run_id_change_with_the_same_hash_is_recorded_and_the_run_goes_on(staged):
    w, _ = staged

    def relaunch(reader):
        if reader.calls == 10:
            reader.run_id = "u20261212-110000-bbbbbbbb"

    reader = Reader(on_call=relaunch)
    assert sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=spark_client(reader)) == 0
    (folder,) = run_dirs(w)
    snap = summary_of(folder)["spark_identity"]
    assert snap["run_id_changed"] and snap["run_ids"] == [RUN_ID, "u20261212-110000-bbbbbbbb"] and len(snap["identity_shas_seen"]) == 1
    assert summary_of(folder)["stopped"] is None


def test_a_resumed_spark_run_keeps_the_run_ids_of_the_earlier_session(staged):
    w, _ = staged
    first = Reader()
    gw = Gateway()
    stop = {"n": 0}

    class Dies(Gateway):
        def send(self, request, **kw):
            stop["n"] += 1
            if stop["n"] > 5:
                raise requests.exceptions.ConnectionError("down")
            return super().send(request, **kw)

    reader1 = Reader(on_call=lambda r: setattr(r, "run_id", "u20261212-090000-cccccccc"))
    sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=spark_client(reader1, Dies()))
    assert sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=spark_client(first, gw)) in (0, 1)
    (folder,) = run_dirs(w)
    summary = summary_of(folder)
    assert summary["spark_identity"]["run_ids"] == ["u20261212-090000-cccccccc", RUN_ID]
    assert len(summary["quiet_attestations"]) == 2


def test_the_spark_repeat_check_draws_from_non_withheld_key_rows_only_and_says_so(staged, capsys):
    w, private = staged
    gw = Gateway()
    assert sgo(w, "run", "--design-digest", digest_of(w), *attest(), spark=spark_client(gateway=gw)) == 0
    gw.bodies.clear()
    capsys.readouterr()
    assert sgo(w, "repeat-check", "--design-digest", digest_of(w), *attest(), spark=spark_client(gateway=gw),
               probe=PrivateMarkProbe(names_of(w, private))) == 0
    out = capsys.readouterr().out
    assert "drawn from non-withheld key rows only" in out and f"{len(private)} withheld" in out
    assert PRIV not in gw.text()
    (folder,) = run_dirs(w)
    record = json.loads((folder / "repeat_check.json").read_text(encoding="utf-8"))
    kept_key = len(key_ids(w)) - len(private)
    assert len(record["checked"]) == len(gw.bodies) == min(pr.REPEAT_ROWS, kept_key)  # every non-withheld key row, up to 20
    assert not private & set(record["checked"]) and record["drawn_from"] == "non_withheld_key_rows"
    assert record["machine"] == "spark" and record["spark_identity"]["run_ids"] == [RUN_ID]


# =========================================================================== trial --machine spark
def test_the_spark_trial_records_the_private_canary_as_withheld_and_never_sends_it(world, capsys):
    gw = Gateway()
    capsys.readouterr()
    code = sgo(world, "trial", "--machine", "spark", "--canaries", "3", spark=spark_client(gateway=gw),
               )
    out = capsys.readouterr().out
    assert code == 0
    assert "withheld=2" in out and "population=private_withheld" in out
    assert len(gw.bodies) == 1  # the first canary only: it goes down the cleared path
    ledger = json.loads((world.work / pk.TRIAL_DIR / pk.TRIAL_INPUTS_FILE).read_text(encoding="utf-8"))
    canaries = sorted(p.name for p in (world.work / pk.TRIAL_DIR / "canaries").glob("*.epub"))
    assert len(canaries) == 3 and len(ledger) == 3
    tokens = [name[len("canary_"):-len(".epub")] for name in canaries]
    shown = [t for t in tokens if f"canary_tokens={t}" in out or f"canary_tokens=" in out and t in out]
    assert len(shown) == 1  # only the cleared canary's token is printed
    for token in tokens:
        if token not in out:
            assert token not in gw.text()  # a private canary's token was never in a request
    (withheld,) = list((world.work / pk.TRIAL_DIR).rglob("withheld.json"))
    record = json.loads(withheld.read_text(encoding="utf-8"))
    assert record["population"] == "private_withheld" and len(record["withheld"]) == 2


def test_the_spark_trial_takes_no_control_file(world, capsys, tmp_path):
    gw = Gateway()
    control = tmp_path / "control.pdf"
    control.write_bytes(b"%PDF control")
    assert sgo(world, "trial", "--machine", "spark", "--control", str(control), spark=spark_client(gateway=gw)) == cli.ExitCode.FAIL
    assert gw.bodies == []


# =========================================================================== preflight --machine spark
def test_preflight_spark_needs_a_passing_probe_record_for_the_served_identity(staged, capsys):
    w, _ = staged
    reader = Reader()
    capsys.readouterr()
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == cli.ExitCode.FAIL
    out = capsys.readouterr().out
    assert "no_passing_probe_record" in out and reader.sha[:12] in out
    write_probe_record(w.root / "spark", "0" * 64)  # a record for another build
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == cli.ExitCode.FAIL
    write_probe_record(w.root / "spark", reader.sha, stamp="20261212T190000Z")
    capsys.readouterr()
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == 0
    out = capsys.readouterr().out
    assert "preflight: ok machine=spark" in out and f"fingerprint={reader.sha[:12]}" in out and RUN_ID in out
    assert "probe record probe-spark-20261212T190000Z" in out


def test_preflight_spark_prints_withheld_and_compared_counts_per_source_and_role(staged, capsys):
    w, private = staged
    reader = Reader()
    write_probe_record(w.root / "spark", reader.sha)
    capsys.readouterr()
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == 0
    out = capsys.readouterr().out
    m = manifest(w)
    key = {r["row_id"]: r for r in pf.key_rows(m)}
    n_withheld = len(private)
    assert f"population total compared={len(key) - n_withheld + sum(1 for r in m['rows'] if r['role'] == pf.ROLE_SHELVED)} withheld={n_withheld}" in out
    assert "population source=downloads role=key" in out and "population source=review role=pilot" in out
    assert "population source=shelf role=shelved" in out and "withheld=0" in out
    review = next(line for line in out.splitlines() if "source=review role=pilot" in line)
    assert "withheld=3" in review and "non_library_withheld=3" in review
    assert SENTINEL not in out


def test_preflight_spark_fails_once_a_key_row_has_moved(staged, capsys):
    w, _ = staged
    reader = Reader()
    write_probe_record(w.root / "spark", reader.sha)
    victim = sorted(r["row_id"] for r in pf.key_rows(manifest(w)))[0]
    by_id = {r["row_id"]: r for r in manifest(w)["rows"]}
    Path(by_id[victim]["path"]).unlink()
    capsys.readouterr()
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == cli.ExitCode.FAIL
    out = capsys.readouterr().out
    assert "key_rows_moved" in out and victim in out and "not run" in out
    assert SENTINEL not in out and by_id[victim]["path"] not in out


def test_a_spark_command_marks_its_model_calls_as_measurement_and_restores_the_environment(staged, monkeypatch):
    w, _ = staged
    monkeypatch.setenv("EBOOK_LLM_JOB_KIND", "production")
    seen: list[str | None] = []
    reader = Reader(on_call=lambda r: seen.append(os.environ.get("EBOOK_LLM_JOB_KIND")))
    write_probe_record(w.root / "spark", reader.sha)
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == 0
    assert seen and set(seen) == {"measurement"}
    assert os.environ["EBOOK_LLM_JOB_KIND"] == "production"
    monkeypatch.delenv("EBOOK_LLM_JOB_KIND")
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(reader)) == 0
    assert "EBOOK_LLM_JOB_KIND" not in os.environ


def test_preflight_spark_names_the_reason_when_the_spark_is_not_available(staged, capsys):
    w, _ = staged
    capsys.readouterr()
    assert sgo(w, "preflight", "--machine", "spark", spark=spark_client(Reader(available=False, reason="tunnel:not_running"))) == cli.ExitCode.FAIL
    out = capsys.readouterr().out
    assert "identity unavailable (spark_unavailable:tunnel:not_running)" in out and "preflight: FAIL identity" in out


def test_without_a_spark_target_in_the_settings_preflight_fails_and_asks_nothing(staged, capsys):
    w, _ = staged
    capsys.readouterr()
    code = cli.main(["--settings", str(w.settings), "preflight", "--machine", "spark"], ignore_check=lambda p: True,
                    now=lambda: NOW, pages_fn=lambda p: 9, probe=TextProbe())
    assert code == cli.ExitCode.FAIL and "spark_unavailable:target_config" in capsys.readouterr().out


# =========================================================================== score and compare
def two_builds(w, *, shift=0, reader=None, spark_gw=None):
    """A sealed world with a full Blackwell run and a Spark run, both with a repeat check."""
    d = digest_of(w)
    assert go(w, "run", "--design-digest", d, client=ModelClient()) == 0
    assert go(w, "repeat-check", "--design-digest", d, client=ModelClient()) in (0, 1)
    reader = reader or Reader()
    gw = spark_gw or Gateway(shift=shift)
    assert sgo(w, "run", "--design-digest", d, *attest(), spark=spark_client(reader, gw)) == 0
    assert sgo(w, "repeat-check", "--design-digest", d, *attest(), spark=spark_client(reader, gw)) in (0, 1)
    return d, reader, identity().fingerprint[:12], reader.sha[:12]


def test_score_spark_is_provisional_names_its_own_file_and_leaves_the_blackwell_summary_alone(staged, capsys):
    w, private = staged
    d, reader, fb, fs = two_builds(w)
    out_dir = w.root / "tr"
    assert go(w, "score", "--design-digest", d, "--report-dir", str(out_dir), "--fingerprint", fb) == 0
    blackwell_summary = (out_dir / "summary.md").read_bytes()
    blackwell_folder = {p.name: p.read_bytes() for p in next(f for f in run_dirs(w) if f.name.endswith(fb)).iterdir() if p.is_file()}
    capsys.readouterr()
    assert sgo(w, "score", "--design-digest", d, "--report-dir", str(out_dir), "--fingerprint", fs, "--machine", "spark") == cli.ExitCode.WARN
    out = capsys.readouterr().out
    assert "provisional=yes" in out
    text = (out_dir / f"summary-spark-{fs}.md").read_text(encoding="utf-8")
    assert "PROVISIONAL" in text and "Non-library error rates are withheld" in text and f"{len(private)} private rows were withheld" in text
    assert d in text  # the design digest the scorer reports is the frozen one
    assert (out_dir / "summary.md").read_bytes() == blackwell_summary  # the Blackwell's summary keeps its bytes
    assert blackwell_folder == {p.name: p.read_bytes() for p in next(f for f in run_dirs(w) if f.name.endswith(fb)).iterdir() if p.is_file()}
    spark_folder = next(f for f in run_dirs(w) if f.name.endswith(fs))
    report = json.loads((spark_folder / "report.json").read_text(encoding="utf-8"))["result"]
    assert report["provisional"] and report["unassessed"] == len(private)
    assert all(b["book_or_not"]["non_library_shown_as_library"] is None for b in report["sources"].values())
    assert all(d_["show"] == "provisional" for d_ in report["decisions"].values())
    assert SENTINEL not in text and "decision=provisional" in out


def test_score_spark_never_overwrites_an_existing_summary_and_writes_nothing(staged, capsys):
    w, _ = staged
    d, reader, fb, fs = two_builds(w)
    out_dir = w.root / "tr"
    assert sgo(w, "score", "--design-digest", d, "--report-dir", str(out_dir), "--fingerprint", fs, "--machine", "spark") == cli.ExitCode.WARN
    spark_folder = next(f for f in run_dirs(w) if f.name.endswith(fs))
    target_file = out_dir / f"summary-spark-{fs}.md"
    target_file.write_text("kept by hand", encoding="utf-8")
    for p in (spark_folder / "report.md", spark_folder / "report.json", spark_folder / "adjudication_sheet.csv"):
        p.unlink()
    before = sorted(str(p.relative_to(w.root)) for p in w.root.rglob("*") if p.is_file())
    capsys.readouterr()
    assert sgo(w, "score", "--design-digest", d, "--report-dir", str(out_dir), "--fingerprint", fs, "--machine", "spark") == cli.ExitCode.FAIL
    assert "never overwritten" in capsys.readouterr().out
    assert target_file.read_text(encoding="utf-8") == "kept by hand"
    assert before == sorted(str(p.relative_to(w.root)) for p in w.root.rglob("*") if p.is_file())  # not one file was written


def test_each_machine_scores_only_its_own_runs(staged, capsys):
    w, _ = staged
    d, reader, fb, fs = two_builds(w)
    out_dir = str(w.root / "tr")
    capsys.readouterr()
    assert go(w, "score", "--design-digest", d, "--report-dir", out_dir, "--fingerprint", fs) == cli.ExitCode.FAIL
    assert "made on the spark" in capsys.readouterr().out
    assert sgo(w, "score", "--design-digest", d, "--report-dir", out_dir, "--fingerprint", fb, "--machine", "spark") == cli.ExitCode.FAIL
    assert "made on the blackwell" in capsys.readouterr().out
    assert not (w.root / "tr").exists()


def run_compare(w, fb, fs, *, now=NOW, extra=()):
    return sgo(w, "compare", "--blackwell", fb, "--spark", fs, *extra, now=now)


def test_compare_writes_counts_only_with_both_identities_the_departure_and_the_provisional_status(staged, capsys):
    w, private = staged
    d, reader, fb, fs = two_builds(w)
    capsys.readouterr()
    code = run_compare(w, fb, fs, extra=("--design-digest", d))
    out = capsys.readouterr().out
    assert code == 0, out
    stamp = "20270115T080000Z"
    md = (w.root / "spark" / f"r2-compare-{stamp}.md").read_text(encoding="utf-8")
    record = json.loads((w.root / "spark" / f"r2-compare-{stamp}.json").read_text(encoding="utf-8"))
    assert record["schema"] == "eb403-r2-compare-v1" and record["gate"] == "pass"
    assert record["spark"]["frozen_rule_status"] == "provisional by the frozen rule" and "provisional by the frozen rule" in md
    assert record["blackwell"]["fingerprint"] == identity().fingerprint and record["spark"]["fingerprint"] == reader.sha
    assert record["spark"]["identity"]["fields"] == SPARK_FIELDS and record["spark"]["identity"]["run_ids"] == [RUN_ID]
    assert record["spark"]["repeat_check"].endswith("rows differing") and record["blackwell"]["repeat_check"].endswith("rows differing")
    assert record["spark"]["quiet_attested"] and record["spark"]["quiet_attested_at"] == "2027-01-15T08:00:00Z"
    assert "Departure from the EB-366 preregistration" in record["departure"] and f"the {len(private)} key and pilot rows" in record["departure"]
    assert record["population"]["excluded"]["withheld"] == len(private)
    assert record["margin"]["right_as_shown_per_source_max_below"] == 2 and record["margin"]["non_library_shown_total_max_above"] == 1
    # counts only: no sentinel, no path, no file name, and no name of the person who attested
    blob = md + json.dumps(record)
    assert SENTINEL not in blob and "Tester" not in blob and str(w.root) not in blob
    assert not any(Path(r["path"]).name in blob for r in manifest(w)["rows"])
    assert f"compare: gate=pass paired={record['population']['paired']}" in out and "spark run_id unchanged" in out
    # the one cleared non-library row is shown as a library book by both builds' stand-in models
    assert "non_library_shown_as_library blackwell=1 spark=1" in out
    # the clause arithmetic in the record is the margin applied to the record's own counts
    for source, v in record["sources"].items():
        if v["tested"]:
            assert v["right_clause_ok"] == (v["spark"]["right_as_shown"] >= v["blackwell"]["right_as_shown"] - 2)
    assert record["non_library_coverage"]["review"]["non_library_key_rows"] == 4
    assert record["non_library_coverage"]["review"]["non_library_compared"] == 1  # the three private ones were withheld


def test_compare_applies_the_margin_to_the_real_runs_and_fails_when_the_spark_does_worse(staged, capsys):
    w, _ = staged
    # a Spark that answers every row with a different shelf: far fewer rows right than the Blackwell
    d, reader, fb, fs = two_builds(w, spark_gw=Gateway(shift=3))
    capsys.readouterr()
    code = run_compare(w, fb, fs)
    out = capsys.readouterr().out
    record = json.loads((w.root / "spark" / "r2-compare-20270115T080000Z.json").read_text(encoding="utf-8"))
    losses = [v["right_as_shown_delta"] for v in record["sources"].values() if v["tested"]]
    assert min(losses) < -2, losses  # the fixture really makes the Spark worse than the margin allows
    assert code == cli.ExitCode.FAIL and record["gate"] == "fail" and "compare: fail:" in out
    assert any("right as shown" in r for r in record["reasons"])


def test_compare_reports_a_run_id_change_and_exits_with_a_warning(staged, capsys):
    w, _ = staged

    def relaunch(reader):
        if reader.calls == 12:
            reader.run_id = "u20261212-110000-bbbbbbbb"

    d, reader, fb, fs = two_builds(w, reader=Reader(on_call=relaunch))
    capsys.readouterr()
    assert run_compare(w, fb, fs) == cli.ExitCode.WARN
    out = capsys.readouterr().out
    record = json.loads((w.root / "spark" / "r2-compare-20270115T080000Z.json").read_text(encoding="utf-8"))
    assert "spark run_id CHANGED (2 seen)" in out and record["gate"] == "pass"
    assert record["run_id_change"]["during_run"] and "run_id changed" in (w.root / "spark" / "r2-compare-20270115T080000Z.md").read_text(encoding="utf-8")


def test_compare_could_not_assess_when_the_spark_build_changed_mid_run(staged, capsys):
    w, _ = staged
    d = digest_of(w)
    assert go(w, "run", "--design-digest", d, client=ModelClient()) == 0

    def swap(reader):
        if reader.calls == 8:
            reader.fields["checkpoint"] = "vendor/Another-Checkpoint"

    reader = Reader(on_call=swap)
    assert sgo(w, "run", "--design-digest", d, *attest(), spark=spark_client(reader)) == cli.ExitCode.FAIL
    capsys.readouterr()
    code = run_compare(w, identity().fingerprint[:12], spark_fp_of(w, d))
    out = capsys.readouterr().out
    assert code == cli.ExitCode.FAIL and "gate=could_not_assess" in out and "changed during the run" in out


def spark_fp_of(w, digest) -> str:
    folder = next(f for f in run_dirs(w) if summary_of(f).get("machine") == "spark")
    return folder.name.split("-", 1)[1]


def test_compare_never_overwrites_and_refuses_the_wrong_machine(staged, capsys):
    w, _ = staged
    d, reader, fb, fs = two_builds(w)
    capsys.readouterr()
    assert run_compare(w, fb, fs) == 0
    capsys.readouterr()
    assert run_compare(w, fb, fs) == cli.ExitCode.FAIL  # the same stamp
    assert "never overwritten" in capsys.readouterr().out
    assert run_compare(w, fs, fb, now=NOW + 60) == cli.ExitCode.FAIL  # the builds named the wrong way round
    assert "was made on the spark, not the blackwell" in capsys.readouterr().out
    assert run_compare(w, fb, fs, now=NOW + 120, extra=("--design-digest", d[:12])) == cli.ExitCode.FAIL
    assert sorted(p.name for p in (w.root / "spark").glob("r2-compare-*")) == ["r2-compare-20270115T080000Z.json", "r2-compare-20270115T080000Z.md"]


def test_compare_treats_an_old_blackwell_summary_without_population_as_full(staged, capsys):
    w, _ = staged
    d, reader, fb, fs = two_builds(w)
    folder = next(f for f in run_dirs(w) if f.name.endswith(fb))
    assert "population" not in summary_of(folder)  # what the unchanged Blackwell run wrote
    capsys.readouterr()
    assert run_compare(w, fb, fs) == 0
    summary = summary_of(folder)
    summary["population"] = "private_withheld"  # a Blackwell run that was not a full population cannot be the reference
    (folder / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    assert run_compare(w, fb, fs, now=NOW + 60) == cli.ExitCode.FAIL


def test_the_spark_measurement_module_is_only_imported_by_the_pilot_cli():
    tools = Path(__file__).resolve().parent.parent / "tools"
    importers = sorted(p.relative_to(tools).as_posix() for p in tools.rglob("*.py")
                       if "spark_measurement" in p.read_text(encoding="utf-8") and p.name != "spark_measurement.py")
    assert importers == ["book_intake_pilot.py"]
