"""EB-411: the planted-defect bench. No model, no Calibre, no library: passages here are made up."""
from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import qa_bench as qb  # noqa: E402
import qa_bench_pages as pages  # noqa: E402
import text_qa  # noqa: E402
from qa_bench_pages import Block  # noqa: E402

LONG = ("The committee met in the early spring and agreed that the harbour works should continue until the money "
        "was gone; nobody present thought to ask the engineers. Their silence was noted in the minutes by a "
        "careful clerk who had seen such meetings end badly before. ")
PASSAGE = (
    Block("h2", (("The Harbour Works", ""),)),
    Block("p", ((LONG * 2 + "It wasn’t “finished” in 1871.", ""),)),
    Block("p", (("A shorter paragraph follows, " + LONG[:150], ""), ("with italics", "i"), (" at the end.", ""))),
    Block("p", ((LONG + LONG.replace("committee", "council"), ""),)),
)


def text_of(blocks):
    return "\n".join(b.text for b in blocks)


# ------------------------------------------------------------------ planting
@pytest.mark.parametrize("defect", list(pages.ALL_DEFECTS))
def test_each_defect_changes_the_page_the_same_way_every_time(defect):
    one, two = (pages.plant(defect, PASSAGE, "seed", "Harbour") for _ in range(2))
    assert one == two and one.blocks != PASSAGE


@pytest.mark.parametrize("defect", list(pages.TEXT_DEFECTS))
def test_text_damage_is_marked_where_it_is_and_is_absent_from_the_clean_twin(defect):
    planted = pages.plant(defect, PASSAGE, "seed", "Harbour")
    assert planted.needles and all(qb.needle_spans(text_of(planted.blocks), [n]) for n in planted.needles)
    clean = qb.needle_spans(text_of(PASSAGE), planted.needles)
    assert len(clean) == (1 if defect == "duplicated_paragraph" else 0)


@pytest.mark.parametrize("defect", [d for d in pages.VISUAL_DEFECTS if d != "missing_image"])
def test_a_visual_defect_leaves_the_words_unchanged(defect):
    planted = pages.plant(defect, PASSAGE, "seed", "Harbour")
    assert not planted.needles and pages.squash(text_of(planted.blocks)) == pages.squash(text_of(PASSAGE))


def test_no_room_for_a_defect_gives_none():
    assert pages.plant("garbled_heading", PASSAGE[1:], "s", "H") is None


# ------------------------------------------------------------------ passages
def test_passages_skip_pages_that_are_not_clean():
    para = Block("p", ((LONG * 2, ""),))
    assert pages.passages("d", [para, para, para])
    bare_heading = Block("p", (("Is the Harbour Dead?", ""),))
    assert not pages.passages("d", [para, bare_heading, para, None])
    boxed = Block("p", ((LONG + "□□", ""),))
    assert not pages.passages("d", [para, boxed, para, None])
    assert not pages.passages("d", [para, None, para])


def test_blocks_of_breaks_at_pictures_and_forced_line_breaks():
    blocks = pages.blocks_of("<body><p>One <i>two</i></p><p>a<br/>b</p><img src='x'/><blockquote><p>Q</p></blockquote></body>")
    assert blocks == [Block("p", (("One ", ""), ("two", "i"))), None, None, Block("blockquote", (("Q", ""),))]


def test_headings_are_not_real_heading_tags():
    """Calibre starts a new page at every h1 and h2, which would split one item over two pages."""
    made = pages.document_html([PASSAGE])
    assert '<p class="h2">The Harbour Works</p>' in made and "<h2" not in made


def test_text_running_off_the_page_is_clipped_in_its_own_box():
    """Wider than the page, it would make Calibre shrink every page of the document."""
    planted = pages.plant("text_off_page", PASSAGE, "seed", "H")
    assert '<div style="overflow:hidden"><p style="margin-right:-13em">' in pages.document_html([planted.blocks])


def test_body_size_is_the_size_of_most_characters():
    assert pages.body_size([(21.2, 10), (15.02, 400), (14.98, 400), (8.7, 500)]) == 15.0


