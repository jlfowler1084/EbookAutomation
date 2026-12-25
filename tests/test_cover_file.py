"""One book's files take a cover and give it back (EB-496, stage 2, Unit 2).

Every book here is invented (``tests/cover_file_fakes.py``), and a stand-in takes Calibre's place, so no test
needs Calibre or touches a real book. The tests with the installed Calibre are in
``tests/test_cover_calibre.py``.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_file  # noqa: E402
from cover_file_fakes import OPF, FakeCalibre, book_bytes, cover_in, picture, rebuilt, stored_date  # noqa: E402

OLD_TIME_NS = 1_600_000_000_123_456_700     # a time stamp well in the past, with a part under a second


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Crash(BaseException):
    """A run broken off: nothing after the step it was raised at happens."""


class Disk(cover_file.Io):
    """The disk, with a list of what was done and one step at which the run breaks off."""

    def __init__(self, crash_at: str | None = None, at: dict | None = None) -> None:
        self.crash_at = crash_at
        self.at = at or {}                  # step name -> something to call at that step
        self.done: list[str] = []

    def sync(self, handle) -> None:
        self.done.append(f"sync {Path(handle.name).name}")
        super().sync(handle)

    def rename(self, source: Path, target: Path) -> None:
        self.done.append(f"rename {Path(source).name} -> {Path(target).name}")
        super().rename(source, target)

    def step(self, name: str) -> None:
        self.done.append(f"step {name}")
        if name in self.at:
            self.at.pop(name)()
        if name == self.crash_at:
            raise Crash(name)


class AfterTheFirstFile(Disk):
    """Breaks off when the first of a book's two files has taken its name."""

    def __init__(self) -> None:
        super().__init__()
        self.swaps = 0

    def step(self, name: str) -> None:
        if name == "moved_in":
            self.swaps += 1
            if self.swaps == 1:
                raise Crash(name)
        super().step(name)


class World:
    """A Kindle folder with one book, a work folder, and the calls of the tool on them."""

    def __init__(self, tmp_path: Path, *, name: str = "A Book - A. Writer.kfx", epub: bool = False, **book) -> None:
        self.kindle = tmp_path / "kindle"
        self.kindle.mkdir()
        self.work = tmp_path / "work"
        self.store = cover_file.Store(self.work)
        self.calibre = FakeCalibre()
        self.book = self.kindle / name
        self.first = book_bytes(**book)
        self.put(self.book, self.first)
        self.epub = self.book.with_suffix(".epub")
        self.first_epub = book_bytes(text="The mail copy.", **book)
        if epub:
            self.put(self.epub, self.first_epub)

    @staticmethod
    def put(path: Path, data: bytes, time_ns: int = OLD_TIME_NS) -> None:
        path.write_bytes(data)
        os.utime(path, ns=(time_ns, time_ns))

    def change(self, pic: bytes, *, expected: str | None = None, disk: Disk | None = None, book: Path | None = None):
        book = book or self.book
        expected = expected if expected is not None else sha(self.first)
        return cover_file.change(self.store, book, pic, expected=expected, calibre=self.calibre, io=disk or Disk())

    def put_back(self, *, disk: Disk | None = None, book: Path | None = None):
        return cover_file.put_back(self.store, book or self.book, calibre=self.calibre, io=disk or Disk())

    def settle(self, disk: Disk | None = None):
        return cover_file.settle(self.store, io=disk or Disk())

    def journal(self) -> list[dict]:
        if not self.store.journal.is_file():
            return []
        return [json.loads(line) for line in self.store.journal.read_text(encoding="utf-8").splitlines() if line.strip()]

    def kinds(self) -> list[str]:
        return [f"{line['kind']}:{line.get('op') or line.get('as') or ''}".rstrip(":") for line in self.journal()]

    def kept(self) -> list[str]:
        return sorted(path.name for path in self.store.kept.glob("*")) if self.store.kept.is_dir() else []

    def left_in_kindle(self) -> list[str]:
        return sorted(path.name for path in self.kindle.iterdir())


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# ---------------------------------------------------------------------------------------------------------------
# A cover goes in
# ---------------------------------------------------------------------------------------------------------------

def test_a_change_puts_the_picture_in_keeps_the_original_and_leaves_the_time_stamp(world):
    new = picture(2)
    outcome = world.change(new)

    assert (outcome.code, outcome.done, outcome.epub) == ("changed", True, None)
    assert cover_in(world.book) == new
    assert world.kept() == [sha(world.first) + ".kfx"]
    assert (world.store.kept / world.kept()[0]).read_bytes() == world.first
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    intent, commit = world.journal()
    assert (intent["kind"], intent["op"], commit["kind"], commit["seq"]) == ("intent", "change", "commit", intent["seq"])
    assert intent["picture"] == sha(new)
    assert intent["files"] == [{"name": world.book.name, "before": sha(world.first), "after": sha(world.book.read_bytes()),
                                "size": world.book.stat().st_size, "mtime_ns": OLD_TIME_NS, "original": sha(world.first)}]
    assert stored_date(world.book) == "2001-05-01"
    assert world.left_in_kindle() == [world.book.name]


def test_the_writer_gets_a_copy_under_another_name_and_a_picture_named_by_its_digest(world):
    new = picture(2)
    world.change(new)
    assert world.calibre.picture_names == [sha(new) + ".jpg"]
    for name in world.calibre.sources + world.calibre.targets:
        assert world.book.stem not in name and name.endswith(".kfx")
    assert world.calibre.sources != world.calibre.targets


def test_the_writer_never_gets_the_book_itself(world):
    seen = []

    class Watching(FakeCalibre):
        def read(self, path):
            seen.append(Path(path))
            return super().read(path)

        def set_cover(self, source, picture_path, target, timeout_s):
            seen.extend([Path(source), Path(target)])
            return super().set_cover(source, picture_path, target, timeout_s)

        def unpack(self, path, folder, timeout_s):
            seen.append(Path(path))
            return super().unpack(path, folder, timeout_s)

    world.calibre = Watching()
    assert world.change(picture(2)).code == "changed"
    assert seen and all(world.kindle not in path.parents and world.work not in path.parents for path in seen)


def test_a_file_that_is_no_kfx_has_no_writer(tmp_path):
    world = World(tmp_path, name="A Book - A. Writer.azw3")
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("not_a_kfx", False)
    assert world.book.read_bytes() == world.first and world.kept() == [] and world.journal() == []


def test_a_file_that_is_not_the_one_looked_at_is_refused_and_nothing_is_kept(world):
    outcome = world.change(picture(2), expected="0" * 64)
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == world.first
    assert world.kept() == [] and world.journal() == []


def test_a_file_that_is_gone_is_refused(world):
    world.book.unlink()
    assert world.change(picture(2)).code == "changed:file"
    assert world.journal() == []


@pytest.mark.parametrize("mode, code", [
    ("nothing", "cover_degraded"),
    ("other_picture", "cover_degraded"),
    ("no_file", "not_opened"),
    ("breaks_the_file", "not_opened"),
    ("refuses", "cover_page_kept"),
    ("title", "details_changed"),
    ("identifier", "details_changed"),
    ("stores_what_it_read", "details_changed"),
    ("text", "text_changed"),
    ("markup", "text_changed"),
    ("picture", "pictures_changed"),
    ("other_plate", "pictures_changed"),
    ("link", "contents_changed"),
    ("contents", "contents_changed"),
    ("hang", "timeout"),
    ("read_writes", "copy_changed"),
])
def test_a_copy_that_fails_a_check_is_thrown_away_and_the_book_is_untouched(world, mode, code):
    world.calibre.mode = mode
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == (code, False)
    assert world.book.read_bytes() == world.first
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert [line["kind"] for line in world.journal()] == []
    assert world.left_in_kindle() == [world.book.name]
    assert world.kept() == [sha(world.first) + ".kfx"]         # kept before the writer ran, and harmless


def test_a_date_the_reader_shows_alike_is_still_a_change_of_the_file(world):
    """Calibre reads 1 May as 2 May, so a writer that stores what was read passes the reader: the stored
    details must be compared as well. Every real Kindle file tried did this under ``ebook-meta --cover``."""
    world.calibre.mode = "stores_what_it_read"
    before = world.calibre.read(world.book)
    target = world.kindle.parent / "written.kfx"
    world.calibre.set_cover(world.book, _picture_file(world, picture(2)), target, 10)
    assert world.calibre.read(target).details == before.details      # the reader sees no difference
    assert stored_date(target) == "2001-05-02"                         # and the file was changed
    assert world.change(picture(2)).code == "details_changed"


def _picture_file(world, data: bytes) -> Path:
    path = world.kindle.parent / (sha(data) + ".jpg")
    path.write_bytes(data)
    return path


def test_a_book_without_a_cover_of_its_own_has_none_to_replace(tmp_path):
    world = World(tmp_path, with_cover=False)
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("no_cover_to_replace", False)
    assert world.book.read_bytes() == world.first and world.journal() == []


def test_a_title_the_writer_made_from_the_copys_name_is_a_change(tmp_path):
    world = World(tmp_path, title=None)
    world.calibre.mode = "names_the_copy"
    assert world.change(picture(2)).code == "details_changed"
    assert world.book.read_bytes() == world.first


