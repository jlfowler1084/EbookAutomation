"""EB-402 Unit 4: a card for every named, readable row, made by the local model (a scripted one here)."""
from __future__ import annotations

import ast
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from intake_fixtures import LEGACY, SENTINEL, make_intake_world, put  # noqa: E402
from test_book_intake_run import ModelClient, TextProbe  # noqa: E402

import book_intake as cli  # noqa: E402
from book_filer import intake_assess as assess  # noqa: E402
from book_filer import intake_registry as reg  # noqa: E402
from book_filer import pilot_key as pk  # noqa: E402
from book_filer import pilot_run as pr  # noqa: E402
from book_filer.taxonomy import load_taxonomy  # noqa: E402
from book_filer.textprobe import STATUS_UNREADABLE, Limits, ProbeResult  # noqa: E402
from pilot_fixtures import NOW, identity, names, snapshot  # noqa: E402

FP = identity().fingerprint


@pytest.fixture(autouse=True)
def socket_guard(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("real network access attempted in a unit test")

    for target, name in ((socket.socket, "connect"), (socket, "getaddrinfo"), (socket, "create_connection")):
        monkeypatch.setattr(target, name, _boom)


def registry(tmp_path, review="show", downloads="show", fingerprint=FP) -> Path:
    parts = pk.build_surface(load_taxonomy(), taxonomy_path=None, limits=Limits())
    path = tmp_path / "measured.json"
    path.write_text(json.dumps({"schema": 1, "sets": [{
        "surface": parts, "surface_digest": reg.surface_digest(parts), "fingerprint": fingerprint,
        "date": "2026-12-12", "decisions": {"review": review, "downloads": downloads},
        "design_digest": "d" * 64, "key_digest": "k" * 64}]}), encoding="utf-8")
    return path


class Probe(TextProbe):
    """``limit`` names are over the reader's limit."""

    def __init__(self, unreadable=(), limit=()):
        super().__init__(unreadable=unreadable)
        self.limit = limit

    def __call__(self, path, limits=None, error_log=None):
        if any(x in Path(path).name for x in self.limit):
            return ProbeResult(status=STATUS_UNREADABLE, category="limit", reason="x")
        return super().__call__(path, limits, error_log)


def world_with(tmp_path, *files):
    w = make_intake_world(tmp_path)
    for rel in files:
        put(w.lib / rel)
    w.registry = registry(tmp_path)
    return w


def go(w, *argv, client=None, probe=None, registry_path=None):
    return cli.main(
        ["--settings", str(w.settings), "--registry", str(registry_path or w.registry), *argv],
        client_factory=lambda cfg: client or ModelClient(), ignore_check=lambda p: True, now=lambda: NOW,
        probe=probe or Probe(),
    )


def set_folders(w):
    return sorted((w.work / "review" / assess.SETS_DIR).glob("*"))


def set_states(w):
    (folder,) = set_folders(w)
    return pr.all_states(folder / "state")


def asked(client):
    return [u.split("file name: ")[1].splitlines()[0] for _, u in client.calls]


THREE = ("_Needs_Review/Alpha Title By Somebody.pdf", "_Inbox/Bravo Title By Somebody.epub",
         "Old Novels/Charlie Title By Somebody.pdf")


def test_three_rows_give_three_cards_and_a_second_run_asks_nothing(tmp_path, capsys):
    w = world_with(tmp_path, *THREE)
    first = ModelClient()
    assert go(w, "assess", client=first) == 0
    assert len(first.calls) == 3
    (folder,) = set_folders(w)
    assert len(list(folder.glob("answers/*/*.json"))) == 3
    assert json.loads((folder / assess.SET_FILE).read_text(encoding="utf-8"))["fingerprint"] == FP
    second = ModelClient()
    assert go(w, "assess", client=second) == 0
    assert second.calls == []


def test_inbox_rows_are_asked_first(tmp_path):
    w = world_with(tmp_path, *THREE)
    client = ModelClient()
    assert go(w, "assess", client=client) == 0
    assert [n.split()[0] for n in asked(client)] == ["Bravo", "Alpha", "Charlie"]


def test_nothing_is_written_into_a_pilot_store_in_the_same_working_root(tmp_path):
    w = world_with(tmp_path, *THREE)
    put(w.work / "answers" / "ab" / "pilot.json")
    put(w.work / "trial" / "sets" / "x" / "set.json")
    before = snapshot(w.work)
    assert go(w, "assess") == 0
    after = snapshot(w.work)
    assert all(after[k] == v for k, v in before.items())
    assert all(Path(k).parts[0] == "review" for k in set(after) - set(before))


def test_rows_with_no_readable_text_or_an_unread_format_or_an_opaque_name(tmp_path):
    w = world_with(tmp_path, "_Needs_Review/Blank Title By Somebody.pdf", "_Needs_Review/Huge Title By Somebody.pdf",
                   "_Needs_Review/Kindle Title By Somebody.mobi", "_Needs_Review/scan0001.pdf")
    client = ModelClient()
    assert go(w, "assess", client=client, probe=Probe(unreadable=("Blank",), limit=("Huge",))) == 0
    assert client.calls == []
    assert sorted(s["state"] for s in set_states(w).values()) == [pr.ST_LIMIT, pr.ST_NO_TEXT]


def test_a_row_with_a_card_is_not_asked_under_another_set(tmp_path):
    w = world_with(tmp_path, *THREE)
    assert go(w, "assess") == 0
    other = ModelClient(identity("Weights-B.gguf"))
    put(w.review / "Delta Title By Somebody.pdf")
    assert go(w, "assess", "--ask-unmeasured", client=other) == 0
    assert [n.split()[0] for n in asked(other)] == ["Delta"]


def test_a_row_whose_only_card_is_withheld_is_asked_again(tmp_path):
    w = world_with(tmp_path, *THREE)
    assert go(w, "assess") == 0
    w.registry = registry(tmp_path, "do not show", "do not show")  # the first build is now withheld
    other = ModelClient(identity("Weights-B.gguf"))
    assert go(w, "assess", "--ask-unmeasured", client=other) == 0
    assert len(other.calls) == 3


def test_an_unregistered_set_asks_nothing_and_names_what_differs(tmp_path, capsys):
    w = world_with(tmp_path, *THREE)
    client = ModelClient(identity("Weights-B.gguf"))
    assert go(w, "assess", client=client) == 1
    assert client.calls == [] and client.canary_calls == [] and not set_folders(w)
    assert "differs=build" in capsys.readouterr().out
    assert go(w, "assess", "--ask-unmeasured", client=client) == 0
    assert len(set_states(w)) == 3


def test_a_set_registered_do_not_show_is_never_asked(tmp_path):
    w = world_with(tmp_path, *THREE)
    client = ModelClient()
    path = registry(tmp_path, "do not show", "show")
    assert go(w, "assess", "--ask-unmeasured", client=client, registry_path=path) == 1
    assert client.calls == [] and client.canary_calls == []


def test_inbox_rows_are_not_asked_when_they_would_be_withheld(tmp_path):
    w = world_with(tmp_path, *THREE)
    client = ModelClient()
    assert go(w, "assess", client=client, registry_path=registry(tmp_path, "show", "do not show")) == 0
    assert [n.split()[0] for n in asked(client)] == ["Alpha", "Charlie"]


def test_a_failed_opening_check_asks_no_row_and_stores_nothing(tmp_path):
    w = world_with(tmp_path, *THREE)
    client = ModelClient(canary_mode="invalid")
    assert go(w, "assess", client=client) == 2
    assert client.calls == []
    (folder,) = set_folders(w)
    assert not list(folder.glob("answers/*/*.json")) and not pr.all_states(folder / "state")


def test_a_server_that_stops_answering_leaves_the_rest_for_the_next_run(tmp_path):
    w = world_with(tmp_path, *THREE)
    assert go(w, "assess", client=ModelClient(outage_after=1)) == 2
    again = ModelClient()
    assert go(w, "assess", client=again) == 0
    assert len(again.calls) == 2
    assert {s["state"] for s in set_states(w).values()} == {pr.ST_ASSESSED}


def test_an_identity_change_stops_the_run_and_stores_nothing_for_that_row(tmp_path):
    w = world_with(tmp_path, *THREE)
    assert go(w, "assess", client=ModelClient(swap_at=2)) == 2
    (folder,) = set_folders(w)
    assert len(list(folder.glob("answers/*/*.json"))) == 1


def test_an_unknown_identity_asks_nothing(tmp_path):
    w = world_with(tmp_path, *THREE)
    client = ModelClient(identity(known=False))
    assert go(w, "assess", client=client) == 2
    assert client.calls == [] and not set_folders(w)


def test_a_file_changed_after_listing_gets_no_card(tmp_path):
    w = world_with(tmp_path, THREE[0])
    ctx_rows = cli.Context(cli.build_parser().parse_args(["--settings", str(w.settings), "status"]),
                           client_factory=lambda cfg: ModelClient(), ignore_check=lambda p: True, console=None,
                           now=lambda: NOW).rows().rows
    put(w.lib / THREE[0], b"different bytes now")
    result = assess.assess(
        ctx_rows, review_dir=w.work / "review", entries=reg.load_registry(w.registry),
        surface=pk.build_surface(load_taxonomy(), taxonomy_path=None, limits=Limits()), ident=identity(),
        client=ModelClient(), taxonomy=load_taxonomy(), limits=Limits(), probe=Probe(), ignore_check=lambda p: True,
        forbidden_roots=[w.lib],
    )
    assert result.report.counts[pr.ST_CHANGED] == 1
    assert not list((w.work / "review").glob("sets/*/answers/*/*.json"))


def test_the_library_is_unchanged_and_the_console_names_nothing(tmp_path, capsys):
    w = world_with(tmp_path, f"_Needs_Review/{SENTINEL} Alpha Title By Somebody.pdf",
                   f"{LEGACY[0]}/{SENTINEL} Bravo Title By Somebody.epub")
    before = snapshot(w.lib), names(w.lib)
    assert go(w, "assess") == 0
    assert (snapshot(w.lib), names(w.lib)) == before

    class Boom(ModelClient):
        def complete(self, *a, **k):
            if "CANARYMARK" in a[1]:
                return super().complete(*a, **k)
            raise RuntimeError(f"boom {SENTINEL}")

    put(w.review / f"{SENTINEL} Echo Title By Somebody.pdf")
    assert go(w, "assess", client=Boom()) == 3
    seen = capsys.readouterr()
    assert SENTINEL not in seen.out + seen.err and "Lighthouse" not in seen.out + seen.err


def test_the_module_imports_no_cloud_provider():
    tree = ast.parse(Path(assess.__file__).read_text(encoding="utf-8"))
    imported = {n.name for x in ast.walk(tree) if isinstance(x, ast.Import) for n in x.names}
    imported |= {x.module or "" for x in ast.walk(tree) if isinstance(x, ast.ImportFrom)}
    assert not [m for m in imported if any(w in m for w in ("anthropic", "openai", "gemini", "google", "llm_providers"))]
