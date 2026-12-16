"""EB-407 (Stage C of EB-403): the per-job target resolver and its CLI (tools/llm_targets/resolve.py, cli.py).

No test contacts a real server. Identities come from ``validate_spark_status`` on a status body (the real
hash, no transport) or are built by hand, and the resolver's identity reader is injected. The one subprocess
test points the CLI at a settings file whose tunnel script does not exist, so the Spark port is never touched.
"""
from __future__ import annotations

import copy
import io
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import intake_input_check  # noqa: E402
from llm_targets import cli  # noqa: E402
from llm_targets import resolve as rs  # noqa: E402
from llm_targets.identity import (  # noqa: E402
    SPARK_IDENTITY_FIELDS,
    TargetIdentity,
    load_targets,
    spark_identity_sha,
    validate_spark_status,
)

SPARK_FIELDS = {
    "checkpoint": "dealignai/Qwen3.8-Flash-Next-ABLITERATED-FP8",
    "revision": "e6b9e4541bb6ff7c5a02410d22a1fa3c19d17eda",
    "precision": "fp8",
    "kv_precision": "bfloat16",
    "context": 131072,
    "alias": "sb-flash-unc",
    "image_id": "sha256:07c25a2f87be1fd3fbe021fa66a804310a39bdad650787b9b2cfc5d8ab83e91b",
    "source_revision": "4ccff141dbe992794f9da6c3aa23535b4f72000d",
}
RUN_ID = "u20261025-221040-17cadc49"
OTHER_RUN_ID = "u20261025-231111-aaaaaaaa"
NEW_REVISION = "f" * 40


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)
    for var in ("EBOOK_OCR_PROVIDER", "EBOOK_TEXT_PROVIDER"):
        monkeypatch.delenv(var, raising=False)


def real_settings() -> dict:
    return json.loads((REPO / "config" / "settings.json").read_text(encoding="utf-8"))


def entry_for(fields: dict | None = None, **over) -> dict:
    fields = dict(SPARK_FIELDS if fields is None else fields)
    entry = {
        "identity_sha256": spark_identity_sha(fields),
        "fields": fields,
        "evidence": ["data/batch_reports/eb403-spark/r3-report.md"],
        "date": "2026-12-15",
        "cleared_by": "Joe",
    }
    entry.update(over)
    return entry


def settings_with(entries=None, *, accept_new_revision: bool = False, **cleared_extra) -> dict:
    s = real_settings()
    spark = s["llm"]["targets"]["spark"]
    spark["cleared_for"] = {"ocr": [entry_for()] if entries is None else entries, **cleared_extra}
    if accept_new_revision:
        spark["accepted_checkpoints"].append(f"{SPARK_FIELDS['checkpoint']}@{NEW_REVISION}")
    return s


def served(**over) -> TargetIdentity:
    """The identity a real ``/tier-status`` body with these field overrides would produce."""
    body = {**SPARK_FIELDS, "state": "serving", "provenance_verified": True, "age_s": 3.0, "run_id": RUN_ID}
    body.update(over)
    cfg = load_targets(settings_with(accept_new_revision=True))["spark"]
    ident = validate_spark_status(body, cfg)
    assert ident.available, ident.reason
    return ident


class Reader:
    """An injected identity reader that records every call. ``None`` means "must not be called"."""

    def __init__(self, result: TargetIdentity | dict | None):
        self.result = result
        self.calls: list[str] = []

    def __call__(self, name, targets):
        self.calls.append(name)
        assert self.result is not None, "the identity reader must not be called here"
        if isinstance(self.result, dict):
            return self.result[name]
        return self.result


def unavailable(reason="tunnel:script_missing", machine="spark") -> TargetIdentity:
    return TargetIdentity.unavailable(machine, reason)


# --------------------------------------------------------------------------- resolve: happy path
def test_cleared_identity_resolves_for_ocr_with_its_values():
    reader = Reader(served())
    res = rs.resolve("ocr", "spark", settings=settings_with(), env={}, reader=reader)
    assert res.ok and res.refusal == "" and res.directed is True
    assert res.base_url == "http://127.0.0.1:13000/v1"
    assert res.model == "sb-flash-unc"
    assert res.timeout_s == 600  # llm.targets.spark.timeouts.vision
    assert res.n_ctx == 131072
    assert res.identity_sha == spark_identity_sha(SPARK_FIELDS)
    assert res.run_id == RUN_ID
    assert res.identity["checkpoint"] == SPARK_FIELDS["checkpoint"]
    assert reader.calls == ["spark"]
    out = res.to_json()
    assert out["ok"] is True
    assert out["pin"] == {"target": "spark", "identity_sha": res.identity_sha, "run_id": RUN_ID}