def test_the_checked_copy_is_read_under_a_name_the_writer_never_saw(world):
    read = []

    class Watching(FakeCalibre):
        def read(self, path):
            read.append(Path(path).name)
            return super().read(path)

    world.calibre = Watching()
    world.change(picture(2))
    assert len(read) == 2 and read[1] not in world.calibre.sources + world.calibre.targets


def test_a_file_calibre_cannot_open_is_not_opened(world):
    world.first = b"no book at all"
    world.put(world.book, world.first)
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("not_opened", False)
    assert world.book.read_bytes() == world.first and world.journal() == []


def test_details_the_reader_shows_differently_are_a_change_though_the_unpacked_form_shows_none(world):
    """The details are compared twice. Here the unpacked form holds none, so only the reader can tell."""
    class NoDetailsUnpacked(FakeCalibre):
        def unpack(self, path, folder, timeout_s):
            done = super().unpack(path, folder, timeout_s)
            (Path(folder) / OPF).unlink()
            return done

    world.calibre = NoDetailsUnpacked("title")
    assert world.change(picture(2)).code == "details_changed"
    assert world.book.read_bytes() == world.first and world.journal() == []


def test_a_reader_that_changes_the_file_it_reads_is_named_before_anything_it_said_is_used(world):
    class SecondReadWrites(FakeCalibre):
        reads = 0

        def read(self, path):
            said = super().read(path)
            self.reads += 1
            if self.reads == 2:             # the new file, read back
                added = rebuilt(Path(path).read_bytes(), lambda held: held.update({"text/three.html": b"<p>Added.</p>"}))
                Path(path).write_bytes(added)
            return said

    world.calibre = SecondReadWrites()
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("copy_changed", False)      # and not what the added page looks like
    assert world.book.read_bytes() == world.first and world.journal() == []


def test_an_unpacker_that_changes_the_file_it_reads_is_found(world):
    class UnpackWrites(FakeCalibre):
        def unpack(self, path, folder, timeout_s):
            done = super().unpack(path, folder, timeout_s)
            Path(path).write_bytes(Path(path).read_bytes() + b"\0")
            return done

    world.calibre = UnpackWrites()
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("copy_changed", False)
    assert world.book.read_bytes() == world.first and world.journal() == []


@pytest.mark.parametrize("failing", ["the copy", "the new file", "both"])
def test_a_file_that_cannot_be_unpacked_is_not_opened(world, failing):
    class CannotUnpack(FakeCalibre):
        calls = 0

        def unpack(self, path, folder, timeout_s):
            self.calls += 1
            if failing == "both" or (self.calls == 1) == (failing == "the copy"):
                return False
            return super().unpack(path, folder, timeout_s)

    world.calibre = CannotUnpack()
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done) == ("not_opened", False)
    assert world.book.read_bytes() == world.first and world.journal() == []


def test_the_content_check_agrees_with_itself_on_an_unchanged_file(world, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    assert world.calibre.unpack(world.book, one, 10) and world.calibre.unpack(world.book, two, 10)
    old = cover_in(world.book)
    assert cover_file.content_difference(one, two, old_cover=old, new_cover=old) is None


def test_a_picture_that_changed_must_be_the_old_cover_giving_way_to_the_new_one(world, tmp_path):
    new = picture(2)
    one, two = tmp_path / "one", tmp_path / "two"
    world.calibre.unpack(world.book, one, 10)
    world.calibre.unpack(world.book, two, 10)
    old = cover_in(world.book)
    (two / "images" / "cover.jpg").write_bytes(new)
    assert cover_file.content_difference(one, two, old_cover=old, new_cover=new) is None
    assert cover_file.content_difference(one, two, old_cover=old, new_cover=picture(3)) == "pictures_changed"
    assert cover_file.content_difference(one, two, old_cover=picture(4), new_cover=new) == "pictures_changed"


# ---------------------------------------------------------------------------------------------------------------
# A rehearsal, and what is noted with a change
# ---------------------------------------------------------------------------------------------------------------

def folder_as_it_lies(folder: Path) -> dict[str, tuple[str, int]]:
    return {path.name: (sha(path.read_bytes()), path.stat().st_mtime_ns) for path in folder.iterdir()}


def test_a_rehearsal_says_what_a_change_would_and_writes_nothing(tmp_path):
    world = World(tmp_path, epub=True)
    before = folder_as_it_lies(world.kindle)
    outcome = cover_file.change(world.store, world.book, picture(2), expected=sha(world.first), calibre=world.calibre,
                                io=Disk(), rehearse=True)

    assert (outcome.code, outcome.done, outcome.epub) == ("changed", False, "changed")
    assert folder_as_it_lies(world.kindle) == before
    assert world.journal() == [] and world.kept() == [] and not world.store.pictures.exists()
    assert len(world.calibre.sources) == 2                  # both copies were made and checked


@pytest.mark.parametrize("mode, code", [("text", "text_changed"), ("refuses", "cover_page_kept"), ("hang", "timeout")])
def test_a_rehearsal_gives_the_code_the_change_would_give(world, mode, code):
    world.calibre.mode = mode
    outcome = cover_file.change(world.store, world.book, picture(2), expected=sha(world.first), calibre=world.calibre,
                                rehearse=True)
    assert (outcome.code, outcome.done) == (code, False)
    assert world.journal() == [] and world.kept() == []


def test_a_rehearsal_refuses_what_a_change_refuses_before_any_copy(world):
    assert cover_file.change(world.store, world.book, picture(2), expected="0" * 64, calibre=world.calibre,
                             rehearse=True).code == "changed:file"
    world.change(picture(2))
    kept = world.store.kept / world.kept()[0]
    kept.write_bytes(kept.read_bytes() + b"x")
    lines = world.journal()
    assert cover_file.change(world.store, world.book, picture(3), expected=sha(world.first), calibre=world.calibre,
                             rehearse=True).code == "kept_changed"
    assert world.journal() == lines and cover_in(world.book) == picture(2)


def test_a_rehearsal_of_a_second_change_leaves_the_first_in_place(world):
    world.change(picture(2))
    lines, changed = world.journal(), world.book.read_bytes()
    outcome = cover_file.change(world.store, world.book, picture(3), expected=sha(world.first), calibre=world.calibre,
                                rehearse=True)
    assert (outcome.code, outcome.done) == ("changed", False)
    assert world.journal() == lines and world.book.read_bytes() == changed
    assert sorted(path.name for path in world.store.pictures.iterdir()) == [sha(picture(2)) + ".jpg"]


def test_what_is_noted_with_a_change_comes_back_with_the_chosen_cover(world):
    note = {"kind": "published", "source_sha256": "ab" * 32}
    cover_file.change(world.store, world.book, picture(2), expected=sha(world.first), calibre=world.calibre, record=note)

    found = cover_file.chosen_cover(world.store, world.kindle, world.book.name)
    assert (found.picture, found.after, found.record) == (sha(picture(2)), sha(world.book.read_bytes()), note)
    world.change(picture(3))                                # a change without a note has none
    assert cover_file.chosen_cover(world.store, world.kindle, world.book.name).record == {}
    world.put_back()
    assert cover_file.chosen_cover(world.store, world.kindle, world.book.name) is None


def test_a_withdrawal_can_say_why_and_is_found_from_a_line_on(world):
    world.change(picture(2))
    at_offer = cover_file.journal_lines(world.store)
    assert at_offer == 2
    assert not cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)

    cover_file.put_back(world.store, world.book, calibre=world.calibre, reason="not_a_cover")
    withdrawal = world.journal()[2]
    assert (withdrawal["kind"], withdrawal["reason"], withdrawal["picture"]) == ("withdrawal", "not_a_cover", sha(picture(2)))
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), at_offer)
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name.upper(), sha(picture(2)), 0)
    # Not another picture, not another file, and not from a later line on.
    assert not cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(3)), 0)
    assert not cover_file.withdrawn_since(world.store, world.kindle, "Another.kfx", sha(picture(2)), 0)
    assert not cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)),
                                          cover_file.journal_lines(world.store))


def test_a_cover_put_in_again_after_its_withdrawal_is_withdrawn_no_longer(world):
    world.change(picture(2))
    world.put_back()
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)

    world.change(picture(3))                    # another picture goes in: the first one is still withdrawn
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)
    world.put_back()
    other = world.kindle / "Another Book - B. Writer.kfx"
    World.put(other, book_bytes(text="Another book."))
    world.change(picture(2), expected=sha(other.read_bytes()), book=other)      # into another book: still withdrawn
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)
    world.change(picture(2))                    # the same one goes in again
    assert not cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(3)), 0)


def test_a_change_that_was_not_done_does_not_take_a_withdrawal_back(world, monkeypatch):
    world.change(picture(2))
    world.put_back()
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)

    class Held(Disk):
        def rename(self, source, target):
            raise PermissionError(13, "held")

    assert world.change(picture(2), disk=Held()).code == "file_in_use"
    assert world.kinds()[-2:] == ["intent:change", "closed:not_done"]
    assert cover_file.withdrawn_since(world.store, world.kindle, world.book.name, sha(picture(2)), 0)


def test_a_plain_withdrawal_gives_no_reason(world):
    world.change(picture(2))
    world.put_back()
    assert "reason" not in world.journal()[2]


