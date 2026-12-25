"""EB-496 stage 2, Units 9 and 10: the rehearsal of the cover lookup and its verdict (``tools/cover_lookup.py``).

The two book sites are played by a stand-in; no test opens a connection. The real rehearsal is run
once, by hand, on Joe's go. Every title, name, number and picture is invented.
"""
from __future__ import annotations

import io
import json
import random
import re
import socket
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_lookup  # noqa: E402
from cover_lookup import Refused, committed, judge_run, main  # noqa: E402
from cover_lookup_ask import Asker, Reply  # noqa: E402

MARKS = {"recent_found_right_and_actual_at_least": 3, "wrong_accepts_at_most": 0, "nonsense_must_end": "none_found",
         "hosts_off_the_list_at_most": 0}
AUTHOR = "Thessaly Vornackle"
WORDS = ("Amberline", "Brackwater", "Cindermoor", "Dunhollow")      # one invented title each


@pytest.fixture(autouse=True)
def no_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("a test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def cover_bytes(size: tuple[int, int] = (1200, 1800), seed: int = 1) -> bytes:
    rng = random.Random(seed)
    image = Image.new("RGB", size, tuple(rng.randrange(40, 200) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for top in range(0, size[1], max(20, size[1] // 12)):
        draw.rectangle((0, top, size[0], top + max(8, size[1] // 30)), fill=tuple(rng.randrange(256) for _ in range(3)))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90, comment=b"a comment ZEBRAQUARTZ")
    return out.getvalue()


def queries() -> list[dict]:
    recent = [{"id": f"r{number:02d}", "kind": "recent", "title": f"The {word} Lanterns: A Long Subtitle",
               "author": AUTHOR, "year": 1987, "language": "en"} for number, word in enumerate(WORDS, start=1)]
    return [*recent,
            {"id": "t01", "kind": "trap", "title": "Emberfall", "author": AUTHOR, "year": 1960, "language": "en"},
            {"id": "n01", "kind": "nonsense", "title": "Zorvath Quelmire", "author": "Orrin Dastwick", "year": 1987,
             "language": "en"}]


def write_set(folder: Path, *, marks: dict | None = None, listed: list[dict] | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "rehearsal-set.json"
    path.write_text(json.dumps({"schema": "cover-lookup-rehearsal-set/1", "pass_marks": marks or MARKS,
                                "queries": queries() if listed is None else listed}), encoding="utf-8")
    return path


class Sites:
    """Both sites.

    Open Library: each invented title is one work with one edition of 1987; "Emberfall" has one of 1961;
    the rest it does not know. Its cover host hands a cover it has on to the archive. Google names the
    volume ``vol<number>`` for every ISBN.
    """

    def __init__(self, covers: dict[str, object] | None = None, *, stop_at: int | None = None) -> None:
        self.covers = dict(covers or {})
        self.asked: list[str] = []
        self.stop_at = stop_at

    def __call__(self, address: str, timeout: float, max_bytes: int) -> Reply:
        self.asked.append(address)
        if self.stop_at is not None and len(self.asked) >= self.stop_at:
            raise KeyboardInterrupt
        parts = urllib.parse.urlsplit(address)
        if parts.netloc == "openlibrary.org" and parts.path == "/search.json":
            title = urllib.parse.parse_qs(parts.query)["title"][0]
            docs = [self._doc(number, f"The {word} Lanterns") for number, word in enumerate(WORDS, start=1)
                    if word.lower() in title]
            if "emberfall" in title:
                docs.append(self._doc(9, "Emberfall"))
            return Reply(200, body=json.dumps({"numFound": len(docs), "docs": docs}).encode("utf-8"))
        if parts.netloc == "openlibrary.org":
            number = int(re.fullmatch(r"/works/OL(\d+)W/editions\.json", parts.path).group(1))
            entry = {"key": f"/books/OL{number}M", "title": self._title(number),
                     "publish_date": "February 1961" if number == 9 else "1987",
                     "languages": [{"key": "/languages/eng"}], "isbn_13": [f"97800000{number:05d}"],
                     "covers": [4000 + number]}
            return Reply(200, body=json.dumps({"size": 1, "entries": [entry]}).encode("utf-8"))
        if parts.netloc == "books.google.com" and "jscmd=viewapi" in parts.query:
            isbn = re.search(r"ISBN:(\d{13})", parts.query).group(1)
            info = {f"ISBN:{isbn}": {"thumbnail_url": "https://books.google.com/books/content?id="
                                                      f"vol{int(isbn[-5:]):03d}&printsec=frontcover&img=1&zoom=5"}}
            return Reply(200, body=("var _GBSBookInfo = " + json.dumps(info) + ";").encode("utf-8"))
        if parts.netloc == "covers.openlibrary.org":
            name = parts.path.rsplit("/", 1)[-1]
            if name in self.covers:
                return Reply(302, location=f"https://ia800100.us.archive.org/covers/{name}")
            return Reply(404)
        name = parts.path.rsplit("/", 1)[-1] if "archive.org" in parts.netloc else "google:" + parts.query
        for start, answer in self.covers.items():
            if name.startswith(start):
                return answer if isinstance(answer, Reply) else Reply(200, body=answer)  # type: ignore[arg-type]
        return Reply(404)

    @staticmethod
    def _title(number: int) -> str:
        return "Emberfall" if number == 9 else f"The {WORDS[number - 1]} Lanterns"

    def _doc(self, number: int, title: str) -> dict:
        return {"key": f"/works/OL{number}W", "title": title, "author_name": [AUTHOR], "edition_count": 1}


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def original(number: int) -> str:
    return f"{4000 + number}.jpg"


def rehearse(tmp_path: Path, sites: Sites, *arguments: str, commit: str | None = "c" * 40,
             set_path: Path | None = None) -> tuple[int, dict, Path, Path]:
    records, work = tmp_path / "records", tmp_path / "work"
    set_path = set_path or (records / "rehearsal-set.json" if (records / "rehearsal-set.json").exists()
                            else write_set(records))
    clock = Clock()
    code = main(["rehearse", "--records", str(records), "--work-dir", str(work), "--set", str(set_path), *arguments],
                asker=Asker(sites, clock=clock, sleep=clock.sleep), is_committed=lambda _: commit)
    return code, {}, records, work


def last_line(capsys: pytest.CaptureFixture) -> dict:
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1, "one line on stdout"
    return json.loads(out[0])


# === a run ==========================================================================================

def test_a_run_writes_its_record_its_pictures_and_one_line(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites({original(1): cover_bytes(), original(2): cover_bytes(seed=2),
                   "google:id=vol002": cover_bytes((200, 300)), original(3): cover_bytes((300, 450)),
                   original(4): Reply(429)})
    code, _, records, work = rehearse(tmp_path, sites)
    line = last_line(capsys)
    assert code == 1 and line["exit_code"] == 1, "one query could not be asked"
    assert line == {"event": "cover_lookup_rehearsed", "run": 1, "partial": False, "queries": 6,
                    "codes": {"could_not_ask:partial": 1, "found": 2, "none_found": 1, "too_small": 1, "year_differs": 1},
                    "requests": line["requests"], "hosts": ["openlibrary.org", "books.google.com",
                                                           "covers.openlibrary.org", "ia800100.us.archive.org"],
                    "hosts_refused": 0, "pictures": 4, "pages": 1, "exit_code": 1}
    record = json.loads((records / "rehearsal-1.json").read_text(encoding="utf-8"))
    assert record["complete"] and not record["partial"] and record["set_commit"] == "c" * 40
    assert record["floor"] == 500 and record["client"] == "cover-lookup/1.0" and len(record["set_sha256"]) == 64
    assert sorted(record["code_sha256"]) == ["cover_lookup.py", "cover_lookup_ask.py", "cover_picture.py"]
    by_id = {query["id"]: query for query in record["queries"]}
    assert [query["id"] for query in record["queries"]] == ["r01", "r02", "r03", "r04", "t01", "n01"]
    assert by_id["r01"]["code"] == "found" and by_id["r01"]["chosen"] == "r01.1O"
    assert by_id["r01"]["works"] == 1 and by_id["r01"]["listed"] == 1 and not by_id["r01"]["list_full"]
    assert by_id["r01"]["searches"] == 1 and by_id["n01"]["searches"] == 1
    assert by_id["r01"]["chosen_isbn"] == "9780000000001" and by_id["r01"]["chosen_year"] == 1987
    assert by_id["r01"]["chosen_size"] == [1200, 1800]
    assert [(one["tile"], one["status"], one["picture"], one["size"]) for one in by_id["r02"]["tries"]] == [
        ("r02.1G", "answered", "too_small", [200, 300]), ("r02.1O", "answered", "ok", [1200, 1800]),
        ("r02.1L", "none", None, None)], "every route was asked, to measure it"
    assert by_id["r03"]["code"] == "too_small" and by_id["r03"]["small"] == [300, 450]
    assert by_id["r04"]["code"] == "could_not_ask:partial"
    assert by_id["t01"]["code"] == "year_differs" and by_id["t01"]["year_band"] == "1" and by_id["t01"]["tries"] == []
    assert by_id["n01"]["code"] == "none_found" and by_id["n01"]["listed"] == 0
    folder = work / "rehearsal" / "run-1"
    assert sorted(path.name for path in (folder / "pictures").iterdir()) == ["r01.1O.jpg", "r02.1G.jpg", "r02.1O.jpg",
                                                                            "r03.1O.jpg"]
    assert (folder / "pages" / "page-01.png").stat().st_size > 1000
    shown = (folder / "pictures" / "r01.1O.jpg").read_bytes()
    assert b"ZEBRAQUARTZ" in cover_bytes() and b"ZEBRAQUARTZ" not in shown, "written out again, not as it came"


def test_no_title_and_no_author_is_printed_logged_or_recorded(tmp_path: Path, capsys: pytest.CaptureFixture,
                                                              caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    _, _, records, _ = rehearse(tmp_path, Sites({original(1): cover_bytes()}))
    seen = capsys.readouterr()
    texts = [seen.out, seen.err, caplog.text, (records / "rehearsal-1.json").read_text(encoding="utf-8")]
    for word in (*WORDS, "Lanterns", "Vornackle", "Emberfall", "Quelmire", "Dastwick"):
        assert not any(word in text for text in texts), word


def test_each_run_gets_the_next_number(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    rehearse(tmp_path, Sites())
    assert last_line(capsys)["run"] == 1
    _, _, records, work = rehearse(tmp_path, Sites())
    assert last_line(capsys)["run"] == 2
    assert (records / "rehearsal-2.json").exists() and (work / "rehearsal" / "run-2").is_dir()


def test_a_run_that_left_only_its_folder_has_used_its_number(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    (tmp_path / "work" / "rehearsal" / "run-4" / "pictures").mkdir(parents=True)     # killed before its record
    (tmp_path / "work" / "rehearsal" / "notes").mkdir()
    code, _, records, work = rehearse(tmp_path, Sites())
    assert code == 0 and last_line(capsys)["run"] == 5
    assert (records / "rehearsal-5.json").exists() and (work / "rehearsal" / "run-5").is_dir()


def test_a_trial_of_some_queries_is_marked_and_never_judged(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites({original(1): cover_bytes()})
    code, _, records, _ = rehearse(tmp_path, sites, "--only", "n01", "r01")
    line = last_line(capsys)
    assert code == 0 and line["partial"] and line["queries"] == 2 and line["codes"] == {"found": 1, "none_found": 1}
    assert json.loads((records / "rehearsal-1.json").read_text(encoding="utf-8"))["partial"]
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
    assert last_line(capsys)["reason"] == "not_a_full_run"


def test_a_run_stopped_by_hand_still_writes_its_record_and_is_never_judged(tmp_path: Path,
                                                                          capsys: pytest.CaptureFixture) -> None:
    code, _, records, _ = rehearse(tmp_path, Sites({original(1): cover_bytes()}, stop_at=8))
    assert code == 3 and last_line(capsys) == {"event": "cover_lookup_refused", "reason": "interrupted", "run": 1,
                                               "exit_code": 3}
    record = json.loads((records / "rehearsal-1.json").read_text(encoding="utf-8"))
    assert not record["complete"] and [query["id"] for query in record["queries"]] == ["r01"]
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
    assert last_line(capsys)["reason"] == "not_a_full_run"


def test_a_run_that_broke_off_still_writes_its_record_and_says_which_run_it_was(
        tmp_path: Path, capsys: pytest.CaptureFixture, caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch) -> None:
    real, calls = cover_lookup.look_up, []

    def breaks_on_the_second(*arguments: object, **options: object) -> cover_lookup.Outcome:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("The Amberline Lanterns by Thessaly Vornackle")
        return real(*arguments, **options)  # type: ignore[arg-type]

    caplog.set_level("DEBUG")
    monkeypatch.setattr(cover_lookup, "look_up", breaks_on_the_second)
    code, _, records, work = rehearse(tmp_path, Sites({original(1): cover_bytes()}))
    seen = capsys.readouterr()
    assert code == 3 and json.loads(seen.out) == {"event": "cover_lookup_refused", "reason": "error", "run": 1,
                                                  "exit_code": 3}
    record = json.loads((records / "rehearsal-1.json").read_text(encoding="utf-8"))
    assert not record["complete"] and [query["id"] for query in record["queries"]] == ["r01"]
    assert record["pictures"] == 1 and record["pages"] == 1 and record["finished"]
    assert (work / "rehearsal" / "run-1" / "pages" / "page-01.png").exists(), "what came can still be looked at"
    assert "RuntimeError" in caplog.text
    assert not any(word in text for word in ("Amberline", "Vornackle") for text in (seen.out, seen.err, caplog.text))
    monkeypatch.setattr(cover_lookup, "look_up", real)
    assert rehearse(tmp_path, Sites())[0] == 0 and last_line(capsys)["run"] == 2, "the next run is not held up"


def test_pages_that_cannot_be_drawn_do_not_cost_the_record(tmp_path: Path, capsys: pytest.CaptureFixture,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*_: object, **__: object) -> list:
        raise OSError("no room for The Amberline Lanterns")

    monkeypatch.setattr(cover_lookup.cover_sheet_page, "render_proofs", fails)
    code, _, records, work = rehearse(tmp_path, Sites({original(1): cover_bytes()}))
    assert code == 3 and last_line(capsys) == {"event": "cover_lookup_refused", "reason": "pages_failed", "run": 1,
                                               "exit_code": 3}
    record = json.loads((records / "rehearsal-1.json").read_text(encoding="utf-8"))
    assert record["complete"] and len(record["queries"]) == 6 and record["pictures"] == 1 and record["pages"] == 0
    assert (work / "rehearsal" / "run-1" / "pictures" / "r01.1O.jpg").exists()


# === what a run is refused for ======================================================================

def test_a_set_that_is_not_committed_is_not_run(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites()
    code, _, records, work = rehearse(tmp_path, sites, commit=None)
    assert code == 2 and last_line(capsys) == {"event": "cover_lookup_refused", "reason": "set_not_committed",
                                               "exit_code": 2}
    assert sites.asked == [] and not work.exists() and not list(records.glob("rehearsal-[0-9]*.json"))


def test_committed_means_tracked_and_unchanged(tmp_path: Path) -> None:
    def git(*arguments: str) -> None:
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={tmp_path / 'no-hooks'}", *arguments],
                       check=True, capture_output=True, timeout=60)

    path = write_set(tmp_path)
    assert committed(path) is None, "no repository"
    git("init", "-q")
    assert committed(path) is None, "not tracked"
    git("add", path.name)
    assert committed(path) is None, "added, not committed"
    git("commit", "-q", "-m", "the set")
    commit = committed(path)
    assert commit is not None and len(commit) == 40
    path.write_text(path.read_text(encoding="utf-8") + " ", encoding="utf-8")
    assert committed(path) is None, "changed since"


@pytest.mark.parametrize("error", [FileNotFoundError("no git here"), subprocess.TimeoutExpired("git", 60)])
def test_git_that_does_not_run_is_not_an_uncommitted_set(tmp_path: Path, capsys: pytest.CaptureFixture,
                                                       monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fails(*_: object, **__: object) -> None:
        raise error

    path = write_set(tmp_path / "records")
    monkeypatch.setattr(cover_lookup.subprocess, "run", fails)
    with pytest.raises(Refused) as refusal:
        committed(path)
    assert (refusal.value.reason, refusal.value.code) == ("no_git", 3)
    assert main(["rehearse", "--records", str(path.parent), "--work-dir", str(tmp_path / "work")]) == 3
    assert last_line(capsys) == {"event": "cover_lookup_refused", "reason": "no_git", "exit_code": 3}
    assert not (tmp_path / "work").exists()


def test_pictures_are_never_written_inside_a_repository(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    sites = Sites()
    code, _, _, _ = rehearse(tmp_path, sites)
    assert code == 3 and last_line(capsys)["reason"] == "work_dir_refused" and sites.asked == []


def test_nor_in_a_folder_deeper_inside_one(tmp_path: Path, capsys: pytest.CaptureFixture,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".git").mkdir()                             # the work folder is two levels down, and not there yet
    sites = Sites()
    records = tmp_path / "records"
    write_set(records)
    arguments = ["rehearse", "--records", str(records), "--work-dir"]
    asker = Asker(sites, clock=Clock(), sleep=Clock().sleep)
    assert main([*arguments, str(tmp_path / "deep" / "work")], asker=asker, is_committed=lambda _: "c" * 40) == 3
    assert last_line(capsys)["reason"] == "work_dir_refused"
    (tmp_path / "inner").mkdir()
    monkeypatch.chdir(tmp_path / "inner")                   # a folder named from here is found all the same
    assert main([*arguments, "work"], asker=asker, is_committed=lambda _: "c" * 40) == 3
    assert last_line(capsys)["reason"] == "work_dir_refused"
    assert sites.asked == [] and not (tmp_path / "deep").exists() and not (tmp_path / "inner" / "work").exists()


def test_where_the_pictures_go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(cover_lookup.ENV_DIR, raising=False)
    usual = cover_lookup.work_folder(None)
    assert usual == cover_lookup.llm_calllog.default_path().parent / "cover-change"
    monkeypatch.setenv(cover_lookup.ENV_DIR, f"  {tmp_path / 'by-env'}  ")
    assert cover_lookup.work_folder(None) == tmp_path / "by-env"
    assert cover_lookup.work_folder(str(tmp_path / "by-hand")) == tmp_path / "by-hand", "the argument comes first"
    monkeypatch.setenv(cover_lookup.ENV_DIR, "   ")
    assert cover_lookup.work_folder(None) == usual


def test_an_unknown_query_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites()
    assert rehearse(tmp_path, sites, "--only", "r01", "x99")[0] == 2
    assert last_line(capsys)["reason"] == "unknown_id"
    assert rehearse(tmp_path, sites, "--only", "r01", "r01")[0] == 2
    assert last_line(capsys)["reason"] == "unknown_id" and sites.asked == []


def broken_sets() -> dict[str, object]:
    def without(key: str) -> list[dict]:
        return [{name: value for name, value in query.items() if name != key} for query in queries()]

    def with_first(**changes: object) -> list[dict]:
        listed = queries()
        listed[0].update(changes)
        return listed

    return {
        "no pass marks": {"schema": "cover-lookup-rehearsal-set/1", "queries": queries()},
        "another schema": {"schema": "x/1", "pass_marks": MARKS, "queries": queries()},
        "a mark missing": {"schema": "cover-lookup-rehearsal-set/1", "queries": queries(),
                           "pass_marks": {key: value for key, value in MARKS.items() if key != "wrong_accepts_at_most"}},
        "a mark that is no number": {"schema": "cover-lookup-rehearsal-set/1", "queries": queries(),
                                     "pass_marks": {**MARKS, "wrong_accepts_at_most": "0"}},
        "nonsense may match": {"schema": "cover-lookup-rehearsal-set/1", "queries": queries(),
                               "pass_marks": {**MARKS, "nonsense_must_end": "found"}},
        "no queries": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS, "queries": []},
        "no year": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS, "queries": without("year")},
        "no language": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS, "queries": without("language")},
        "a year as text": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS,
                           "queries": with_first(year="1987")},
        "an id twice": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS, "queries": with_first(id="r02")},
        "an odd id": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS,
                      "queries": with_first(id="../r01")},
        "an unknown kind": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS,
                            "queries": with_first(kind="famous")},
        "two nonsense queries": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS,
                                 "queries": with_first(kind="nonsense")},
        "no nonsense query": {"schema": "cover-lookup-rehearsal-set/1", "pass_marks": MARKS, "queries": queries()[:-1]},
        "a list": [1, 2],
    }


@pytest.mark.parametrize("name", sorted(broken_sets()))
def test_a_set_that_is_not_sound_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture, name: str) -> None:
    path = tmp_path / "records" / "rehearsal-set.json"
    path.parent.mkdir()
    path.write_text(json.dumps(broken_sets()[name]), encoding="utf-8")
    sites = Sites()
    assert rehearse(tmp_path, sites, set_path=path)[0] == 3
    assert last_line(capsys)["reason"] == "bad_set" and sites.asked == []


def test_a_missing_or_unreadable_set_and_a_wrong_argument(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert rehearse(tmp_path, Sites(), set_path=tmp_path / "nowhere.json")[0] == 3
    assert last_line(capsys)["reason"] == "no_set"
    path = tmp_path / "text.json"
    path.write_text("not json", encoding="utf-8")
    assert rehearse(tmp_path, Sites(), set_path=path)[0] == 3
    assert last_line(capsys)["reason"] == "bad_set"
    for arguments in (["rehearse", "--title", "A Real Title"], ["verdict"], ["verdict", "--run", "one"], []):
        assert main(arguments) == 3
        seen = capsys.readouterr()
        assert json.loads(seen.out)["reason"] == "usage" and "A Real Title" not in seen.out + seen.err


def test_an_unexpected_error_is_one_code_and_its_words_are_not_passed_on(tmp_path: Path, capsys: pytest.CaptureFixture,
                                                                       caplog: pytest.LogCaptureFixture) -> None:
    def fails(_: Path) -> str:
        raise RuntimeError("The Amberline Lanterns by Thessaly Vornackle")

    caplog.set_level("DEBUG")
    records = tmp_path / "records"
    write_set(records)
    assert main(["rehearse", "--records", str(records), "--work-dir", str(tmp_path / "work")], is_committed=fails) == 3
    seen = capsys.readouterr()
    assert json.loads(seen.out) == {"event": "cover_lookup_refused", "reason": "error", "exit_code": 3}
    assert "RuntimeError" in caplog.text
    assert not any(word in text for word in ("Amberline", "Vornackle") for text in (seen.out, seen.err, caplog.text))


def test_the_chosen_tile_is_the_cover_that_was_taken_not_the_first_that_passed() -> None:
    from cover_lookup import Outcome, Try, _query_record
    from cover_lookup_ask import OPEN_LIBRARY_LARGE, OPEN_LIBRARY_ORIGINAL, Edition
    from cover_picture import check

    taken = check(cover_bytes())
    tries = (Try(1, OPEN_LIBRARY_ORIGINAL, "answered", "ok", (600, 900)), Try(2, OPEN_LIBRARY_ORIGINAL, "none"),
             Try(2, OPEN_LIBRARY_LARGE, "answered", "ok", (1200, 1800)), Try(3, OPEN_LIBRARY_ORIGINAL, "answered", "ok",
                                                                             (1600, 2400)))
    outcome = Outcome("found", edition=Edition(id="OL2M", title="T", year=1987, isbns=("9780000000002",)),
                      route=OPEN_LIBRARY_LARGE, tried=2, cover=taken, tries=tries, searches=2)
    entry = _query_record({"id": "r01", "kind": "recent"}, outcome)
    assert entry["chosen"] == "r01.2L" and entry["chosen_size"] == [1200, 1800] and entry["searches"] == 2
    assert _query_record({"id": "r01", "kind": "recent"}, Outcome("no_cover", tries=tries))["chosen"] is None


# === the verdict ====================================================================================

def record_of(codes: dict[str, str], hosts: list[str] | None = None) -> dict:
    kinds = {"r": "recent", "t": "trap", "n": "nonsense", "o": "old", "v": "variant"}
    return {"schema": "cover-lookup-rehearsal/1", "run": 1, "partial": False, "complete": True, "requests": 40,
            "hosts": ["openlibrary.org", "covers.openlibrary.org"] if hosts is None else hosts,
            "hosts_refused": [], "floor": 500,
            "queries": [{"id": one, "kind": kinds[one[0]], "code": code,
                         "tries": [{"tile": f"{one}.1O", "route": "openlibrary_original", "status": "answered",
                                    "picture": "ok", "size": [1200, 1800]}] if code == "found" else []}
                        for one, code in codes.items()]}


YES = {"right_book": True, "actual_cover": True}
GOOD_RUN = {"r01": "found", "r02": "found", "r03": "found", "r04": "none_found", "t01": "year_differs",
            "n01": "none_found"}


def test_three_right_covers_and_no_wrong_one_pass() -> None:
    result = judge_run(record_of(GOOD_RUN), {"r01": YES, "r02": YES, "r03": YES}, MARKS)
    assert result["verdict"] == "pass" and result["reasons"] == []
    assert result["recent"] == {"queries": 4, "found": 3, "right_and_actual": 3, "could_not_ask": 0}


@pytest.mark.parametrize(("codes", "judged", "verdict", "reasons"), [
    ({**GOOD_RUN, "t01": "found"}, {"r01": YES, "r02": YES, "r03": YES, "t01": {"right_book": False, "actual_cover": True}},
     "fail", ["wrong_accept"]),
    (GOOD_RUN, {"r01": YES, "r02": YES, "r03": {"right_book": False, "actual_cover": True}}, "fail",
     ["wrong_accept", "under_the_mark"]),
    (GOOD_RUN, {"r01": YES, "r02": YES, "r03": {"right_book": True, "actual_cover": False}}, "fail", ["under_the_mark"]),
    ({**GOOD_RUN, "r03": "too_small"}, {"r01": YES, "r02": YES}, "fail", ["under_the_mark"]),
    ({**GOOD_RUN, "n01": "found"}, {"r01": YES, "r02": YES, "r03": YES, "n01": YES}, "fail", ["nonsense_matched"]),
    ({**GOOD_RUN, "n01": "year_differs"}, {"r01": YES, "r02": YES, "r03": YES}, "fail", ["nonsense_matched"]),
    (GOOD_RUN, {"r01": YES, "r02": YES}, "could_not_assess", ["not_judged"]),
    (GOOD_RUN, {"r01": YES, "r02": YES, "r03": {"right_book": "yes", "actual_cover": True}}, "could_not_assess",
     ["not_judged"]),
    ({**GOOD_RUN, "n01": "could_not_ask:throttled"}, {"r01": YES, "r02": YES, "r03": YES}, "could_not_assess",
     ["nonsense_not_asked"]),
    ({**GOOD_RUN, "r03": "could_not_ask:refused"}, {"r01": YES, "r02": YES}, "could_not_assess", ["recent_not_asked"]),
    ({**GOOD_RUN, "r04": "could_not_ask:partial"}, {"r01": YES, "r02": YES, "r03": YES}, "pass", []),
    ({**GOOD_RUN, "o01": "could_not_ask:partial"}, {"r01": YES, "r02": YES, "r03": YES}, "pass", []),
    ({**GOOD_RUN, "t01": "could_not_ask:throttled"}, {"r01": YES, "r02": YES, "r03": YES}, "could_not_assess",
     ["trap_not_asked"]),                   # a trap that was not asked has not shown "no wrong accept"
    ({**GOOD_RUN, "v01": "could_not_ask:partial"}, {"r01": YES, "r02": YES, "r03": YES}, "could_not_assess",
     ["variant_not_asked"]),
    ({**GOOD_RUN, "t01": "could_not_ask:timeout", "v01": "could_not_ask:server", "n01": "could_not_ask:refused"},
     {"r01": YES, "r02": YES, "r03": YES}, "could_not_assess", ["nonsense_not_asked", "trap_not_asked",
                                                                  "variant_not_asked"]),
    ({**GOOD_RUN, "t01": "could_not_ask:picture", "r03": "too_small"}, {"r01": YES, "r02": YES}, "fail",
     ["under_the_mark", "trap_not_asked"]),
    ({**GOOD_RUN, "v01": "none_found", "t02": "found"}, {"r01": YES, "r02": YES, "r03": YES, "t02": YES}, "pass", []),
    ({**GOOD_RUN, "t01": "found", "n01": "could_not_ask:timeout"},
     {"r01": YES, "r02": YES, "r03": YES, "t01": {"right_book": False, "actual_cover": True}}, "fail",
     ["wrong_accept", "nonsense_not_asked"]),
])
def test_the_pass_marks(codes: dict, judged: dict, verdict: str, reasons: list[str]) -> None:
    result = judge_run(record_of(codes), judged, MARKS)
    assert (result["verdict"], result["reasons"]) == (verdict, reasons)


def test_the_verdict_names_the_traps_and_variants_that_were_not_asked() -> None:
    codes = {**GOOD_RUN, "t01": "could_not_ask:throttled", "t02": "found", "v02": "could_not_ask:partial",
             "o01": "could_not_ask:partial"}
    result = judge_run(record_of(codes), {"r01": YES, "r02": YES, "r03": YES, "t02": YES}, MARKS)
    assert result["not_asked"] == ["t01", "v02"], "an old title that was not asked hides no trap"


def test_only_recent_titles_count_towards_the_mark() -> None:
    codes = {**GOOD_RUN, "r03": "none_found", "o01": "found", "v01": "found", "t01": "found"}
    judged = {one: YES for one in ("r01", "r02", "o01", "v01", "t01")}
    result = judge_run(record_of(codes), judged, MARKS)
    assert (result["verdict"], result["reasons"]) == ("fail", ["under_the_mark"])
    assert result["recent"] == {"queries": 4, "found": 2, "right_and_actual": 2, "could_not_ask": 0}


def test_a_host_off_the_list_fails_the_run() -> None:
    record = record_of(GOOD_RUN, hosts=["openlibrary.org", "books.googleusercontent.com"])
    result = judge_run(record, {"r01": YES, "r02": YES, "r03": YES}, MARKS)
    assert result["verdict"] == "fail" and result["reasons"] == ["host_off_the_list"]
    assert result["hosts_off_the_list"] == ["books.googleusercontent.com"]


def test_the_verdict_command_reads_the_run_and_writes_its_tables(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites({original(1): cover_bytes(), original(2): cover_bytes(seed=2), original(3): cover_bytes(seed=3)})
    _, _, records, _ = rehearse(tmp_path, sites)
    capsys.readouterr()
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
    assert last_line(capsys)["reasons"] == ["not_judged"]
    (records / "rehearsal-1-judged.json").write_text(json.dumps(
        {"schema": "cover-lookup-rehearsal-judged/1", "run": 1, "judged": {"r01": YES, "r02": YES, "r03": YES}}),
        encoding="utf-8")
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 0
    line = last_line(capsys)
    assert line["event"] == "cover_lookup_verdict" and line["verdict"] == "pass" and line["wrong_accepts"] == []
    table = (records / "rehearsal-1.md").read_text(encoding="utf-8")
    assert "Verdict: **pass**" in table and "| recent | 4 | 3 | 0 | 1 | 0 | 0 | 0 | 3 | 3 |" in table
    assert "| openlibrary_original | 4 | 3 | 3 | 0 | 1 | 0 | 1800 | 1800 |" in table
    assert "| google | 4 | 0 | 0 | 0 | 4 | 0 | - | - |" in table
    assert "covers.openlibrary.org" in table and not any(word in table for word in WORDS)


def test_a_verdict_is_refused_for_no_run_a_changed_set_and_unreadable_judgments(tmp_path: Path,
                                                                             capsys: pytest.CaptureFixture) -> None:
    _, _, records, _ = rehearse(tmp_path, Sites({original(1): cover_bytes()}))
    capsys.readouterr()
    assert main(["verdict", "--run", "7", "--records", str(records)]) == 2
    assert last_line(capsys)["reason"] == "no_run"
    for text in ("not json", json.dumps({"schema": "cover-lookup-rehearsal-judged/1", "run": 2, "judged": {}}),
                 json.dumps({"schema": "cover-lookup-rehearsal-judged/1", "run": 1, "judged": {"r01": {"right_book": 1}}}),
                 json.dumps({"schema": "x", "run": 1, "judged": {}}), json.dumps([1])):
        (records / "rehearsal-1-judged.json").write_text(text, encoding="utf-8")
        assert main(["verdict", "--run", "1", "--records", str(records)]) == 3
        assert last_line(capsys)["reason"] == "bad_judgments"
    (records / "rehearsal-1-judged.json").unlink()
    marks = {**MARKS, "recent_found_right_and_actual_at_least": 1}
    write_set(records, marks=marks)                         # the marks were changed after the run
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
    assert last_line(capsys)["reason"] == "changed:set"


def test_a_run_is_judged_only_by_the_code_that_made_it(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    sites = Sites({original(1): cover_bytes(), original(2): cover_bytes(seed=2), original(3): cover_bytes(seed=3)})
    _, _, records, _ = rehearse(tmp_path, sites)
    capsys.readouterr()
    judged = {"schema": "cover-lookup-rehearsal-judged/1", "run": 1, "judged": {"r01": YES, "r02": YES, "r03": YES}}
    (records / "rehearsal-1-judged.json").write_text(json.dumps(judged), encoding="utf-8-sig")
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 0, "a byte order mark is no fault"
    assert last_line(capsys)["verdict"] == "pass"
    written = (records / "rehearsal-1.md").read_bytes()
    path = records / "rehearsal-1.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    for name in cover_lookup.TOOLS:
        changed = {**record, "code_sha256": {**record["code_sha256"], name: "0" * 64}}
        path.write_text(json.dumps(changed), encoding="utf-8")
        assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
        assert last_line(capsys) == {"event": "cover_lookup_refused", "reason": "changed:code", "exit_code": 2}
    path.write_text(json.dumps({key: value for key, value in record.items() if key != "code_sha256"}), encoding="utf-8")
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 2
    assert last_line(capsys)["reason"] == "changed:code", "a record that names no code was made by none we know"
    assert (records / "rehearsal-1.md").read_bytes() == written, "the tables written before stand"


def damaged_records() -> dict[str, object]:
    sound = record_of(GOOD_RUN)
    first = sound["queries"][0]

    def with_first(**fields: object) -> dict:
        return {**sound, "queries": [{**first, **fields}, *sound["queries"][1:]]}

    return {
        "not json": "not json",
        "a list": [1],
        "another schema": {**sound, "schema": "x"},
        "no queries": {key: value for key, value in sound.items() if key != "queries"},
        "queries are text": {**sound, "queries": "text"},
        "a query without a code": {**sound, "queries": [{key: value for key, value in first.items() if key != "code"},
                                                        *sound["queries"][1:]]},
        "a code that is a number": with_first(code=7),
        "a query without an id": {**sound, "queries": [{key: value for key, value in first.items() if key != "id"},
                                                       *sound["queries"][1:]]},
        "a kind that is none": with_first(kind="other"),
        "tries are text": with_first(tries="text"),
        "tries are a number": with_first(tries=7),
        "a try by no route": with_first(tries=[{"route": "elsewhere", "status": "answered", "picture": "ok", "size": None}]),
        "a size of one side": with_first(tries=[{"route": "google", "status": "answered", "picture": "ok", "size": [9]}]),
        "no nonsense query": {**sound, "queries": [one for one in sound["queries"] if one["kind"] != "nonsense"]},
        "hosts are text": {**sound, "hosts": "openlibrary.org"},
        "a host that is a number": {**sound, "hosts": [7]},
        "no run": {key: value for key, value in sound.items() if key != "run"},
    }


@pytest.mark.parametrize("name", sorted(damaged_records()))
def test_a_damaged_record_is_not_a_missing_run(tmp_path: Path, capsys: pytest.CaptureFixture, name: str) -> None:
    records = tmp_path / "records"
    write_set(records)
    damaged = damaged_records()[name]
    (records / "rehearsal-1.json").write_text(damaged if isinstance(damaged, str) else json.dumps(damaged),
                                              encoding="utf-8")
    assert main(["verdict", "--run", "1", "--records", str(records)]) == 3
    assert last_line(capsys) == {"event": "cover_lookup_refused", "reason": "bad_run", "exit_code": 3}
    assert not (records / "rehearsal-1.md").exists()


def test_the_tool_runs_as_a_script_and_says_what_it_writes(tmp_path: Path) -> None:
    def script(*arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(TOOLS / "cover_lookup.py"), *arguments], capture_output=True,
                              text=True, encoding="utf-8", timeout=120, check=False)

    write_set(tmp_path / "records")
    gone = script("verdict", "--run", "7", "--records", str(tmp_path / "records"))
    assert gone.returncode == 2
    assert json.loads(gone.stdout) == {"event": "cover_lookup_refused", "reason": "no_run", "exit_code": 2}
    wrong = script("rehearse", "--title", "A Real Title")
    assert wrong.returncode == 3 and json.loads(wrong.stdout)["reason"] == "usage"
    assert "A Real Title" not in wrong.stdout + wrong.stderr
    shown = script("--help")
    assert shown.returncode == 0
    for words in ("rehearsal-N-judged.json", "cover-lookup-rehearsal-judged/1", "right_book", "actual_cover",
                  "page-NN.png", "rehearsal-N.md", "real book sites"):
        assert words in shown.stdout, words
