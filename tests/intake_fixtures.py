"""Fixtures for the EB-402 intake tests: a made-up library with every kind of top-level folder.

Built on ``pilot_fixtures``. Everything is invented and lives under ``tmp_path``.
"""
from __future__ import annotations

from pathlib import Path

from pilot_fixtures import SENTINEL, World, make_world, put  # noqa: F401  (re-exported for the tests)

from book_filer.pathsafe import sanitize_component

LEGACY = ("Old Novels", "Misc Reading")
UNDERSCORE = "_scratch_verify"


def make_intake_world(tmp_path: Path) -> World:
    """Review pile, inbox with a subfolder, two legacy folders, the twelve sections, the operational
    folders, an excluded folder and one underscore folder that is none of those."""
    world = make_world(tmp_path)
    for section, subs in world.taxonomy.sections.items():
        (world.lib / sanitize_component(section) / sanitize_component(subs[0])).mkdir(parents=True, exist_ok=True)
    (world.lib / "_Inbox" / "BookFinder").mkdir()
    for name in LEGACY:
        (world.lib / name).mkdir()
    (world.lib / "Audio_Books").mkdir()
    (world.lib / UNDERSCORE).mkdir()
    (tmp_path / "docs").mkdir()
    return world
