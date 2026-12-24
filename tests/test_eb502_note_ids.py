"""EB-502: a note link leads to its own note, and no id stands twice.

Two of the older routes of the note linker broke that. The footnote blocks (Strategy 4) linked a reference to a note in
italics and set no anchor there. The notes after each chapter (Strategy 2) named an id after the first letters of the
chapter's title and the number, and gave every raised figure with a number the note with that number: dates, and the
numbers printed before the notes themselves, among them.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import extract_tts_text as ett  # noqa: E402
from test_pipeline import note_link_faults  # noqa: E402

WORDS = "abbot baker cooper dyer farmer glover hatter mason".split()


def _link(html: str) -> str:
    """The linked text, after a look at every link in it."""
    out = ett._link_endnotes(html, lambda _msg: None)
    ids = Counter(re.findall(r'\bid="([^"]+)"', out))
    assert [i for i, n in ids.items() if n > 1] == []
    assert [t for t in re.findall(r'href="#([^"]+)"', out) if t not in ids] == []
    return out


def _leads_to(out: str) -> dict[str, str]:
    """{words before a reference: words of the note it opens}, for texts written "The <who> says<sup>N</sup>" and notes
    that begin "Of the <who>"."""
    found = {}
    for m in re.finditer(r'The ([\w ]+) says<sup><a id="([^"]+)" href="#([^"]+)">(\d+)</a></sup>', out):
        note = re.search(rf'<a id="{m[3]}"></a><a href="#{m[2]}">{m[4]}\.?</a>\s*(?:<em>)?\s*Of the ([\w ]+?)[.<]', out)
        assert note, f"the note of reference {m[4]} ({m[1]}) does not lead back"
        found[m[1]] = note[1]
    return found


# ── Footnote blocks ──────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("opens, closes", [
    ("", ""), ("<em>", "</em>"), ("<strong>", "</strong>"), ("<strong><em>", "</em></strong>")])
@pytest.mark.parametrize("stop", [".", ""])
def test_a_footnote_is_found_however_it_opens(opens: str, closes: str, stop: str) -> None:
    html = "".join(
        f'<p>The {who} says<sup>{n}</sup> so.</p>\n<hr class="footnote-separator">\n<div class="footnotes">\n'
        f'<p>{opens}{n}{stop} Of the {who}.{closes}</p>\n</div>\n' for n, who in enumerate(WORDS, start=1))
    out = _link(html)
    assert _leads_to(out) == {who: who for who in WORDS}
    # The tags stay in order: bold round the number, italics behind it
    assert out.count("</a> " + ("<em>" if "<em>" in opens else "") + "Of the") == len(WORDS)
    assert out.count("<p><strong><a id=") == (len(WORDS) if "<strong>" in opens else 0)
    for tag in ("em", "strong", "a", "p"):
        assert out.count(f"<{tag}>") + out.count(f"<{tag} ") == out.count(f"</{tag}>")


# ── Notes numbered once under a "Notes" heading ──────────────────────────────────────────────
def test_a_note_cited_twice_is_opened_by_both_references() -> None:
    html = ("<h1>One</h1>\n" + "".join(f"<p>The {who} says<sup>{n}</sup> so.</p>\n" for n, who in enumerate(WORDS, 1))
            + "<p>Again the farmer<sup>5</sup> and once more.<sup>5</sup></p>\n<h1>Notes</h1>\n"
            + "".join(f"<p>{n}. Of the {who}.</p>\n" for n, who in enumerate(WORDS, start=1))
            + "<p>5. An afterword.</p>\n<p>6 Another.</p>\n")
    out = _link(html)
    assert _leads_to(out) == {who: who for who in WORDS}
    assert re.findall(r'<sup><a id="([^"]+)" href="#endnote_5">', out) == ["noteref_5", "noteref_5_2", "noteref_5_3"]
    assert "<p>5. An afterword.</p>" in out and "<p>6 Another.</p>" in out


# ── Notes after each chapter ─────────────────────────────────────────────────────────────────
def _chapter(title: str, name: str, stop: str = "", count: int = 5, first: int = 1) -> str:
    who = [f"{name} {w}" for w in WORDS[:count]]
    return (f"<h1>{title}</h1>\n" + "".join(f"<p>The {w} says<sup>{n}</sup> so.</p>\n" for n, w in enumerate(who, first))
            + "".join(f"<p>{n}{stop} Of the {w}.</p>\n" for n, w in enumerate(who, first)))


def test_notes_without_a_full_stop_after_each_chapter_are_linked() -> None:
    """What only this route knows."""
    out = _link("".join(_chapter(f"Chapter {c}", name) for c, name in enumerate(("old", "new", "last"), start=1)))
    assert _leads_to(out) == {f"{name} {w}": f"{name} {w}" for name in ("old", "new", "last") for w in WORDS[:5]}
    assert re.search(r">3</a> Of the old cooper\.", out)        # as printed: no full stop put in


def test_two_chapters_whose_titles_begin_alike_keep_their_own_notes() -> None:
    out = _link(_chapter("Introduction to the First Book", "old") + _chapter("Introduction to the Second Book", "new"))
    assert _leads_to(out) == {f"{name} {w}": f"{name} {w}" for name in ("old", "new") for w in WORDS[:5]}


def test_a_figure_that_repeats_a_reference_does_not_share_its_note() -> None:
    """A date with a raised day beside the real reference 3: one of the two at most is right, and no one can say which."""
    html = "".join(_chapter(f"Chapter {c}", name) for c, name in enumerate(("old", "new"), start=1))
    html = html.replace("<p>The old cooper says", "<p>On May<sup>3</sup> it rained.</p>\n<p>The old cooper says")
    found = _leads_to(_link(html))
    assert "old cooper" not in found
    assert found == {f"{name} {w}": f"{name} {w}" for name in ("old", "new") for w in WORDS[:5]
                     if (name, w) != ("old", "cooper")}


def test_the_numbers_before_the_notes_are_no_references() -> None:
    """Notes at the back in two shapes: a raised number for most chapters, "3. Text" for the last one.  The raised numbers
    are not references to the last chapter's notes."""
    text = "".join(f"<p>The {name} {w} says<sup>{n}</sup> so.</p>\n"
                   for name in ("old", "new", "last") for n, w in enumerate(WORDS, start=1))
    notes = "".join(f"<p><sup>{n}</sup> Of the {name} {w}. [Return]</p>\n"
                    for name in ("old", "new") for n, w in enumerate(WORDS, start=1))
    html = ("<h1>Morning</h1>\n" + text + "<h2>Notes - Volume 1</h2>\n<h3>Chapter 1</h3>\n" + notes
            + "".join(f"<p>{n}. Of the last {w}. [Return]</p>\n" for n, w in enumerate(WORDS, start=1)))
    out = _link(html)
    behind = out[out.index("Notes - Volume 1"):]
    assert "noteref_" not in re.sub(r'href="#noteref_[^"]*"', "", behind)