def test_assignment_spreads_defects_over_books_and_is_repeatable():
    bases = [{"id": f"{b}-{n}", "book": b, "title": b, "blocks": PASSAGE} for b in "abcdefgh" for n in (1, 2)]
    planted = qb.assign_defects(bases, 2, 7)
    assert planted == qb.assign_defects(bases, 2, 7)
    assert len(planted) == 2 * len(pages.ALL_DEFECTS) and len({p["id"] for p in planted}) == len(planted)
    for defect in pages.ALL_DEFECTS:
        assert len({p["base"].split("-")[0] for p in planted if p["defect"] == defect}) == 2
    assert max(sum(p["base"] == b["id"] for p in planted) for b in bases) <= qb.MAX_PER_PASSAGE


def test_an_excluded_passage_is_replaced_and_the_others_stay():
    para = Block("p", ((LONG * 2, ""),))
    documents = [(f"doc{n}", [para] * 4) for n in range(8)]
    before = qb.draw_passages(documents, random.Random("s"), 4)
    gone = before[1]
    after = qb.draw_passages(documents, random.Random("s"), 4, frozenset({(gone.doc, gone.start)}))
    assert len(after) == 4 and gone not in after
    assert sum(p in after for p in before) >= 2


def test_the_two_sets_share_no_book():
    assert not set(qb.BOOKS["dev"]) & set(qb.BOOKS["test"])


def test_map_pages_refuses_an_item_that_runs_over():
    items = [{"id": "a", "blocks": PASSAGE}, {"id": "b", "blocks": PASSAGE[1:]}]
    texts = [text_of(PASSAGE), "", text_of(PASSAGE[1:])]
    assert qb.map_pages(items, texts) == {"a": 1, "b": 3}
    with pytest.raises(qb.BenchError) as err:
        qb.map_pages(items, [text_of(PASSAGE), "left over words", text_of(PASSAGE[1:])])
    assert err.value.code == "page_mismatch"
    with pytest.raises(qb.BenchError) as err:
        qb.map_pages(items, texts + ["left over words"])
    assert err.value.code == "page_count_mismatch"


# ------------------------------------------------------------------ scoring
ITEMS = [{"id": "p-1", "base": "p-1", "defect": None, "spans": []},
         {"id": "p-1--garbled_words", "base": "p-1", "defect": "garbled_words", "spans": [[10, 20]]},
         {"id": "p-1--large_void", "base": "p-1", "defect": "large_void", "spans": []}]


def row(item_id, claims=(), status="ok"):
    return {"id": item_id, "status": status, "failure_class": None if status == "ok" else "truncated",
            "claims": list(claims), "seconds": 1.0}


def image_claim(category, severity="moderate"):
    return {"category": category, "severity": severity, "why": "SECRET WORDS"}


def test_a_text_claim_must_overlap_the_damage():
    item, twin = ITEMS[1], row("p-1")
    assert is_found(item, row(item["id"], [text_claim([15, 30])]), twin, "text")
    assert not is_found(item, row(item["id"], [text_claim([40, 50])]), twin, "text")
    assert not is_found(item, row(item["id"], [text_claim([15, 30])], "failed"), twin, "text")
    assert not is_found(item, row(item["id"], [text_claim([15, 30])]), row("p-1", [], "failed"), "text")


def test_words_also_claimed_on_the_clean_twin_are_not_a_find():
    item = ITEMS[1]
    hit = row(item["id"], [text_claim([15, 30], "had not been asked")])
    assert not is_found(item, hit, row("p-1", [text_claim([11, 26], "had not been")]), "text")
    assert is_found(item, hit, row("p-1", [text_claim([60, 70], "elsewhere")]), "text")


def test_a_repeated_paragraph_must_be_named_as_a_repeat():
    """Both copies count as damage, over a third of the page: any claim at all could land there by chance."""
    item = {"id": "p-1--duplicated_paragraph", "base": "p-1", "defect": "duplicated_paragraph", "spans": [[0, 400]]}
    assert not is_found(item, row(item["id"], [text_claim([15, 30], kind="split")]), row("p-1"), "text")
    assert is_found(item, row(item["id"], [text_claim([15, 30], kind="duplicate")]), row("p-1"), "text")


