"""EB-366 Unit 5: frame, draw and privacy pre-screen (tools/book_filer/pilot_frame.py)."""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from book_filer import pilot_frame as pf  # noqa: E402
from book_filer.card import NO_FIT, shelf_values  # noqa: E402
from book_filer.pathsafe import sanitize_component  # noqa: E402
from pilot_fixtures import NOW, SENTINEL, make_world, names, populate_review, put, snapshot  # noqa: E402


def frame(world, *, hasher=None, settle_s=600):
    entries = pf.list_sources(world.lib, world.downloads, world.taxonomy)
    kw = {"hasher": hasher} if hasher else {}
    pf.classify_entries(entries, now=NOW, settle_s=settle_s, **kw)
    return entries


def state_of(entries, path: Path) -> tuple[str, str]:
    (e,) = [e for e in entries if e.path == path]
    return e.state, e.reason


# --------------------------------------------------------------------------- listing and shelves
def test_rows_land_in_the_right_groups_and_only_mapped_folders_are_shelves(tmp_path):
    w = make_world(tmp_path)
    review_file = put(w.review / "Jane Austen - Emma Collected.pdf")
    download = put(w.downloads / "Marcus Aurelius - Meditations Notes.epub")
    shelved = put(w.shelf_dir(0, 0) / "Gibbon - Decline.pdf")
    legacy = put(w.lib / "Legacy_Old_Folder" / "legacy book.pdf")
    verify = put(w.lib / "_eb87_verify" / "probe.pdf")
    audio = put(w.lib / "Audio_Books" / "track.mp3")
    inbox = put(w.lib / "_Inbox" / "waiting.pdf")
    entries = frame(w)
    sources = {e.path: e.source for e in entries}
    assert sources[review_file] == pf.SRC_REVIEW
    assert sources[download] == pf.SRC_DOWNLOADS
    assert sources[shelved] == pf.SRC_SHELF
    for not_listed in (legacy, verify, audio, inbox):
        assert not_listed not in sources, not_listed
    (shelf_entry,) = [e for e in entries if e.path == shelved]
    assert shelf_entry.shelf == w.shelf_pair(0, 0)


def test_books_under_the_two_slash_named_subcategories_map_back_to_the_taxonomy(tmp_path):
    w = make_world(tmp_path)
    slash_subs = [
        (si, bi, sub)
        for si, (sec, subs) in enumerate(w.taxonomy.sections.items())
        for bi, sub in enumerate(subs)
        if "/" in sub
    ]
    assert len(slash_subs) == 2
    for si, bi, sub in slash_subs:
        folder = w.shelf_dir(si, bi)
        assert "/" not in folder.parent.name and " - " in folder.parent.name  # the on-disk name differs
        put(folder / f"book {bi}.pdf")
    entries = frame(w)
    for si, bi, sub in slash_subs:
        (e,) = [x for x in entries if x.source == pf.SRC_SHELF and x.path.name == f"book {bi}.pdf"]
        assert e.shelf == w.shelf_pair(si, bi) and e.shelf[1] == sub  # the taxonomy's exact name
        assert e.state == pf.STATE_IN_FRAME


def test_a_folder_under_a_section_that_maps_to_nothing_is_a_frame_error(tmp_path):
    w = make_world(tmp_path)
    section = sanitize_component(list(w.taxonomy.sections)[0])
    unmapped = put(w.lib / section / "Not A Real Subcategory" / "Author" / "orphan.pdf")
    loose = put(w.lib / section / "loose file.pdf")
    entries = frame(w)
    assert state_of(entries, unmapped) == (pf.STATE_FRAME_ERROR, "unmapped_subcategory")
    assert state_of(entries, loose) == (pf.STATE_FRAME_ERROR, "file_outside_subcategory")