def test_conversion_text_is_refused_not_cleared_even_with_a_list_in_config():
    """Text failed R2, so there is no conversion_text list and nothing clears it: the resolver never reads one."""
    reader = Reader(None)  # must not even read the identity
    s = settings_with(conversion_text=[entry_for()])
    res = rs.resolve("conversion_text", "spark", settings=s, env={}, reader=reader)
    assert not res.ok and res.refusal == "not_cleared"
    assert reader.calls == []


def test_unknown_task_is_not_cleared():
    res = rs.resolve("vqa", "spark", settings=settings_with(), env={}, reader=Reader(None))
    assert not res.ok and res.refusal == "not_cleared"


# --------------------------------------------------------------------------- resolve: cleared or not
def test_new_image_id_is_reopen_eligible():
    new = served(image_id="sha256:" + "c" * 64)
    res = rs.resolve("ocr", "spark", settings=settings_with(), env={}, reader=Reader(new))
    assert not res.ok and res.refusal == "reopen_eligible"
    assert res.identity_sha == new.identity_sha  # the served hash is reported so Joe can probe it


def test_new_source_revision_is_reopen_eligible():
    res = rs.resolve("ocr", "spark", settings=settings_with(), env={},
                     reader=Reader(served(source_revision="9" * 40)))
    assert res.refusal == "reopen_eligible"


def test_new_checkpoint_revision_is_not_cleared():
    res = rs.resolve("ocr", "spark", settings=settings_with(accept_new_revision=True), env={},
                     reader=Reader(served(revision=NEW_REVISION)))
    assert not res.ok and res.refusal == "not_cleared"


@pytest.mark.parametrize("field,value", [("precision", "fp16"), ("kv_precision", "fp8"), ("context", 65536)])
def test_any_other_field_change_is_not_cleared(field, value):
    res = rs.resolve("ocr", "spark", settings=settings_with(), env={}, reader=Reader(served(**{field: value})))
    assert res.refusal == "not_cleared"


def test_empty_cleared_list_clears_nothing():
    res = rs.resolve("ocr", "spark", settings=settings_with(entries=[]), env={}, reader=Reader(served()))
    assert res.refusal == "not_cleared"


def test_every_committed_clearance_is_valid_and_its_evidence_passed_on_that_build():
    """A typo in a committed entry would silently clear nothing, and an entry whose report is missing, failed or
    measured another build would clear a machine on no evidence. Either way the commit is wrong."""
    settings = real_settings()
    assert set(settings["llm"]["targets"]["spark"]["cleared_for"]) == {"ocr"}  # text failed R2: no list for it
    entries, invalid = rs.cleared_entries(settings, "ocr")
    assert invalid == 0

    def stable(entry):
        return {k: entry.fields[k] for k in rs.REOPEN_STABLE_FIELDS}

    reports = {e.identity_sha: [(REPO / p).read_text(encoding="utf-8") for p in e.evidence] for e in entries}
    measured = [e for e in entries
                if any(e.identity_sha in t and "**Verdict: no worse**" in t for t in reports[e.identity_sha])]
    for entry in entries:
        assert any(entry.identity_sha in t for t in reports[entry.identity_sha]), "no evidence names this build"
        # A full pass on this build, or on one that differs only in image_id / source_revision (reopen rule).
        assert any(stable(entry) == stable(m) for m in measured), "no passing measurement covers this build"


def test_committed_config_allows_ocr_on_the_cleared_build_and_still_refuses_text():
    settings = real_settings()
    res = rs.resolve("ocr", "spark", settings=settings, env={}, reader=Reader(served()))
    assert res.ok and res.directed and res.identity_sha == spark_identity_sha(SPARK_FIELDS)
    text = rs.resolve("conversion_text", "spark", settings=settings, env={}, reader=Reader(None))
    assert text.refusal == "not_cleared"
    # A build nobody measured is refused by the committed config, not only by a constructed one.
    other = rs.resolve("ocr", "spark", settings=settings, env={}, reader=Reader(served(precision="fp4")))
    assert other.refusal == "not_cleared"


