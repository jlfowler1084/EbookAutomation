"""EB-366 Unit 4: answer cache and canonical projection (tools/book_filer/cardstore.py)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import cardstore  # noqa: E402
from book_filer.card import NO_FIT, build_prompt, make_card, prompt_digest  # noqa: E402
from book_filer.cardstore import (  # noqa: E402
    AlreadyStored,
    CardStore,
    RootRefused,
    StoreKey,
    UnknownIdentity,
    compare_projections,
)
from book_filer.local_model import Identity, ModelAnswer  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402

TAX = load_taxonomy()
SECTION = next(iter(TAX.sections))
SHELF = f"{SECTION} | {TAX.sections[SECTION][0]}"
TEXT = "THE HOBBIT\nby J.R.R. Tolkien\nIn a hole in the ground there lived a hobbit and more text follows here.\n"
QUOTE_SENTINEL = "In a hole in the ground there lived a hobbit"
HASH_A = "a" * 64
HASH_B = "b" * 64


def identity(weights="Weights-A.gguf", *, known=True) -> Identity:
    if not known:
        return Identity.unknown("test")
    import hashlib

    fp = hashlib.sha256(weights.encode()).hexdigest()
    return Identity(
        known=True, tier="flash", selection_id="sel-1", backend_model="m", weights_file=weights,
        quantisation="IQ4_XS", n_ctx=131072, build="b1", total_slots=1, fingerprint=fp,
    )


def raw_answer(**over) -> str:
    base = {"kind": "book", "title": "The Hobbit", "authors": ["J. R. R. Tolkien"], "year": "", "series": "",
            "shelf": SHELF, "suggested_category": "", "quote": QUOTE_SENTINEL}
    base.update(over)
    return json.dumps(base)


def model_answer(text: str | None = None, status="completed", **kw) -> ModelAnswer:
    return ModelAnswer(status=status, text=raw_answer() if text is None else text, finish_reason="stop",
                       prompt_tokens=11, completion_tokens=7, attempts_used=1, selection_id="sel-1", **kw)


def key_for(content_hash=HASH_A, text="body", ident=None, mode="text_only") -> StoreKey:
    pair = build_prompt(mode, text, TAX, **({"file_name": "x.pdf"} if mode == "with_name" else {}))
    return StoreKey(content_hash=content_hash, prompt_digest=prompt_digest(pair), prompt_mode=pair.mode,
                    prompt_version=pair.version, identity=ident or identity())


def always_ignored(_p: Path) -> bool:
    return True


@pytest.fixture
def store(tmp_path) -> CardStore:
    return CardStore(tmp_path / "work", ignore_check=always_ignored)


def put(store, key, answer=None, *, text=TEXT, private=False, elapsed=1.0, **card_kw):
    answer = answer or model_answer()
    card = make_card(answer.text, text, TAX, original_name="x.pdf", private=private)
    return store.put(key, answer, card, private=private, taxonomy_version=TAX.version, elapsed_s=elapsed)


# --------------------------------------------------------------------------- keys and read-back
def test_stored_answer_reads_back_equal(store):
    key = key_for()
    rec = put(store, key)
    got = store.get(key)
    assert got == rec
    assert got["content_hash"] == HASH_A
    assert got["identity"]["weights_file"] == "Weights-A.gguf"
    assert got["taxonomy_version"] == TAX.version and got["prompt_version"]
    assert got["card"]["title"] == "The Hobbit" and got["card"]["valid"] is True
    assert got["answer_text"] == raw_answer()


def test_same_file_under_a_different_identity_or_prompt_is_a_different_entry(store):
    put(store, key_for())
    assert store.get(key_for(ident=identity("Weights-B.gguf"))) is None
    assert store.get(key_for(text="different body")) is None
    assert store.get(key_for(content_hash=HASH_B)) is None
    assert store.get(key_for(mode="with_name")) is None
    put(store, key_for(ident=identity("Weights-B.gguf")))
    assert len({store.key_id(k) for k in (key_for(), key_for(ident=identity("Weights-B.gguf")))}) == 2


def test_changing_one_character_of_the_prompt_text_changes_the_key(store):
    assert store.key_id(key_for(text="alpha")) != store.key_id(key_for(text="alphb"))
    assert store.key_id(key_for(text="alpha")) == store.key_id(key_for(text="alpha"))


def test_session_id_is_not_part_of_the_key():
    a = identity()
    b = Identity(**{**a.__dict__, "selection_id": "other-session"})
    assert CardStore.key_id(key_for(ident=a)) == CardStore.key_id(key_for(ident=b))


# --------------------------------------------------------------------------- write once
def test_second_write_to_a_key_is_refused_and_the_first_record_is_intact(store):
    key = key_for()
    put(store, key)
    path = store.record_path(key)
    before = path.read_bytes()
    with pytest.raises(AlreadyStored):
        put(store, key, model_answer(raw_answer(title="Something Else")))
    assert path.read_bytes() == before


def test_invalid_answer_is_stored_and_asking_again_makes_zero_model_calls(store):
    key = key_for()
    calls = []

    def compute():
        calls.append(1)
        ans = model_answer("this is not json at all")
        return ans, make_card(ans.text, TEXT, TAX, original_name="x.pdf")

    first, cached1 = store.get_or_compute(key, compute, private=False, taxonomy_version=TAX.version)
    second, cached2 = store.get_or_compute(key, compute, private=False, taxonomy_version=TAX.version)
    assert len(calls) == 1
    assert (cached1, cached2) == (False, True)
    assert first["card"]["valid"] is False and first["status"] == "completed"
    assert second == first


def test_invalid_output_status_from_the_client_is_stored_too(store):
    key = key_for()
    ans = model_answer(raw_answer(), status="invalid_output")
    card = make_card(ans.text, TEXT, TAX, original_name="x.pdf")
    rec = store.put(key, ans, card, private=False, taxonomy_version=TAX.version)
    assert rec["status"] == "invalid_output"


@pytest.mark.parametrize("status", ["not_assessed", "identity_changed", "anything_else"])
def test_transport_failures_and_identity_changes_store_nothing(store, status):
    key = key_for()
    ans = ModelAnswer(status=status, text="")
    with pytest.raises(ValueError):
        store.put(key, ans, make_card("{}", TEXT, TAX, original_name="x.pdf"), private=False, taxonomy_version=1)
    assert store.get(key) is None
    assert not list(store.root.rglob("*.json")) if store.root.exists() else True


def test_crash_between_temp_file_and_rename_leaves_the_previous_state(store, monkeypatch):
    key = key_for()
    real_rename = cardstore.os.rename

    def boom(src, dst):
        raise OSError("simulated crash before rename")

    monkeypatch.setattr(cardstore.os, "rename", boom)
    with pytest.raises(OSError):
        put(store, key)
    monkeypatch.setattr(cardstore.os, "rename", real_rename)
    assert store.get(key) is None
    assert list(store.root.rglob("*.tmp")), "the crash should have left a temp file behind"
    assert store.projection() == b""  # leftover temp files are ignored on load
    put(store, key)  # a retry succeeds
    assert store.get(key) is not None


def test_corrupt_record_is_reported_and_treated_as_absent(store):
    key = key_for()
    put(store, key)
    path = store.record_path(key)
    path.write_text("{ this is not json", encoding="utf-8")
    assert store.get(key) is None
    assert store.key_id(key) in store.corrupt_keys
    assert store.projection() == b""
    path.write_text(json.dumps({"key": "wrong"}), encoding="utf-8")  # parses, but is not a record
    assert store.get(key) is None


# --------------------------------------------------------------------------- unknown identity
def test_writing_with_an_unknown_identity_is_refused(store):
    key = key_for(ident=identity(known=False))
    with pytest.raises(UnknownIdentity):
        put(store, key)
    with pytest.raises(UnknownIdentity):
        store.get_or_compute(key, lambda: (_ for _ in ()).throw(AssertionError("must not ask")), private=False,
                             taxonomy_version=1)


# --------------------------------------------------------------------------- R18
def test_private_and_non_library_records_hold_neither_quote_nor_raw_answer(tmp_path):
    s = CardStore(tmp_path / "work", ignore_check=always_ignored)
    text = TEXT + "Case number 12-3456 filed against the defendant.\n"
    private_rec = put(s, key_for(content_hash=HASH_A), model_answer(raw_answer(quote=QUOTE_SENTINEL)), text=text, private=True)
    nonlib_ans = model_answer(raw_answer(kind="non_library_document", shelf=NO_FIT, quote=QUOTE_SENTINEL))
    nonlib_rec = put(s, key_for(content_hash=HASH_B), nonlib_ans, text=text)
    ordinary = put(s, key_for(content_hash="c" * 64), model_answer(raw_answer(quote=QUOTE_SENTINEL)), text=text)

    for rec in (private_rec, nonlib_rec):
        on_disk = s.record_path_for_id(rec["key"]).read_text(encoding="utf-8")
        assert QUOTE_SENTINEL not in on_disk
        assert rec["answer_kept"] is False and rec["answer_text"] is None
        assert len(rec["answer_digest"]) == 64
        assert rec["card"]["quote"] == "" and rec["card"]["raw"]["quote"] == ""
    assert ordinary["answer_kept"] is True and QUOTE_SENTINEL in ordinary["answer_text"]
    assert private_rec["private"] is True


# --------------------------------------------------------------------------- projection
def _fill(store, order):
    keys = {
        "a": key_for(content_hash=HASH_A),
        "b": key_for(content_hash=HASH_B),
        "c": key_for(content_hash="c" * 64, mode="with_name"),
        "d": key_for(content_hash=HASH_A, mode="with_name"),
    }
    for i, name in enumerate(order):
        put(store, keys[name], elapsed=0.5 + i, )


def test_records_inserted_in_two_orders_give_identical_projection_bytes(tmp_path):
    s1 = CardStore(tmp_path / "w1", ignore_check=always_ignored)
    s2 = CardStore(tmp_path / "w2", ignore_check=always_ignored)
    _fill(s1, ["a", "b", "c", "d"])
    _fill(s2, ["d", "c", "b", "a"])  # different order and different timings
    p1, p2 = s1.projection(), s2.projection()
    assert isinstance(p1, bytes) and p1 == p2
    assert b"\r" not in p1 and p1.endswith(b"\n")
    assert len(p1.splitlines()) == 4
    assert s1.projection_digest() == s2.projection_digest()


def test_timings_attempts_and_session_ids_never_appear_in_the_projection(tmp_path):
    s = CardStore(tmp_path / "w", ignore_check=always_ignored)
    put(s, key_for(), elapsed=123.456)
    proj = s.projection().decode("utf-8")
    for needle in ("123.456", "elapsed", "attempts", "sel-1", "selection_id", "prompt_tokens", "recorded_at"):
        assert needle not in proj, needle


def test_a_rerun_over_an_unchanged_cache_reproduces_the_projection_byte_for_byte(store):
    _fill(store, ["a", "b", "c"])
    first = store.projection()
    reopened = CardStore(store.root, ignore_check=always_ignored)
    assert reopened.projection() == first


def test_projection_is_utf8_with_unicode_unescaped(store):
    ans = model_answer(raw_answer(title="Les Misérables", authors=["Victor Hugo"], quote=""))
    put(store, key_for(), ans, text="LES MISÉRABLES\npar Victor Hugo\n" + TEXT)
    assert "Les Misérables".encode("utf-8") in store.projection()


def test_two_projections_differing_in_one_field_compare_as_not_identical_and_name_the_key(tmp_path):
    s1 = CardStore(tmp_path / "w1", ignore_check=always_ignored)
    s2 = CardStore(tmp_path / "w2", ignore_check=always_ignored)
    _fill(s1, ["a", "b"])
    _fill(s2, ["a", "b"])
    same = compare_projections(s1.projection(), s2.projection())
    assert same.identical and same.differing_keys == ()
    path = s2.record_path(key_for(content_hash=HASH_B))
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["card"]["title"] = "Altered"
    path.write_text(json.dumps(rec), encoding="utf-8")
    diff = compare_projections(s1.projection(), s2.projection())
    assert not diff.identical
    assert diff.differing_keys == (CardStore.key_id(key_for(content_hash=HASH_B)),)
    only_one = CardStore(tmp_path / "w3", ignore_check=always_ignored)
    put(only_one, key_for(content_hash=HASH_A))
    missing = compare_projections(s1.projection(), only_one.projection())
    assert not missing.identical and CardStore.key_id(key_for(content_hash=HASH_B)) in missing.differing_keys


# --------------------------------------------------------------------------- the ignore check
def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_ignore_check_passes_for_a_root_that_does_not_exist_yet(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitignore").write_text("data/book_intake/\n", encoding="utf-8")
    root = repo / "data" / "book_intake"
    assert not root.exists()
    CardStore(root)  # default git-backed check; must not raise


def test_ignore_check_refuses_a_root_git_would_track(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for root in (repo / "data" / "book_intake", repo / "elsewhere"):
        with pytest.raises(RootRefused):
            CardStore(root)
    (repo / "elsewhere").mkdir()
    with pytest.raises(RootRefused):  # also when the folder exists
        CardStore(repo / "elsewhere")


def test_ignore_check_refuses_a_root_outside_any_repository(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    outside = tmp_path / "not_a_repo" / "work"
    with pytest.raises(RootRefused):
        CardStore(outside)
    assert not outside.exists()  # nothing was created while refusing


def test_root_inside_the_library_or_a_download_source_is_refused(tmp_path):
    library = tmp_path / "Books"
    downloads = tmp_path / "Downloads"
    for forbidden, sub in ((library, "work"), (downloads, "deep/work"), (library, "")):
        with pytest.raises(RootRefused):
            CardStore((forbidden / sub) if sub else forbidden, ignore_check=always_ignored, forbidden_roots=[library, downloads])
    CardStore(tmp_path / "elsewhere", ignore_check=always_ignored, forbidden_roots=[library, downloads])  # fine


def test_a_failing_or_missing_git_is_a_refusal_not_a_pass(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(cardstore.subprocess, "run", boom)
    with pytest.raises(RootRefused):
        CardStore(tmp_path / "work")


def test_the_repos_own_gitignore_covers_the_working_root():
    repo_root = Path(__file__).resolve().parent.parent
    probe = "data/book_intake/answers/ab/probe.json"
    r = subprocess.run(["git", "check-ignore", "-q", probe], cwd=repo_root, capture_output=True)
    assert r.returncode == 0, "data/book_intake/ must be git-ignored"


def test_nothing_is_written_until_the_first_put(tmp_path):
    root = tmp_path / "work"
    CardStore(root, ignore_check=always_ignored)
    assert not root.exists()
