"""``cover_change.py offer`` (EB-496 stage 2, Unit 3): a picture that needs no lookup becomes a book's candidate.

Every book, sheet and picture here is invented. The books are the small zips of ``cover_file_fakes``; the
stand-in reader gives the cover such a zip holds, as ``read_own(..., keep_cover=True)`` gives a Kindle file's.
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

TOOLS = Path(__file__).resolve().parent.parent / "tools"
for folder in (str(TOOLS), str(Path(__file__).resolve().parent)):
    if folder not in sys.path:
        sys.path.insert(0, folder)

import cover_change  # noqa: E402
import cover_file  # noqa: E402
import cover_lookup  # noqa: E402
from cover_change_fakes import CANARY, Shelf, given, jacket, sha, size_of  # noqa: E402
from cover_file_fakes import FakeCalibre, book_bytes, cover_in, picture  # noqa: E402


@pytest.fixture
def shelf(tmp_path, capsys) -> Shelf:
    made = Shelf(tmp_path, capsys)
    made.book(f"{CANARY} One - A. Writer.kfx", text="The first book.")
    made.book(f"{CANARY} Two - B. Writer.kfx", text="The second book.", cover=jacket())
    made.book(f"SB_{CANARY} Course.kfx", text="A book of his own.", cover=jacket())
    made.sheet("20261223-1", [("c001", f"{CANARY} One - A. Writer.kfx"), ("c002", f"{CANARY} Two - B. Writer.kfx"),
                              ("c003", f"SB_{CANARY} Course.kfx")], own=("c003",))
    return made


# ---------------------------------------------------------------------------------------------------------------
# A picture of Joe's own
# ---------------------------------------------------------------------------------------------------------------

def test_a_sound_picture_becomes_the_rows_candidate(shelf, tmp_path):
    offered = picture(3, (1000, 1500))
    line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, offered)))

    assert (line["event"], line["sheet"], line["row"], line["kind"]) == ("cover_change_offered", "20261223-1", "c001", "own_choice")
    assert line["size"] == [1000, 1500]
    (candidate,) = shelf.candidates()
    stored = (shelf.work / "pictures" / (candidate["picture"] + ".jpg")).read_bytes()
    assert sha(stored) == candidate["picture"] and size_of(stored) == [1000, 1500]
    assert (candidate["sheet"], candidate["row"], candidate["kind"]) == ("20261223-1", "c001", "own_choice")
    assert candidate["name"] == f"{CANARY} One - A. Writer.kfx" and Path(candidate["folder"]) == shelf.kindle
    assert candidate["file_sha256"] == sha((shelf.kindle / candidate["name"]).read_bytes())
    assert shelf.asked == []                        # nothing in the Kindle folder was read for it


def test_a_picture_is_written_out_by_the_rule_not_stored_as_it_came(shelf, tmp_path):
    out = io.BytesIO()
    Image.open(io.BytesIO(picture(3, (1000, 1500)))).save(out, "PNG")
    line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, out.getvalue())))
    (name,) = shelf.pictures()
    assert (shelf.work / "pictures" / name).read_bytes()[:4] == b"\xff\xd8\xff\xe0" and line["exit_code"] == 0


def test_a_second_offer_replaces_the_first_and_the_first_picture_stays(shelf, tmp_path):
    shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3), "one.jpg")))
    first = shelf.candidates()[0]["picture"]
    shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(4), "two.jpg")))
    (candidate,) = shelf.candidates()
    assert candidate["picture"] != first
    assert shelf.pictures() == sorted([first + ".jpg", candidate["picture"] + ".jpg"])


def test_any_row_may_be_named_an_own_book_too(shelf, tmp_path):
    line = shelf.run("--row", "c003", "--picture", str(given(tmp_path, picture(3))))
    assert line["kind"] == "own_choice" and shelf.candidates()[0]["row"] == "c003"


def test_a_file_name_finds_its_row_on_the_newest_sheet_that_has_it(shelf, tmp_path):
    shelf.book(f"{CANARY} Three - C. Writer.kfx", text="A third book.")
    shelf.sheet("20261224-1", [("c001", f"{CANARY} Three - C. Writer.kfx"), ("c002", f"{CANARY} One - A. Writer.kfx")])
    shelf.sheet("20261224-2", [("c001", f"{CANARY} Three - C. Writer.kfx")])

    line = shelf.run("--file", f"{CANARY} One - A. Writer.kfx", "--picture", str(given(tmp_path, picture(3))))
    assert (line["sheet"], line["row"]) == ("20261224-1", "c002")        # the newer of the two that have it
    line = shelf.run("--file", f"{CANARY} Two - B. Writer.kfx", "--picture", str(given(tmp_path, picture(3))))
    assert (line["sheet"], line["row"]) == ("20261223-1", "c002")
    assert len(shelf.candidates()) == 2


def test_a_row_id_that_names_two_books_on_two_sheets_needs_its_sheet(shelf, tmp_path):
    shelf.sheet("20261224-1", [("c001", f"{CANARY} Two - B. Writer.kfx")])
    pic = str(given(tmp_path, picture(3)))

    assert shelf.run("--row", "c001", "--picture", pic, expect=3)["reason"] == "usage"
    assert shelf.candidates() == []
    line = shelf.run("--row", "c001", "--sheet", "20261223-1", "--picture", pic)
    assert shelf.candidates()[0]["name"] == f"{CANARY} One - A. Writer.kfx" and line["sheet"] == "20261223-1"
    # A row id that is the same book on both sheets needs none: the newer sheet has it.
    assert shelf.run("--row", "c002", "--sheet", "20261223-1", "--picture", pic)["row"] == "c002"


def test_one_row_id_for_one_book_on_two_sheets_is_the_newer_sheets(shelf, tmp_path):
    shelf.sheet("20261224-1", [("c001", f"{CANARY} One - A. Writer.kfx")])
    line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))))
    assert line["sheet"] == "20261224-1"


@pytest.mark.parametrize("data, code", [
    (b"not a picture at all", "picture:not_a_picture"),
    (None, "picture:too_small"),
])
def test_a_picture_the_rule_refuses_is_not_recorded(shelf, tmp_path, data, code):
    if data is None:
        out = io.BytesIO()
        Image.open(io.BytesIO(picture(3))).resize((200, 300)).save(out, "PNG")
        data = out.getvalue()
    line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, data)), expect=2)
    assert (line["event"], line["reason"]) == ("cover_change_refused", code)
    assert shelf.candidates() == [] and shelf.pictures() == []


def test_the_sheet_the_row_and_the_file_must_be_known(shelf, tmp_path):
    pic = str(given(tmp_path, picture(3)))
    assert shelf.run("--row", "c001", "--sheet", "20260101-1", "--picture", pic, expect=2)["reason"] == "unknown_sheet"
    assert shelf.run("--row", "c009", "--picture", pic, expect=2)["reason"] == "unknown_id"
    assert shelf.run("--row", "c009", "--sheet", "20261223-1", "--picture", pic, expect=2)["reason"] == "unknown_id"
    assert shelf.run("--file", "No Such Book.kfx", "--picture", pic, expect=2)["reason"] == "not_on_a_sheet"
    assert shelf.run("--row", "c001", "--picture", str(tmp_path / "gone.png"), expect=2)["reason"] == "no_file"
    assert shelf.candidates() == []


def test_without_any_sheet_there_is_nothing_to_name(tmp_path, capsys):
    bare = Shelf(tmp_path, capsys)
    assert bare.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))), expect=2)["reason"] == "no_sheet"


@pytest.mark.parametrize("argv", [
    ["--row", "c001"],                                                  # nothing to do
    ["--picture", "x.png"],                                             # no book
    ["--row", "c001", "--file", "x.kfx", "--picture", "x.png"],         # two books
    ["--row", "c001", "--picture", "x.png", "--cut-proof"],             # two things to do
    ["--row", "c001", "--cut", "0.5,0,1"],
    ["--row", "c001", "--cut", "a,b,c,d"],
    ["--row", "c001", "--cut", "0.5,0,1.2,1"],                          # out of range
    ["--row", "c001", "--cut", "1,0,0.5,1"],                            # the wrong way round
    ["--row", "c001", "--picture", "x.png", "--nonsense"],
])
def test_a_command_that_cannot_be_meant_is_usage(shelf, argv):
    assert shelf.run(*argv, expect=3)["reason"] == "usage"
    assert shelf.candidates() == [] and shelf.asked == []


def test_a_command_without_its_name_is_usage_and_still_one_line(capsys):
    assert cover_change.main([]) == 3
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and json.loads(out[0])["reason"] == "usage"


def test_a_file_too_large_to_be_a_picture_is_not_read(shelf, tmp_path, monkeypatch):
    offered = str(given(tmp_path, picture(3)))
    monkeypatch.setattr(cover_change.cover_picture, "MAX_BYTES", 100)
    monkeypatch.setattr(cover_change.cover_picture, "check", lambda data: pytest.fail("the file was read"))
    assert shelf.run("--row", "c001", "--picture", offered, expect=2)["reason"] == "picture:too_large"
    assert shelf.candidates() == []


def test_a_file_name_is_found_whatever_its_case(shelf, tmp_path):
    line = shelf.run("--file", f"{CANARY} two - b. writer.KFX".lower(), "--picture", str(given(tmp_path, picture(3))))
    assert line["row"] == "c002" and shelf.candidates()[0]["name"] == f"{CANARY} Two - B. Writer.kfx"


def test_a_row_whose_id_is_no_id_is_on_no_sheet(shelf, tmp_path):
    """The id goes into a line and into a page's name, so a sheet file cannot put a path there."""
    shelf.book(f"{CANARY} Odd.kfx", text="An odd row.")
    shelf.sheet("20261224-1", [("..\\..\\elsewhere", f"{CANARY} Odd.kfx")])
    pic = str(given(tmp_path, picture(3)))
    assert shelf.run("--file", f"{CANARY} Odd.kfx", "--picture", pic, expect=2)["reason"] == "not_on_a_sheet"
    assert shelf.candidates() == []