def test_missing_cleared_for_clears_nothing():
    s = real_settings()
    s["llm"]["targets"]["spark"].pop("cleared_for", None)
    assert rs.resolve("ocr", "spark", settings=s, env={}, reader=Reader(served())).refusal == "not_cleared"


# --------------------------------------------------------------------------- strict entry validation
def _mutate(fn):
    def build():
        e = entry_for()
        fn(e)
        return e
    return build


MALFORMED = {
    "hash_mismatch": lambda e: e.update(identity_sha256="0" * 64),
    "hash_uppercase_of_right_value": lambda e: e.update(identity_sha256=e["identity_sha256"].upper()),
    "hash_not_string": lambda e: e.update(identity_sha256=12345),
    "hash_missing": lambda e: e.pop("identity_sha256"),
    "fields_missing": lambda e: e.pop("fields"),
    "field_dropped": lambda e: e["fields"].pop("image_id"),
    "field_extra": lambda e: e["fields"].update(extra="x"),
    "context_string": lambda e: e["fields"].update(context="131072"),
    "context_bool": lambda e: e["fields"].update(context=True),
    "field_empty": lambda e: e["fields"].update(alias=""),
    "fields_changed_hash_kept": lambda e: e["fields"].update(precision="fp16"),
    "evidence_missing": lambda e: e.pop("evidence"),
    "evidence_empty_list": lambda e: e.update(evidence=[]),
    "evidence_not_strings": lambda e: e.update(evidence=[1]),
    "evidence_blank": lambda e: e.update(evidence=[" "]),
    "date_missing": lambda e: e.pop("date"),
    "date_bad": lambda e: e.update(date="15/12/2026"),
    "date_impossible": lambda e: e.update(date="2026-13-45"),
    "cleared_by_missing": lambda e: e.pop("cleared_by"),
    "cleared_by_blank": lambda e: e.update(cleared_by="  "),
    "unknown_key": lambda e: e.update(note="x"),
}


@pytest.mark.parametrize("name", sorted(MALFORMED))
def test_a_malformed_entry_clears_nothing(name):
    entry = entry_for()
    MALFORMED[name](entry)
    res = rs.resolve("ocr", "spark", settings=settings_with(entries=[entry]), env={}, reader=Reader(served()))
    assert not res.ok and res.refusal == "not_cleared", name
    assert res.invalid_entries == 1


def test_a_bad_entry_does_not_poison_a_good_one():
    bad = entry_for()
    bad["date"] = "nope"
    res = rs.resolve("ocr", "spark", settings=settings_with(entries=[bad, entry_for()]), env={},
                     reader=Reader(served()))
    assert res.ok and res.invalid_entries == 1


@pytest.mark.parametrize("cleared_for", [[], "ocr", {"ocr": "x"}, {"ocr": {"a": 1}}, {"ocr": [None]}, {"ocr": ["x"]}, 7])
def test_malformed_containers_clear_nothing(cleared_for):
    s = real_settings()
    s["llm"]["targets"]["spark"]["cleared_for"] = cleared_for
    res = rs.resolve("ocr", "spark", settings=s, env={}, reader=Reader(served()))
    assert not res.ok and res.refusal == "not_cleared"


def test_duplicate_valid_entries_are_harmless():
    res = rs.resolve("ocr", "spark", settings=settings_with(entries=[entry_for(), entry_for()]), env={},
                     reader=Reader(served()))
    assert res.ok


# --------------------------------------------------------------------------- conflict
@pytest.mark.parametrize("env", [
    {"EBOOK_OCR_PROVIDER": "gemini"},
    {"EBOOK_OCR_PROVIDER": " Gemini "},
    {"EBOOK_TEXT_PROVIDER": "claude"},
    {"EBOOK_OCR_PROVIDER": "local", "EBOOK_TEXT_PROVIDER": "claude"},
])
def test_a_paid_switch_with_a_named_spark_target_is_a_conflict_and_nothing_is_asked(env):
    reader = Reader(None)
    res = rs.resolve("ocr", "spark", settings=settings_with(), env=env, reader=reader)
    assert not res.ok and res.refusal == "conflict"
    assert reader.calls == []  # no request to any host