# --------------------------------------------------------------------------- frame states
def test_every_directory_entry_has_exactly_one_state_and_counts_reconcile(tmp_path):
    w = make_world(tmp_path)
    populate_review(w, pdf_named=4, pdf_opaque=3, epub_named=2)
    put(w.review / "empty.pdf", b"")
    put(w.review / ".hidden.pdf")
    put(w.review / "book.azw3")
    put(w.downloads / "fresh.pdf", age_s=5)
    put(w.downloads / "dl.pdf.crdownload")
    put(w.downloads / "subdir" / "inner.pdf")
    put(w.shelf_dir(1, 0) / "shelved.pdf")
    entries = frame(w)
    assert all(e.state in pf.ALL_STATES for e in entries)
    counts = pf.state_counts(entries)
    assert sum(sum(c.values()) for c in counts.values()) == len(entries)
    assert "unclassified" not in {k for c in counts.values() for k in c}


def test_each_special_file_lands_in_its_own_state(tmp_path):
    w = make_world(tmp_path)
    zero = put(w.review / "empty.pdf", b"")
    dot = put(w.review / ".hidden.pdf")
    azw = put(w.review / "book.azw3")
    mobi = put(w.review / "other.mobi")
    frags = [put(w.review / f"Big Work - {i}.pdf") for i in (1, 2, 3)]
    ok = put(w.review / "Jane Austen - Emma Collected.pdf")
    partial = put(w.downloads / "dl.pdf.crdownload")
    fresh = put(w.downloads / "fresh book download.pdf", age_s=30)
    old = put(w.downloads / "old book download.pdf")
    subdir_file = put(w.downloads / "sub" / "inner.pdf")
    entries = frame(w)
    assert state_of(entries, zero) == (pf.STATE_SKIPPED, "zero_byte")
    assert state_of(entries, dot) == (pf.STATE_SKIPPED, "dot_name")
    assert state_of(entries, azw)[0] == pf.STATE_UNSUPPORTED
    assert state_of(entries, mobi)[0] == pf.STATE_UNSUPPORTED
    for f in frags:
        assert state_of(entries, f)[0] == pf.STATE_FRAGMENT
    assert state_of(entries, ok)[0] == pf.STATE_IN_FRAME
    assert state_of(entries, partial) == (pf.STATE_SETTLING, "partial_download")
    assert state_of(entries, fresh) == (pf.STATE_SETTLING, "modified_recently")
    assert state_of(entries, old)[0] == pf.STATE_IN_FRAME
    assert not any(e.path == subdir_file for e in entries)  # Downloads is top level only...
    assert state_of(entries, w.downloads / "sub") == (pf.STATE_SKIPPED, "subdirectory_not_scanned")  # ...and said so


@pytest.mark.skipif(sys.platform != "win32", reason="hidden/system attributes are a Windows concept")
def test_hidden_and_system_attribute_files_are_skipped_with_a_reason(tmp_path):
    w = make_world(tmp_path)
    hidden = put(w.review / "attr hidden.pdf")
    system = put(w.review / "attr system.pdf")
    ctypes.windll.kernel32.SetFileAttributesW(str(hidden), 0x2)
    ctypes.windll.kernel32.SetFileAttributesW(str(system), 0x4)
    try:
        entries = frame(w)
        assert state_of(entries, hidden) == (pf.STATE_SKIPPED, "hidden_or_system")
        assert state_of(entries, system) == (pf.STATE_SKIPPED, "hidden_or_system")
    finally:
        for p in (hidden, system):
            ctypes.windll.kernel32.SetFileAttributesW(str(p), 0x80)


def test_a_directory_behind_a_reparse_point_is_skipped_not_followed(tmp_path, monkeypatch):
    w = make_world(tmp_path)
    behind = w.review / "linked_folder"
    put(behind / "inside.pdf")
    real = pf.has_reparse_in_ancestry
    monkeypatch.setattr(pf, "has_reparse_in_ancestry", lambda p: Path(p) == behind or real(p))
    entries = frame(w)
    assert state_of(entries, behind) == (pf.STATE_SKIPPED, "reparse_in_ancestry")
    assert not any(e.path.name == "inside.pdf" for e in entries)