def test_the_changed_books_are_the_kindle_files_not_put_back(tmp_path):
    world = World(tmp_path, epub=True)
    twin = world.kindle / "Another Name.kfx"
    world.put(twin, book_bytes(text="Another book."))
    assert cover_file.changed_books(world.store) == []
    world.change(picture(2))
    cover_file.change(world.store, twin, picture(3), expected=sha(twin.read_bytes()), calibre=world.calibre)
    assert cover_file.changed_books(world.store) == sorted([world.book, twin])      # and no EPUB
    world.put_back()
    assert cover_file.changed_books(world.store) == [twin]


# ---------------------------------------------------------------------------------------------------------------
# And comes out again
# ---------------------------------------------------------------------------------------------------------------

def test_put_back_gives_the_first_bytes_and_time_stamp_and_keeps_the_kept_file(world):
    world.change(picture(2))
    outcome = world.put_back()

    assert (outcome.code, outcome.done) == ("put_back", True)
    assert world.book.read_bytes() == world.first
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.kept() == [sha(world.first) + ".kfx"]
    assert world.kinds() == ["intent:change", "commit", "withdrawal", "intent:put_back", "commit"]
    assert world.left_in_kindle() == [world.book.name]


def test_two_changes_then_put_back_gives_the_first_original_and_one_kept_file(world):
    world.change(picture(2))
    second = world.change(picture(3))
    assert second.code == "changed" and cover_in(world.book) == picture(3)
    assert world.kept() == [sha(world.first) + ".kfx"]

    assert world.put_back().code == "put_back"
    assert world.book.read_bytes() == world.first
    assert world.kept() == [sha(world.first) + ".kfx"]


def test_two_books_with_the_same_bytes_share_one_kept_file_and_both_come_back(world):
    twin = world.kindle / "Another Name.kfx"
    world.put(twin, world.first)
    assert world.change(picture(2)).code == "changed"
    assert world.change(picture(3), book=twin).code == "changed"
    assert world.kept() == [sha(world.first) + ".kfx"]

    assert world.put_back().code == "put_back" and world.put_back(book=twin).code == "put_back"
    assert world.book.read_bytes() == world.first and twin.read_bytes() == world.first


def test_put_back_twice_the_second_says_already_back_and_writes_nothing(world):
    world.change(picture(2))
    world.put_back()
    lines = world.journal()
    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("already_back", False, None)
    assert world.journal() == lines


def test_put_back_of_a_book_that_was_never_changed_does_nothing(world):
    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("not_changed", False)
    assert world.journal() == [] and world.book.read_bytes() == world.first


def test_put_back_is_refused_when_the_live_file_is_no_longer_the_changed_one(world):
    world.change(picture(2))
    other = book_bytes(text="A new conversion.")
    world.put(world.book, other)
    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == other
    assert world.kinds()[-1] == "withdrawal"          # the choice is withdrawn all the same
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None


def test_a_book_someone_put_back_by_hand_is_already_back_and_the_choice_is_withdrawn(world):
    world.change(picture(2))
    world.put(world.book, world.first)
    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("already_back", False)
    assert world.book.read_bytes() == world.first
    assert world.kinds() == ["intent:change", "commit", "withdrawal"]
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None


def test_after_a_put_back_the_changed_file_under_the_name_again_is_not_put_back_a_second_time(world):
    world.change(picture(2))
    changed = world.book.read_bytes()
    world.put_back()
    world.put(world.book, changed)              # not this tool's doing: the row of changes has ended
    lines = world.journal()

    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == changed and world.journal() == lines


def test_a_kept_file_that_was_altered_stops_the_next_change_and_the_put_back(world):
    world.change(picture(2))
    changed = world.book.read_bytes()
    kept = world.store.kept / world.kept()[0]
    kept.write_bytes(kept.read_bytes() + b"x")

    assert world.change(picture(3)).code == "kept_changed"
    assert world.put_back().code == "kept_changed"
    assert world.book.read_bytes() == changed


def test_a_kept_file_that_was_altered_stops_a_twin_with_the_same_bytes(world):
    twin = world.kindle / "Another Name.kfx"
    world.put(twin, world.first)
    world.change(picture(2))
    kept = world.store.kept / world.kept()[0]
    kept.write_bytes(kept.read_bytes() + b"x")
    lines = world.journal()

    outcome = world.change(picture(3), book=twin)           # a new row of changes that would start from those bytes
    assert (outcome.code, outcome.done) == ("kept_changed", False)
    assert twin.read_bytes() == world.first and world.journal() == lines


def test_a_kept_file_altered_after_it_was_checked_never_takes_the_books_place(world):
    world.change(picture(2))
    changed = world.book.read_bytes()
    kept = world.store.kept / world.kept()[0]
    disk = Disk(at={"intent_written": lambda: kept.write_bytes(kept.read_bytes() + b"x")})

    outcome = world.put_back(disk=disk)
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == changed
    assert world.left_in_kindle() == [world.book.name]
    assert world.kinds()[-2:] == ["intent:put_back", "closed:not_done"]


def test_the_kept_first_file_is_given_only_while_the_book_carries_this_tools_cover(world):
    assert cover_file.kept_original(world.store, world.book) is None           # never changed
    world.change(picture(2))
    kept = cover_file.kept_original(world.store, world.book)
    assert kept == world.store.kept / (sha(world.first) + ".kfx") and kept.read_bytes() == world.first
    world.change(picture(3))
    assert cover_file.kept_original(world.store, world.book) == kept           # the first one, after two changes
    world.put_back()
    assert cover_file.kept_original(world.store, world.book) is None           # put back: the book is its own first file


def test_no_kept_first_file_is_given_for_another_file_under_the_books_name(world):
    world.change(picture(2))
    world.put(world.book, book_bytes(text="A new conversion."))
    assert cover_file.kept_original(world.store, world.book) is None


def test_no_kept_first_file_is_given_once_the_row_of_changes_has_ended(world):
    world.change(picture(2))
    changed = world.book.read_bytes()
    world.put_back()
    world.put(world.book, changed)              # the changed file again, and not by this tool
    assert cover_file.kept_original(world.store, world.book) is None


def test_a_kept_first_file_that_was_altered_is_not_given(world):
    world.change(picture(2))
    kept = world.store.kept / world.kept()[0]
    kept.write_bytes(kept.read_bytes() + b"x")
    with pytest.raises(cover_file.Refused) as refused:
        cover_file.kept_original(world.store, world.book)
    assert refused.value.code == "kept_changed"


def test_a_new_file_under_the_books_name_starts_a_new_chain(world):
    world.change(picture(2))
    second = book_bytes(text="A new conversion.")
    world.put(world.book, second)
    assert world.change(picture(3), expected=sha(second)).code == "changed"
    assert world.kept() == sorted([sha(world.first) + ".kfx", sha(second) + ".kfx"])

    assert world.put_back().code == "put_back"
    assert world.book.read_bytes() == second


def test_a_changed_file_under_another_name_starts_no_chain(world):
    world.change(picture(2))
    changed = world.book.read_bytes()
    moved = world.kindle / "Renamed.kfx"
    world.book.rename(moved)
    lines = world.journal()

    outcome = world.change(picture(3), book=moved, expected=sha(changed))
    assert (outcome.code, outcome.done) == ("renamed", False)
    assert world.journal() == lines and world.kept() == [sha(world.first) + ".kfx"]

    back = world.put_back()                          # of the book under its old name
    assert (back.code, back.done) == ("renamed", False)
    assert not world.book.exists() and moved.read_bytes() == changed


def test_a_book_that_is_gone_comes_back_from_the_kept_file(world):
    world.change(picture(2))
    world.book.unlink()
    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("put_back", True)
    assert world.book.read_bytes() == world.first and world.book.stat().st_mtime_ns == OLD_TIME_NS


def test_the_chosen_cover_is_the_last_one_put_in_until_it_is_withdrawn(world):
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None
    world.change(picture(2))
    assert cover_file.chosen(world.store, world.kindle, world.book.name) == sha(picture(2))
    world.change(picture(3))
    assert cover_file.chosen(world.store, world.kindle, world.book.name) == sha(picture(3))
    world.put_back()
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None


# ---------------------------------------------------------------------------------------------------------------
# The swap never overwrites
# ---------------------------------------------------------------------------------------------------------------

def test_a_file_held_open_is_file_in_use_and_no_temp_file_is_left(world, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)

    class Held(Disk):
        def rename(self, source, target):
            if Path(source).name == world.book.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=Held())
    assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, None)
    assert world.book.read_bytes() == world.first
    assert world.left_in_kindle() == [world.book.name]
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_a_file_held_for_a_moment_is_tried_again(world, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)

    class HeldOnce(Disk):
        held = 1

        def rename(self, source, target):
            if Path(source).name == world.book.name and self.held:
                self.held -= 1
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=HeldOnce())
    assert (outcome.code, outcome.done) == ("changed", True) and cover_in(world.book) == picture(2)


def test_another_programs_file_written_before_the_swap_is_left_as_it_is(world):
    theirs = book_bytes(text="Written by another program.")
    disk = Disk(at={"new_written": lambda: world.put(world.book, theirs, time_ns=OLD_TIME_NS + 5)})
    outcome = world.change(picture(2), disk=disk)

    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == theirs
    assert world.left_in_kindle() == [world.book.name]
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_another_programs_file_written_during_the_swap_is_left_as_it_is(world):
    theirs = book_bytes(text="Written by another program.")
    disk = Disk(at={"moved_aside": lambda: world.put(world.book, theirs)})
    outcome = world.change(picture(2), disk=disk)

    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == theirs
    assert world.left_in_kindle() == [world.book.name]          # the old file is in kept\, so the aside copy could go
    assert (world.store.kept / (sha(world.first) + ".kfx")).read_bytes() == world.first