def test_an_image_claim_made_about_the_clean_twin_too_is_not_a_find():
    item = ITEMS[2]
    hit = row(item["id"], [image_claim("page_layout")])
    assert is_found(item, hit, row("p-1"), "image")
    assert not is_found(item, hit, row("p-1", [image_claim("page_layout")]), "image")
    assert not is_found(item, hit, row("p-1", [], "failed"), "image")
    assert not is_found(item, row(item["id"], [image_claim("page_layout", "minor")]), row("p-1"), "image")
    assert not is_found(item, row(item["id"], [image_claim("cover_images")]), row("p-1"), "image")


def test_a_layout_claim_must_be_of_the_kind_that_names_the_defect():
    item, twin = ITEMS[2], row("p-1")
    assert is_found(item, row(item["id"], [image_claim("gap")]), twin, "layout")
    assert not is_found(item, row(item["id"], [image_claim("small_type")]), twin, "layout")
    assert not is_found(ITEMS[1], row(ITEMS[1]["id"], [image_claim("gap")]), twin, "layout")


def test_a_failed_clean_page_is_a_false_alarm():
    run = {"run_id": "r", "check": "image",
           "pages": [row("p-1", [], "failed"), row("p-1--garbled_words"), row("p-1--large_void")]}
    score = qb.score_run({"items": ITEMS, "counts_as_found": qb.counts_as_found()}, run)
    assert score["false_alarms"] == [1, 1, 1.0] and score["failure_classes"] == {"truncated": 1}


def is_found(item, hit, twin, check):
    return qb.found(item, hit, twin, check, qb.counts_as_found())


def text_claim(span, quote="SECRET WORDS", kind="garbled"):
    return {"span": span, "quote": quote, "kind": kind}


def a_set():
    """Enough pages for the marks to be exact: 10 clean, one planted page of every type on each."""
    items = [{"id": f"p-{n}", "base": f"p-{n}", "defect": None, "spans": []} for n in range(10)]
    items += [{"id": f"p-{n}--{d}", "base": f"p-{n}", "defect": d, "spans": [[0, 9]] if d in pages.TEXT_DEFECTS else []}
              for n in range(10) for d in pages.ALL_DEFECTS]
    return {"set": "test", "items": items, "pass_marks": qb.PASS_MARKS, "counts_as_found": qb.counts_as_found(),
            "counts": {"clean": 10, "text_defects": 110, "visual_defects": 80}}


def a_run(data, arm, *, misses=(), alarms=(), sha="build", n=1):
    check = qb.ARMS[arm]["check"]
    rows = []
    for item in data["items"]:
        loud = item["id"] in alarms if item["defect"] is None else item["id"] not in misses
        kinds = qb.counts_as_found()[check].get(item["defect"]) or ["none"]
        claim = text_claim([0, 5], f"SECRET {item['id']}", kinds[0]) if check == "text" else image_claim(kinds[0])
        rows.append(row(item["id"], [claim] if loud else []))
    fields = {"model_path": "m.gguf"} | ({"tier": "flash", "backend_model": "b"} if check == "text" else {})
    return {"run_id": f"{arm}-{n}", "arm": arm, **qb.ARMS[arm], "set": data["set"], "set_sha256": "set",
            "prompt_sha256": "p", "code_sha256": "c", "status": "complete",
            "identity": {"identity_sha": sha, "run_id": "s", "fields": fields},
            "quiet_attested": None, "pages": rows}


def all_runs(data, **changes):
    runs = {arm: [a_run(data, arm, n=n) for n in (1, 2)] for arm in (qb.TEXT_ARM, qb.LAYOUT_ARM, qb.BASELINE_ARM)}
    runs.update(changes)
    return runs


