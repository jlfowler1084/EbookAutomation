"""EB-515: the clean-up pass takes a stray space before a punctuation mark, but not the space before a word or a figure
that itself begins with a full stop (".NET", "the .psd1 file", "a .22"), nor the one before "!=". The text is invented."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import fix_engine  # noqa: E402


def _cleaned(text: str) -> str:
    return fix_engine.fix_whitespace(text, lambda message: None)[0]


@pytest.mark.parametrize("text", [
    "Using .NET at the mill", "<p>The .NET mill</p>", '<h2 id="x">Using .NET</h2>', "With the shell, .NET is near",
    "a \u201craw\u201d .NET object", "the last parameter. .NET is next", "Electronic .PDF",         # a name in capitals
    "the .psd1 file", "<p>The .psrc file</p>", "ends in .txt", "your .psm1 and .psd1 files", "the \u201cmain\u201d .psm1",
    "inside .ps1 and .psm1 files", "add your .gitignore", "rm -rf .git",                             # an ending of files
    "a .22 rifle", "for his .45", "a level of .05", "p \u00bc .010", "a mounted .50-caliber gun",        # a figure
    "if a != b", "( var != None )",
])
def test_the_space_before_a_word_or_a_figure_with_a_stop_of_its_own_stays(text):
    assert _cleaned(text) == text


@pytest.mark.parametrize(("text", "clean"), [
    ("the mill .", "the mill."), ("the mill . Then", "the mill. Then"), ("bread , cheese ; wine : all", "bread, cheese; wine: all"),
    ("Really ? Yes !", "Really? Yes!"), ("<em>the mill</em> .", "<em>the mill</em>."), ("the mill   .", "the mill."),
    ("Running hello_world .py", "Running hello_world.py"), ("Modifying base .html", "Modifying base.html"),
    ("Using json .dump()", "Using json.dump()"), ("www .mill.example", "www.mill.example"),
    ("unittest .TestCase", "unittest.TestCase"), ("1 .26", "1.26"),
    ("see <sup>2</sup> .2-10", "see <sup>2</sup>.2-10"), ("the N .Y. mill", "the N.Y. mill"),
    ("the mill . . .NET", "the mill...NET"), ("Mills ........ .44", "Mills.........44"),
])
def test_a_stray_space_before_a_mark_goes_as_before(text, clean):
    assert _cleaned(text) == clean


def test_the_count_says_what_was_changed():
    assert fix_engine.fix_whitespace("Using .NET .", lambda message: None) == ("Using .NET.", 1)
    assert fix_engine.fix_whitespace("Using .NET", lambda message: None) == ("Using .NET", 0)