def test_a_file_of_another_program_that_cannot_go_back_under_its_name_is_never_removed(world):
    """Two files written by another program inside one swap: the first was moved aside and its name is taken."""
    theirs, later = book_bytes(text="Written by another program."), book_bytes(text="And written again.")
    disk = Disk(at={"new_written": lambda: world.put(world.book, theirs), "moved_aside": lambda: world.put(world.book, later)})
    outcome = world.change(picture(2), disk=disk)

    aside = world.kindle / (world.book.name + cover_file.OLD_SUFFIX)
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.book.read_bytes() == later and aside.read_bytes() == theirs
    assert world.left_in_kindle() == sorted([world.book.name, aside.name])
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_a_new_file_that_another_program_rewrote_before_it_took_the_name_is_not_called_a_change(world):
    theirs = book_bytes(text="Written by another program.")
    new = world.kindle / (world.book.name + cover_file.NEW_SUFFIX)
    outcome = world.change(picture(2), disk=Disk(at={"moved_aside": lambda: new.write_bytes(theirs)}))

    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.kinds() == ["intent:change", "closed:not_done"]
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None
    assert (world.store.kept / (sha(world.first) + ".kfx")).read_bytes() == world.first


def test_a_book_rewritten_before_it_was_kept_leaves_no_kept_file_under_the_old_digest(world):
    theirs = book_bytes(text="Written by another program.")

    class RewrittenWhileRoomIsMeasured(Disk):
        def free_bytes(self, folder):
            world.put(world.book, theirs)
            return super().free_bytes(folder)

    outcome = world.change(picture(2), disk=RewrittenWhileRoomIsMeasured())
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.kept() == [] and world.book.read_bytes() == theirs and world.journal() == []


def test_a_book_rewritten_after_it_was_kept_never_reaches_the_writer(world):
    theirs = book_bytes(text="Written by another program.")
    outcome = world.change(picture(2), disk=Disk(at={"kept_written": lambda: world.put(world.book, theirs)}))
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert world.calibre.sources == [] and world.book.read_bytes() == theirs and world.journal() == []


def test_the_kept_file_and_the_new_file_are_written_through_before_they_get_their_names(world):
    disk = Disk()
    world.change(picture(2), disk=disk)
    done = disk.done
    kept_name = sha(world.first) + ".kfx"
    kept_rename = next(i for i, line in enumerate(done) if line.endswith(f"-> {kept_name}"))
    new_rename = next(i for i, line in enumerate(done) if line.endswith(f"-> {world.book.name}"))
    assert any(line.startswith("sync ") for line in done[:kept_rename])
    assert f"sync {world.book.name}{cover_file.NEW_SUFFIX}" in done[kept_rename:new_rename]
    assert done.index("step intent_written") < done.index(f"sync {world.book.name}{cover_file.NEW_SUFFIX}")


def test_too_little_room_is_refused_before_anything_is_written(world):
    class Full(Disk):
        def free_bytes(self, folder):
            return len(world.first)          # room for the file once, not twice

    outcome = world.change(picture(2), disk=Full())
    assert (outcome.code, outcome.done) == ("no_space", False)
    assert world.kept() == [] and world.journal() == []


@pytest.mark.parametrize("short, room", [("work", 1), ("kindle", 1), ("temp", 3)])
def test_each_of_the_three_folders_must_have_room(world, short, room):
    """Twice the book in the work folder and beside the book; four times in the temp folder, for the copy,
    the new file and both unpacked."""
    size = len(world.first)
    folders = {"work": world.work, "kindle": world.kindle, "temp": Path(tempfile.gettempdir())}

    class OneFull(Disk):
        def free_bytes(self, folder):
            return room * size if Path(folder) == folders[short] else 100 * size

    outcome = world.change(picture(2), disk=OneFull())
    assert (outcome.code, outcome.done) == ("no_space", False)
    assert world.kept() == [] and world.journal() == []


def test_just_enough_room_is_enough(world):
    size = len(world.first)

    class JustEnough(Disk):
        def free_bytes(self, folder):
            return (4 if Path(folder) == Path(tempfile.gettempdir()) else 2) * size

    assert world.change(picture(2), disk=JustEnough()).code == "changed"


# ---------------------------------------------------------------------------------------------------------------
# A run broken off, and the next one
# ---------------------------------------------------------------------------------------------------------------

def test_broken_off_after_the_intent_the_next_run_finds_the_file_as_before(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="intent_written"))
    assert world.book.read_bytes() == world.first

    assert world.settle() == [("not_done", world.book.name)]
    assert world.kinds() == ["intent:change", "closed:not_done"]
    assert world.change(picture(2)).code == "changed"


def test_broken_off_with_the_new_file_written_the_next_run_clears_it(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="new_written"))
    assert world.book.name + cover_file.NEW_SUFFIX in world.left_in_kindle()

    world.settle()
    assert world.left_in_kindle() == [world.book.name]
    assert world.book.read_bytes() == world.first
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_broken_off_with_the_live_file_aside_the_next_run_renames_it_back(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="moved_aside"))
    assert world.book.name not in world.left_in_kindle()

    assert world.settle() == [("not_done", world.book.name)]
    assert world.left_in_kindle() == [world.book.name]
    assert world.book.read_bytes() == world.first and world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_broken_off_after_the_swap_the_next_run_commits(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="moved_in"))
    assert cover_in(world.book) == picture(2)

    assert world.settle() == [("changed", world.book.name)]
    assert world.kinds() == ["intent:change", "commit"]
    assert world.left_in_kindle() == [world.book.name]
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert cover_file.chosen(world.store, world.kindle, world.book.name) == sha(picture(2))
    assert world.put_back().code == "put_back" and world.book.read_bytes() == world.first


def test_a_time_stamp_lost_in_a_crash_is_set_again_from_the_intent(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="moved_in"))
    os.utime(world.book, ns=(time.time_ns(), time.time_ns()))
    world.settle()
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS


def test_broken_off_and_a_third_file_under_the_name_nothing_is_touched(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="moved_in"))
    third = book_bytes(text="Something else again.")
    world.put(world.book, third)

    assert world.settle() == [("changed:file", world.book.name)]
    assert world.book.read_bytes() == third
    assert world.kinds() == ["intent:change", "closed:changed"]
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None
    # The first file is kept, so the copy moved aside can go: left there, it would refuse every later change.
    assert world.left_in_kindle() == [world.book.name]
    assert world.change(picture(3), expected=sha(third)).code == "changed"


def test_broken_off_after_the_commit_nothing_is_left_beside_the_book_and_the_next_change_goes_on(world):
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="committed"))
    assert world.left_in_kindle() == [world.book.name]
    assert world.settle() == []
    assert world.change(picture(3)).code == "changed" and cover_in(world.book) == picture(3)
    assert world.put_back().code == "put_back" and world.book.read_bytes() == world.first


def test_put_back_broken_off_after_its_commit_leaves_nothing_beside_the_book(world):
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="committed"))
    assert world.left_in_kindle() == [world.book.name] and world.book.read_bytes() == world.first
    assert world.change(picture(3)).code == "changed"


def test_a_journal_cut_off_in_mid_line_is_mended_and_goes_on(world):
    world.change(picture(2))
    whole = world.store.journal.read_bytes()
    world.store.journal.write_bytes(whole + b'{"kind": "intent", "seq": 9, "fil')

    world.settle()
    assert world.store.journal.read_bytes() == whole
    assert world.change(picture(3)).code == "changed"
    assert world.put_back().code == "put_back"
    assert world.kinds() == ["intent:change", "commit", "intent:change", "commit", "withdrawal", "intent:put_back", "commit"]


def test_a_journal_with_a_broken_line_in_the_middle_is_not_guessed_at(world):
    world.change(picture(2))
    whole = world.store.journal.read_bytes()
    world.store.journal.write_bytes(b"not json\n" + whole)
    with pytest.raises(cover_file.Refused) as refused:
        world.settle()
    assert refused.value.code == "journal_unreadable"
    assert world.store.journal.read_bytes() == b"not json\n" + whole


def test_put_back_broken_off_after_the_withdrawal_is_finished_by_the_next(world):
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="withdrawn"))
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None
    assert cover_in(world.book) == picture(2)

    world.settle()
    outcome = world.put_back()
    assert (outcome.code, outcome.done) == ("put_back", True)
    assert world.book.read_bytes() == world.first


def test_put_back_broken_off_in_the_swap_is_finished_by_settling(world):
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="moved_in"))
    assert world.settle() == [("put_back", world.book.name)]
    assert world.book.read_bytes() == world.first and world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.left_in_kindle() == [world.book.name]
    assert world.put_back().code == "already_back"


def test_a_temp_file_of_a_broken_run_goes_and_no_book_is_removed(world):
    stray = world.kindle / "Stray.kfx"
    world.put(stray, b"another book")
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="new_written"))
    (world.store.kept / ".part-left").write_bytes(b"half a copy")

    world.settle()
    assert world.left_in_kindle() == sorted([world.book.name, stray.name])
    assert world.kept() == [sha(world.first) + ".kfx"]


# ---------------------------------------------------------------------------------------------------------------
# A book and its mail copy are one change
# ---------------------------------------------------------------------------------------------------------------