def test_a_configured_paid_ocr_provider_is_a_conflict_too():
    s = settings_with()
    s["llm"]["ocr"]["provider"] = "gemini"
    reader = Reader(None)
    res = rs.resolve("ocr", "spark", settings=s, env={}, reader=reader)
    assert res.refusal == "conflict" and reader.calls == []


@pytest.mark.parametrize("env", [{}, {"EBOOK_OCR_PROVIDER": ""}, {"EBOOK_OCR_PROVIDER": "local"},
                                 {"EBOOK_TEXT_PROVIDER": "local"}])
def test_local_or_blank_switches_are_not_a_conflict(env):
    res = rs.resolve("ocr", "spark", settings=settings_with(), env=env, reader=Reader(served()))
    assert res.ok


def test_a_paid_switch_does_not_block_naming_r9700():
    res = rs.resolve("ocr", "r9700", settings=settings_with(), env={"EBOOK_OCR_PROVIDER": "gemini"},
                     reader=Reader(unavailable(machine="r9700", reason="models_unreachable")))
    assert res.ok and res.directed is False


# --------------------------------------------------------------------------- unavailable
def test_unavailable_spark_carries_the_identity_reason_and_never_falls_back():
    reader = Reader({"spark": unavailable("tunnel:script_missing"),
                     "blackwell": served(), "r9700": served()})
    res = rs.resolve("ocr", "spark", settings=settings_with(), env={}, reader=reader)
    assert not res.ok and res.refusal == "unavailable"
    assert res.reason == "unavailable:tunnel:script_missing"
    assert reader.calls == ["spark"]  # no blackwell, no r9700


# --------------------------------------------------------------------------- naming the other machines
def test_naming_r9700_is_naming_nothing_apart_from_the_identity():
    ident = TargetIdentity("r9700", True, "", {"model_served": "sb-vision", "n_ctx": 8192}, "ab" * 32)
    res = rs.resolve("ocr", "r9700", settings=settings_with(), env={}, reader=Reader(ident))
    assert res.ok and res.directed is False
    assert res.base_url == "" and res.model == "" and res.n_ctx is None
    assert res.identity_sha == "ab" * 32
    assert res.to_json()["directed"] is False


def test_an_unreachable_r9700_still_does_not_refuse():
    res = rs.resolve("ocr", "r9700", settings=settings_with(), env={}, reader=Reader(unavailable(machine="r9700")))
    assert res.ok and res.directed is False and res.identity_sha == ""
    assert res.identity_reason == "tunnel:script_missing"


def test_unknown_target_is_a_usage_error():
    with pytest.raises(rs.ResolveUsageError):
        rs.resolve("ocr", "gpu9000", settings=settings_with(), env={}, reader=Reader(None))


# --------------------------------------------------------------------------- check
def pin_of(ident: TargetIdentity) -> dict:
    return {"identity_sha": ident.identity_sha, "run_id": ident.run_id}


def test_check_passes_for_the_same_hash_and_run_id():
    ident = served()
    res = rs.check("spark", pin_of(ident), settings=settings_with(), reader=Reader(served()))
    assert res.ok and res.identity_sha == ident.identity_sha


def test_check_fails_for_the_same_hash_and_a_new_run_id():
    ident = served()
    res = rs.check("spark", pin_of(ident), settings=settings_with(), reader=Reader(served(run_id=OTHER_RUN_ID)))
    assert not res.ok and res.refusal == "changed" and res.reason == "changed:run_id"


def test_check_fails_for_a_new_hash():
    ident = served()
    res = rs.check("spark", pin_of(ident), settings=settings_with(),
                   reader=Reader(served(image_id="sha256:" + "d" * 64)))
    assert res.refusal == "changed" and res.reason == "changed:identity_sha"


def test_check_fails_when_the_target_is_now_unavailable():
    res = rs.check("spark", pin_of(served()), settings=settings_with(), reader=Reader(unavailable("stale")))
    assert res.refusal == "unavailable" and res.reason == "unavailable:stale"


@pytest.mark.parametrize("pin", [{}, {"identity_sha": "x"}, {"identity_sha": "", "run_id": RUN_ID},
                                 {"identity_sha": "a" * 64, "run_id": ""}, {"identity_sha": 1, "run_id": RUN_ID}])