def test_report_passes_good_runs_and_holds_no_claim_text():
    data = a_set()
    report = qb.build_report(data, "set", all_runs(data), "stamp")
    assert set(report["verdicts"].values()) == {"pass"}
    assert report["both_checks_found"] == [[190, 190, 1.0]] * 2
    assert "SECRET" not in qb.render_report(report) + json.dumps(report)


def test_one_weak_damage_type_fails_the_text_check():
    data = a_set()
    misses = [f"p-{n}--mojibake" for n in range(3)]
    weak = [a_run(data, qb.TEXT_ARM, misses=misses, n=n) for n in (1, 2)]
    report = qb.build_report(data, "set", all_runs(data, **{qb.TEXT_ARM: weak}), "stamp")
    assert report["scores"][qb.TEXT_ARM][0]["found"][2] > 0.9
    assert report["verdicts"]["text check (Blackwell)"] == "fail"


def test_one_good_and_one_bad_run_is_could_not_tell():
    data = a_set()
    runs = [a_run(data, qb.TEXT_ARM), a_run(data, qb.TEXT_ARM, alarms=["p-0", "p-1"], n=2)]
    report = qb.build_report(data, "set", all_runs(data, **{qb.TEXT_ARM: runs}), "stamp")
    assert report["verdicts"]["text check (Blackwell)"] == "could not tell"


@pytest.mark.parametrize("spoil, words", [
    (lambda runs: runs.pop(), "1 complete runs"),
    (lambda runs: runs[1]["identity"].update(identity_sha="other"), "served build changed"),
    (lambda runs: runs[1].update(prompt_sha256="other"), "prompt changed"),
    (lambda runs: runs[1].update(set_sha256="other"), "another page set"),
    (lambda runs: runs[1].update(code_sha256="other"), "code changed"),
    (lambda runs: runs[1].update(run_id=runs[0]["run_id"]), "the same run twice"),
    (lambda runs: runs[1]["identity"]["fields"].update(tier="vllm"), "served build changed"),
])
def test_runs_that_cannot_be_compared_decide_nothing(spoil, words):
    data = a_set()
    runs = all_runs(data)
    spoil(runs[qb.TEXT_ARM])
    report = qb.build_report(data, "set", runs, "stamp")
    assert report["verdicts"]["text check (Blackwell)"] == "could not tell"
    assert any(words in p for p in report["problems"])


def test_the_image_check_must_match_the_r9700():
    data = a_set()
    alarms = ["p-0"]
    ours = [a_run(data, qb.LAYOUT_ARM, alarms=alarms, n=n) for n in (1, 2)]
    report = qb.build_report(data, "set", all_runs(data, **{qb.LAYOUT_ARM: ours}), "stamp")
    assert report["checks"][qb.LAYOUT_ARM][0]["false_alarms"]
    assert not report["checks"][qb.LAYOUT_ARM][0]["not_worse_than_r9700"]
    assert report["verdicts"]["layout check (Spark)"] == "fail"


def test_a_failing_r9700_is_no_bar_to_clear():
    """Its failed pages score as misses and false alarms, so a dead R9700 would let any layout check pass."""
    data = a_set()
    dead = [a_run(data, qb.BASELINE_ARM, n=n) for n in (1, 2)]
    for run in dead:
        for page in run["pages"]:
            page.update(status="failed", failure_class="http_500", claims=[])
    weak = [a_run(data, qb.LAYOUT_ARM, misses=[f"p-{n}--large_void" for n in range(9)], n=n) for n in (1, 2)]
    report = qb.build_report(data, "set", all_runs(data, **{qb.BASELINE_ARM: dead, qb.LAYOUT_ARM: weak}), "stamp")
    assert report["verdicts"]["layout check (Spark)"] == "could not tell"
    assert "r9700-today run 1: 200 of 200 pages failed, so it is no measure for the layout check" in report["problems"]


def test_an_exact_tie_with_the_r9700_is_not_worse():
    """25/32 - 2/40 and 29/32 - 7/40 are both 0.73125; rounded shares called the first one lower."""
    def score(found, alarms):
        return {"found": [found, 32, round(found / 32, 4)], "false_alarms": [alarms, 40, round(alarms / 40, 4)],
                "failed": [0, 72, 0.0], "per_type": {}}

    assert qb.judge(score(25, 2), "layout", qb.PASS_MARKS, score(29, 7))["not_worse_than_r9700"]
    assert not qb.judge(score(25, 3), "layout", qb.PASS_MARKS, score(29, 7))["not_worse_than_r9700"]