def test_the_epub_beside_the_book_takes_the_cover_in_the_same_change(tmp_path):
    world = World(tmp_path, epub=True)
    new = picture(2)
    outcome = world.change(new)

    assert (outcome.code, outcome.done, outcome.epub) == ("changed", True, "changed")
    assert cover_in(world.book) == new and cover_in(world.epub) == new
    assert world.kept() == sorted([sha(world.first) + ".kfx", sha(world.first_epub) + ".epub"])
    assert world.epub.stat().st_mtime_ns == OLD_TIME_NS
    intent, commit = world.journal()
    assert [entry["name"] for entry in intent["files"]] == [world.book.name, world.epub.name]
    assert intent["files"][1]["original"] == sha(world.first_epub)
    assert world.kinds() == ["intent:change", "commit"]


def test_an_epub_that_fails_its_check_stops_the_whole_book(tmp_path):
    world = World(tmp_path, epub=True)

    class OnlyTheEpubFails(FakeCalibre):
        def set_cover(self, source, picture_path, target, timeout_s):
            self.mode = "text" if Path(source).suffix == ".epub" else "ok"
            return super().set_cover(source, picture_path, target, timeout_s)

    world.calibre = OnlyTheEpubFails()
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done, outcome.epub) == ("text_changed", False, "text_changed")
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.journal() == []


def test_put_back_brings_both_files_back(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("put_back", True, "put_back")
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.epub.stat().st_mtime_ns == OLD_TIME_NS
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_the_cover_chosen_for_the_mail_copy_ends_with_the_put_back(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    assert cover_file.chosen(world.store, world.kindle, world.epub.name) == sha(picture(2))
    world.put_back()
    assert cover_file.chosen(world.store, world.kindle, world.epub.name) is None


def test_an_epub_that_declares_no_cover_stops_the_whole_book(tmp_path):
    world = World(tmp_path)
    bare = book_bytes(text="The mail copy.", with_cover=False)
    world.put(world.epub, bare)
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.done, outcome.epub) == ("no_cover_to_replace", False, "no_cover_to_replace")
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == bare
    assert world.journal() == []


def test_an_epub_another_program_replaced_after_the_change_stops_the_next_change(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    theirs = book_bytes(text="Another mail copy.")
    world.put(world.epub, theirs)
    lines = world.journal()

    outcome = world.change(picture(3))
    assert (outcome.code, outcome.done) == ("changed:file", False)
    assert cover_in(world.book) == picture(2) and world.epub.read_bytes() == theirs
    assert world.journal() == lines


def test_put_back_leaves_an_epub_that_another_program_replaced_after_the_change(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    theirs = book_bytes(text="Another mail copy.")
    world.put(world.epub, theirs)

    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("put_back", True, "epub_left")
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == theirs
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_put_back_broken_off_between_the_two_files_is_finished_by_the_next_run(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=AfterTheFirstFile())
    assert world.book.read_bytes() == world.first and cover_in(world.epub) == picture(2)

    assert world.settle() == [("put_back", world.book.name)]
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.epub.stat().st_mtime_ns == OLD_TIME_NS
    assert world.kinds()[-2:] == ["intent:put_back", "commit"]
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])
    assert world.put_back().code == "already_back"


def test_a_half_put_back_whose_epub_was_replaced_meanwhile_leaves_that_epub(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=AfterTheFirstFile())
    theirs = book_bytes(text="Another mail copy.")
    world.put(world.epub, theirs)

    assert world.settle() == [("changed:file", world.book.name)]
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == theirs
    assert world.kinds()[-1] == "closed:changed"
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_broken_off_between_the_two_files_with_the_file_moved_aside_gone_nothing_is_guessed(tmp_path):
    world = World(tmp_path, epub=True)
    with pytest.raises(Crash):
        world.change(picture(2), disk=AfterTheFirstFile())
    (world.kindle / (world.book.name + cover_file.OLD_SUFFIX)).unlink()

    assert world.settle() == [("changed:file", world.book.name)]
    assert cover_in(world.book) == picture(2) and world.epub.read_bytes() == world.first_epub
    assert world.kinds() == ["intent:change", "closed:changed"]
    assert (world.store.kept / (sha(world.first) + ".kfx")).read_bytes() == world.first


def test_broken_off_between_the_two_swaps_the_next_run_puts_the_kindle_file_back(tmp_path):
    world = World(tmp_path, epub=True)
    swaps = []

    class AfterTheFirstSwap(Disk):
        def step(self, name):
            if name == "moved_in":
                swaps.append(name)
                if len(swaps) == 1:
                    raise Crash(name)
            super().step(name)

    with pytest.raises(Crash):
        world.change(picture(2), disk=AfterTheFirstSwap())
    assert cover_in(world.book) == picture(2) and world.epub.read_bytes() == world.first_epub

    assert world.settle() == [("not_done", world.book.name)]
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.kinds() == ["intent:change", "closed:not_done"]
    assert cover_file.chosen(world.store, world.kindle, world.book.name) is None
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_the_putting_back_after_a_break_between_the_swaps_can_itself_be_broken_off(tmp_path):
    world = World(tmp_path, epub=True)
    swaps = []

    class AfterTheFirstSwap(Disk):
        def step(self, name):
            if name == "moved_in":
                swaps.append(name)
                if len(swaps) == 1:
                    raise Crash(name)
            super().step(name)

    with pytest.raises(Crash):
        world.change(picture(2), disk=AfterTheFirstSwap())
    with pytest.raises(Crash):
        world.settle(Disk(crash_at="moved_aside"))
    world.settle()
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])
    assert world.kinds()[-1] == "closed:not_done"


def test_an_epub_whose_swap_fails_puts_the_kindle_file_back_at_once(tmp_path, monkeypatch):
    world = World(tmp_path, epub=True)
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)

    class EpubHeld(Disk):
        def rename(self, source, target):
            if Path(source).name == world.epub.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=EpubHeld())
    assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, "file_in_use")     # it was the EPUB
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.kinds() == ["intent:change", "closed:not_done"]
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_an_epub_held_at_the_put_back_leaves_both_files_changed_and_says_it_was_the_epub(tmp_path, monkeypatch):
    world = World(tmp_path, epub=True)
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    world.change(picture(2))
    changed = folder_as_it_lies(world.kindle)

    class EpubHeld(Disk):
        def rename(self, source, target):
            if Path(source).name == world.epub.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.put_back(disk=EpubHeld())
    assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, "file_in_use")
    assert folder_as_it_lies(world.kindle) == changed
    assert world.kinds()[-3:] == ["withdrawal", "intent:put_back", "closed:not_done"]
    assert world.put_back().code == "put_back" and world.book.read_bytes() == world.first      # and a second try goes


def test_a_book_held_at_the_put_back_says_file_in_use_and_the_epub_was_not_the_one(tmp_path, monkeypatch):
    world = World(tmp_path, epub=True)
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    world.change(picture(2))

    class BookHeld(Disk):
        def rename(self, source, target):
            if Path(source).name == world.book.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.put_back(disk=BookHeld())
    assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, "epub_left")


# ---------------------------------------------------------------------------------------------------------------
# An EPUB that came after the change
# ---------------------------------------------------------------------------------------------------------------

def epub_built_at_send_time(world: World, cover: bytes | None) -> bytes:
    data = book_bytes(text="Built at send time.", cover=cover, with_cover=cover is not None)
    world.put(world.epub, data, time_ns=OLD_TIME_NS + 1000)
    return data


def test_an_epub_built_after_the_change_with_the_new_cover_is_set_aside_by_put_back(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))

    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("put_back", True, "set_aside")
    assert not world.epub.exists()
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built
    assert world.left_in_kindle() == [world.book.name]


def test_a_second_change_changes_such_an_epub_and_put_back_then_sets_it_aside(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))

    second = world.change(picture(3))
    assert (second.code, second.epub) == ("changed", "changed")
    assert cover_in(world.epub) == picture(3)
    assert world.journal()[-2]["files"][1]["original"] is None      # none lay there when the chain began
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])
    assert sha(built) + ".epub" in world.kept()                     # what was replaced can be found again

    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("put_back", "set_aside")
    assert not world.epub.exists() and world.book.read_bytes() == world.first
    assert world.left_in_kindle() == [world.book.name]


def test_an_epub_that_came_later_has_no_first_file_to_give(world):
    world.change(picture(2))
    epub_built_at_send_time(world, picture(2))
    assert world.change(picture(3)).epub == "changed"
    assert cover_file.kept_original(world.store, world.epub) is None
    assert cover_file.kept_original(world.store, world.book) == world.store.kept / (sha(world.first) + ".kfx")


@pytest.mark.parametrize("its_cover", ["none", "another"])
def test_an_epub_that_came_with_no_cover_or_another_one_is_left(world, its_cover):
    world.change(picture(2))
    built = epub_built_at_send_time(world, None if its_cover == "none" else picture(5))
    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("put_back", "epub_left")
    assert world.epub.read_bytes() == built
    assert not world.store.set_aside.is_dir() or list(world.store.set_aside.iterdir()) == []
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_when_the_kindle_file_is_left_the_epub_beside_it_is_left_too(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    world.put(world.book, book_bytes(text="A new conversion."))
    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("changed:file", "epub_left")
    assert world.epub.read_bytes() == built


def test_setting_aside_is_a_copy_and_a_break_before_the_removal_is_finished(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="set_aside_copied"))
    assert world.epub.exists()

    world.settle()
    assert not world.epub.exists()
    assert [path.name for path in world.store.set_aside.iterdir()] == [sha(built) + ".epub"]
    assert world.kinds()[-2:] == ["intent:set_aside", "commit"]