def test_precedence_unsupported_beats_settling_and_fragment_beats_duplicate(tmp_path):
    w = make_world(tmp_path)
    both = put(w.downloads / "just arrived.azw3", age_s=1)
    assert state_of(frame(w), both)[0] == pf.STATE_UNSUPPORTED
    same = b"identical bytes for every part\n" * 5
    parts = [put(w.review / f"Split Book - {i}.pdf", same) for i in (1, 2, 3)]
    entries = frame(w)
    for p in parts:
        assert state_of(entries, p)[0] == pf.STATE_FRAGMENT  # not "duplicate"


# --------------------------------------------------------------------------- duplicates and hashing
def test_duplicates_inside_one_source_keep_the_first_path_in_sorted_order(tmp_path):
    w = make_world(tmp_path)
    data = b"same content in two folders\n" * 4
    first = put(w.review / "a_folder" / "copy.pdf", data)
    second = put(w.review / "b_folder" / "copy.pdf", data)
    entries = frame(w)
    assert state_of(entries, first)[0] == pf.STATE_IN_FRAME
    assert state_of(entries, second) == (pf.STATE_DUPLICATE, "same_content_earlier_in_source")


def test_a_file_in_review_and_downloads_is_one_unit_counted_under_downloads(tmp_path):
    w = make_world(tmp_path)
    data = b"on both piles\n" * 6
    in_review = put(w.review / "Plato - Republic Dialogues.pdf", data)
    in_dl = put(w.downloads / "Plato - Republic Dialogues.pdf", data)
    entries = frame(w)
    assert state_of(entries, in_dl)[0] == pf.STATE_IN_FRAME
    assert state_of(entries, in_review) == (pf.STATE_DUPLICATE, "counted_under_downloads")


def test_downloads_file_identical_to_a_shelved_book_is_counted_and_reported(tmp_path):
    w = make_world(tmp_path)
    data = b"already on a shelf\n" * 6
    shelved = put(w.shelf_dir(0, 0) / "Gibbon Decline Fall.pdf", data)
    in_dl = put(w.downloads / "Gibbon Decline Fall copy.pdf", data)
    entries = frame(w)
    assert state_of(entries, in_dl)[0] == pf.STATE_IN_FRAME
    assert state_of(entries, shelved)[0] == pf.STATE_IN_FRAME  # the shelved row stays
    manifest = pf.build_manifest(entries, seed=1, pilot_size=5, dev_size=2)
    assert manifest["downloads_also_shelved"] == 1
    (row,) = [r for r in manifest["rows"] if r["source"] == pf.SRC_DOWNLOADS]
    assert row["also_shelved"] is True


def test_a_file_that_cannot_be_hashed_is_a_hash_error_and_never_joins_a_duplicate_group(tmp_path):
    w = make_world(tmp_path)
    data = b"identical but one is unreadable\n" * 4
    bad = put(w.review / "a" / "bad.pdf", data)
    good = put(w.review / "b" / "good.pdf", data)
    from book_filer.move import sha256_file

    def hasher(path):
        if path == bad:
            raise PermissionError("locked")
        return sha256_file(path)

    entries = frame(w, hasher=hasher)
    assert state_of(entries, bad) == (pf.STATE_HASH_ERROR, "unreadable")
    assert state_of(entries, good)[0] == pf.STATE_IN_FRAME  # not swallowed into a duplicate group
    assert next(e for e in entries if e.path == bad).content_hash == ""


@pytest.mark.parametrize("missing", ["review", "downloads", "library"])
def test_a_missing_source_is_an_error_not_an_empty_source(tmp_path, missing):
    w = make_world(tmp_path, with_review=missing != "review", with_downloads=missing != "downloads")
    lib = w.lib if missing != "library" else tmp_path / "NoSuchLibrary"
    with pytest.raises(pf.SourceError) as exc:
        pf.list_sources(lib, w.downloads, w.taxonomy)
    assert exc.value.reason == "missing"


