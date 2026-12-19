"""EB-411: the text check of a whole converted book (``tools/text_check_book.py``).

No test talks to a model, a server or Calibre: the page check, the target resolver, the probe and the render are
all passed in. The real ``text_qa.check_page`` is used where its claim rules matter.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import text_check_book as tcb  # noqa: E402
import text_qa  # noqa: E402

LOCAL = {"provider": "local", "base_url": "http://localhost:8000/v1", "model": "sb-chat", "timeout": 120.0}
SECRET = "Phlogiston merchants of Antwerp"  # stands for book text: it must never reach stdout


def ok(*claims):
    return text_qa.PageCheck("ok", None, list(claims), {})


def claim(quote="tra ding", kind="split", severity="major"):
    return text_qa.Claim(quote, kind, severity, "why", 0, len(quote))


def scripted(results):
    """A page check that answers from a list, in page order, and records what it was asked."""
    asked = []

    def check(page_text, *, prompt=None, request=None):
        asked.append(page_text)
        result = results[len(asked) - 1]
        if isinstance(result, BaseException):
            raise result
        return result

    check.asked = asked
    return check


# =========================================================================== reading the pages
def test_every_page_is_checked_and_counted():
    check = scripted([ok(), ok(claim()), text_qa.PageCheck("failed", "timeout"), ok()])
    book = tcb.check_pages(["one", "two", "three", "four"], check=check, prompt="p")
    summary = tcb.summarize(book)
    assert check.asked == ["one", "two", "three", "four"]
    assert summary["pages"] == 4 and summary["pages_checked"] == 3 and summary["pages_failed"] == 1
    assert summary["failed_pages"] == [3] and summary["failure_classes"] == {"timeout": 1}
    assert summary["claims"] == 1 and summary["claims_by_kind"] == {"split": 1} and summary["claim_pages"] == [2]


def test_a_page_without_text_is_empty_not_failed_and_not_sent():
    check = scripted([ok(), ok()])
    book = tcb.check_pages(["one", "  \n ", "three"], check=check, prompt="p")
    summary = tcb.summarize(book)
    assert check.asked == ["one", "three"]
    assert summary["pages_empty"] == 1 and summary["pages_failed"] == 0 and summary["empty_pages"] == [2]


def test_it_stops_after_five_failed_pages_in_a_row_and_leaves_the_rest_unchecked():
    failed = text_qa.PageCheck("failed", "http_500")
    check = scripted([ok()] + [failed] * 5 + [ok()] * 4)
    book = tcb.check_pages(["p"] * 10, check=check, prompt="p")
    summary = tcb.summarize(book)
    assert len(check.asked) == 6
    assert book.stopped == "failures_in_a_row" and summary["pages_not_checked"] == 4
    assert tcb.verdict(summary) == (2, "failures_in_a_row")


def test_an_answered_page_or_an_empty_one_does_not_end_the_run_of_failures_early():
    failed = text_qa.PageCheck("failed", "timeout")
    # four failures, one answer, four failures: never five in a row
    check = scripted([failed] * 4 + [ok()] + [failed] * 4)
    book = tcb.check_pages(["p"] * 9, check=check, prompt="p")
    assert book.stopped is None and len(check.asked) == 9
    # an empty page between failures neither resets nor adds to the run
    check = scripted([failed] * 5)
    book = tcb.check_pages(["p", "p", "", "p", "p", "p"], check=check, prompt="p")
    assert book.stopped == "failures_in_a_row" and len(check.asked) == 5


def test_a_check_that_raises_is_a_failed_page_not_a_crash():
    check = scripted([RuntimeError("boom"), ok()])
    summary = tcb.summarize(tcb.check_pages(["one", "two"], check=check, prompt="p"))
    assert summary["pages_failed"] == 1 and summary["failure_classes"] == {"RuntimeError": 1}


@pytest.mark.parametrize("results, texts, expected", [
    ([ok(), ok()], ["a", "b"], (0, None)),
    ([ok(claim()), ok()], ["a", "b"], (1, None)),
    ([ok(), text_qa.PageCheck("failed", "truncated")], ["a", "b"], (1, None)),  # an unanswered page needs a look
    ([text_qa.PageCheck("failed", "timeout")] * 2, ["a", "b"], (2, "no_page_answered")),
    ([], ["", " "], (2, "no_text")),
])
def test_the_verdict(results, texts, expected):
    summary = tcb.summarize(tcb.check_pages(texts, check=scripted(results), prompt="p"))
    assert tcb.verdict(summary) == expected


# =========================================================================== the whole run
class Recorder:
    def __init__(self):
        self.rendered = []
        self.probed = []

    def render(self, book, calibre):
        self.rendered.append((book, calibre))
        return [f"{SECRET} one", f"{SECRET} the tra ding day", ""]

    def probe(self, base_url, model):
        self.probed.append((base_url, model))
        return {"probe_ok": True, "model_served": "x"}


def book_file(tmp_path, name="Some Book - Some Author.kfx"):
    path = tmp_path / name
    path.write_bytes(b"kfx")
    return path


def run(tmp_path, capsys, *, check=None, resolve=lambda: dict(LOCAL), rec=None, extra=(), book=None):
    rec = rec or Recorder()
    book = book or book_file(tmp_path)
    check = check or scripted([ok(), ok(claim("tra ding"))])
    out = tmp_path / "reports"
    code = tcb.main(["--input", str(book), "--out-dir", str(out), *extra],
                    render=rec.render, check=check, resolve=resolve, probe=rec.probe, find_calibre=lambda p: "calibre")
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1, lines
    return code, json.loads(lines[0]), out, rec


def test_a_run_prints_one_line_of_counts_and_keeps_the_book_text_in_the_local_reports(tmp_path, capsys):
    code, line, out, rec = run(tmp_path, capsys)
    assert code == 1 and line["event"] == "text_check_finished" and line["exit_code"] == 1
    assert line["pages"] == 3 and line["pages_checked"] == 2 and line["pages_empty"] == 1
    assert line["claims"] == 1 and line["claim_pages"] == [2] and line["claims_by_kind"] == {"split": 1}
    assert line["target"] == {"base_url": "http://localhost:8000/v1", "model": "sb-chat"}
    assert SECRET not in json.dumps(line) and "tra ding" not in json.dumps(line)
    report = json.loads(Path(line["report_json"]).read_text(encoding="utf-8"))
    assert report["schema"] == "eb411-text-check-v1" and report["summary"]["claims"] == 1
    assert report["pages"][1]["claims"][0]["quote"] == "tra ding"
    markdown = Path(line["report"]).read_text(encoding="utf-8")
    assert "tra ding" in markdown and "| 2 |" in markdown
    assert Path(line["report"]).parent == out


def test_a_clean_book_exits_0(tmp_path, capsys):
    code, line, _out, _rec = run(tmp_path, capsys, check=scripted([ok(), ok()]))
    assert code == 0 and line["claims"] == 0 and line["pages_failed"] == 0


def test_a_paid_text_provider_is_refused_before_any_render_or_request(tmp_path, capsys):
    check = scripted([])
    code, line, _out, rec = run(tmp_path, capsys, check=check, resolve=lambda: {**LOCAL, "provider": "claude"})
    assert (code, line["reason"]) == (2, "paid_provider")
    assert rec.rendered == [] and rec.probed == [] and check.asked == []


def test_the_real_resolver_sees_a_paid_provider_in_the_environment(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("EBOOK_TEXT_PROVIDER", "claude")
    code, line, _out, rec = run(tmp_path, capsys, resolve=tcb.resolve_text_target)
    assert (code, line["reason"]) == (2, "paid_provider") and rec.rendered == []


def test_env_file_is_loaded_before_the_provider_is_read():
    # visual_qa loads .env when imported; the runner imports it at the top, so the provider check sees what
    # request_text will see.
    import importlib

    source = Path(tcb.__file__).read_text(encoding="utf-8")
    assert source.index("import visual_qa") < source.index("def run(")
    assert importlib.import_module("visual_qa") is tcb.visual_qa


def test_an_unavailable_text_machine_is_could_not_assess_and_nothing_is_rendered(tmp_path, capsys):
    rec = Recorder()
    rec.probe = lambda base_url, model: {"probe_ok": False, "reason": "Connection refused by host 10.0.0.9"}
    code, line, _out, _rec = run(tmp_path, capsys, rec=rec)
    assert (code, line["reason"]) == (2, "unavailable") and rec.rendered == []
    assert "Connection refused" not in json.dumps(line)


def test_a_bad_text_config_is_a_config_error(tmp_path, capsys):
    def bad():
        raise ValueError("Unsupported text LLM provider: 'x'")

    code, line, _out, _rec = run(tmp_path, capsys, resolve=bad)
    assert (code, line["reason"]) == (3, "config_error")


@pytest.mark.parametrize("error, reason", [
    (RuntimeError("Calibre conversion failed (exit 1)"), "render_failed"),
    (subprocess.TimeoutExpired("ebook-convert", 300), "render_timeout"),
    (KeyError("anything else"), "unexpected"),
])
def test_render_failures_are_infra_errors_with_fixed_reasons(tmp_path, capsys, error, reason):
    rec = Recorder()

    def render(book, calibre):
        raise error

    rec.render = render
    code, line, _out, _rec = run(tmp_path, capsys, rec=rec)
    assert (code, line["reason"]) == (3, reason)


def test_a_missing_book_or_calibre_is_an_infra_error(tmp_path, capsys):
    code = tcb.main(["--input", str(tmp_path / "absent.kfx"), "--out-dir", str(tmp_path)],
                    render=Recorder().render, check=scripted([]), resolve=lambda: dict(LOCAL),
                    probe=Recorder().probe, find_calibre=lambda p: "calibre")
    assert code == 3 and json.loads(capsys.readouterr().out)["reason"] == "input_missing"
    code = tcb.main(["--input", str(book_file(tmp_path)), "--out-dir", str(tmp_path)],
                    render=Recorder().render, check=scripted([]), resolve=lambda: dict(LOCAL),
                    probe=Recorder().probe, find_calibre=lambda p: None)
    assert code == 3 and json.loads(capsys.readouterr().out)["reason"] == "calibre_missing"


def test_a_bad_argument_exits_3_not_argparse_2(capsys):
    assert tcb.main(["--no-such-flag"]) == 3


def test_stopping_after_failures_still_writes_the_reports(tmp_path, capsys):
    failed = text_qa.PageCheck("failed", "timeout")
    rec = Recorder()
    rec.render = lambda book, calibre: ["p"] * 8
    code, line, _out, _rec = run(tmp_path, capsys, rec=rec, check=scripted([failed] * 5))
    assert (code, line["reason"]) == (2, "failures_in_a_row") and line["pages_not_checked"] == 3
    assert Path(line["report"]).is_file()


def test_report_names_stay_short_for_a_very_long_book_name(tmp_path, capsys):
    book = book_file(tmp_path, "A" * 180 + ".kfx")
    _code, line, out, _rec = run(tmp_path, capsys, book=book)
    assert len(Path(line["report"]).name) <= 90 and Path(line["report"]).parent == out


def test_the_default_folder_is_local_and_can_be_moved(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    monkeypatch.delenv("EBOOK_TEXT_CHECK_DIR", raising=False)
    assert tcb.report_dir(None) == tmp_path / "lad" / "EbookAutomation" / "text-check"
    monkeypatch.setenv("EBOOK_TEXT_CHECK_DIR", str(tmp_path / "elsewhere"))
    assert tcb.report_dir(None) == tmp_path / "elsewhere"
    assert tcb.report_dir(str(tmp_path / "cli")) == tmp_path / "cli"


# =========================================================================== rendering
def test_render_uses_a_short_copy_of_the_book_and_reads_each_page(tmp_path, monkeypatch):
    import fitz

    seen = {}

    def fake_convert(input_path, calibre_path, output_dir=None):
        seen["input"] = Path(input_path)
        seen["calibre"] = calibre_path
        pdf = Path(output_dir) / "book.pdf"
        doc = fitz.open()
        for words in ("first page words", "second page words"):
            doc.new_page().insert_text((72, 72), words)
        doc.save(str(pdf))
        doc.close()
        return str(pdf)

    monkeypatch.setattr(tcb.visual_qa, "convert_to_pdf", fake_convert)
    texts = tcb.render_page_texts(book_file(tmp_path, "B" * 200 + ".kfx"), "ebook-convert")
    assert seen["input"].name == "book.kfx" and seen["calibre"] == "ebook-convert"
    assert [t.strip() for t in texts] == ["first page words", "second page words"]
    assert not seen["input"].exists()  # the work copy is removed with its folder
