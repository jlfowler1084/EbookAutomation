"""
EB-348 regression tests: monospace-font detection in _flush_line_group.

The detection is extract_tts_text._is_monospace_font (inline until EB-430, when these
tests mirrored it); they check the curated keyword list and the Monotype exclusion guard.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from extract_tts_text import _is_monospace_font as _is_monospace  # noqa: E402  (EB-430: the real function)


# ---------------------------------------------------------------------------
# Cases that MUST be detected as monospace
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("font_name", [
    "CourierNew",
    "ABCDEF+CourierNew",       # embedded/subset prefix
    "Courier-BoldOblique",
    "Consolas",
    "Consolas-Bold",
    "Inconsolata",
    "Menlo-Regular",
    "Monaco",
    "Anonymous Pro",
    "Anonymous Pro-Bold",
    "DejaVuSansMono",
    "DejaVuMono",
    "UbuntuMono",
    "CascadiaCode",
    "CascadiaMono",            # contains 'cascadia'
    "FiraCode",
    "Fira Mono",
    "JetBrainsMono",
    "LiberationMono",
    "Liberation Mono",
    "Andale Mono",             # contains 'andale'
    "PTMono",
    "PT Mono",
    "IBMPlexMono",
    "IBM Plex Mono",
    "SourceCodePro",
    "Source Code Pro",
    "RobotoMono",
    "Roboto Mono",
    "SpaceMono",
    "LucidaConsole",
    "Lucida Console",
    "NimbusMono",
    # EB-435: "mono" as a part of the name
    "ABCDEF+TheSansMono-SemiLight",
    "TheSansMonoCondensed-Plain",
    "FreeMono",
    "Monospace",
])
def test_detected_as_monospace(font_name):
    assert _is_monospace(font_name), f"Expected {font_name!r} to be monospace"


# ---------------------------------------------------------------------------
# Cases that MUST NOT be detected as monospace
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("font_name", [
    # Monotype foundry fonts — the core regression being fixed
    "MonotypeCorsiva",
    "ABCDEF+MonotypeCorsiva",  # embedded/subset prefix common in PDFs
    "Monotype Corsiva",
    "MonotypeSorts",
    "MonotypeOldStyle",
    # EB-435: display faces with "mono" in the name
    "Monoton",
    "Monofett",
    # Other non-monospace serif/script fonts
    "TimesNewRoman",
    "Arial",
    "Helvetica",
    "Georgia",
    "Palatino",
    "GaramondPremrPro",
    "MinionPro",
    "CenturySchoolbook",
    # Empty / missing
    "",
])
def test_not_detected_as_monospace(font_name):
    assert not _is_monospace(font_name), f"Expected {font_name!r} NOT to be monospace"