def test_check_with_an_incomplete_pin_is_a_usage_error(pin):
    with pytest.raises(rs.ResolveUsageError):
        rs.check("spark", pin, settings=settings_with(), reader=Reader(None))


# --------------------------------------------------------------------------- intake roots
def fake_layout(*roots):
    class _Src:
        def __init__(self, root):
            self.root = Path(root)

    return lambda: [_Src(r) for r in roots]


def test_an_input_under_an_intake_source_root_is_refused(tmp_path):
    inbox = tmp_path / "_Inbox"
    (inbox / "sub").mkdir(parents=True)
    book = inbox / "sub" / "b.pdf"
    book.write_bytes(b"%PDF")
    res = rs.check_input(book, find_sources=fake_layout(inbox))
    assert not res.ok and res.refusal == "intake_source"


def test_case_differences_do_not_get_past_the_intake_check(tmp_path):
    inbox = tmp_path / "_Inbox"
    inbox.mkdir()
    book = inbox / "b.pdf"
    book.write_bytes(b"%PDF")
    swapped = Path(str(book).swapcase()) if os.name == "nt" else book
    assert rs.check_input(swapped, find_sources=fake_layout(inbox)).refusal == "intake_source"


def test_an_input_elsewhere_is_allowed(tmp_path):
    inbox = tmp_path / "_Inbox"
    inbox.mkdir()
    other = tmp_path / "Shelf"
    other.mkdir()
    book = other / "b.pdf"
    book.write_bytes(b"%PDF")
    assert rs.check_input(book, find_sources=fake_layout(inbox)).ok


def test_a_sibling_with_a_shared_name_prefix_is_not_under_the_root(tmp_path):
    inbox = tmp_path / "_Inbox"
    inbox.mkdir()
    sibling = tmp_path / "_Inbox-archive"
    sibling.mkdir()
    book = sibling / "b.pdf"
    book.write_bytes(b"%PDF")
    assert rs.check_input(book, find_sources=fake_layout(inbox)).ok


def test_an_unreadable_layout_fails_closed(tmp_path):
    def boom():
        raise RuntimeError("library: missing")

    res = rs.check_input(tmp_path / "b.pdf", find_sources=boom)
    assert not res.ok and res.refusal == "intake_source" and res.reason == "intake_source:unreadable"


# --------------------------------------------------------------------------- CLI (in process)
def run_cli(argv, *, reader=None):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, reader=reader, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def settings_file(tmp_path):
    def make(settings=None):
        path = tmp_path / "settings.json"
        path.write_text(json.dumps(settings or settings_with()), encoding="utf-8")
        return str(path)

    return make


def test_cli_resolve_prints_one_json_line_and_exits_zero(settings_file):
    code, out, err = run_cli(["resolve", "--task", "ocr", "--target", "spark", "--settings", settings_file()],
                             reader=Reader(served()))
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["ok"] is True and data["base_url"] == "http://127.0.0.1:13000/v1"
    assert data["pin"]["run_id"] == RUN_ID and data["n_ctx"] == 131072


def test_cli_unavailable_exits_nonzero_with_a_reason_and_nothing_else(settings_file):
    code, out, err = run_cli(["resolve", "--task", "ocr", "--target", "spark", "--settings", settings_file()],
                             reader=Reader(unavailable("stale")))
    assert code == 2
    lines = out.splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == {"ok": False, "refusal": "unavailable", "reason": "unavailable:stale",
                                    "task": "ocr", "target": "spark"}
    assert "Traceback" not in out + err


def test_cli_refuses_conversion_text(settings_file):
    code, out, _ = run_cli(["resolve", "--task", "conversion_text", "--target", "spark",
                            "--settings", settings_file()], reader=Reader(None))
    assert code == 2 and json.loads(out)["refusal"] == "not_cleared"