def _save(tmp_path, name, *records):
    (tmp_path / "runs").mkdir(exist_ok=True)
    for n, record in enumerate(records):
        (tmp_path / "runs" / f"qa-{name}-{record['arm']}-{n}.json").write_text(json.dumps(record), encoding="utf-8")


def test_running_again_until_it_passes_does_not_work(tmp_path):
    """The test set is scored on the first two complete runs. The dev set, for tuning, on the last two."""
    data = a_set()
    runs = [a_run(data, qb.TEXT_ARM, n=n) for n in range(5)]
    runs[0]["status"] = "interrupted"
    _save(tmp_path, "test", *runs)
    every = qb.all_runs(tmp_path, "test", qb.TEXT_ARM)
    assert [r["run_id"][-1] for r in every] == list("01234")
    assert [r["run_id"][-1] for r in qb.scored_runs(every, "test", "set")] == ["1", "2"]
    assert [r["run_id"][-1] for r in qb.scored_runs(every, "dev", "set")] == ["3", "4"]


def test_the_report_lists_every_run_scored_or_not():
    data = a_set()
    runs = all_runs(data)
    extra = a_run(data, qb.TEXT_ARM, n=3)
    unfinished = {**a_run(data, qb.TEXT_ARM, n=0), "status": "interrupted"}
    history = {**runs, qb.TEXT_ARM: [unfinished, *runs[qb.TEXT_ARM], extra]}
    text = qb.render_report(qb.build_report(data, "set", runs, "stamp", history))
    assert "blackwell-text-0: interrupted, not scored" in text
    assert "blackwell-text-1: complete, scored" in text
    assert "blackwell-text-3: complete, not scored" in text


def test_the_report_shows_dropped_claims_and_the_gateway_tier():
    data = a_set()
    runs = all_runs(data)
    runs[qb.TEXT_ARM][0]["pages"][0]["rejected"] = {"quote_not_on_page": 2}
    text = qb.render_report(qb.build_report(data, "set", runs, "stamp"))
    assert "blackwell-text run 1: quote_not_on_page 2" in text and "tier flash" in text


# ------------------------------------------------------------------ running
def identity(sha="build", available=True):
    return SimpleNamespace(available=available, reason=None if available else "stale_status", sha=sha)


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setattr(qb, "_n_ctx_of", lambda ident: 8192)
    monkeypatch.setattr(qb, "_identity_view", lambda ident: {"identity_sha": ident.sha})
    monkeypatch.setattr(qb, "same_build", lambda a, b: b.available and a.sha == b.sha)


def do_run(tmp_path, idents, limit=None, arm="spark-layout", ask=lambda *a: {"status": "ok", "failure_class": None, "claims": []}):
    data = {"set": "dev", "items": copy.deepcopy(ITEMS)}
    idents = iter(idents)
    return qb.run_arm(arm, data, "set", tmp_path, SimpleNamespace(), "prompt", ask=ask,
                      read_ident=lambda: next(idents), limit=limit, retry_wait=0)


def test_a_full_run_is_complete_and_a_limited_one_is_not(tmp_path, harness):
    code, record, path = do_run(tmp_path, [identity()] * 4)
    assert (code, record["status"], len(record["pages"])) == (0, "complete", 3) and path.is_file()
    assert do_run(tmp_path, [identity()] * 4, limit=2)[1]["status"] == "partial"


def test_a_changed_build_stops_the_run_and_drops_that_page(tmp_path, harness):
    code, record, _path = do_run(tmp_path, [identity(), identity(), identity("other")])
    assert (code, record["status"], record["changed"]) == (2, "could_not_assess", "served_build_changed")
    assert len(record["pages"]) == 1