def test_a_paragraph_of_the_text_that_begins_with_a_number_is_no_note() -> None:
    """The notes begin at three numbers in a row."""
    html = "".join(_chapter(f"Chapter {c}", name) for c, name in enumerate(("old", "new"), start=1))
    html = html.replace("<p>The new baker says", "<p>1 Dog barked all night.</p>\n<p>The new baker says")
    html += "<h1>Chapter 3</h1>\n<p>The rain came<sup>4</sup> down.</p>\n<p>4 Men went home.</p>\n"
    out = _link(html)
    assert _leads_to(out) == {f"{name} {w}": f"{name} {w}" for name in ("old", "new") for w in WORDS[:5]}
    assert "<p>1 Dog barked all night.</p>" in out and "<p>4 Men went home.</p>" in out


def test_raised_days_and_a_numbered_list_are_no_notes() -> None:
    """A chronicle: forty raised days, and a numbered list behind them with two of the numbers."""
    days = "".join(f"<p>It was June<sup>{d}</sup> then.</p>\n" for d in [2] + [17 + n % 14 for n in range(38)] + [12])
    html = "<h1>Contents</h1>\n" + days + "".join(f"<p>{n}. The {w} came in.</p>\n" for n, w in enumerate(WORDS * 2, 1))
    assert _link(html) == html


def test_an_article_with_two_numbered_lists_is_linked_to_its_references() -> None:
    """The first references of an article, three numbered points in a box, the rest of the text, the list at the end: the
    other routes see all of it, this one only the references before the box."""
    who = [f"{a} {b}" for a in ("tall", "short", "wise") for b in WORDS][:19]
    text = [f"<p>The {w} says<sup>{n}</sup> so.</p>\n" for n, w in enumerate(who, start=1)]
    html = ("<h1>Introduction</h1>\n" + "".join(text[:10])
            + "".join(f"<p>{n}. Of the point about sound.</p>\n" for n in (1, 2, 3)) + "".join(text[10:])
            + "".join(f"<p>{n}. Of the {w}.</p>\n" for n, w in enumerate(who, start=1)))
    assert _leads_to(_link(html)) == {w: w for w in who}


# ── The check in the harness ─────────────────────────────────────────────────────────────────
def test_the_harness_sees_a_dead_link_and_an_id_used_twice() -> None:
    good = '<p>A<sup><a id="noteref_1" href="#endnote_1">1</a></sup></p><p><a id="endnote_1"></a><a href="#noteref_1">1.</a> B</p>'
    assert note_link_faults(good) == ([], [])
    assert note_link_faults(good.replace('<a id="endnote_1"></a>', "")) == (["endnote_1"], [])
    assert note_link_faults(good + '<p><a id="endnote_1"></a>C</p>') == ([], ["endnote_1"])
    # Other links are not this check's: the contents, the web, page anchors
    assert note_link_faults('<a href="#page_9">9</a><a href="https://example.org/#endnote_4">x</a>') == ([], [])