def test_an_epub_that_took_the_name_before_the_removal_is_not_removed(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="set_aside_copied"))
    theirs = book_bytes(text="A newer mail copy.")
    world.put(world.epub, theirs)

    assert world.settle() == [("changed:file", world.epub.name)]
    assert world.epub.read_bytes() == theirs
    assert world.kinds()[-2:] == ["intent:set_aside", "closed:changed"]
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built


def test_setting_aside_never_renames_across_the_two_folders(world):
    world.change(picture(2))
    epub_built_at_send_time(world, picture(2))

    class TwoDrives(Disk):
        def rename(self, source, target):
            if Path(source).parent != Path(target).parent:
                raise OSError(17, "The system cannot move the file to a different disk drive")
            super().rename(source, target)

    assert world.put_back(disk=TwoDrives()).epub == "set_aside"
    assert not world.epub.exists()


# ---------------------------------------------------------------------------------------------------------------
# One command at a time
# ---------------------------------------------------------------------------------------------------------------

def test_a_second_command_is_refused_while_the_first_holds_the_lock(world):
    with cover_file.locked(world.store):
        with pytest.raises(cover_file.Refused) as refused:
            with cover_file.locked(world.store):
                pass
    assert refused.value.code == "busy"
    with cover_file.locked(world.store):          # free again
        pass


