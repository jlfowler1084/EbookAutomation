"""EB-402 Unit 3: one row per source file."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import LEGACY, SENTINEL, make_intake_world, put  # noqa: E402

import book_intake as cli  # noqa: E402
from book_filer import intake_rows as rows_mod  # noqa: E402
from book_filer import intake_sources as src  # noqa: E402
from book_filer.config import load_library_config  # noqa: E402
from book_filer.move import sha256_file  # noqa: E402
from pilot_fixtures import NOW, FakeClient, snapshot  # noqa: E402


class Hasher:
    def __init__(self, vanish: str = "", boom: str = ""):
        self.calls: list[str] = []
        self.vanish, self.boom = vanish, boom

    def __call__(self, path: Path) -> str:
        self.calls.append(Path(path).name)
        if self.vanish and self.vanish in Path(path).name:
            Path(path).unlink()
        if self.boom and self.boom in Path(path).name:
            raise ValueError(f"boom {SENTINEL}")
        return sha256_file(path)


def build(world, *, hasher=None, now=NOW):
    library = load_library_config(world.settings)
    return rows_mod.build_rows(
        src.find_sources(library, world.taxonomy), library=library, taxonomy=world.taxonomy,
        review_dir=world.work / "review", now=now, hasher=hasher or Hasher(),
    )


def by_name(result):
    return {r.path.name: r for r in result.rows}


def test_the_same_bytes_at_two_paths_are_two_flagged_rows(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "One Title By Somebody.pdf", b"same")
    put(world.lib / "_Inbox" / "Another Title By Somebody.pdf", b"same")
    a, b = build(world).rows
    assert a.row_id != b.row_id and a.content_hash == b.content_hash
    assert all(rows_mod.FLAG_SAME_BYTES in r.flags for r in (a, b))


def test_a_copy_of_a_shelved_file_is_flagged_and_keeps_the_shelved_path(tmp_path, capsys):
    world = make_intake_world(tmp_path)
    shelved = put(world.shelf_dir(0, 0) / f"{SENTINEL} Shelved.pdf", b"book-bytes")
    put(world.review / "Copy Of The Book.pdf", b"book-bytes")
    put(world.review / "A Different Book.pdf", b"other-bytes")
    got = by_name(build(world))
    assert got["Copy Of The Book.pdf"].shelved_path == shelved
    assert rows_mod.FLAG_SHELVED_COPY in got["Copy Of The Book.pdf"].flags
    assert rows_mod.FLAG_SHELVED_COPY not in got["A Different Book.pdf"].flags
    assert not capsys.readouterr().out


def test_unpacked_epub_parts_and_numbered_sets_are_fragments(tmp_path):
    world = make_intake_world(tmp_path)
    unpacked = world.review / "unpacked"
    for name in ("content.opf", "toc.ncx", "chapter.xhtml", "cover page.pdf"):
        put(unpacked / name)
    for i in (1, 2, 3):
        put(world.review / f"Long Work ({i}).pdf")
    put(world.review / "Whole Book By Somebody.pdf")
    got = by_name(build(world))
    flagged = {n for n, r in got.items() if rows_mod.FLAG_FRAGMENT in r.flags}
    assert flagged == {"cover page.pdf", "Long Work (1).pdf", "Long Work (2).pdf", "Long Work (3).pdf"}


def test_an_id_is_stable_and_changes_with_the_bytes_or_the_name(tmp_path):
    world = make_intake_world(tmp_path)
    path = put(world.review / "Stable Title By Somebody.pdf", b"v1")
    first = build(world).rows[0].row_id
    assert build(world).rows[0].row_id == first
    put(path, b"v2", age_s=10)
    second = build(world).rows[0].row_id
    path.rename(path.with_name("Renamed Title By Somebody.pdf"))
    assert len({first, second, build(world).rows[0].row_id}) == 3


def test_no_id_reads_as_a_number_a_date_or_an_exponent():
    ids = {rows_mod.row_id_for(hashlib.sha256(str(i).encode()).hexdigest(), f"d/{i}.pdf") for i in range(10_000)}
    assert len(ids) == 10_000
    assert all(re.fullmatch(r"U-[0-9a-f]{12}", i) for i in ids)


def test_formats(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "Some Kindle Book.mobi")
    put(world.review / "Some Plain Notes.txt")
    put(world.review / "scan0001.pdf")
    result = build(world)
    got = by_name(result)
    assert set(got) == {"Some Kindle Book.mobi", "scan0001.pdf"} and result.other_format == 1
    assert got["Some Kindle Book.mobi"].flags == (rows_mod.FLAG_FORMAT_NOT_READ,)
    assert got["scan0001.pdf"].flags == (rows_mod.FLAG_OPAQUE,) and got["scan0001.pdf"].name_class == "opaque"


def test_an_unchanged_file_is_not_hashed_twice(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.shelf_dir(0, 0) / "Shelved.pdf")
    path = put(world.review / "Unsorted Title By Somebody.pdf")
    build(world)
    again = Hasher()
    build(world, hasher=again)
    assert again.calls == []
    os.utime(path, (NOW, NOW))
    changed = Hasher()
    build(world, hasher=changed)
    assert changed.calls == [path.name]


def test_the_listing_ledger_only_gains_new_ids(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "First Title By Somebody.pdf")
    build(world, now=NOW)
    ledger = world.work / "review" / rows_mod.LEDGER_FILE
    before = json.loads(ledger.read_text(encoding="utf-8"))
    put(world.lib / LEGACY[0] / "Second Title By Somebody.pdf")
    build(world, now=NOW + 100)
    after = json.loads(ledger.read_text(encoding="utf-8"))
    assert after["first_build"] == before["first_build"] == NOW
    assert all(after["rows"][k] == v for k, v in before["rows"].items())
    assert [v["source"] for k, v in after["rows"].items() if k not in before["rows"]] == ["legacy"]


def test_a_file_that_vanishes_is_a_source_missing_row(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "Vanishing Title By Somebody.pdf")
    put(world.review / "Staying Title By Somebody.pdf")
    got = by_name(build(world, hasher=Hasher(vanish="Vanishing")))
    assert got["Vanishing Title By Somebody.pdf"].state == rows_mod.STATE_MISSING
    assert got["Staying Title By Somebody.pdf"].state == rows_mod.STATE_LISTED


def test_rows_are_listed_in_a_fixed_order_and_no_library_file_changes(tmp_path):
    world = make_intake_world(tmp_path)
    put(world.review / "B Title By Somebody.pdf")
    put(world.lib / "_Inbox" / "BookFinder" / "A Title By Somebody.pdf")
    put(world.lib / LEGACY[0] / "C Title By Somebody.epub")
    before = snapshot(world.lib)
    result = build(world)
    assert [r.source for r in result.rows] == ["inbox", "review", "legacy"]
    assert snapshot(world.lib) == before
    written = [p.relative_to(world.work) for p in world.work.rglob("*") if p.is_file()]
    assert written and all(p.parts[0] == "review" for p in written)


def test_a_forced_failure_prints_the_class_and_the_row_id_only(tmp_path, capsys, monkeypatch):
    world = make_intake_world(tmp_path)
    put(world.review / f"{SENTINEL} Title By Somebody.pdf")
    monkeypatch.setattr(rows_mod, "sha256_file", Hasher(boom=SENTINEL))
    code = cli.main(["--settings", str(world.settings), "status"], ignore_check=lambda p: True,
                    client_factory=lambda cfg: FakeClient())
    seen = capsys.readouterr()
    assert code == 3 and re.search(r"ValueError on row U-[0-9a-f]{12}", seen.err)
    assert SENTINEL not in seen.out + seen.err


def test_status_counts_rows_and_names_nothing(tmp_path, capsys):
    world = make_intake_world(tmp_path)
    put(world.review / f"{SENTINEL} Title By Somebody.pdf")
    put(world.lib / "_Inbox" / f"{SENTINEL} scan.mobi")
    assert cli.main(["--settings", str(world.settings), "status"], ignore_check=lambda p: True,
                    client_factory=lambda cfg: FakeClient()) == 0
    out = capsys.readouterr().out
    assert "status: rows=2 inbox=1 review=1 legacy=0" in out and "format_not_read=1" in out
    assert SENTINEL not in out
