"""EB-413: whole-book OCR retries a failed page, keeps the good ones, and never hides a failed directed job."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import gemini_ocr
import local_vlm_ocr as ocr
from llm_providers.base import VisionResponse


class FakeServer:
    """Answers one page per request; ``bad`` maps a page to how many more times it fails."""

    def __init__(self, bad=None):
        self.bad = dict(bad or {})
        self.asked: list[int] = []

    def describe(self, refresh=False):
        return {"base_url": "http://vision:8080/v1", "model_served": "sb-vision", "n_ctx": 32768,
                "total_slots": 1, "probe_ok": True, "model_path": "/m/vision.gguf", "build_info": "b1"}

    def output_budget_for(self, count):
        return 8192

    def call(self, payload):
        page = int(payload["messages"][1]["content"][0]["text"].split()[2])
        self.asked.append(page)
        if self.bad.get(page, 0) > 0:
            self.bad[page] -= 1
            raise RuntimeError(f"no answer for page {page}")
        return VisionResponse(f"<<PAGE:{page}>>\nText of page {page}.", 100, 20)


@pytest.fixture
def book(tmp_path, monkeypatch):
    """A four-page book and a way to run whole-book OCR on it against a fake server."""
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(b"%PDF-1.4 four pages")
    monkeypatch.setenv("EBOOK_OCR_PAGE_DIR", str(tmp_path / "pages"))
    for name in ("EBOOK_OCR_TARGET", "EBOOK_OCR_TARGET_IDENTITY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("LOCAL_LLM_N_CTX", "LOCAL_LLM_BASE_URL", "LOCAL_LLM_VISION_MODEL"):
        monkeypatch.setenv(name, "")
    monkeypatch.setenv("EBOOK_OCR_PROVIDER", "local")
    monkeypatch.setattr(ocr, "load_settings_json", lambda: {
        "visual_qa": {"local_base_url": "http://vision:8080/v1", "local_model": "sb-vision"}})
    monkeypatch.setattr(ocr, "_get_page_count", lambda path: 4)
    monkeypatch.setattr(ocr, "_ensure_safe_path", lambda path: (path, None))
    monkeypatch.setattr(ocr, "_cleanup_safe_path", lambda path: None)
    monkeypatch.setattr(ocr, "_render_pages", lambda path, pages, **kw: [(pages[0], b"png")])
    logs: list[str] = []

    def run(server, **kwargs):
        monkeypatch.setattr(ocr, "LocalVisionProvider", lambda **kw: server)
        return ocr.extract_text_ocr(str(pdf), logs.append, **kwargs)

    run.logs = logs
    return run


def test_a_page_that_fails_once_is_asked_again(book):
    server = FakeServer(bad={2: 1})
    result = book(server)
    assert server.asked == [1, 2, 2, 3, 4]
    assert result["failed_pages"] == [] and list(result["pages"]) == [1, 2, 3, 4]


def test_a_page_that_keeps_failing_rejects_the_book(book):
    server = FakeServer(bad={3: 9})
    assert book(server) is None
    assert server.asked == [1, 2, 3, 3]


def test_the_next_run_asks_only_for_the_missing_pages(book):
    assert book(FakeServer(bad={3: 9})) is None
    server = FakeServer()
    result = book(server)
    assert server.asked == [3, 4]
    assert result["text"].count("Text of page") == 4
    assert result["pages_reused"] == 2
    assert list(result["pages"]) == [1, 2, 3, 4]


def test_a_fresh_run_reads_every_page_again_and_replaces_the_saved_ones(book):
    book(FakeServer())
    server = FakeServer()
    assert book(server, reuse_pages=False)["pages_reused"] == 0
    assert server.asked == [1, 2, 3, 4]


def test_the_log_says_how_many_pages_were_reused(book):
    book(FakeServer(bad={3: 9}))
    book(FakeServer())
    assert any("2 of 4 pages already read by this build" in line for line in book.logs)


def test_page_remediation_still_asks_once_and_saves_nothing(book, tmp_path, monkeypatch):
    server = FakeServer(bad={2: 1})
    monkeypatch.setattr(ocr, "LocalVisionProvider", lambda **kw: server)
    result = ocr.remediate_pages_ocr(str(tmp_path / "book.pdf"), [1, 2], lambda m: None)
    assert server.asked == [1, 2] and result["failed_pages"] == [2]
    assert not (tmp_path / "pages").exists()


# -- a job that named its machine ----------------------------------------------------------------
def test_a_directed_job_stops_when_a_page_cannot_be_read(book, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_TARGET", "spark")
    with pytest.raises(ocr.DirectedOcrFailed) as caught:
        book(FakeServer(bad={3: 9}))
    message = str(caught.value)
    assert "spark" in message and "page 3" in message and "RuntimeError" in message
    assert "2 of 4 pages" in message


def test_a_directed_job_stops_when_the_machine_cannot_be_reached(book, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_TARGET", "r9700")
    server = FakeServer()
    server.describe = MagicMock(side_effect=ConnectionError("down"))
    with pytest.raises(ocr.DirectedOcrFailed, match="ConnectionError"):
        book(server)


def test_a_directed_job_never_uses_the_paid_provider(book, monkeypatch):
    paid = MagicMock(side_effect=AssertionError("paid call"))
    monkeypatch.setattr(gemini_ocr, "extract_text_gemini", paid)
    monkeypatch.setenv("EBOOK_OCR_TARGET", "r9700")
    monkeypatch.setenv("EBOOK_OCR_PROVIDER", "gemini")
    with pytest.raises(ocr.DirectedOcrFailed):
        book(FakeServer())
    paid.assert_not_called()


def test_a_directed_job_that_succeeds_returns_the_book(book, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_TARGET", "spark")
    assert book(FakeServer())["pages_processed"] == 4


def test_a_directed_remediation_that_repairs_nothing_stops(book, tmp_path, monkeypatch):
    monkeypatch.setenv("EBOOK_OCR_TARGET", "spark")
    monkeypatch.setattr(ocr, "LocalVisionProvider", lambda **kw: FakeServer(bad={2: 9}))
    with pytest.raises(ocr.DirectedOcrFailed):
        ocr.remediate_pages_ocr(str(tmp_path / "book.pdf"), [2], lambda m: None)


# -- EB-412: dotted leaders that run away --------------------------------------------------------
class DottedServer(FakeServer):
    """Page 2 is a contents page. Until told to leave the dots out, the answer drowns in them."""

    def __init__(self, learns=True, cut_off=""):
        super().__init__()
        self.learns, self.cut_off = learns, cut_off
        self.retried_timeouts = []

    def call(self, payload):
        page = int(payload["messages"][1]["content"][0]["text"].split()[2])
        if page != 2:
            return super().call(payload)
        self.asked.append(page)
        # The R9700's model runs on in spite of the sentence alone; a small penalty on repeats stops it.
        told = ("dots" in payload["messages"][1]["content"][-1]["text"]
                and 0 < payload.get("frequency_penalty", 0) <= 0.3)
        if told and self.learns:
            return VisionResponse("<<PAGE:2>>\nPreface 1\nThe Mill 5\nThe Bridge 9", 100, 20)
        if self.cut_off == "length":
            raise ocr.OutputTruncatedError("finish_reason length", 8192, 8192)
        if self.cut_off == "timeout":                   # the Spark's model is still writing dots after 120 s
            self.retried_timeouts.append(self.retry_timeouts)
            raise RuntimeError("no answer") from TimeoutError()
        return VisionResponse("<<PAGE:2>>\nPreface" + " ." * 800, 100, 20)


@pytest.mark.parametrize("cut_off", ["", "length", "timeout"])
def test_a_contents_page_lost_in_dots_is_asked_again_without_them(book, cut_off):
    server = DottedServer(cut_off=cut_off)
    result = book(server)
    assert server.asked == [1, 2, 2, 3, 4]
    assert "The Bridge 9" in result["pages"][2]


def test_a_first_request_that_times_out_is_not_sent_again_as_it_was(book):
    """The same request would run into the same 120 s, four times over."""
    server = DottedServer(cut_off="timeout", learns=False)
    assert book(server) is None
    assert server.retried_timeouts == [False, True]


def test_the_first_request_for_a_page_is_the_measured_one(book):
    server, sent = DottedServer(), []
    answer = server.call
    server.call = lambda payload: (sent.append(payload), answer(payload))[1]
    book(server)
    changed = ["frequency_penalty" in p or "dots" in p["messages"][1]["content"][-1]["text"] for p in sent]
    assert changed == [False, False, True, False, False]


def test_a_saved_page_lost_in_dots_is_read_again(book):
    book(DottedServer(learns=False))
    server = DottedServer()
    result = book(server)
    assert set(server.asked) == {2}
    assert "The Bridge 9" in result["pages"][2]
    later = DottedServer()
    assert book(later)["pages_reused"] == 4 and later.asked == []


def test_dots_that_do_not_go_away_keep_the_first_answer(book):
    result = book(DottedServer(learns=False))
    assert result["pages"][2].startswith("Preface")
    assert any("page 2" in line and "dots" in line for line in book.logs)


def test_ordinary_leaders_are_not_a_fault(book, monkeypatch):
    server = FakeServer()
    plain = server.call
    server.call = lambda payload: VisionResponse(
        plain(payload).raw_text + "\nThe Mill" + " ." * 30 + " 5", 100, 20)
    book(server)
    assert server.asked == [1, 2, 3, 4]