def test_listing_and_hashing_never_change_a_source_file(tmp_path):
    w = make_world(tmp_path)
    populate_review(w, pdf_named=5, pdf_opaque=3, epub_named=2)
    put(w.downloads / "a book download.pdf")
    put(w.shelf_dir(0, 0) / "shelved.pdf")
    before = snapshot(w.root)
    names_before = names(w.root)
    entries = frame(w)
    pf.build_manifest(entries, seed=5, pilot_size=5, dev_size=2)
    assert snapshot(w.root) == before
    assert names(w.root) == names_before


# --------------------------------------------------------------------------- the draw
def _world_for_draw(tmp_path, pdf_named=60, pdf_opaque=30, epub_named=10, epub_opaque=0):
    w = make_world(tmp_path)
    populate_review(w, pdf_named=pdf_named, pdf_opaque=pdf_opaque, epub_named=epub_named, epub_opaque=epub_opaque)
    return w


def roles(manifest):
    out = {}
    for r in manifest["rows"]:
        out.setdefault(r["role"], set()).add(r["row_id"])
    return out


def test_same_seed_and_listing_give_the_same_draw_and_another_seed_a_different_one(tmp_path):
    w = _world_for_draw(tmp_path)
    entries = frame(w)
    a = pf.build_manifest(entries, seed=7, pilot_size=50, dev_size=15)
    b = pf.build_manifest(frame(w), seed=7, pilot_size=50, dev_size=15)
    c = pf.build_manifest(frame(w), seed=8, pilot_size=50, dev_size=15)
    assert pf.manifest_digest(a) == pf.manifest_digest(b)
    assert roles(a)[pf.ROLE_PILOT] == roles(b)[pf.ROLE_PILOT]
    assert pf.manifest_digest(a) != pf.manifest_digest(c)
    assert roles(a)[pf.ROLE_PILOT] != roles(c)[pf.ROLE_PILOT]


def test_pilot_and_development_rows_are_disjoint_and_a_further_draw_is_disjoint_from_both(tmp_path):
    w = _world_for_draw(tmp_path)
    m = pf.build_manifest(frame(w), seed=3, pilot_size=50, dev_size=15)
    r = roles(m)
    assert len(r[pf.ROLE_PILOT]) == 50 and len(r[pf.ROLE_DEV]) == 15
    assert not r[pf.ROLE_PILOT] & r[pf.ROLE_DEV]
    further = set(pf.further_rows(m, 20))
    assert len(further) == 20
    assert not further & r[pf.ROLE_PILOT] and not further & r[pf.ROLE_DEV]
    assert further <= r[pf.ROLE_RESERVE]
    # the recorded order is what a further draw follows: the first reserve rows of each stratum
    for key, rec in m["strata"].items():
        taken = rec["pilot"] + rec["dev"]
        assert set(rec["order"][taken:taken + 1]) <= further | set(rec["order"][taken + 1:])


def test_allocation_is_proportional_to_stratum_sizes_and_sums_to_fifty(tmp_path):
    w = _world_for_draw(tmp_path, pdf_named=60, pdf_opaque=30, epub_named=10)
    m = pf.build_manifest(frame(w), seed=1, pilot_size=50, dev_size=15)
    alloc = {k: v["pilot"] for k, v in m["strata"].items()}
    assert sum(alloc.values()) == 50
    assert alloc == {"pdf-named": 30, "pdf-opaque": 15, "epub-named": 5}
    assert sum(v["dev"] for v in m["strata"].values()) == 15


def test_allocate_handles_caps_remainders_and_empty_input():
    out = pf.allocate(10, {"a": 3, "b": 100})
    assert sum(out.values()) == 10 and out["a"] <= 3
    assert pf.allocate(100, {"a": 2, "b": 3}) == {"a": 2, "b": 3}  # capped at stratum size
    assert pf.allocate(5, {}) == {}
    assert pf.allocate(0, {"a": 4}) == {"a": 0}
    out = pf.allocate(7, {"a": 1, "b": 1, "c": 1, "d": 100})
    assert sum(out.values()) == 7 and all(out[k] <= s for k, s in {"a": 1, "b": 1, "c": 1, "d": 100}.items())