def test_candidates_that_cannot_be_read_are_not_written_over(shelf, tmp_path):
    shelf.work.mkdir()
    (shelf.work / "candidates.json").write_text("{ no json", encoding="utf-8")
    line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))), expect=3)
    assert line["reason"] == "candidates_unreadable"
    assert (shelf.work / "candidates.json").read_text(encoding="utf-8") == "{ no json"

    (shelf.work / "candidates.json").write_text(json.dumps({"schema": "another/9", "candidates": {}}), encoding="utf-8")
    assert shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))), expect=3)["reason"] == "candidates_unreadable"


def test_a_stored_picture_that_was_damaged_is_written_again(shelf, tmp_path):
    offered = str(given(tmp_path, picture(3)))
    shelf.run("--row", "c001", "--picture", offered)
    (stored,) = [shelf.work / "pictures" / name for name in shelf.pictures()]
    stored.write_bytes(b"damaged")
    shelf.run("--row", "c001", "--picture", offered)
    assert sha(stored.read_bytes()) == stored.stem


def test_another_kindle_folder_can_be_named_and_the_candidate_is_for_that_one(shelf, tmp_path):
    elsewhere = tmp_path / "a copy of the folder"
    elsewhere.mkdir()
    name = f"{CANARY} Two - B. Writer.kfx"
    (elsewhere / name).write_bytes((shelf.kindle / name).read_bytes())
    (shelf.kindle / name).write_bytes(book_bytes(text="Converted again.", cover=jacket()))   # the sheet's folder moved on

    line = shelf.run("--row", "c002", "--cut", "0.5,0,1,1", "--kindle-dir", str(elsewhere))
    assert line["size"] == [1000, 1500]
    assert Path(shelf.candidates()[0]["folder"]) == elsewhere
    assert shelf.run("--row", "c002", "--cut-proof", "--kindle-dir", str(tmp_path / "nowhere"), expect=3)["reason"] == "no_kindle_folder"