def test_a_run_killed_while_it_held_the_lock_blocks_nothing(world, tmp_path):
    script = tmp_path / "hold.py"
    script.write_text(textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(TOOLS)!r})
        import cover_file
        with cover_file.locked(cover_file.Store({str(world.work)!r})):
            print("held", flush=True)
            time.sleep(60)
    """), encoding="utf-8")
    holder = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(cover_file.Refused):
            with cover_file.locked(world.store):
                pass
    finally:
        holder.kill()
        holder.wait(timeout=30)
    with cover_file.locked(world.store):
        assert world.change(picture(2)).code == "changed"


# ---------------------------------------------------------------------------------------------------------------
# What the result sheet reads: how a book stands, the EPUBs set aside, the room the kept files take
# ---------------------------------------------------------------------------------------------------------------

def test_how_a_book_stands_is_told_by_the_journal_and_the_file_under_its_name(world):
    stands = lambda: cover_file.standing(world.store, world.book)       # noqa: E731
    assert stands() == cover_file.Standing("not_changed")
    assert not world.work.exists()                  # asking makes nothing

    cover_file.change(world.store, world.book, picture(2), expected=sha(world.first), calibre=world.calibre,
                      record={"kind": "published"})
    changed, journal = world.book.read_bytes(), world.store.journal.read_bytes()
    assert stands() == cover_file.Standing("as_applied", sha(picture(2)), {"kind": "published"}, None, sha(world.first))

    World.put(world.book, book_bytes(text="Converted again."))
    assert stands().code == "changed_since"
    world.book.unlink()
    assert stands().code == "missing"
    moved = world.kindle / "A Book, renamed - A. Writer.kfx"
    World.put(moved, changed)
    assert stands().code == "renamed"
    moved.unlink()
    World.put(world.book, world.first)              # the first file is back by another hand
    assert (stands().code, stands().picture) == ("put_back", sha(picture(2)))
    World.put(world.book, changed)
    assert world.store.journal.read_bytes() == journal      # and nothing was written by asking

    cover_file.put_back(world.store, world.book, calibre=world.calibre, reason="not_a_cover")
    assert stands() == cover_file.Standing("put_back", sha(picture(2)), {"kind": "published"}, "not_a_cover", sha(world.first))
    World.put(world.book, book_bytes(text="Converted again."))
    assert stands().code == "changed_since"         # put back then, and not the first file now
    world.book.unlink()
    assert stands().code == "missing"
    World.put(moved, changed)                       # its row has ended: what lies under another name is not looked for
    assert stands().code == "missing"
    moved.unlink()
    World.put(world.book, changed)                  # the changed file again, by another hand
    assert stands().code == "changed_since"
    World.put(world.book, world.first)
    assert stands().code == "put_back"


def test_a_withdrawn_cover_that_the_file_still_carries_is_said_so(world, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    world.change(picture(2))

    class Held(Disk):
        def rename(self, source, target):
            raise PermissionError(13, "held")

    assert world.put_back(disk=Held()).code == "file_in_use"
    first = sha(world.first)
    assert cover_file.standing(world.store, world.book) == cover_file.Standing("not_back", sha(picture(2)), {}, None, first)
    world.put_back()
    assert cover_file.standing(world.store, world.book).code == "put_back"

    world.change(picture(3))                        # a new cover: the old withdrawal and its reason are history
    assert cover_file.standing(world.store, world.book) == cover_file.Standing("as_applied", sha(picture(3)), {}, None, first)


def test_the_epubs_set_aside_are_listed_while_they_lie_there(world):
    assert cover_file.set_aside_files(world.store) == []
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    assert cover_file.set_aside_files(world.store) == []
    world.put_back()

    aside = world.store.set_aside / (sha(built) + ".epub")
    assert cover_file.set_aside_files(world.store) == [(world.epub.name, aside)]
    aside.unlink()                                  # Joe took it away
    assert cover_file.set_aside_files(world.store) == []


def test_a_setting_aside_that_was_not_finished_is_not_listed(world):
    world.change(picture(2))
    epub_built_at_send_time(world, picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="set_aside_copied"))
    assert cover_file.set_aside_files(world.store) == [] and world.epub.exists()
    world.settle()
    assert [name for name, _ in cover_file.set_aside_files(world.store)] == [world.epub.name]


def test_the_room_the_kept_files_take_is_their_bytes(tmp_path):
    world = World(tmp_path, epub=True)
    assert cover_file.kept_bytes(world.store) == 0
    world.change(picture(2))
    assert cover_file.kept_bytes(world.store) == len(world.first) + len(world.first_epub)
    world.change(picture(3))                        # a second cover keeps nothing new
    assert cover_file.kept_bytes(world.store) == len(world.first) + len(world.first_epub)


# ---------------------------------------------------------------------------------------------------------------
# A file that another program holds never closes a change
# ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def quick(monkeypatch):
    """A held file is tried twice, a hundredth of a second apart."""
    monkeypatch.setattr(cover_file, "HELD_TRIES", 2)
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)


@contextlib.contextmanager
def held(path: Path):
    """Hold a file as a reader or a scanner does: it can be read, and neither renamed nor removed."""
    handle = open(path, "rb")  # noqa: SIM115 - held until the block ends
    try:
        yield
    finally:
        handle.close()


def test_a_file_held_as_these_tests_hold_it_can_be_read_and_neither_renamed_nor_removed(tmp_path):
    path = tmp_path / "held.bin"
    path.write_bytes(b"x")
    with held(path):
        with pytest.raises(PermissionError):
            os.rename(path, tmp_path / "other.bin")
        with pytest.raises(PermissionError):
            os.unlink(path)
        assert path.read_bytes() == b"x"
    os.unlink(path)


def test_a_new_file_held_as_it_is_written_leaves_the_book_under_its_name(world, quick):
    class NewHeld(Disk):
        def rename(self, source, target):
            if Path(source).name.endswith(cover_file.NEW_SUFFIX):
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=NewHeld())
    assert (outcome.code, outcome.done) == ("file_in_use", False)
    assert world.book.read_bytes() == world.first and world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.left_in_kindle() == [world.book.name]
    assert world.kinds() == ["intent:change", "closed:not_done"]


def test_a_new_file_that_cannot_be_removed_either_keeps_the_change_open_until_it_can(world, quick):
    new = world.kindle / (world.book.name + cover_file.NEW_SUFFIX)
    holds = []
    try:
        outcome = world.change(picture(2), disk=Disk(at={"new_written": lambda: holds.append(open(new, "rb"))}))
        assert (outcome.code, outcome.done) == ("file_in_use", False)
        assert world.book.read_bytes() == world.first       # the book has its name again at once
        assert world.kinds() == ["intent:change"]           # and the change is not closed: a file of it lies there
        assert world.settle() == [("file_in_use", world.book.name)]
        assert world.kinds() == ["intent:change"]
    finally:
        for handle in holds:
            handle.close()
    assert world.settle() == [("not_done", world.book.name)]
    assert world.left_in_kindle() == [world.book.name] and world.book.read_bytes() == world.first
    assert world.change(picture(2)).code == "changed"


def test_a_book_held_when_a_broken_change_is_taken_back_keeps_that_change_open(tmp_path, quick):
    world = World(tmp_path, epub=True)
    with pytest.raises(Crash):
        world.change(picture(2), disk=AfterTheFirstFile())
    lines = world.journal()
    with held(world.book):
        assert world.settle() == [("file_in_use", world.book.name)]
        assert world.journal() == lines                     # nothing is closed
        assert cover_in(world.book) == picture(2)
        assert (world.kindle / (world.book.name + cover_file.OLD_SUFFIX)).read_bytes() == world.first
        # While it is open the book takes no other change, and none is taken back.
        assert world.change(picture(3)).code == "file_in_use" and world.put_back().code == "file_in_use"
        assert world.journal() == lines
    assert world.settle() == [("not_done", world.book.name)]
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])
    assert world.kinds()[-1] == "closed:not_done"
    assert world.change(picture(3)).code == "changed"


def test_a_kindle_file_that_cannot_be_taken_back_at_once_keeps_the_change_open(tmp_path, quick):
    world = World(tmp_path, epub=True)

    class Both(Disk):
        book_renames = 0

        def rename(self, source, target):
            name = Path(source).name
            if name == world.epub.name:
                raise PermissionError(13, "held")
            if name == world.book.name:
                self.book_renames += 1
                if self.book_renames > 1:           # free for the swap, held when it is to be taken back
                    raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=Both())
    assert (outcome.code, outcome.done) == ("file_in_use", False)
    assert world.kinds() == ["intent:change"]               # not "not done": the Kindle file is changed still
    assert cover_in(world.book) == picture(2) and world.epub.read_bytes() == world.first_epub

    assert world.settle() == [("not_done", world.book.name)]
    assert world.book.read_bytes() == world.first and world.book.stat().st_mtime_ns == OLD_TIME_NS
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_an_epub_held_when_a_broken_put_back_goes_on_keeps_it_open(tmp_path, quick):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=AfterTheFirstFile())
    lines = world.journal()
    with held(world.epub):
        assert world.settle() == [("file_in_use", world.book.name)]
        assert world.journal() == lines and cover_in(world.epub) == picture(2)
    assert world.settle() == [("put_back", world.book.name)]
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub
    assert world.kinds()[-2:] == ["intent:put_back", "commit"]
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_an_epub_open_in_a_reader_at_the_undo_stays_and_stops_no_other_book(world, quick):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    other = world.kindle / "Another Book - B. Writer.kfx"
    World.put(other, book_bytes(text="Another book."))
    with held(world.epub):
        outcome = world.put_back()
        assert (outcome.code, outcome.done, outcome.epub) == ("put_back", True, "epub_left")
        assert world.epub.read_bytes() == built and world.kinds()[-1] == "intent:set_aside"
        assert world.settle() == [("file_in_use", world.epub.name)]
        lines = world.journal()
        assert world.change(picture(3)).code == "file_in_use" and world.journal() == lines    # not this book, while it is open
        assert world.change(picture(3), expected=sha(other.read_bytes()), book=other).code == "changed"
    assert world.settle() == [("set_aside", world.epub.name)]
    assert not world.epub.exists()
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built


def test_an_epub_replaced_between_its_copy_and_its_removal_is_not_removed(world):
    world.change(picture(2))
    epub_built_at_send_time(world, picture(2))
    theirs = book_bytes(text="A newer mail copy.")
    outcome = world.put_back(disk=Disk(at={"set_aside_copied": lambda: world.put(world.epub, theirs)}))
    assert (outcome.code, outcome.epub) == ("put_back", "epub_left")
    assert world.epub.read_bytes() == theirs
    assert world.kinds()[-2:] == ["intent:set_aside", "closed:changed"]


def test_a_file_in_set_aside_that_is_not_what_its_name_says_keeps_the_epub_where_it_is(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    world.store.set_aside.mkdir(parents=True)
    wrong = world.store.set_aside / (sha(built) + ".epub")
    wrong.write_bytes(b"not those bytes")
    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("put_back", "epub_left")
    assert world.epub.read_bytes() == built and wrong.read_bytes() == b"not those bytes"


# ---------------------------------------------------------------------------------------------------------------
# Books that are refused before anything is written
# ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("epub, room, code", [(False, 10, "changed"), (False, 9, "name_too_long"), (True, 10, "name_too_long")])
def test_a_name_with_no_room_for_the_names_beside_it_is_refused(tmp_path, monkeypatch, epub, room, code):
    world = World(tmp_path, epub=epub)
    monkeypatch.setattr(cover_file, "MAX_NAME", len(world.book.name) + room)
    assert world.change(picture(2)).code == code
    if code != "changed":
        assert not world.work.exists() and world.book.read_bytes() == world.first


def test_a_name_is_measured_as_windows_measures_it(tmp_path, monkeypatch):
    world = World(tmp_path, name="A Book \U0001d518 - A. Writer.kfx")      # one letter that takes two of Windows' units
    monkeypatch.setattr(cover_file, "MAX_NAME", len(world.book.name) + 10)
    assert world.change(picture(2)).code == "name_too_long"


def writable(path: Path, yes: bool) -> None:
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE if yes else stat.S_IREAD)


def test_a_book_marked_read_only_is_left_alone(world):
    writable(world.book, False)
    try:
        assert world.change(picture(2)).code == "read_only"
        assert not world.work.exists() and world.book.read_bytes() == world.first
    finally:
        writable(world.book, True)


def test_a_mail_copy_marked_read_only_stops_its_book(tmp_path):
    world = World(tmp_path, epub=True)
    writable(world.epub, False)
    try:
        outcome = world.change(picture(2))
        assert (outcome.code, outcome.epub) == ("read_only", "read_only")
        assert not world.work.exists()
    finally:
        writable(world.epub, True)


def test_a_changed_book_marked_read_only_since_is_not_taken_back(world):
    world.change(picture(2))
    lines = world.kinds()
    writable(world.book, False)
    try:
        assert world.put_back().code == "read_only"
        assert cover_in(world.book) == picture(2) and world.kinds() == lines + ["withdrawal"]
    finally:
        writable(world.book, True)
    assert world.put_back().code == "put_back" and world.book.read_bytes() == world.first


def test_a_later_epub_marked_read_only_is_left_and_no_setting_aside_is_begun(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    writable(world.epub, False)
    try:
        outcome = world.put_back()
        assert (outcome.code, outcome.epub) == ("put_back", "epub_left")
        assert world.epub.read_bytes() == built and "intent:set_aside" not in world.kinds()
    finally:
        writable(world.epub, True)


# ---------------------------------------------------------------------------------------------------------------
# A mail copy built anew, a reason given later, a journal line that names no file
# ---------------------------------------------------------------------------------------------------------------

def test_an_epub_built_anew_from_the_changed_book_is_set_aside_by_put_back(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    world.epub.unlink()
    built = epub_built_at_send_time(world, picture(2))
    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("put_back", True, "set_aside")
    assert world.left_in_kindle() == [world.book.name]
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built


def test_a_mail_copy_gone_at_the_put_back_does_not_stop_a_later_one(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    world.epub.unlink()
    assert world.put_back().code == "put_back"
    assert world.change(picture(3)).code == "changed"
    epub_built_at_send_time(world, picture(3))
    outcome = world.change(picture(4))
    assert (outcome.code, outcome.epub) == ("changed", "changed") and cover_in(world.epub) == picture(4)
    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("put_back", "set_aside")


class AllHeld(Disk):
    def rename(self, source, target):
        raise PermissionError(13, "held")


def withdrawals(world: World) -> list:
    return [line.get("reason") for line in world.journal() if line["kind"] == "withdrawal"]


def test_a_reason_given_at_a_second_undo_is_written(world, quick):
    world.change(picture(2))
    assert world.put_back(disk=AllHeld()).code == "file_in_use"
    assert cover_file.standing(world.store, world.book).reason is None
    outcome = cover_file.put_back(world.store, world.book, calibre=world.calibre, io=Disk(), reason="not_a_cover")
    assert outcome.code == "put_back"
    assert cover_file.standing(world.store, world.book).reason == "not_a_cover"
    assert withdrawals(world) == [None, "not_a_cover"]


def test_a_second_undo_that_says_nothing_new_writes_no_second_withdrawal(world, quick):
    world.change(picture(2))
    held_disk = AllHeld()
    assert cover_file.put_back(world.store, world.book, calibre=world.calibre, io=held_disk, reason="not_a_cover").code == "file_in_use"
    assert cover_file.put_back(world.store, world.book, calibre=world.calibre, io=AllHeld(), reason="not_a_cover").code == "file_in_use"
    assert world.put_back().code == "put_back"              # no reason given: the one that was given stands
    assert withdrawals(world) == ["not_a_cover"]
    assert cover_file.standing(world.store, world.book).reason == "not_a_cover"


def test_a_journal_line_whose_digest_is_no_digest_names_no_file(world):
    world.change(picture(2))
    epub_built_at_send_time(world, picture(2))
    world.put_back()
    assert len(cover_file.set_aside_files(world.store)) == 1
    (world.work / "other.epub").write_bytes(b"not set aside by this tool")
    lines = [json.loads(line) for line in world.store.journal.read_text(encoding="utf-8").splitlines()]
    for line in lines:
        if line.get("op") == "set_aside":
            line["sha256"] = "..\\other"
    world.store.journal.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    assert cover_file.set_aside_files(world.store) == []


# ---------------------------------------------------------------------------------------------------------------
# Held for a moment, held at the tidying, a part of a copy that is held
# ---------------------------------------------------------------------------------------------------------------

def once_held(suffix: str):
    """A disk on which a file whose name ends so is held at its first renaming, and free after."""
    class Once(Disk):
        held = 1

        def rename(self, source, target):
            if Path(source).name.endswith(suffix) and self.held:
                self.held -= 1
                raise PermissionError(13, "held")
            super().rename(source, target)

    return Once()


def test_a_new_file_held_for_a_moment_is_tried_again(world, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    outcome = world.change(picture(2), disk=once_held(cover_file.NEW_SUFFIX))
    assert (outcome.code, outcome.done) == ("changed", True) and cover_in(world.book) == picture(2)


def test_a_book_moved_aside_and_held_for_a_moment_gets_its_name_back(world, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    with pytest.raises(Crash):
        world.change(picture(2), disk=Disk(crash_at="moved_aside"))
    assert world.settle(once_held(cover_file.OLD_SUFFIX)) == [("not_done", world.book.name)]
    assert world.book.read_bytes() == world.first and world.left_in_kindle() == [world.book.name]


def test_a_change_taken_back_goes_on_past_a_file_held_for_a_moment(tmp_path, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    world = World(tmp_path, epub=True)
    with pytest.raises(Crash):
        world.change(picture(2), disk=AfterTheFirstFile())
    assert world.settle(once_held(cover_file.OLD_SUFFIX)) == [("not_done", world.book.name)]
    assert world.book.read_bytes() == world.first
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_a_file_moved_aside_that_cannot_be_removed_keeps_the_change_open_and_the_next_run_commits_it(world, quick):
    old = world.kindle / (world.book.name + cover_file.OLD_SUFFIX)
    holds = []
    try:
        outcome = world.change(picture(2), disk=Disk(at={"moved_in": lambda: holds.append(open(old, "rb"))}))
        assert (outcome.code, outcome.done) == ("file_in_use", False)
        assert cover_in(world.book) == picture(2) and world.kinds() == ["intent:change"]
    finally:
        for handle in holds:
            handle.close()
    assert world.settle() == [("changed", world.book.name)]
    assert world.kinds() == ["intent:change", "commit"] and world.left_in_kindle() == [world.book.name]
    assert world.put_back().code == "put_back" and world.book.read_bytes() == world.first


def test_the_same_at_a_put_back_and_the_next_run_commits_that(world, quick):
    world.change(picture(2))
    old = world.kindle / (world.book.name + cover_file.OLD_SUFFIX)
    holds = []
    try:
        outcome = world.put_back(disk=Disk(at={"moved_in": lambda: holds.append(open(old, "rb"))}))
        assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, None)
        assert world.book.read_bytes() == world.first and world.kinds()[-1] == "intent:put_back"
    finally:
        for handle in holds:
            handle.close()
    assert world.settle() == [("put_back", world.book.name)]
    assert world.kinds()[-1] == "commit" and world.left_in_kindle() == [world.book.name]
    assert world.put_back().code == "already_back"


def test_a_part_of_a_copy_that_is_held_stops_no_settling(world):
    world.change(picture(2))
    part = world.store.kept / (cover_file.PART_PREFIX + "left")
    part.write_bytes(b"half a copy")
    with held(part):
        assert world.settle() == [] and part.exists()
    world.settle()
    assert not part.exists()


def test_a_change_that_cannot_be_taken_back_at_all_is_not_called_not_done(tmp_path, quick):
    world = World(tmp_path, epub=True)
    old = world.kindle / (world.book.name + cover_file.OLD_SUFFIX)

    class EpubHeld(Disk):
        def rename(self, source, target):
            if Path(source).name == world.epub.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.change(picture(2), disk=EpubHeld(at={"moved_in": old.unlink}))      # another hand removes what was moved aside
    assert (outcome.code, outcome.done) == ("file_in_use", False)
    assert world.kinds() == ["intent:change"] and cover_in(world.book) == picture(2)
    assert world.settle() == [("changed:file", world.book.name)]
    assert world.kinds()[-1] == "closed:changed" and sha(world.first) + ".kfx" in world.kept()


def test_a_mail_copy_marked_read_only_since_stops_the_put_back_of_its_book(tmp_path):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    changed = folder_as_it_lies(world.kindle)
    writable(world.epub, False)
    try:
        outcome = world.put_back()
        assert (outcome.code, outcome.done, outcome.epub) == ("read_only", False, "read_only")
        assert folder_as_it_lies(world.kindle) == changed
    finally:
        writable(world.epub, True)


# ---------------------------------------------------------------------------------------------------------------
# An EPUB that an undo had to leave is looked at again by the next undo of its book
# ---------------------------------------------------------------------------------------------------------------

def test_a_later_epub_that_was_read_only_goes_at_the_next_undo_of_its_book(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    writable(world.epub, False)
    try:
        assert world.put_back().epub == "epub_left"
    finally:
        writable(world.epub, True)

    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("already_back", False, "set_aside")
    assert world.left_in_kindle() == [world.book.name] and world.book.read_bytes() == world.first
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built
    assert world.kinds()[-2:] == ["intent:set_aside", "commit"]


def test_an_undo_broken_off_before_it_looked_at_the_later_epub_is_finished_by_the_next(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    with pytest.raises(Crash):
        world.put_back(disk=Disk(crash_at="committed"))
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == built
    assert world.settle() == []                         # nothing is open: the journal knows of no EPUB

    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("already_back", "set_aside")
    assert world.left_in_kindle() == [world.book.name]
    assert (world.store.set_aside / (sha(built) + ".epub")).read_bytes() == built


def test_a_second_undo_leaves_an_epub_that_does_not_carry_the_withdrawn_cover(world):
    world.change(picture(2))
    world.put_back()
    built = epub_built_at_send_time(world, picture(1))  # a send since the undo: the book's own cover
    lines = world.journal()

    outcome = world.put_back()
    assert (outcome.code, outcome.done, outcome.epub) == ("already_back", False, "epub_left")
    assert world.epub.read_bytes() == built and world.journal() == lines
    assert not world.store.set_aside.exists() or not list(world.store.set_aside.iterdir())


def test_a_second_undo_of_a_book_that_was_converted_again_looks_at_no_epub(world):
    world.change(picture(2))
    world.put_back()
    built = epub_built_at_send_time(world, picture(2))
    world.put(world.book, book_bytes(text="A new conversion."))
    lines = world.journal()

    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("changed:file", None)
    assert world.epub.read_bytes() == built and world.journal() == lines


# ---------------------------------------------------------------------------------------------------------------
# Four breaks of the code that no test had noticed
# ---------------------------------------------------------------------------------------------------------------

def test_a_change_is_taken_back_past_a_file_held_for_a_moment(tmp_path, monkeypatch):
    monkeypatch.setattr(cover_file, "HELD_WAIT_S", 0.01)
    world = World(tmp_path, epub=True)
    other = book_bytes(text="Another mail copy.")

    class TakenBackLate(Disk):
        held = 1

        def rename(self, source, target):
            if Path(source).name == world.book.name and Path(target).name.endswith(cover_file.NEW_SUFFIX) and self.held:
                self.held -= 1
                raise PermissionError(13, "held")
            super().rename(source, target)

    disk = TakenBackLate(at={"moved_in": lambda: world.put(world.epub, other)})     # the EPUB is replaced meanwhile
    outcome = world.change(picture(2), disk=disk)
    assert (outcome.code, outcome.done, outcome.epub) == ("changed:file", False, "changed:file") and disk.held == 0
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == other
    assert world.kinds() == ["intent:change", "closed:not_done"]
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_a_put_back_that_cannot_be_taken_back_stays_open_and_the_next_run_finishes_it(tmp_path, quick):
    world = World(tmp_path, epub=True)
    world.change(picture(2))
    changed_epub = world.epub.read_bytes()
    old = world.kindle / (world.book.name + cover_file.OLD_SUFFIX)

    class EpubHeld(Disk):
        def rename(self, source, target):
            if Path(source).name == world.epub.name:
                raise PermissionError(13, "held")
            super().rename(source, target)

    outcome = world.put_back(disk=EpubHeld(at={"moved_in": old.unlink}))    # another hand removes what was moved aside
    assert (outcome.code, outcome.done, outcome.epub) == ("file_in_use", False, "epub_left")
    assert world.kinds()[-1] == "intent:put_back"
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == changed_epub

    assert world.settle() == [("put_back", world.book.name)]
    assert world.kinds()[-1] == "commit" and world.epub.read_bytes() == world.first_epub
    assert world.left_in_kindle() == sorted([world.book.name, world.epub.name])


def test_a_book_whose_name_holds_half_a_surrogate_pair_takes_a_cover_and_gives_it_back(tmp_path):
    world = World(tmp_path, name="A Book \ud83d - A. Writer.kfx", epub=True)
    outcome = world.change(picture(2))
    assert (outcome.code, outcome.epub) == ("changed", "changed") and cover_in(world.book) == picture(2)
    assert cover_file.standing(world.store, world.book).code == "as_applied"
    assert cover_file.changed_books(world.store) == [world.book]
    outcome = world.put_back()
    assert (outcome.code, outcome.epub) == ("put_back", "put_back")
    assert world.book.read_bytes() == world.first and world.epub.read_bytes() == world.first_epub


def test_an_epub_that_went_by_itself_while_it_was_set_aside_counts_as_set_aside(world):
    world.change(picture(2))
    built = epub_built_at_send_time(world, picture(2))
    outcome = world.put_back(disk=Disk(at={"set_aside_copied": world.epub.unlink}))
    assert (outcome.code, outcome.epub) == ("put_back", "set_aside")
    assert world.kinds()[-2:] == ["intent:set_aside", "commit"]
    assert cover_file.set_aside_files(world.store) == [(world.epub.name, world.store.set_aside / (sha(built) + ".epub"))]