def test_a_small_review_pile_is_drawn_whole_without_error(tmp_path):
    w = _world_for_draw(tmp_path, pdf_named=6, pdf_opaque=2, epub_named=0)
    m = pf.build_manifest(frame(w), seed=1, pilot_size=50, dev_size=15)
    r = roles(m)
    assert len(r[pf.ROLE_PILOT]) == 8 and pf.ROLE_DEV not in r  # everything went to the pilot; no dev rows left


def test_key_rows_are_the_pilot_rows_plus_every_in_frame_downloads_row(tmp_path):
    w = _world_for_draw(tmp_path, pdf_named=20, pdf_opaque=10, epub_named=5)
    for i in range(4):
        put(w.downloads / f"Downloaded Book Title {'ABCDEFG'[i]}.pdf")
    put(w.shelf_dir(0, 0) / "shelved.pdf")
    m = pf.build_manifest(frame(w), seed=2, pilot_size=10, dev_size=3)
    keys = pf.key_rows(m)
    assert {r["role"] for r in keys} == {pf.ROLE_PILOT, pf.ROLE_KEY}
    assert sum(1 for r in keys if r["source"] == pf.SRC_DOWNLOADS) == 4
    assert sum(1 for r in keys if r["role"] == pf.ROLE_PILOT) == 10
    assert all(r["source"] != pf.SRC_SHELF for r in keys)


def test_manifest_counts_reconcile_to_the_listing_and_digest_ignores_provenance(tmp_path):
    w = _world_for_draw(tmp_path, pdf_named=8, pdf_opaque=4, epub_named=2)
    entries = frame(w)
    a = pf.build_manifest(entries, seed=1, pilot_size=5, dev_size=2, provenance={"x": 1})
    b = pf.build_manifest(entries, seed=1, pilot_size=5, dev_size=2, provenance={"x": 2})
    assert a["listing_total"] == len(entries) == len(a["entries"])
    assert pf.manifest_digest(a) == pf.manifest_digest(b)


# --------------------------------------------------------------------------- names
@pytest.mark.parametrize(
    "stem,expected",
    [
        ("Jane Austen - Pride and Prejudice", pf.NAME_NAMED),
        ("Frankenstein", pf.NAME_NAMED),
        ("scan0042", pf.NAME_OPAQUE),
        ("IMG_2231", pf.NAME_OPAQUE),
        ("a1b2c3d4e5f6a7b8", pf.NAME_OPAQUE),
        ("2f8a91c4-77de-4b21-9a0c-5c1e0d3b7a10", pf.NAME_OPAQUE),
        ("document (3)", pf.NAME_OPAQUE),
        ("New Document", pf.NAME_OPAQUE),
        ("", pf.NAME_OPAQUE),
        ("12345", pf.NAME_OPAQUE),
    ],
)
def test_name_class(stem, expected):
    assert pf.classify_name(stem) == expected


@pytest.mark.parametrize("stem,expected", [("Tax Return 2019", True), ("my resume final", True), ("Pride and Prejudice", False), ("Medical Ethics Primer", True)])
def test_personal_document_words_premark_a_row_private(stem, expected):
    assert pf.looks_personal(stem) is expected


# --------------------------------------------------------------------------- pre-screen
def _prescreen_world(tmp_path):
    w = _world_for_draw(tmp_path, pdf_named=14, pdf_opaque=12, epub_named=4)
    for i in range(3):
        put(w.downloads / f"Downloaded Book Title {'ABCDEFG'[i]}.pdf")
    m = pf.build_manifest(frame(w), seed=4, pilot_size=20, dev_size=5)
    return w, m