def test_a_picture_needs_no_calibre_and_a_cut_does(shelf, tmp_path):
    def run(*argv):
        code = cover_change.main(["offer", *argv, "--work-dir", str(shelf.work), "--sheet-dir", str(shelf.sheets)],
                                 reader=shelf.reader, find_meta=lambda config: None)
        return code, json.loads(shelf.capsys.readouterr().out)

    code, line = run("--row", "c001", "--picture", str(given(tmp_path, picture(3))))
    assert (code, line["event"]) == (0, "cover_change_offered")
    code, line = run("--row", "c002", "--cut-proof")
    assert (code, line["reason"]) == (3, "no_calibre") and shelf.asked == []


def test_a_command_stopped_by_hand_still_says_so_in_one_line(shelf, tmp_path, monkeypatch):
    offered = str(given(tmp_path, picture(3)))

    def stopped(data):
        raise KeyboardInterrupt

    monkeypatch.setattr(cover_change.cover_picture, "check", stopped)
    assert shelf.run("--row", "c001", "--picture", offered, expect=3)["reason"] == "interrupted"
    with cover_file.locked(cover_file.Store(shelf.work)):       # and the work folder is free again
        pass


def test_a_picture_that_cannot_be_read_is_no_file_and_its_path_is_on_neither_stream(shelf, tmp_path):
    folder = given(tmp_path, b"x").parent                               # a folder where a file was named
    line = shelf.run("--row", "c001", "--picture", str(folder), expect=2)
    assert line["reason"] == "no_file" and CANARY not in shelf.said


