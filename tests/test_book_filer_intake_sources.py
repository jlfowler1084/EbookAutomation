"""EB-402 Unit 1: which folders of the library are sources."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import LEGACY, SENTINEL, UNDERSCORE, make_intake_world, put  # noqa: E402

from book_filer import intake_sources as src  # noqa: E402
from book_filer import pilot_frame as pf  # noqa: E402
from book_filer.config import load_intake_config, load_library_config  # noqa: E402
from book_filer.inbox import LOCK_FILENAME  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def find(world, legacy=None):
    return src.find_sources(load_library_config(world.settings), world.taxonomy, legacy)


def test_exactly_four_sources_and_one_folder_treated_as_nothing(tmp_path):
    world = make_intake_world(tmp_path)
    layout = find(world)
    assert [(s.role, s.root.name) for s in layout.sources] == [
        ("inbox", "_Inbox"), ("review", "_Needs_Review"),
        ("legacy", "Misc Reading"), ("legacy", "Old Novels"),
    ]
    assert layout.counts["other"] == 1
    assert layout.counts["section"] == len(world.taxonomy.sections)
    assert layout.counts["excluded"] == 1


def test_a_settings_list_of_legacy_folders_replaces_the_rule(tmp_path):
    world = make_intake_world(tmp_path)
    layout = find(world, legacy=("Old Novels",))
    assert [s.root.name for s in layout.sources if s.role == "legacy"] == ["Old Novels"]
    assert layout.counts["other"] == 2  # the underscore folder and the legacy folder left off the list


def test_a_listed_legacy_folder_that_is_missing_is_an_error(tmp_path):
    world = make_intake_world(tmp_path)
    with pytest.raises(pf.SourceError) as caught:
        find(world, legacy=("No Such Folder",))
    assert (caught.value.source, caught.value.reason) == ("legacy", "missing")


def test_a_listed_name_that_is_a_shelf_section_is_refused(tmp_path):
    world = make_intake_world(tmp_path)
    section = next(iter(world.taxonomy.sections))
    with pytest.raises(pf.SourceError):
        find(world, legacy=(section,))


@pytest.mark.parametrize("folder, role", [("_Needs_Review", "review"), ("_Inbox", "inbox")])
def test_a_missing_source_is_an_error_and_never_empty(tmp_path, folder, role):
    world = make_intake_world(tmp_path)
    if role == "inbox":
        (world.lib / folder / "BookFinder").rmdir()
    (world.lib / folder).rmdir()
    with pytest.raises(pf.SourceError) as caught:
        find(world)
    assert (caught.value.source, caught.value.reason) == (role, "missing")


@pytest.mark.skipif(os.name != "nt", reason="junctions are Windows only")
def test_a_source_that_is_a_junction_is_refused(tmp_path):
    world = make_intake_world(tmp_path)
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = world.lib / "Linked Shelf"
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
    if made.returncode != 0:
        pytest.skip("cannot create a junction here")
    try:
        with pytest.raises(pf.SourceError) as caught:
            find(world)
        assert caught.value.source == "legacy"
    finally:
        os.rmdir(link)  # removes the link only, never the target


def test_listing_splits_recognised_files_from_the_rest(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.lib / LEGACY[0] / f"{SENTINEL} notes.txt")
    put(world.lib / LEGACY[0] / "deeper" / f"{SENTINEL} picture.jpg")
    put(world.lib / "_Inbox" / "BookFinder" / f"{SENTINEL} one.EPUB")
    put(world.lib / "_Inbox" / "two.mobi")
    listings = {listing.source.root.name: listing for listing in map(src.list_source, find(world).sources)}
    assert (len(listings[LEGACY[0]].files), len(listings[LEGACY[0]].other_paths)) == (0, 2)
    assert sorted(e.path.name for e in listings["_Inbox"].files) == [f"{SENTINEL} one.EPUB", "two.mobi"]


def test_listing_counts_what_the_tree_scan_skipped(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "empty.pdf", b"")
    put(world.review / ".hidden.pdf")
    listing = src.list_source(next(s for s in find(world).sources if s.role == "review"))
    assert (listing.files, listing.other_paths, listing.skipped) == ((), (), 2)


# --------------------------------------------------------------------------- settings
def test_the_configured_sweep_lock_path_is_the_sweeps_own():
    script = (REPO / "scripts" / "Invoke-BookFileGuarded.ps1").read_text(encoding="utf-8")
    match = re.search(r"Join-Path \$ProjectRoot '(data\\batch_reports\\[^']+)'", script)
    assert match, "the wrapper no longer names its default run folder this way"
    expected = REPO / Path(match.group(1).replace("\\", "/")) / LOCK_FILENAME
    assert load_intake_config(None).sweep_lock_path == expected


def test_intake_settings_have_the_stage_one_numbers():
    config = load_intake_config(None)
    assert (config.bulk_threshold, config.misfile_target) == (10, 0.10)
    assert (config.warmup_checked_rows, config.warmup_batch_rows) == (30, 20)
    assert config.review_dir == config.working_root / "review"
    assert config.documents_subfolder and "\\" not in config.documents_subfolder
    assert config.legacy_folders is None


def test_taxonomy_folders_on_disk_count_as_sections(tmp_path):
    """Two subcategories hold a slash, so on-disk names are the sanitised ones."""
    world = make_intake_world(tmp_path)
    assert not [s for s in find(world).sources if s.root.name in {UNDERSCORE, "Audio_Books"}]