def test_one_missed_status_reading_is_retried(tmp_path, harness):
    readings = [identity(), identity(available=False), identity(), identity(), identity()]
    assert do_run(tmp_path, readings)[1]["status"] == "complete"


def test_an_interrupted_run_still_leaves_a_record_that_is_not_complete(tmp_path, harness):
    def ask(*_a):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        do_run(tmp_path, [identity()] * 4, ask=ask)
    record = json.loads(next((tmp_path / "runs").glob("*.json")).read_text(encoding="utf-8"))
    assert record["status"] == "interrupted"


def test_the_text_run_refuses_any_gateway_tier_but_flash(tmp_path, harness):
    """Another tier is another model on another port, while the identity hash still describes the flash weights."""
    other = identity()
    other.machine, other.fields = "blackwell", {"tier": "vllm"}
    with pytest.raises(qb.BenchError) as err:
        do_run(tmp_path, [other], arm="blackwell-text")
    assert err.value.code == "wrong_tier"


def test_a_run_records_the_code_that_judges_it(tmp_path, harness):
    record = do_run(tmp_path, [identity()] * 4)[1]
    assert record["code_sha256"] == qb.code_sha256("layout") != qb.code_sha256("text")


def test_a_proxy_is_refused_before_any_page_is_sent(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(qb, "getproxies", lambda: {"http": "http://elsewhere:1"})
    code, out = cli(capsys, "run", "--set", "dev", "--arm", "blackwell-text", "--work-dir", str(tmp_path),
                    "--out-dir", str(tmp_path))
    assert (code, out["reason"]) == (3, "proxy_set")


def test_an_unavailable_machine_is_a_refusal(tmp_path, harness):
    with pytest.raises(qb.BenchError) as err:
        do_run(tmp_path, [identity(available=False)])
    assert err.value.code == "target_unavailable"


def _image_answer(monkeypatch, outcome):
    import llm_providers.local_provider as lp

    class Fake:
        def __init__(self, **_):
            pass

        def build_detection_request(self, images, prompt, model):
            return (images, prompt, model)

        def call(self, _request):
            if isinstance(outcome, Exception):
                raise outcome
            return SimpleNamespace(raw_text=outcome)

    monkeypatch.setattr(lp, "LocalVisionProvider", Fake)


@pytest.mark.parametrize("outcome", ["not json", '{"pages": []}', '{"pages": [{}]}', RuntimeError("server words")])
def test_a_broken_image_answer_is_a_failure_not_a_clean_page(tmp_path, monkeypatch, outcome):
    _image_answer(monkeypatch, outcome)
    (tmp_path / "x.png").write_bytes(b"png")
    answer = qb.ask_image({"id": "x"}, tmp_path, SimpleNamespace(base_url="u", model="m"), 8192, "p")
    assert answer["status"] == "failed" and "server words" not in json.dumps(answer)


def test_an_empty_issue_list_is_a_clean_page(tmp_path, monkeypatch):
    _image_answer(monkeypatch, '{"pages": [{"page": 1, "issues": []}]}')
    (tmp_path / "x.png").write_bytes(b"png")
    answer = qb.ask_image({"id": "x"}, tmp_path, SimpleNamespace(base_url="u", model="m"), 8192, "p")
    assert answer == {"status": "ok", "failure_class": None, "claims": []}


# ------------------------------------------------------------------ command line
def cli(capsys, *argv):
    code = qb.main(list(argv))
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.mark.parametrize("extra, reason", [
    ((), "quiet_attestation_required"),
    (("--quiet-attested-by", "  "), "quiet_attestation_required"),
    (("--quiet-attested-by", "Someone", "--limit", "3"), "limit_not_allowed_on_test_set"),
])
def test_a_scored_spark_run_needs_an_attestation_and_every_page(tmp_path, capsys, extra, reason):
    code, out = cli(capsys, "run", "--set", "test", "--arm", "spark-layout", "--work-dir", str(tmp_path),
                    "--out-dir", str(tmp_path), *extra)
    assert (code, out["reason"]) == (3, reason)


def test_draw_never_replaces_a_frozen_set_unasked(tmp_path, capsys):
    qb.set_path(tmp_path, "test").write_text("{}", encoding="utf-8")
    code, out = cli(capsys, "draw", "--set", "test", "--out-dir", str(tmp_path), "--work-dir", str(tmp_path))
    assert (code, out["reason"]) == (3, "set_exists")


def test_changed_pages_are_refused(tmp_path):
    (tmp_path / "x.txt").write_text("words", encoding="utf-8")
    (tmp_path / "x.png").write_bytes(b"png")
    data = {"items": [{"id": "x", "text_sha256": qb.text_sha256("words"), "png_sha256": qb.file_sha256(tmp_path / "x.png")}]}
    qb.verify_work(data, tmp_path)
    (tmp_path / "x.txt").write_text("other words", encoding="utf-8")
    with pytest.raises(qb.BenchError) as err:
        qb.verify_work(data, tmp_path)
    assert err.value.code == "pages_changed"


def test_the_frozen_sets_hold_digests_not_book_text():
    """The tracked set files may name passages and places, never quote them."""
    for path in (Path(qb.REPO_ROOT) / qb.DEFAULT_OUT_DIR).glob("qa-set-*.json"):
        data, _sha = qb.load_set(path)
        assert set(data["items"][0]) == {"id", "base", "defect", "spans", "text_sha256", "png_sha256"}
        assert set(data["passages"][0]) == {"id", "book", "doc", "start", "count", "kind"}
        assert data["pass_marks"] == qb.PASS_MARKS
        assert data["counts_as_found"] == qb.counts_as_found()


def test_random_is_seeded_by_text_not_by_hash():
    """A str seed is stable between processes; hash() is not."""
    assert random.Random("411001|x").random() == random.Random("411001|x").random()


def test_every_defect_maps_to_claims_its_checker_can_make():
    import layout_qa

    from llm_providers.local_provider import _build_detection_schema

    issue = _build_detection_schema(1)["properties"]["pages"]["items"]["properties"]["issues"]["items"]
    rules = qb.counts_as_found()
    assert {c for kinds in rules["image"].values() for c in kinds} <= set(issue["properties"]["category"]["enum"])
    assert set(rules["text"]) == set(pages.TEXT_DEFECTS)
    assert {k for kinds in rules["text"].values() for k in kinds} <= set(text_qa.KINDS)
    assert set(qb.LAYOUT_KINDS) == set(pages.VISUAL_DEFECTS)
    assert {k for kinds in qb.LAYOUT_KINDS.values() for k in kinds} == set(layout_qa.KINDS)


def test_collapse_is_shared_so_spans_line_up():
    page = "one  two\nthree"
    start, end = qb.needle_spans(page, ["two three"])[0]
    assert text_qa.collapse(page)[start:end] == "two three"

@pytest.mark.parametrize("markup", [
    '<p>So great was the persecution<span class="ref-footnote"><a href="#n38">38</a></span> against us.</p>',
    '<p>So great was the persecution<a class="footnote_ref" href="#n38">38</a> against us.</p>',
])
def test_a_note_number_raised_by_the_stylesheet_is_still_raised(markup):
    """Only ``<sup>`` was recognised, so these ran on from the word: damage the test page itself had added."""
    (block,) = pages.blocks_of(markup)
    assert block.runs == (("So great was the persecution", ""), ("38", "sup"), (" against us.", ""))


def test_a_starred_note_number_is_raised_but_the_number_that_opens_a_note_is_not():
    (ref,) = pages.blocks_of('<p>beyond normalcy<a href="#f1">*1</a> is an alternative</p>')
    (note,) = pages.blocks_of('<p><span><a href="#r3">*3</a> </span>Though in styling his name</p>')
    assert ("*1", "sup") in ref.runs
    assert note.runs == (("*3 Though in styling his name", ""),)


def test_an_ordinary_link_is_not_raised():
    (block,) = pages.blocks_of('<p>see chapter <a href="#c12">12</a> and <a href="#x">Figure 3</a></p>')
    assert block.runs == (("see chapter 12 and Figure 3", ""),)