def test_an_error_nobody_foresaw_gives_its_kind_and_nothing_of_a_book(shelf, tmp_path, monkeypatch):
    def broken(data):
        raise RuntimeError(f"{CANARY} in a message")

    offered = str(given(tmp_path, picture(3)))          # made first: the invented picture goes through the rule too
    monkeypatch.setattr(cover_change.cover_picture, "check", broken)
    line = shelf.run("--row", "c001", "--picture", offered, expect=3)
    assert (line["reason"], line["error"]) == ("error", "RuntimeError") and CANARY not in shelf.said


def test_a_second_command_is_refused_while_the_first_holds_the_work_folder(shelf, tmp_path):
    with cover_file.locked(cover_file.Store(shelf.work)):
        line = shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))), expect=2)
    assert line["reason"] == "busy" and shelf.candidates() == []


def test_no_line_holds_a_path_a_file_name_or_a_title(shelf, tmp_path):
    shelf.run("--row", "c001", "--picture", str(given(tmp_path, picture(3))))
    assert CANARY not in shelf.said
    shelf.run("--file", f"{CANARY} Two - B. Writer.kfx", "--cut-proof")
    assert CANARY not in shelf.said
    shelf.run("--file", f"{CANARY} Two - B. Writer.kfx", "--cut", "0.5,0,1,1")
    assert CANARY not in shelf.said


def test_the_work_folder_is_never_inside_a_repository_or_among_the_books(shelf, tmp_path):
    pic = str(given(tmp_path, picture(3)))
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    code = cover_change.main(["offer", "--row", "c001", "--picture", pic, "--sheet-dir", str(shelf.sheets),
                              "--work-dir", str(tmp_path / "repo" / "work")])
    assert code == 3 and json.loads(shelf.capsys.readouterr().out)["reason"] == "work_dir_refused"
    code = cover_change.main(["offer", "--row", "c002", "--cut-proof", "--sheet-dir", str(shelf.sheets),
                              "--work-dir", str(shelf.kindle / "work")], reader=shelf.reader,
                             find_meta=lambda config: Path("ebook-meta"))
    assert code == 3 and json.loads(shelf.capsys.readouterr().out)["reason"] == "work_dir_refused"
    assert not (shelf.kindle / "work").exists()


def test_the_work_folder_is_the_one_the_lookup_uses():
    assert cover_change.ENV_DIR == cover_lookup.ENV_DIR


# ---------------------------------------------------------------------------------------------------------------
# The front cut out of the book's own cover
# ---------------------------------------------------------------------------------------------------------------

def test_the_cut_proof_shows_the_books_own_cover_under_a_grid_and_gives_its_size(shelf):
    line = shelf.run("--row", "c002", "--cut-proof")
    assert (line["event"], line["row"], line["size"]) == ("cover_change_cut_proof", "c002", [2000, 1500])
    assert line["page"] == "cut/20261223-1-c002-grid.jpg" and shelf.cut_pages() == ["20261223-1-c002-grid.jpg"]
    assert size_of((shelf.work / line["page"]).read_bytes())[0] == 1600        # a proof, not the cover itself
    assert shelf.asked == [f"{CANARY} Two - B. Writer.kfx"]                     # one book's cover, and no other file
    assert shelf.candidates() == []


def test_a_cut_records_the_part_and_writes_the_whole_and_the_part_side_by_side(shelf):
    line = shelf.run("--row", "c002", "--cut", "0.5,0,1,1")

    assert (line["event"], line["kind"], line["size"]) == ("cover_change_offered", "cut", [1000, 1500])
    assert line["page"] == "cut/20261223-1-c002-cut.jpg"
    (candidate,) = shelf.candidates()
    part = (shelf.work / "pictures" / (candidate["picture"] + ".jpg")).read_bytes()
    assert candidate["kind"] == "cut" and candidate["box"] == [0.5, 0.0, 1.0, 1.0] and size_of(part) == [1000, 1500]
    with Image.open(io.BytesIO(part)) as image:                         # the right half: the front, red, not the back
        red, green, blue = image.convert("RGB").getpixel((100, 10))
        assert red > 180 and green < 90
    width, height = size_of((shelf.work / line["page"]).read_bytes())
    assert width > height                                               # two pictures beside each other