def test_cli_conflict_uses_the_process_environment(settings_file, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_PROVIDER", "gemini")
    code, out, _ = run_cli(["resolve", "--task", "ocr", "--target", "spark", "--settings", settings_file()],
                           reader=Reader(None))
    assert code == 2 and json.loads(out)["refusal"] == "conflict"


def test_cli_check_pass_and_fail(settings_file):
    ident = served()
    args = ["check", "--target", "spark", "--pin-sha", ident.identity_sha, "--pin-run-id", RUN_ID,
            "--settings", settings_file()]
    code, out, _ = run_cli(args, reader=Reader(served()))
    assert code == 0 and json.loads(out)["ok"] is True
    code, out, _ = run_cli(args, reader=Reader(served(run_id=OTHER_RUN_ID)))
    assert code == 2 and json.loads(out)["reason"] == "changed:run_id"


def test_cli_bad_usage_exits_3_with_one_json_line(settings_file):
    for argv in (["resolve"], ["resolve", "--task", "ocr", "--target", "nope"], ["frobnicate"], []):
        code, out, err = run_cli(argv, reader=Reader(None))
        assert code == 3, argv
        assert out.count("\n") <= 1
        if out:
            assert json.loads(out)["ok"] is False
        assert "Traceback" not in out + err


def test_cli_config_error_exits_3(tmp_path):
    bad = tmp_path / "s.json"
    bad.write_text("{}", encoding="utf-8")
    code, out, err = run_cli(["resolve", "--task", "ocr", "--target", "spark", "--settings", str(bad)],
                             reader=Reader(None))
    assert code == 3 and json.loads(out)["reason"] == "config_error"
    assert "Traceback" not in out + err


def test_input_check_cli(tmp_path):
    inbox = tmp_path / "_Inbox"
    inbox.mkdir()
    book = inbox / "b.pdf"
    book.write_bytes(b"%PDF")
    elsewhere = tmp_path / "x.pdf"
    elsewhere.write_bytes(b"%PDF")

    def run(path, finder=fake_layout(inbox)):
        out = io.StringIO()
        code = intake_input_check.main(["--path", str(path)], find_sources=finder, stdout=out)
        assert out.getvalue().count("\n") == 1
        return code, json.loads(out.getvalue())

    code, data = run(book)
    assert code == 2 and data["refusal"] == "intake_source" and data["reason"] == "intake_source:under_root"
    code, data = run(elsewhere)
    assert code == 0 and data["ok"] is True

    def boom():
        raise RuntimeError("library: missing")

    code, data = run(elsewhere, boom)
    assert code == 2 and data["reason"] == "intake_source:unreadable"
    out = io.StringIO()
    assert intake_input_check.main([], stdout=out) == 3 and json.loads(out.getvalue())["ok"] is False


# --------------------------------------------------------------------------- CLI (real process, no network)
def test_cli_subprocess_unavailable_is_one_json_line_and_exit_2(tmp_path):
    """Real process, real tunnel-script check: the script does not exist, so the port is never touched."""
    s = settings_with()
    spark = s["llm"]["targets"]["spark"]
    root = tmp_path / "no-sb"
    spark["sb_root"] = str(root)
    spark["tunnel_check_script"] = str(root / ".codex" / "spark-setup" / "Test-PilotTunnel.ps1")
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(s), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-I", str(REPO / "tools" / "llm_targets" / "cli.py"), "resolve", "--task", "ocr",
         "--target", "spark", "--settings", str(path)],
        capture_output=True, text=True, timeout=60, cwd=str(tmp_path), check=False,
    )
    assert proc.returncode == 2, proc.stderr
    lines = proc.stdout.splitlines()
    assert len(lines) == 1
    data = json.loads(lines[0])
    assert data["ok"] is False and data["refusal"] == "unavailable"
    assert data["reason"] == "unavailable:tunnel:script_missing"
    assert "Traceback" not in proc.stderr


# --------------------------------------------------------------------------- source hygiene
def test_resolver_modules_never_name_a_lifecycle_entry_point_or_a_cloud_host():
    text = "".join((REPO / "tools" / n).read_text(encoding="utf-8") for n in ("llm_targets/resolve.py", "llm_targets/cli.py", "intake_input_check.py"))
    for forbidden in ("Start-PilotTunnel", "Stop-PilotTunnel", "Ensure-SparkOperatorTunnel", "anthropic.com",
                      "googleapis.com", "openrouter.ai"):
        assert forbidden not in text


def test_identity_fields_in_the_entry_shape_match_the_readers_eight_fields():
    assert tuple(sorted(entry_for()["fields"])) == tuple(sorted(SPARK_IDENTITY_FIELDS))
    assert copy.deepcopy(entry_for()) == entry_for()