def sheet_from(m, **per_row):
    """Sheet rows as the CSV reader would give them, optionally overriding columns per row id."""
    out = []
    for r in pf.sheet_rows(m):
        line = {"row_id": r["row_id"], "decision": "", "kind": "", "shelf": ""}
        line.update(per_row.get(r["row_id"], {}))
        out.append(line)
    return out


def test_a_blank_sheet_clears_nothing_every_row_is_private_and_pending(tmp_path):
    _w, m = _prescreen_world(tmp_path)
    res = pf.apply_prescreen(m, sheet_from(m), _w.taxonomy)
    assert res.ok
    assert all(d["decision"] == pf.DECISION_PRIVATE and d["pending"] for d in res.decisions.values())
    assert pf.cleared_rows(m, res.decisions) == []
    assert pf.pick_blind_labels(m, res.decisions, seed=1) == []


def test_there_is_no_way_to_clear_the_whole_sample_at_once(tmp_path):
    w, m = _prescreen_world(tmp_path)
    for bulk in ("all", "*", "cleared ", "yes"):
        res = pf.apply_prescreen(m, [{"row_id": "ALL", "decision": bulk}], w.taxonomy)
        assert not res.ok
        assert pf.cleared_rows(m, res.decisions) == []


def test_cleared_and_private_decisions_are_accepted(tmp_path):
    w, m = _prescreen_world(tmp_path)
    rows = pf.sheet_rows(m)
    a, b, c = rows[0]["row_id"], rows[1]["row_id"], rows[2]["row_id"]
    sh = shelf_values(w.taxonomy)[0]
    sheet = sheet_from(m, **{
        a: {"decision": "cleared"},
        b: {"decision": "private", "kind": "non_library_document"},
        c: {"decision": "private", "kind": "book", "shelf": sh},
    })
    res = pf.apply_prescreen(m, sheet, w.taxonomy)
    assert res.ok
    assert res.decisions[a] == {"decision": "cleared", "pending": False, "kind": "", "shelf": ""}
    assert res.decisions[b] == {"decision": "private", "pending": False, "kind": "non_library_document", "shelf": ""}
    assert res.decisions[c]["shelf"] == sh and res.decisions[c]["pending"] is False
    assert [r["row_id"] for r in pf.cleared_rows(m, res.decisions)] == [a]


def test_an_unknown_decision_value_is_rejected(tmp_path):
    w, m = _prescreen_world(tmp_path)
    rid = pf.sheet_rows(m)[0]["row_id"]
    res = pf.apply_prescreen(m, sheet_from(m, **{rid: {"decision": "maybe"}}), w.taxonomy)
    assert not res.ok and (rid, "unknown_decision") in res.errors


def test_a_private_row_judged_library_material_needs_a_valid_shelf(tmp_path):
    w, m = _prescreen_world(tmp_path)
    rid = pf.sheet_rows(m)[0]["row_id"]
    for decision_kwargs, code in (
        ({"decision": "private", "kind": "book"}, "shelf_required"),
        ({"decision": "private", "kind": "periodical", "shelf": "99 Nope | Nothing"}, "unknown_shelf"),
        ({"decision": "private", "kind": "novel"}, "unknown_kind"),
    ):
        res = pf.apply_prescreen(m, sheet_from(m, **{rid: decision_kwargs}), w.taxonomy)
        assert (rid, code) in res.errors, code
    ok = pf.apply_prescreen(m, sheet_from(m, **{rid: {"decision": "private", "kind": "book", "shelf": NO_FIT}}), w.taxonomy)
    assert ok.ok


def test_private_row_without_a_kind_stays_pending_and_unknown_rows_are_rejected(tmp_path):
    w, m = _prescreen_world(tmp_path)
    rid = pf.sheet_rows(m)[0]["row_id"]
    res = pf.apply_prescreen(m, sheet_from(m, **{rid: {"decision": "private"}}), w.taxonomy)
    assert res.decisions[rid]["pending"] is True
    bad = pf.apply_prescreen(m, [{"row_id": "P-doesnotexist", "decision": "cleared"}], w.taxonomy)
    assert ("P-doesnotexist", "unknown_row") in bad.errors
    dup = pf.apply_prescreen(m, [{"row_id": rid, "decision": "cleared"}, {"row_id": rid, "decision": "private"}], w.taxonomy)
    assert (rid, "duplicate_row") in dup.errors