def test_a_second_cut_proof_leaves_one_grid_page_and_takes_the_cut_page_of_before_away(shelf):
    shelf.run("--row", "c002", "--cut-proof")
    shelf.run("--row", "c002", "--cut", "0.5,0,1,1")
    assert shelf.cut_pages() == ["20261223-1-c002-cut.jpg", "20261223-1-c002-grid.jpg"]
    shelf.run("--row", "c002", "--cut-proof")
    assert shelf.cut_pages() == ["20261223-1-c002-grid.jpg"]


def test_a_part_that_is_no_pixel_wide_is_usage(shelf):
    line = shelf.run("--row", "c002", "--cut", "0.5,0,0.5001,1", expect=3)      # known only with the cover's size
    assert line["reason"] == "usage" and shelf.candidates() == [] and shelf.cut_pages() == []


def test_a_part_under_the_floor_is_refused_and_never_enlarged(shelf):
    line = shelf.run("--row", "c002", "--cut", "0.5,0,0.6,0.2", expect=2)       # 200 x 300 of the cover
    assert line["reason"] == "picture:too_small" and shelf.candidates() == [] and shelf.cut_pages() == []


def test_a_book_without_a_cover_has_none_to_cut(shelf):
    shelf.book(f"{CANARY} Bare.kfx", with_cover=False)
    shelf.sheet("20261224-1", [("c001", f"{CANARY} Bare.kfx")])
    assert shelf.run("--file", f"{CANARY} Bare.kfx", "--cut-proof", expect=2)["reason"] == "no_cover_to_cut"
    assert shelf.run("--file", f"{CANARY} Bare.kfx", "--cut", "0.5,0,1,1", expect=2)["reason"] == "no_cover_to_cut"
    assert shelf.cut_pages() == [] and shelf.candidates() == []


def test_a_cover_that_is_no_picture_cannot_be_cut(shelf):
    shelf.book(f"{CANARY} Spoilt.kfx", cover=b"not a picture")
    shelf.sheet("20261224-1", [("c001", f"{CANARY} Spoilt.kfx")])
    assert shelf.run("--file", f"{CANARY} Spoilt.kfx", "--cut-proof", expect=2)["reason"] == "no_cover_to_cut"
    assert shelf.run("--file", f"{CANARY} Spoilt.kfx", "--cut", "0.5,0,1,1", expect=2)["reason"] == "picture:not_a_picture"
    assert shelf.cut_pages() == [] and shelf.candidates() == []


def test_a_book_that_is_not_the_one_on_the_sheet_is_not_cut(shelf):
    (shelf.kindle / f"{CANARY} Two - B. Writer.kfx").write_bytes(book_bytes(text="Converted again.", cover=jacket()))
    assert shelf.run("--row", "c002", "--cut-proof", expect=2)["reason"] == "changed:file"
    assert shelf.run("--row", "c002", "--cut", "0.5,0,1,1", expect=2)["reason"] == "changed:file"
    assert shelf.asked == [] and shelf.cut_pages() == [] and shelf.candidates() == []


@pytest.mark.parametrize("how", [["--cut-proof"], ["--cut", "0.5,0,1,1"]])
def test_an_own_book_is_on_no_page_the_session_opens(shelf, how):
    assert shelf.run("--row", "c003", *how, expect=2)["reason"] == "not_on_proofs"
    assert shelf.cut_pages() == [] and shelf.asked == [] and shelf.candidates() == []


@pytest.mark.parametrize("how", [["--cut-proof"], ["--cut", "0.5,0,1,1"]])
def test_a_book_that_only_an_older_sheet_marks_as_own_is_own(shelf, how):
    name = f"{CANARY} Two - B. Writer.kfx"
    shelf.sheet("20261222-1", [("c007", name)], marked_own=("c007",))          # Joe's own mark, on an older sheet
    assert shelf.run("--row", "c002", *how, expect=2)["reason"] == "not_on_proofs"
    assert shelf.run("--row", "c002", "--sheet", "20261223-1", *how, expect=2)["reason"] == "not_on_proofs"
    assert shelf.run("--file", name, *how, expect=2)["reason"] == "not_on_proofs"


