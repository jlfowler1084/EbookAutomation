"""EB-406 Unit 5: OCR bench on degraded pages (tools/ocr_bench.py).

Synthetic PDFs only (generated here with PyMuPDF). No network, no real server, no archive/ directory:
the OCR call and the identity reader are faked, and a socket guard fails any test that reaches for the network.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import socket
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import ocr_bench as ob  # noqa: E402
from llm_targets import pins  # noqa: E402
from llm_targets.identity import TargetConfig, TargetIdentity  # noqa: E402


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)


# =========================================================================== synthetic PDFs
WORDS = ("river lantern harbour morning carried slowly across salt marsh while gulls turned above quiet "
         "village where nets dried beside painted doors children counted boats returned silver catches").split()
SENTINEL = "zzsentinelzz"
PAGE_W, PAGE_H = 300, 400


def body(seed: int, chars: int = 900) -> str:
    rng = random.Random(seed)
    out: list[str] = []
    while len(" ".join(out)) < chars:
        out.append(rng.choice(WORDS))
    return " ".join(out)


def _png(size=60) -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (size, size), "gray").save(buf, "PNG")
    return buf.getvalue()


def make_pdf(path: Path, kinds: list[str], *, producer: str = "", tag: int = 0) -> Path:
    import fitz

    doc = fitz.open()
    for n, kind in enumerate(kinds):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        seed = tag * 1000 + n
        text = (SENTINEL + " " if n == 0 else "") + body(seed)
        full = fitz.Rect(20, 20, 280, 360)
        if kind == "good":
            assert page.insert_textbox(full, text, fontsize=8) >= 0
        elif kind == "short":
            page.insert_textbox(full, body(seed, 80), fontsize=8)
        elif kind == "cid":
            page.insert_textbox(full, "(cid:12) " + text, fontsize=8)
        elif kind == "invisible":
            page.insert_textbox(full, text, fontsize=8)
            page.insert_text((20, 385), "hidden words", fontsize=6, render_mode=3)
        elif kind == "image":
            page.insert_textbox(full, text, fontsize=8)
            page.insert_image(fitz.Rect(40, 40, 200, 200), stream=_png())
        elif kind == "two_col":
            assert page.insert_textbox(fitz.Rect(20, 20, 140, 360), body(seed, 500), fontsize=8) >= 0
            assert page.insert_textbox(fitz.Rect(160, 20, 280, 360), body(seed + 7, 500), fontsize=8) >= 0
        else:
            raise AssertionError(kind)
    if producer:
        doc.set_metadata({"producer": producer})
    doc.save(str(path))
    doc.close()
    return path


class StubPage:
    """Just enough of a page for the checks that run before any geometry."""

    def __init__(self, text: str):
        self._text = text

    def get_text(self, *_a, **_k):
        return self._text


# =========================================================================== fixtures
def _baselines(path: Path) -> Path:
    path.write_text(json.dumps({
        "__metadata__": {"x": 1},
        "Alpha": {"pdf_pattern": "*Alpha*"},
        "Beta": {"pdf_pattern": "*Beta*", "pdf_exclude": "Excl"},
        "Gamma": {"pdf_pattern": "*Gamma*"},
    }), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    root = tmp_path_factory.mktemp("bench")
    archive = root / "archive"
    archive.mkdir()
    make_pdf(archive / "Alpha Book.pdf", ["good"] * 6, tag=1)
    make_pdf(archive / "Beta Book.pdf", ["good"] * 5 + ["short"], tag=2)
    (archive / "Gamma Book.epub").write_bytes(b"not a pdf")
    baselines = _baselines(root / "baselines.json")
    page_set = ob.draw_page_set(baselines, archive)
    page_set_path = root / "ocr-page-set.json"
    ob.write_json(page_set_path, page_set)
    loaded, sha = ob.load_page_set(page_set_path)
    work = root / "work"
    ob.build_degraded(loaded, sha, archive, work)
    problems, refs = ob.verify_page_set(loaded, sha, archive, work)
    assert problems == []
    return {"root": root, "archive": archive, "baselines": baselines, "page_set": loaded, "sha": sha,
            "page_set_path": page_set_path, "work": work, "refs": refs}


@pytest.fixture
def env(bench, tmp_path):
    """A private copy of the work folder (run records are written there) plus the shared page set."""
    work = tmp_path / "work"
    shutil.copytree(bench["work"], work)
    return {**bench, "work": work, "tmp": tmp_path}


def cfg_for(arm: str) -> TargetConfig:
    if arm == "spark":
        return TargetConfig(name="spark", base_url="http://127.0.0.1:13000/v1", model="sb-flash-unc")
    return TargetConfig(name="r9700", base_url="http://192.168.1.33:8080/v1", model="sb-vision")


def ident(arm: str, sha: str = "h1", run_id: str | None = None, available: bool = True) -> TargetIdentity:
    if not available:
        return TargetIdentity.unavailable(arm, "unreachable")
    if arm == "spark":
        return TargetIdentity("spark", True, "", {"context": 131072, "alias": "sb-flash-unc"}, sha,
                              run_id or "u20261212-100000-abcdef01", 3.0)
    return TargetIdentity("r9700", True, "", {"n_ctx": 32768, "model_served": "sb-vision"}, sha)


def fixed(identity: TargetIdentity):
    return lambda: identity


def make_fake_ocr(env, *, damage=None, calls=None):
    """An OCR stand-in: clean pages return the page's reference text, degraded ones the same text, then
    ``damage(arm, condition, key, text)`` may change it or return an OcrOutcome."""
    file_slug = {b["file"]: b["slug"] for b in env["page_set"]["books"]}

    def fn(pdf: Path, page: int, cfg: TargetConfig, n_ctx: int) -> ob.OcrOutcome:
        if pdf.parent.name == "degraded":
            stem = pdf.stem  # slug-p0003
            slug, page_no = stem.rsplit("-p", 1)
            key, condition = ob.page_key(slug, int(page_no)), "degraded"
        else:
            key, condition = ob.page_key(file_slug[pdf.name], page), "clean"
        if calls is not None:
            calls.append((cfg.name, key, condition, n_ctx))
        text = env["refs"][key]
        if damage:
            changed = damage(cfg.name, condition, key, text)
            if isinstance(changed, ob.OcrOutcome):
                return changed
            text = changed
        return ob.OcrOutcome(text, None, {"model_served": cfg.model, "n_ctx": n_ctx, "dpi_effective": 200})

    return fn


def do_run(env, arm, *, ocr_fn=None, identity_reader=None, attested_by=None, minute=0, record=True, items=None):
    base = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc) + timedelta(minutes=minute)
    ticks = iter(range(10_000))
    items = items if items is not None else ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])
    return ob.run_arm(
        arm, cfg_for(arm), items, page_set_sha=env["sha"], work_dir=env["work"],
        ocr_fn=ocr_fn or make_fake_ocr(env), identity_reader=identity_reader or fixed(ident(arm)),
        attested_by=attested_by, record=record, now=lambda: base + timedelta(seconds=next(ticks)),
        sleep=lambda s: None,
    )


# =========================================================================== CER and normalisation
def test_cer_identical_is_zero_and_one_substitution_in_100_is_one_percent():
    ref = ("abcdefghij" * 10)
    assert len(ref) == 100
    assert ob.cer(ref, ref) == 0.0
    hyp = "X" + ref[1:]
    assert ob.cer(ref, hyp) == pytest.approx(0.01)


def test_cer_is_capped_and_handles_empty():
    assert ob.cer("abc", "abcdefgh" * 5) == 1.0
    assert ob.cer("abc", "") == 1.0
    assert ob.cer("", "") == 0.0


def test_edit_distance_matches_plain_dynamic_programming():
    def dp(a, b):
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]

    rng = random.Random(7)
    for _ in range(400):
        a = "".join(rng.choice("abc ") for _ in range(rng.randint(0, 40)))
        b = "".join(rng.choice("abcd") for _ in range(rng.randint(0, 40)))
        assert ob.edit_distance(a, b) == dp(a, b)


@pytest.mark.parametrize("raw, expected", [
    ("\ufb01nd the o\ufb03ce", "find the office"),                       # ligatures (NFKC)
    ("a hyphen-\nated word", "a hyphenated word"),                       # line-end hyphenation joined
    ("a hyphen-\n  ated word", "a hyphenated word"),
    ("soft\u00adhyphen and hy\u00ad\nphen", "softhyphen and hyphen"),     # soft hyphens
    ("\u201cquoted\u201d and \u2018single\u2019", "\"quoted\" and 'single'"),
    ("en\u2013dash em\u2014dash minus\u2212", "en-dash em-dash minus-"),
    ("  many   spaces\n\nand\tlines ", "many spaces and lines"),
    ("Case Is KEPT", "Case Is KEPT"),
    ("well - known and -5 and a-b", "well - known and -5 and a-b"),    # mid-line hyphens untouched
    ("dash\u2014\nbreak", "dash- break"),                                # an em dash at a line end is not a hyphen
    # the markup the production OCR prompt asks for is folded out
    ("territorial.[^21] and [^b]", "territorial.21 and b"),             # footnote markers
    ("an *italic* and **bold** and ***both*** word", "an italic and bold and both word"),
    ("## Chapter One\n> a quoted line\n  ### Sub", "Chapter One a quoted line Sub"),
    ("scene\n* * *\nbreak", "scene * * * break"),                       # spaced asterisks are not emphasis
    # other markup stays and counts as error
    ("[Kissinger meeting](https://example.com)", "[Kissinger meeting](https://example.com)"),
    ("note.^[1]", "note.^[1]"),
    ("#1 bestseller", "#1 bestseller"),                                  # no space after '#': not a heading
])
def test_normalisation(raw, expected):
    assert ob.normalise(raw) == expected


def test_prompt_markup_in_a_transcription_matches_the_plain_reference():
    reference = "The figures were territorial.21 He wrote piso there."
    hypothesis = "## The figures\nwere territorial.[^21] He wrote *piso* there."
    assert ob.cer(ob.normalise(reference), ob.normalise(hypothesis)) == 0.0


def _running_header_pdf(path: Path) -> Path:
    """Six pages: alternating verso/recto running headers, bottom page numbers, a body block, a footnote
    line in the bottom band on page 2 and a one-off section heading in the bottom band on page 4."""
    import fitz

    doc = fitz.open()
    for n in range(6):
        number = 10 + n
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        header = f"{number} The Harbour Book" if number % 2 == 0 else f"Salt and Silver {number}"
        page.insert_text((20, 30), header, fontsize=8)
        assert page.insert_textbox(fitz.Rect(20, 60, 280, 330), body(700 + n, 700), fontsize=8) >= 0
        if n == 2:
            page.insert_text((20, 362), "1 A footnote citing pages 445 ff. of the record", fontsize=7)
        if n == 4:
            page.insert_text((20, 362), "THE GULLS RETURN", fontsize=9)
        page.insert_text((140, 388), str(number), fontsize=8)
    doc.save(str(path))
    doc.close()
    return path


def test_reference_leaves_out_running_headers_and_page_numbers(tmp_path):
    import fitz

    doc = fitz.open(_running_header_pdf(tmp_path / "headers.pdf"))
    try:
        cache: dict = {}
        refs = [ob.extract_reference(doc[i], cache) for i in range(doc.page_count)]
        for i, ref in enumerate(refs):
            number = 10 + i
            assert "Harbour Book" not in ref and "Salt and Silver" not in ref, i
            assert not ref.endswith(f" {number}"), i
            assert ob.normalise(body(700 + i, 700))[:60] in ref, i
        assert "A footnote citing pages 445 ff." in refs[2]                 # footnote in the band is kept
        assert "THE GULLS RETURN" in refs[4]                                  # one-off heading in the band is kept
        # the same answer without a shared cache (the run-time verification path)
        assert ob.extract_reference(doc[3]) == refs[3]
    finally:
        doc.close()


def test_a_long_block_in_the_edge_band_is_body_text(tmp_path):
    import fitz

    doc = fitz.open()
    for n in range(3):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        # a cropped page: body text starts at the very top, wholly inside the top band, and repeats nowhere
        page.insert_textbox(fitz.Rect(20, 2, 280, 46), body(800 + n, 150), fontsize=6)
        page.insert_textbox(fitz.Rect(20, 60, 280, 330), body(900 + n, 600), fontsize=8)
    path = tmp_path / "cropped.pdf"
    doc.save(str(path))
    doc.close()
    doc = fitz.open(path)
    try:
        ref = ob.extract_reference(doc[1])
        assert ob.normalise(body(801, 150))[:40] in ref
    finally:
        doc.close()


def test_ligature_and_hyphenation_make_reference_equal_to_transcription():
    assert ob.normalise("The \ufb01nal hyphen-\nated line") == ob.normalise("The final hyphenated line")


# =========================================================================== bootstrap and margin
def _run(arm, cers: dict[str, float | None], *, statuses=None, condition="degraded"):
    pages = []
    for key, value in cers.items():
        status = (statuses or {}).get(key, "ok" if value is not None else "truncated")
        pages.append({"key": key, "book": key.split("|")[0], "page": int(key.split("|p")[1]), "condition": condition,
                      "status": status, "cer": value, "hypothesis_sha256": None})
    return {"arm": arm, "pages": pages}


def _keys(books=3, per=4):
    return [f"b{b}|p{p}" for b in range(books) for p in range(1, per + 1)]


@pytest.mark.parametrize("diff, passes", [(0.005, True), (0.006, False), (0.0, True), (-0.01, True)])
def test_mean_upper_bound_margin_edges(diff, passes):
    keys = _keys()
    r = _run("r9700", {k: 0.10 for k in keys})
    s = _run("spark", {k: 0.10 + diff for k in keys})
    stats = ob.pair_condition(s, r, "degraded", ob.R3_MARGIN)
    assert stats["pages_paired"] == 12
    judged = ob.judge_pair(stats, ob.R3_MARGIN)
    assert (judged["status"] == "pass") is passes
    assert judged["checks"]["mean_upper_bound"] is passes


def test_upper_bound_is_above_the_mean_when_pages_vary():
    keys = _keys()
    rng = random.Random(3)
    r = _run("r9700", {k: 0.1 for k in keys})
    s = _run("spark", {k: 0.1 + rng.uniform(-0.02, 0.02) for k in keys})
    stats = ob.pair_condition(s, r, "degraded", ob.R3_MARGIN)
    assert stats["upper_bound_pp"] > stats["mean_diff_pp"]


def test_bootstrap_is_deterministic_for_a_frozen_seed():
    data = {"a": [0.01, 0.02, -0.01], "b": [0.0, 0.03], "c": [0.02]}
    kw = dict(resamples=500, seed=11, quantile=0.95)
    assert ob.cluster_bootstrap_upper(data, **kw) == ob.cluster_bootstrap_upper(data, **kw)
    assert ob.cluster_bootstrap_upper({}, **kw) is None


@pytest.mark.parametrize("over, tail_ok", [(2, True), (3, False)])
def test_tail_cap(over, tail_ok):
    keys = _keys()
    r = _run("r9700", {k: 0.10 for k in keys})
    s = _run("spark", {k: (0.17 if i < over else 0.10) for i, k in enumerate(keys)})
    stats = ob.pair_condition(s, r, "degraded", ob.R3_MARGIN)
    assert stats["tail_pages"] == over
    # judged on the tail alone: pretend the mean bound is fine
    judged = ob.judge_pair({**stats, "upper_bound_pp": 0.0}, ob.R3_MARGIN)
    assert judged["checks"]["tail_pages"] is tail_ok
    assert (judged["status"] == "pass") is tail_ok


def test_exactly_five_points_is_not_over_the_tail():
    keys = _keys(1, 2)
    r = _run("r9700", {k: 0.10 for k in keys})
    s = _run("spark", {k: 0.15 for k in keys})
    assert ob.pair_condition(s, r, "degraded", ob.R3_MARGIN)["tail_pages"] == 0


@pytest.mark.parametrize("spark_fail, ok", [(2, True), (3, False)])
def test_failure_counts_allow_one_more_than_r9700(spark_fail, ok):
    keys = _keys()
    r_cers = {k: (None if i == 0 else 0.1) for i, k in enumerate(keys)}      # r9700: 1 truncation
    s_cers = {k: (None if i < spark_fail else 0.1) for i, k in enumerate(keys)}
    stats = ob.pair_condition(_run("spark", s_cers), _run("r9700", r_cers), "degraded", ob.R3_MARGIN)
    assert stats["r9700_failures"]["total"] == 1 and stats["spark_failures"]["total"] == spark_fail
    assert ob.judge_pair({**stats, "upper_bound_pp": 0.0, "tail_pages": 0}, ob.R3_MARGIN)["checks"]["failures"] is ok


def test_truncated_pages_are_kept_apart_from_cer():
    keys = _keys(1, 3)
    r = _run("r9700", {k: 0.1 for k in keys})
    s = _run("spark", {keys[0]: None, keys[1]: 0.1, keys[2]: 0.1})
    stats = ob.pair_condition(s, r, "degraded", ob.R3_MARGIN)
    assert stats["pages_paired"] == 2 and stats["pages_unpaired"] == 1
    assert stats["spark_failures"]["truncated"] == 1


@pytest.mark.parametrize("statuses, verdict", [
    (["pass", "pass"], "no worse"),
    (["fail", "fail"], "worse"),
    (["pass", "fail"], "could not tell"),
    (["fail", "pass"], "could not tell"),
    (["pass", "could_not_assess"], "could not tell"),
])
def test_verdict_from_two_pairs(statuses, verdict):
    assert ob.overall_verdict([{"status": s} for s in statuses], arms_stable=True) == verdict


def test_unstable_arm_means_could_not_tell():
    assert ob.overall_verdict([{"status": "pass"}, {"status": "pass"}], arms_stable=False) == "could not tell"


# =========================================================================== eligibility and draw
def test_each_exclusion_reason_is_counted(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    make_pdf(archive / "Mixed.pdf", ["good", "short", "cid", "invisible", "image", "two_col", "good"], tag=5)
    make_pdf(archive / "Scanned.pdf", ["good", "good"], producer="ABBYY FineReader 14", tag=6)
    baselines = tmp_path / "b.json"
    baselines.write_text(json.dumps({"Mixed": {"pdf_pattern": "*Mixed*"},
                                     "Scanned": {"pdf_pattern": "*Scanned*"}}), encoding="utf-8")
    ps = ob.draw_page_set(baselines, archive)
    mixed, scanned = ps["books"]
    assert mixed["eligible_pages"] == 2
    assert mixed["exclusions"] == {"ocr_producer": 0, "cid_text": 1, "replacement_char": 0, "short_text": 1,
                                   "invisible_text": 1, "image_under_text": 1, "multi_column": 1}
    assert scanned["eligible_pages"] == 0 and scanned["exclusions"]["ocr_producer"] == 2 and scanned["pages"] == []
    assert ps["exclusions_total"]["ocr_producer"] == 2 and ps["exclusions_total"]["cid_text"] == 1


def test_replacement_character_is_excluded():
    text = body(1, 600) + " broken \ufffd glyph"
    reason, ref = ob.assess_page(StubPage(text), ocr_producer=False)
    assert reason == "replacement_char" and ref == ""


def test_multi_column_detector_needs_a_gutter():
    one = [(20, 280, 10 * i, 10 * i + 8) for i in range(10)]
    one = [(x0, y0, x1, y1) for (x0, x1, y0, y1) in one]
    assert ob.is_multi_column(one) is False
    two = [(20, 10 * i, 140, 10 * i + 8) for i in range(6)] + [(160, 10 * i, 280, 10 * i + 8) for i in range(6)]
    assert ob.is_multi_column(two) is True
    assert ob.is_multi_column(two[:4]) is False  # too few lines to call


def test_book_with_fewer_than_four_eligible_pages_contributes_what_it_has(bench):
    # Alpha has 6 eligible pages, Beta 5 eligible plus 1 short page
    by = {b["book"]: b for b in bench["page_set"]["books"]}
    assert len(by["Alpha"]["pages"]) == 4 and len(by["Beta"]["pages"]) == 4
    assert by["Beta"]["exclusions"]["short_text"] == 1 and by["Beta"]["eligible_pages"] == 5
    assert [b["reason"] for b in bench["page_set"]["books_excluded"]] == ["source_not_pdf"]
    assert bench["page_set"]["books_excluded"][0]["book"] == "Gamma"


def test_draw_is_byte_identical_for_the_same_seed_and_files(bench, tmp_path):
    a = ob.draw_page_set(bench["baselines"], bench["archive"])
    b = ob.draw_page_set(bench["baselines"], bench["archive"])
    ob.write_json(tmp_path / "a.json", a)
    ob.write_json(tmp_path / "b.json", b)
    assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()
    assert (tmp_path / "a.json").read_bytes() == bench["page_set_path"].read_bytes()


def test_a_different_seed_draws_a_different_set(bench):
    other = ob.draw_page_set(bench["baselines"], bench["archive"], seed=ob.DRAW_SEED + 1)
    pages = lambda ps: [[p["page"] for p in b["pages"]] for b in ps["books"]]  # noqa: E731
    assert pages(other) != pages(bench["page_set"])


def test_page_set_holds_digests_not_page_text(bench):
    raw = bench["page_set_path"].read_text(encoding="utf-8")
    assert SENTINEL not in raw
    assert "lantern" not in raw and "harbour" not in raw
    data = json.loads(raw)
    assert data["degradation"]["seed"] and data["r3_margin"]["text"] and data["normalisation"]["rules"]
    entry = data["books"][0]["pages"][0]
    assert set(entry) == {"page", "reference_chars", "reference_sha256"}


def test_missing_book_in_the_archive_is_refused(tmp_path):
    archive = tmp_path / "archive"
    archive.mkdir()
    make_pdf(archive / "Alpha.pdf", ["good"] * 2)
    baselines = tmp_path / "b.json"
    baselines.write_text(json.dumps({"Alpha": {"pdf_pattern": "*Alpha*"}, "Ghost": {"pdf_pattern": "*Ghost*"}}),
                         encoding="utf-8")
    with pytest.raises(ob.BenchError) as err:
        ob.draw_page_set(baselines, archive)
    assert err.value.code == "books_missing"
    assert ob.draw_page_set(baselines, archive, allow_missing=True)["books_missing"] == ["Ghost"]


# =========================================================================== degradation and build
def test_degraded_images_are_byte_identical_for_the_same_seed():
    from PIL import Image

    gray = Image.new("L", (600, 800), 255)
    for x in range(100, 500, 7):
        for y in range(100, 700, 90):
            gray.paste(0, (x, y, x + 3, y + 3))
    recipe = {**ob.DEGRADATION, "render_dpi": 300, "scan_dpi": 200}
    a, angle_a = ob.degrade_image(gray, random.Random("s|book|3"), recipe)
    b, angle_b = ob.degrade_image(gray, random.Random("s|book|3"), recipe)
    c, _ = ob.degrade_image(gray, random.Random("s|book|4"), recipe)
    assert a == b and angle_a == angle_b
    assert a != c
    assert abs(angle_a) <= recipe["skew_max_degrees"]


def test_build_is_deterministic_and_wraps_image_only_pdfs(bench, tmp_path):
    import fitz

    work2 = tmp_path / "work2"
    manifest2 = ob.build_degraded(bench["page_set"], bench["sha"], bench["archive"], work2)
    manifest1 = json.loads((bench["work"] / "build-manifest.json").read_text(encoding="utf-8"))
    assert {k: v["jpeg_sha256"] for k, v in manifest1["pages"].items()} == \
           {k: v["jpeg_sha256"] for k, v in manifest2["pages"].items()}
    assert len(manifest1["pages"]) == 8
    first = ob.degraded_path(work2, "alpha", bench["page_set"]["books"][0]["pages"][0]["page"])
    doc = fitz.open(first)
    try:
        assert doc.page_count == 1
        page = doc[0]
        assert page.get_text().strip() == ""
        assert len(page.get_images()) == 1
        assert (page.rect.width, page.rect.height) == (PAGE_W, PAGE_H)
    finally:
        doc.close()


# =========================================================================== running an arm
def test_run_scores_every_page_clean_and_degraded(env):
    calls: list = []
    res = do_run(env, "r9700", ocr_fn=make_fake_ocr(env, calls=calls), minute=0)
    assert res.exit_code == ob.EXIT_OK and res.path and res.path.is_file()
    rec = res.record
    assert rec["status"] == "complete" and rec["pages_expected"] == 16 and len(rec["pages"]) == 16
    assert all(p["cer"] == 0.0 and p["status"] == "ok" for p in rec["pages"])
    assert {p["condition"] for p in rec["pages"]} == {"clean", "degraded"}
    assert rec["counts"]["clean"]["ok"] == 8 and rec["counts"]["degraded"]["ok"] == 8
    assert rec["run_index"] == 1 and rec["target"]["n_ctx_from_identity"] == 32768
    assert {c[3] for c in calls} == {32768}
    assert len(list((env["work"] / "transcripts" / rec["run_id"]).glob("*.txt"))) == 16
    assert do_run(env, "r9700", minute=1).record["run_index"] == 2


def test_an_interrupted_run_still_leaves_a_record_the_report_will_not_pair(env):
    seen = {"n": 0}
    good = make_fake_ocr(env)

    def stops_on_the_fourth_page(pdf, page, cfg, n_ctx):
        seen["n"] += 1
        if seen["n"] == 4:
            raise KeyboardInterrupt  # Ctrl-C: not a page failure, the whole run stops
        return good(pdf, page, cfg, n_ctx)

    with pytest.raises(KeyboardInterrupt):
        do_run(env, "r9700", ocr_fn=stops_on_the_fourth_page, minute=0)
    records = sorted((env["work"] / "runs").glob("ocr-r9700-*.json"))
    assert len(records) == 1
    rec = json.loads(records[0].read_text(encoding="utf-8"))
    assert rec["status"] == "interrupted" and rec["interrupted_by"] == "KeyboardInterrupt"
    assert len(rec["pages"]) == 3 and rec["pages_expected"] == 16
    # it counts as an attempt, and the next run knows it
    assert do_run(env, "r9700", minute=1).record["run_index"] == 2
    # the report refuses to pair an interrupted run
    for minute in (2, 3):
        do_run(env, "spark", minute=minute, attested_by="tester")
    runs = {"r9700": [ob.load_run(p) for p in ob.latest_two_runs(env["work"] / "runs", "r9700", env["sha"])],
            "spark": [ob.load_run(p) for p in ob.latest_two_runs(env["work"] / "runs", "spark", env["sha"])]}
    report = ob.build_report(env["page_set"], env["sha"], runs, "20261212T120000Z")
    assert any(p.startswith("interrupted:") for p in report["problems"])
    assert report["verdict"] == "could not tell"


def test_n_ctx_comes_from_the_spark_identity(env):
    calls: list = []
    do_run(env, "spark", ocr_fn=make_fake_ocr(env, calls=calls), attested_by="Joe")
    assert {c[3] for c in calls} == {131072}


def test_empty_transcription_is_a_refusal_with_cer_one_counted_separately(env):
    def damage(arm, cond, key, text):
        if cond == "degraded" and key.endswith("p1") or key.endswith("p2"):
            return ob.OcrOutcome("", None, {})          # page marker alone: production returns ""
        return text

    rec = do_run(env, "r9700", ocr_fn=make_fake_ocr(env, damage=damage)).record
    refusals = [p for p in rec["pages"] if p["status"] == "refusal"]
    assert refusals and all(p["cer"] == 1.0 and p["failure_class"] == "refusal" for p in refusals)
    assert rec["counts"]["clean"]["refusal"] + rec["counts"]["degraded"]["refusal"] == len(refusals)


def test_blank_reply_failure_class_empty_is_a_refusal(env):
    items = ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])[:2]
    rec = do_run(env, "r9700", ocr_fn=lambda *a: ob.OcrOutcome(None, "empty", {}), items=items).record
    assert [p["status"] for p in rec["pages"]] == ["refusal", "refusal"]
    assert [p["cer"] for p in rec["pages"]] == [1.0, 1.0]


def test_truncated_is_kept_apart_from_cer(env):
    items = ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])[:4]
    rec = do_run(env, "r9700", ocr_fn=lambda *a: ob.OcrOutcome(None, "truncated", {}), items=items).record
    assert all(p["status"] == "truncated" and p["cer"] is None for p in rec["pages"])
    assert rec["counts"]["clean"]["truncated"] == 2 and rec["counts"]["degraded"]["truncated"] == 2


def test_timeout_and_other_failures_are_classified(env):
    items = ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])[:3]
    seq = iter([ob.OcrOutcome(None, "timeout", {}), ob.OcrOutcome(None, "http_503", {}),
                ob.OcrOutcome("some text here", None, {})])
    rec = do_run(env, "r9700", ocr_fn=lambda *a: next(seq), items=items).record
    assert [p["status"] for p in rec["pages"]] == ["timeout", "failed", "ok"]
    assert rec["pages"][1]["failure_class"] == "http_503"


def test_exception_from_the_ocr_call_is_a_failed_page_by_class_name(env):
    items = ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])[:1]

    def boom(*a):
        raise KeyError("x")

    rec = do_run(env, "r9700", ocr_fn=boom, items=items).record
    assert rec["pages"][0]["status"] == "failed" and rec["pages"][0]["failure_class"] == "KeyError"


def test_unavailable_target_runs_nothing_and_writes_nothing(env):
    calls: list = []
    res = do_run(env, "spark", ocr_fn=make_fake_ocr(env, calls=calls),
                 identity_reader=fixed(ident("spark", available=False)), attested_by="Joe")
    assert res.exit_code == ob.EXIT_COULD_NOT_ASSESS and res.record is None and calls == []
    assert not (env["work"] / "runs").exists()


@pytest.mark.parametrize("change", ["hash", "run_id"])
def test_spark_identity_change_mid_run_is_could_not_assess(env, change):
    reads = {"n": 0}

    def reader():
        reads["n"] += 1
        if reads["n"] <= 4:  # before, then after pages 1-3
            return ident("spark")
        return ident("spark", sha="h2") if change == "hash" else ident("spark", run_id="u20261212-110000-abcdef02")

    res = do_run(env, "spark", identity_reader=reader, attested_by="Joe")
    assert res.exit_code == ob.EXIT_COULD_NOT_ASSESS
    rec = res.record
    assert rec["status"] == "could_not_assess" and len(rec["pages"]) == 3
    assert rec["could_not_assess"]["field"] == ("identity_sha" if change == "hash" else "run_id")
    assert res.path.is_file()


def test_a_transient_unavailable_reading_is_retried_but_not_hidden(env):
    seq = [ident("r9700"), ident("r9700", available=False), ident("r9700")]
    state = {"i": 0}

    def reader():
        state["i"] += 1
        return seq[state["i"] - 1] if state["i"] <= len(seq) else ident("r9700")

    items = ob.build_items(env["page_set"], env["archive"], env["work"], env["refs"])[:2]
    res = do_run(env, "r9700", identity_reader=reader, items=items)
    assert res.record["status"] == "complete"

    always_down = {"n": 0}

    def reader2():
        always_down["n"] += 1
        return ident("r9700") if always_down["n"] == 1 else ident("r9700", available=False)

    res2 = do_run(env, "r9700", identity_reader=reader2, items=items, minute=2)
    assert res2.exit_code == ob.EXIT_COULD_NOT_ASSESS
    assert res2.record["could_not_assess"]["field"].startswith("unavailable:")


# =========================================================================== production wiring
def test_arm_env_sets_explicit_values_and_restores(monkeypatch):
    monkeypatch.delenv("LOCAL_LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LOCAL_LLM_N_CTX", "999")
    monkeypatch.setenv("GEMINI_API_KEY", "secret-not-for-use")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("EBOOK_LLM_JOB_KIND", "production")
    cfg = cfg_for("spark")
    with ob.arm_env(cfg, 131072):
        assert os.environ["LOCAL_LLM_BASE_URL"] == cfg.base_url
        assert os.environ["LOCAL_LLM_VISION_MODEL"] == cfg.model
        assert os.environ["LOCAL_LLM_N_CTX"] == "131072"
        assert os.environ["EBOOK_OCR_PROVIDER"] == "local"
        assert os.environ["EBOOK_LLM_JOB_KIND"] == "measurement"
        assert all(os.environ[k] == "" for k in ob.CLOUD_ENV_KEYS)
        # the shared pin list, so the bench cannot drift from the other harnesses
        assert all(os.environ[k] == "" for k in pins.CLOUD_KEY_VARS)
        assert "GOOGLE_API_KEY" in pins.CLOUD_KEY_VARS
        assert os.environ["EBOOK_TEXT_PROVIDER"] == ""
    assert os.environ["EBOOK_LLM_JOB_KIND"] == "production"
    assert "LOCAL_LLM_BASE_URL" not in os.environ
    assert os.environ["LOCAL_LLM_N_CTX"] == "999"
    assert os.environ["GEMINI_API_KEY"] == "secret-not-for-use"
    assert "OPENROUTER_API_KEY" not in os.environ


def test_production_ocr_goes_through_local_pages_with_pinned_target(monkeypatch):
    import local_vlm_ocr

    seen = {}

    def fake_local_pages(pdf, pages, log, poppler, dpi, require_complete, failure_sink=None):
        seen.update(pdf=pdf, pages=list(pages), dpi=dpi, require_complete=require_complete,
                    base=os.environ["LOCAL_LLM_BASE_URL"], model=os.environ["LOCAL_LLM_VISION_MODEL"],
                    n_ctx=os.environ["LOCAL_LLM_N_CTX"], provider=os.environ["EBOOK_OCR_PROVIDER"],
                    cloud=os.environ["ANTHROPIC_API_KEY"])
        failure_sink["failure_class"] = {pages[0]: "timeout"}
        failure_sink["provider_resolved"] = {"model_served": "sb-flash-unc", "dpi_effective": 200}
        return None

    monkeypatch.setattr(local_vlm_ocr, "_local_pages", fake_local_pages)
    out = ob.production_ocr(Path("x.pdf"), 7, cfg_for("spark"), 131072)
    assert out.text is None and out.failure_class == "timeout"
    assert out.provider_resolved["model_served"] == "sb-flash-unc"
    assert seen == {"pdf": "x.pdf", "pages": [7], "dpi": 200, "require_complete": False,
                    "base": "http://127.0.0.1:13000/v1", "model": "sb-flash-unc", "n_ctx": "131072",
                    "provider": "local", "cloud": ""}


def test_production_ocr_returns_the_page_text(monkeypatch):
    import local_vlm_ocr

    monkeypatch.setattr(local_vlm_ocr, "_local_pages",
                        lambda *a, failure_sink=None, **k: {"pages": {3: "hello"}, "provider_resolved": {"n_ctx": 1}})
    out = ob.production_ocr(Path("x.pdf"), 3, cfg_for("r9700"), 32768)
    assert out.text == "hello" and out.failure_class is None


# =========================================================================== cli refusals
def _last_json(capsys) -> dict:
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1, lines
    return json.loads(lines[0])


def _cli_args(env, *more):
    return ["--page-set", str(env["page_set_path"]), "--work-dir", str(env["work"]),
            "--archive-dir", str(env["archive"]), *more]


def test_spark_run_without_attestation_is_refused(env, capsys):
    calls: list = []
    code = ob.main(["run", "--arm", "spark", *_cli_args(env)], ocr_fn=make_fake_ocr(env, calls=calls),
                   identity_reader=fixed(ident("spark")), targets={"spark": cfg_for("spark")})
    out = _last_json(capsys)
    assert code == ob.EXIT_CONFIG and out["reason"] == "quiet_attestation_required" and out["outcome"] == "refused"
    assert calls == [] and not (env["work"] / "runs").exists()
    code = ob.main(["run", "--arm", "spark", "--quiet-attested-by", "  ", *_cli_args(env)],
                   ocr_fn=make_fake_ocr(env, calls=calls), identity_reader=fixed(ident("spark")),
                   targets={"spark": cfg_for("spark")})
    assert code == ob.EXIT_CONFIG and calls == []
    capsys.readouterr()


def test_spark_run_with_attestation_records_who_and_when(env, capsys):
    code = ob.main(["run", "--arm", "spark", "--quiet-attested-by", "Joe", *_cli_args(env)],
                   ocr_fn=make_fake_ocr(env), identity_reader=fixed(ident("spark")),
                   targets={"spark": cfg_for("spark")})
    out = _last_json(capsys)
    assert code == ob.EXIT_OK and out["event"] == "run_finished" and out["status"] == "complete"
    rec = json.loads(Path(out["run_path"]).read_text(encoding="utf-8"))
    assert rec["quiet_attested"]["by"] == "Joe" and rec["quiet_attested"]["utc"].endswith("Z")


def test_r9700_run_needs_no_attestation(env, capsys):
    code = ob.main(["run", "--arm", "r9700", *_cli_args(env)], ocr_fn=make_fake_ocr(env),
                   identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    out = _last_json(capsys)
    assert code == ob.EXIT_OK and out["arm"] == "r9700"


def test_run_refuses_when_a_source_file_changed(env, capsys):
    pdf = env["archive"] / env["page_set"]["books"][0]["file"]
    original = pdf.read_bytes()
    pdf.write_bytes(original + b"\n% tampered\n")
    calls: list = []
    try:
        code = ob.main(["run", "--arm", "r9700", *_cli_args(env)], ocr_fn=make_fake_ocr(env, calls=calls),
                       identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    finally:
        pdf.write_bytes(original)
    out = _last_json(capsys)
    assert code == ob.EXIT_CONFIG and out["reason"] == "page_set_mismatch" and calls == []


def test_run_refuses_when_a_reference_digest_changed(env, capsys):
    ps = json.loads(env["page_set_path"].read_text(encoding="utf-8"))
    ps["books"][0]["pages"][0]["reference_sha256"] = "0" * 64
    altered = env["tmp"] / "altered.json"
    ob.write_json(altered, ps)
    problems, _ = ob.verify_page_set(ps, ob.load_page_set(altered)[1], env["archive"], env["work"])
    assert any(p.startswith("reference_digest:") for p in problems)
    calls: list = []
    args = [a if a != str(env["page_set_path"]) else str(altered) for a in _cli_args(env)]
    assert str(altered) in args
    code = ob.main(["run", "--arm", "r9700", *args], ocr_fn=make_fake_ocr(env, calls=calls),
                   identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    assert code == ob.EXIT_CONFIG and _last_json(capsys)["reason"] == "page_set_mismatch" and calls == []


def test_run_refuses_when_a_degraded_page_changed_or_is_missing(env, capsys):
    victim = next((env["work"] / "degraded").glob("*.pdf"))
    victim.write_bytes(victim.read_bytes() + b"\n%x\n")
    code = ob.main(["run", "--arm", "r9700", *_cli_args(env)], ocr_fn=make_fake_ocr(env),
                   identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    assert code == ob.EXIT_CONFIG and _last_json(capsys)["reason"] == "page_set_mismatch"
    victim.unlink()
    problems, _ = ob.verify_page_set(env["page_set"], env["sha"], env["archive"], env["work"])
    assert any(p.startswith("degraded_missing:") for p in problems)


def test_run_refuses_without_a_build(env, capsys):
    shutil.rmtree(env["work"])
    code = ob.main(["run", "--arm", "r9700", *_cli_args(env)], ocr_fn=make_fake_ocr(env),
                   identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    assert code == ob.EXIT_CONFIG and _last_json(capsys)["reason"] == "page_set_mismatch"


def test_sample_writes_readable_files_and_no_run_record(env, capsys):
    code = ob.main(["sample", "--arm", "r9700", *_cli_args(env)], ocr_fn=make_fake_ocr(env),
                   identity_reader=fixed(ident("r9700")), targets={"r9700": cfg_for("r9700")})
    out = _last_json(capsys)
    assert code == ob.EXIT_OK and out["pages"] == 4   # 2 books x (clean + degraded)
    sample = Path(out["sample_dir"])
    names = sorted(p.name for p in sample.iterdir())
    assert sum(n.endswith(".transcription.txt") for n in names) == 4
    assert sum(n.endswith(".reference.txt") for n in names) == 4
    assert not (env["work"] / "runs").exists()


def test_draw_build_clean_commands(bench, tmp_path, capsys):
    ps = tmp_path / "out" / "ocr-page-set.json"
    work = tmp_path / "work"
    assert ob.main(["draw", "--archive-dir", str(bench["archive"]), "--baselines", str(bench["baselines"]),
                    "--page-set", str(ps)]) == ob.EXIT_OK
    drawn = _last_json(capsys)
    assert drawn["event"] == "draw_finished" and drawn["pages"] == 8 and ps.read_bytes() == bench["page_set_path"].read_bytes()
    # the page set is the freeze: a second draw refuses unless --force says so
    frozen = ps.read_bytes()
    redraw = ["draw", "--archive-dir", str(bench["archive"]), "--baselines", str(bench["baselines"]),
              "--page-set", str(ps), "--seed", "7"]
    assert ob.main(redraw) == ob.EXIT_CONFIG
    refused = _last_json(capsys)
    assert refused["reason"] == "page_set_exists" and ps.read_bytes() == frozen
    assert ob.main([*redraw, "--force"]) == ob.EXIT_OK
    capsys.readouterr()
    assert ob.main(["draw", "--archive-dir", str(bench["archive"]), "--baselines", str(bench["baselines"]),
                    "--page-set", str(ps), "--force"]) == ob.EXIT_OK
    capsys.readouterr()
    assert ps.read_bytes() == frozen  # the default seed draws the same pages again
    assert ob.main(["build", "--page-set", str(ps), "--work-dir", str(work),
                    "--archive-dir", str(bench["archive"])]) == ob.EXIT_OK
    assert _last_json(capsys)["pages"] == 8
    assert (work / "degraded").is_dir() and (work / "build-manifest.json").is_file()
    (work / "runs").mkdir()
    (work / "runs" / "x.json").write_text("{}", encoding="utf-8")
    (work / "unrelated.txt").write_text("keep", encoding="utf-8")
    assert ob.main(["clean", "--work-dir", str(work), "--keep-runs"]) == ob.EXIT_OK
    out = _last_json(capsys)
    assert "degraded" in out["removed"] and (work / "runs" / "x.json").is_file() and not (work / "degraded").exists()
    assert ob.main(["clean", "--work-dir", str(work)]) == ob.EXIT_OK
    capsys.readouterr()
    assert not (work / "runs").exists() and (work / "unrelated.txt").is_file()


def test_argument_errors_exit_3(capsys):
    with pytest.raises(SystemExit) as e:
        ob.main(["run", "--arm", "nope"])
    assert e.value.code == ob.EXIT_CONFIG
    with pytest.raises(SystemExit) as e:
        ob.main([])
    assert e.value.code == ob.EXIT_CONFIG
    capsys.readouterr()


# =========================================================================== report
def _four_runs(env, *, spark_damage=None, spark_reader=None):
    runs = {"r9700": [], "spark": []}
    for minute, arm in enumerate(("r9700", "spark", "r9700", "spark")):
        if arm == "spark":
            res = do_run(env, "spark", ocr_fn=make_fake_ocr(env, damage=spark_damage), attested_by="Joe",
                         minute=minute, identity_reader=(spark_reader(minute) if spark_reader else None))
        else:
            res = do_run(env, "r9700", minute=minute)
        runs[arm].append(res.record)
    return runs


def test_report_no_worse_when_the_arms_read_alike(env):
    runs = _four_runs(env)
    report = ob.build_report(env["page_set"], env["sha"], runs, "20261212T120000Z")
    assert report["verdict"] == "no worse" and report["problems"] == []
    assert [p["judgement"]["status"] for p in report["pairs"]] == ["pass", "pass"]
    assert report["run_to_run"]["spark"]["degraded"]["identical_transcriptions"] == 8
    assert "sb-flash-unc" in report["confound"] and "sb-vision" in report["confound"]
    assert "simulated scans" in report["simulated_scan_limit"]


def test_report_worse_when_the_spark_reads_much_worse(env):
    def damage(arm, cond, key, text):
        return text[: len(text) // 2] if cond == "degraded" else text

    report = ob.build_report(env["page_set"], env["sha"], _four_runs(env, spark_damage=damage), "s")
    assert report["verdict"] == "worse"
    assert [p["judgement"]["status"] for p in report["pairs"]] == ["fail", "fail"]
    assert all(p["clean_for_reference"]["mean_diff_pp"] == 0.0 for p in report["pairs"])


def test_report_could_not_tell_when_one_pair_disagrees(env):
    state = {"n": 0}

    def damage(arm, cond, key, text):
        if cond != "degraded":
            return text
        state["n"] += 1
        return text[: len(text) // 2] if state["n"] <= 8 else text   # only the first Spark run is damaged

    report = ob.build_report(env["page_set"], env["sha"], _four_runs(env, spark_damage=damage), "s")
    assert [p["judgement"]["status"] for p in report["pairs"]] == ["fail", "pass"]
    assert report["verdict"] == "could not tell"


def test_report_could_not_tell_when_a_run_could_not_assess(env):
    def reader(minute):
        n = {"i": 0}

        def read():
            n["i"] += 1
            return ident("spark") if (minute != 3 or n["i"] <= 3) else ident("spark", sha="changed")
        return read

    runs = _four_runs(env, spark_reader=reader)
    assert runs["spark"][1]["status"] == "could_not_assess"
    report = ob.build_report(env["page_set"], env["sha"], runs, "s")
    assert report["verdict"] == "could not tell"
    assert any(p.startswith("could_not_assess:") for p in report["problems"])


def test_report_could_not_tell_when_the_served_build_changed_between_runs(env):
    runs = {"r9700": [], "spark": []}
    for minute, arm in enumerate(("r9700", "spark", "r9700", "spark")):
        sha = "h2" if (arm == "spark" and minute == 3) else "h1"
        res = do_run(env, arm, minute=minute, identity_reader=fixed(ident(arm, sha=sha)),
                     attested_by="Joe" if arm == "spark" else None)
        runs[arm].append(res.record)
    report = ob.build_report(env["page_set"], env["sha"], runs, "s")
    assert report["verdict"] == "could not tell"
    assert "served_build_changed_between_runs:spark" in report["problems"]


def test_report_refuses_a_run_under_the_wrong_arm_or_the_same_run_twice(env):
    runs = _four_runs(env)
    swapped = {"r9700": [runs["spark"][0], runs["r9700"][1]], "spark": [runs["r9700"][0], runs["spark"][1]]}
    report = ob.build_report(env["page_set"], env["sha"], swapped, "s")
    assert report["verdict"] == "could not tell"
    assert f"wrong_arm:{runs['spark'][0]['run_id']}" in report["problems"]
    assert f"wrong_arm:{runs['r9700'][0]['run_id']}" in report["problems"]
    doubled = {"r9700": [runs["r9700"][0], runs["r9700"][0]], "spark": runs["spark"]}
    report = ob.build_report(env["page_set"], env["sha"], doubled, "s")
    assert report["verdict"] == "could not tell"
    assert report["problems"] == [f"duplicate_run:{runs['r9700'][0]['run_id']}"]


def test_a_spark_that_fails_every_degraded_page_is_worse_not_unknown(env):
    def fails(arm, cond, key, text):
        return ob.OcrOutcome(None, "timeout", {}) if cond == "degraded" else text

    report = ob.build_report(env["page_set"], env["sha"], _four_runs(env, spark_damage=fails), "s")
    assert [p["degraded"]["pages_paired"] for p in report["pairs"]] == [0, 0]
    assert [p["judgement"]["status"] for p in report["pairs"]] == ["fail", "fail"]
    assert report["verdict"] == "worse"


def test_no_paired_page_with_failures_within_the_slack_could_not_tell():
    margin = {"mean_diff_upper_bound_pp": 0.5, "tail_max_pages": 2, "failure_slack": 1}
    stats = {"pages_paired": 0, "upper_bound_pp": None, "tail_pages": 0,
             "spark_failures": {"total": 4}, "r9700_failures": {"total": 4}}
    judged = ob.judge_pair(stats, margin)
    assert judged["status"] == "could_not_assess" and judged["reason"] == "no_paired_pages"
    assert ob.overall_verdict([judged, judged], True) == "could not tell"
    assert ob.overall_verdict([{"status": "pass"}], True) == "could not tell"  # one pair is not two


def test_report_needs_two_runs_per_arm(env):
    runs = {"r9700": [do_run(env, "r9700").record], "spark": []}
    report = ob.build_report(env["page_set"], env["sha"], runs, "s")
    assert report["verdict"] == "could not tell" and "need_two_runs_per_arm" in report["problems"]
    assert "Verdict: could not tell" in ob.render_report_markdown(report)


def test_report_command_picks_latest_runs_and_sets_exit_code(env, capsys):
    _four_runs(env)
    out_dir = env["tmp"] / "reports"
    code = ob.main(["report", "--page-set", str(env["page_set_path"]), "--work-dir", str(env["work"]),
                    "--out-dir", str(out_dir)])
    out = _last_json(capsys)
    assert code == ob.EXIT_OK and out["verdict"] == "no worse"
    assert Path(out["json_path"]).is_file() and Path(out["md_path"]).is_file()
    assert Path(out["json_path"]).stem == Path(out["md_path"]).stem and Path(out["md_path"]).name.startswith("ocr-")


def test_report_command_exit_codes_for_worse_and_could_not_tell(env, capsys):
    def damage(arm, cond, key, text):
        return text[: len(text) // 2] if cond == "degraded" else text

    _four_runs(env, spark_damage=damage)
    args = ["report", "--page-set", str(env["page_set_path"]), "--work-dir", str(env["work"]),
            "--out-dir", str(env["tmp"] / "r")]
    assert ob.main(args) == ob.EXIT_WORSE
    capsys.readouterr()
    shutil.rmtree(env["work"] / "runs")
    assert ob.main(args) == ob.EXIT_COULD_NOT_ASSESS
    capsys.readouterr()


def test_nothing_written_to_the_repo_holds_transcription_text(env, capsys):
    secret = "TRANSCRIPTIONSENTINEL"

    def damage(arm, cond, key, text):
        return text + " " + secret

    for minute, arm in enumerate(("r9700", "spark", "r9700", "spark")):
        do_run(env, arm, ocr_fn=make_fake_ocr(env, damage=damage), minute=minute,
               attested_by="Joe" if arm == "spark" else None)
    out_dir = env["tmp"] / "reports"
    ob.main(["report", "--page-set", str(env["page_set_path"]), "--work-dir", str(env["work"]),
             "--out-dir", str(out_dir)])
    console = capsys.readouterr()
    assert secret not in console.out + console.err and SENTINEL not in console.out + console.err
    blobs = [p.read_text(encoding="utf-8") for p in list(out_dir.iterdir()) + list((env["work"] / "runs").iterdir())]
    blobs.append(env["page_set_path"].read_text(encoding="utf-8"))
    assert len(blobs) >= 7
    assert all(secret not in b and SENTINEL not in b for b in blobs)
    transcripts = list((env["work"] / "transcripts").rglob("*.txt"))
    assert any(secret in t.read_text(encoding="utf-8") for t in transcripts)   # raw text stays local


def test_run_to_run_difference_is_reported_per_arm(env):
    def damage_once(counter={"n": 0}):  # noqa: B006 - deliberate state across calls
        def damage(arm, cond, key, text):
            counter["n"] += 1
            return text[:-5] if (cond == "degraded" and counter["n"] % 2 == 0) else text
        return damage

    a = do_run(env, "r9700", ocr_fn=make_fake_ocr(env, damage=damage_once()), minute=0).record
    b = do_run(env, "r9700", minute=1).record
    noise = ob.run_to_run(a, b)
    assert noise["degraded"]["pages_compared"] == 8
    assert noise["degraded"]["mean_abs_cer_diff_pp"] > 0
    assert noise["degraded"]["identical_transcriptions"] < 8
    assert noise["clean"]["mean_abs_cer_diff_pp"] is not None