def test_the_cleared_list_holds_cleared_rows_only_and_blind_picks_include_five_opaque(tmp_path):
    w, m = _prescreen_world(tmp_path)
    key_ids = [r["row_id"] for r in pf.key_rows(m)]
    per_row = {rid: {"decision": "cleared"} for rid in key_ids[: len(key_ids) - 3]}
    res = pf.apply_prescreen(m, sheet_from(m, **per_row), w.taxonomy)
    cleared = pf.cleared_rows(m, res.decisions)
    assert {c["row_id"] for c in cleared} == set(per_row) & {r["row_id"] for r in pf.sheet_rows(m)}
    assert all(set(c) == {"row_id", "path"} for c in cleared)
    blind = pf.pick_blind_labels(m, res.decisions, seed=9)
    by_id = {r["row_id"]: r for r in m["rows"]}
    cleared_key = {r["row_id"] for r in pf.key_rows(m)} & set(per_row)
    assert 0 < len(blind) <= 15 and set(blind) <= cleared_key
    assert sum(1 for rid in blind if by_id[rid]["name_class"] == pf.NAME_OPAQUE) >= 5
    assert blind == pf.pick_blind_labels(m, res.decisions, seed=9)  # reproducible
    assert not set(blind) & {r["row_id"] for r in m["rows"] if r["role"] == pf.ROLE_DEV}


def test_with_fewer_than_five_opaque_cleared_all_of_them_are_taken(tmp_path):
    w, m = _prescreen_world(tmp_path)
    opaque = [r["row_id"] for r in pf.key_rows(m) if r["name_class"] == pf.NAME_OPAQUE]
    named = [r["row_id"] for r in pf.key_rows(m) if r["name_class"] == pf.NAME_NAMED]
    per_row = {rid: {"decision": "cleared"} for rid in opaque[:2] + named}
    res = pf.apply_prescreen(m, sheet_from(m, **per_row), w.taxonomy)
    blind = pf.pick_blind_labels(m, res.decisions, seed=3)
    assert set(opaque[:2]) <= set(blind)


def test_sheet_round_trip_premarks_personal_names_and_keeps_pages(tmp_path):
    w = make_world(tmp_path)
    put(w.review / "Tax Return 2019 scan.pdf")
    put(w.review / "Jane Austen - Emma Collected.pdf")
    m = pf.build_manifest(frame(w), seed=1, pilot_size=5, dev_size=0)
    sheet = tmp_path / "work" / "sheet.csv"
    n = pf.write_prescreen_sheet(sheet, m, lambda p: 42)
    assert n == 2
    rows = pf.read_prescreen_sheet(sheet)
    assert list(rows[0]) == pf.SHEET_COLUMNS
    by_path = {Path(r["path"]).name: r for r in rows}
    tax = by_path["Tax Return 2019 scan.pdf"]
    assert tax["decision"] == "private" and tax["premarked"] == "name-pattern"
    ok = by_path["Jane Austen - Emma Collected.pdf"]
    assert ok["decision"] == "" and ok["pages"] == "42"
    assert pf.apply_prescreen(m, rows, w.taxonomy).ok


def test_sentinel_in_names_is_in_the_manifest_but_the_module_logs_nothing(tmp_path, caplog):
    w = make_world(tmp_path)
    put(w.review / f"{SENTINEL} Quartz Title.pdf")
    caplog.set_level("DEBUG")
    entries = frame(w)
    pf.build_manifest(entries, seed=1, pilot_size=2, dev_size=0)
    assert SENTINEL not in caplog.text