@pytest.mark.parametrize("how", [["--cut-proof"], ["--cut", "0.5,0,1,1"]])
def test_no_page_is_written_while_a_sheet_that_may_call_the_book_own_cannot_be_read(shelf, tmp_path, how):
    name = f"{CANARY} Two - B. Writer.kfx"
    shelf.sheet("20261222-1", [("c007", name)], marked_own=("c007",))
    path = shelf.sheets / "20261222-1" / "answers.json"
    path.write_bytes(path.read_bytes()[:-5])
    assert shelf.run("--row", "c002", *how, expect=3)["reason"] == "sheet_unreadable"
    assert shelf.cut_pages() == [] and shelf.asked == [] and shelf.candidates() == []
    # A picture of his own is on no page of a session's, so it needs no mark.
    shelf.run("--row", "c002", "--picture", str(given(tmp_path, picture(2))))


@pytest.mark.parametrize("how", [["--cut-proof"], ["--cut", "0.5,0,1,1"]])
def test_a_mark_on_the_azw3_of_a_book_keeps_its_kfx_off_the_pages(shelf, how):
    other = f"{CANARY} Two - B. Writer.azw3"
    shelf.book(other, cover=jacket())
    shelf.sheet("20261222-1", [("c007", other)], marked_own=("c007",))
    assert shelf.run("--row", "c002", *how, expect=2)["reason"] == "not_on_proofs" and shelf.cut_pages() == []
    assert shelf.cut_pages() == [] and shelf.asked == []


def test_a_cut_on_a_book_changed_before_is_made_from_the_first_cover(shelf, tmp_path):
    book = shelf.kindle / f"{CANARY} Two - B. Writer.kfx"
    first = book.read_bytes()
    store = cover_file.Store(shelf.work)
    changed = cover_file.change(store, book, picture(5, (600, 900)), expected=sha(first), calibre=FakeCalibre())
    assert changed.done and cover_in(book) != jacket()

    line = shelf.run("--row", "c002", "--cut", "0.5,0,1,1")                    # the row is the file as it was looked at
    assert line["size"] == [1000, 1500]                                         # the jacket's half, not the new cover's
    assert shelf.asked == [sha(first) + ".kfx"]                                 # read from the kept file
    assert shelf.run("--row", "c002", "--cut-proof")["size"] == [2000, 1500]

    # A sheet built after the change knows the file as it is now, and still cuts the first cover.
    shelf.sheet("20261224-1", [("c001", book.name)])
    assert shelf.run("--row", "c001", "--sheet", "20261224-1", "--cut-proof")["size"] == [2000, 1500]

    # Put back, the book is the first file again and its own cover is the one to cut.
    assert cover_file.put_back(store, book, calibre=FakeCalibre()).done
    shelf.asked.clear()
    assert shelf.run("--row", "c002", "--cut-proof")["size"] == [2000, 1500]
    assert shelf.asked == [book.name]


def test_what_a_broken_run_left_is_closed_before_a_cut(shelf):
    book = shelf.kindle / f"{CANARY} Two - B. Writer.kfx"
    first = book.read_bytes()
    store = cover_file.Store(shelf.work)

    class BreaksAfterTheSwap(cover_file.Io):
        def step(self, name):
            if name == "moved_in":
                raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        cover_file.change(store, book, picture(5), expected=sha(first), calibre=FakeCalibre(), io=BreaksAfterTheSwap())
    assert cover_in(book) == picture(5)                         # swapped, and the change still open

    line = shelf.run("--row", "c002", "--cut-proof")
    assert line["size"] == [2000, 1500] and shelf.asked == [sha(first) + ".kfx"]


def test_a_kept_file_that_was_altered_is_not_cut(shelf):
    book = shelf.kindle / f"{CANARY} Two - B. Writer.kfx"
    first = book.read_bytes()
    store = cover_file.Store(shelf.work)
    cover_file.change(store, book, picture(5), expected=sha(first), calibre=FakeCalibre())
    (store.kept / (sha(first) + ".kfx")).write_bytes(b"altered")
    assert shelf.run("--row", "c002", "--cut-proof", expect=2)["reason"] == "kept_changed"
