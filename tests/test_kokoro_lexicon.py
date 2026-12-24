"""EB-509: a pronunciation lexicon for any Kokoro audiobook, and a check that needs no voice model.

A lexicon entry rewrites sounds, not letters, so it also hits every other word that sounds the
same: to espeak "can't" is "Kant". In a series whose scripts avoid such words that does no harm.
In an ordinary book it did: 156 wrong hits in 23 books, most of them "can't". The guard under
test lets an entry act on a piece of text only when the piece holds its word as often as its sound.

The stand-in tokenizer spells each word as its own sound, with "can't" and "Kant" alike.
"""
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import kokoro_lexicon as lx  # noqa: E402
import kokoro_synth as ks  # noqa: E402

SHARED = REPO / "config" / "kokoro_lexicon.json"
SR = 24000
SOUNDS = {"can't": "kænt", "kant": "kænt", "plato": "plɑto", "plato's": "plɑtoz"}

KANT = {"word": "Kant", "say": "KAHNT", "text_pattern": r"\bKant\b",
        "phoneme_pattern": r"(?<!\S)kænt(?=[\s.,]|$)", "ipa": "kɑnt"}
PLATO = {"word": "Plato", "say": "PLAY-toh", "text_pattern": r"\bPlato\b",
         "phoneme_pattern": r"(?<!\S)plɑto(?=[\s.,]|$)", "ipa": "pleɪto"}


class FakeTokenizer:
    vocab = {ch: i for i, ch in enumerate("abcdefghijklmnopqrstuvwxyzæɑɪɛˈ .,'")}

    def phonemize(self, text, lang="en-us", norm=True):
        return re.sub(r"[a-z']+", lambda m: SOUNDS.get(m.group(0), m.group(0)), text.lower())


class FakeKokoro:
    """Keeps the sounds it is asked to speak, as Kokoro.create gets them from its own tokenizer."""

    def __init__(self):
        self.tokenizer = FakeTokenizer()
        self.spoken = []

    def create(self, text, voice, speed=1.0, lang="en-us"):
        self.spoken.append((text, self.tokenizer.phonemize(text, lang)))
        return np.full(SR // 10, 0.3, np.float32), SR


def write_lexicon(path: Path, *entries) -> Path:
    path.write_text(json.dumps({"entries": list(entries)}, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def lexicon(tmp_path) -> Path:
    return write_lexicon(tmp_path / "lexicon.json", KANT, PLATO)


@pytest.fixture
def entries(lexicon) -> list:
    return lx.load_lexicon(lexicon)


@pytest.fixture
def fake(monkeypatch):
    kokoro = FakeKokoro()
    monkeypatch.setattr(ks, "ensure_models", lambda model_dir: (Path("model"), Path("voices")))
    monkeypatch.setattr(ks, "load_kokoro", lambda *a, **k: kokoro)
    monkeypatch.setattr(ks, "load_tokenizer", FakeTokenizer)
    return kokoro


def run_main(monkeypatch, *argv) -> int:
    monkeypatch.setattr(sys, "argv", ["kokoro_synth.py", *[str(a) for a in argv]])
    return ks.main()


def book(tmp_path: Path, text: str) -> Path:
    script = tmp_path / "Book_balabolka.txt"
    script.write_text(text, encoding="utf-8")
    return script


def sounds(text: str) -> str:
    return FakeTokenizer().phonemize(text)


# ── The rewrite and its guard ───────────────────────────────────────────────

def test_a_word_gets_its_stated_sound_each_time_it_stands_there(entries):
    text = "Plato wrote, and Plato taught."
    done = lx.rewrite(text, sounds(text), entries)
    assert done.phonemes == "pleɪto wrote, and pleɪto taught."
    assert done.applied == {"Plato": 2}
    assert done.held == {}


def test_a_word_that_only_sounds_the_same_is_left_alone(entries):
    text = "I can't do that today."
    done = lx.rewrite(text, sounds(text), entries)
    assert done.phonemes == sounds(text)
    assert done.applied == {}
    assert done.held == {"Kant": 1}


def test_a_piece_with_both_words_is_left_as_espeak_reads_it(entries):
    text = "Kant says you can't know it."
    done = lx.rewrite(text, sounds(text), entries)
    assert done.phonemes == sounds(text)
    assert done.held == {"Kant": 2}


def test_a_heading_in_capitals_is_found(entries):
    text = "PLATO AND THE CAVE."
    assert lx.rewrite(text, sounds(text), entries).phonemes == "pleɪto and the cave."


def test_a_form_the_sound_pattern_misses_is_left_and_the_plain_one_mended(entries):
    text = "Plato's cave, by Plato."
    done = lx.rewrite(text, sounds(text), entries)
    assert done.phonemes == "plɑtoz cave, by pleɪto."
    assert done.applied == {"Plato": 1}


def test_applied_restores_the_tokenizer(entries):
    tokenizer = FakeTokenizer()
    with lx.applied(tokenizer, entries) as tally:
        assert tokenizer.phonemize("Plato.") == "pleɪto."
        assert tokenizer.phonemize("I can't.") == "i kænt."
    assert tokenizer.phonemize("Plato.") == "plɑto."
    assert tally.applied == {"Plato": 1}
    assert tally.held == {"Kant": 1}


def test_applied_restores_the_tokenizer_after_an_error(entries):
    tokenizer = FakeTokenizer()
    with pytest.raises(RuntimeError), lx.applied(tokenizer, entries):
        raise RuntimeError("synthesis broke off")
    assert tokenizer.phonemize("Plato.") == "plɑto."


# ── The file ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("content, says", [
    ("{not json", "JSON"),
    ("[]", "entries"),
    ('{"entries": {}}', "entries"),
    ('{"entries": ["Plato"]}', "entry 1"),
    (json.dumps({"entries": [{k: v for k, v in PLATO.items() if k != "ipa"}]}), "ipa"),
    (json.dumps({"entries": [{**PLATO, "ipa": ""}]}), "ipa"),
    (json.dumps({"entries": [{**PLATO, "text_pattern": "(Plato"}]}), "text_pattern"),
    (json.dumps({"entries": [{**PLATO, "phoneme_pattern": "[pl"}]}), "phoneme_pattern"),
    (json.dumps({"entries": [PLATO, PLATO]}), "twice"),
])
def test_a_faulty_lexicon_is_refused_with_its_fault(tmp_path, content, says):
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(lx.LexiconError, match=says):
        lx.load_lexicon(path)


def test_a_missing_lexicon_is_refused(tmp_path):
    with pytest.raises(lx.LexiconError, match="not found"):
        lx.load_lexicon(tmp_path / "none.json")


def test_a_sound_the_model_does_not_know_is_refused(tmp_path):
    path = write_lexicon(tmp_path / "x.json", {**PLATO, "ipa": "pl§to"})
    with pytest.raises(lx.LexiconError, match="§"):
        lx.require_known_sounds(lx.load_lexicon(path), FakeTokenizer.vocab)


# ── Rendering ───────────────────────────────────────────────────────────────

TEXT = "\n\n".join(["FIRST HEADING", "Plato wrote it.", "I can't go on.", "SECOND HEADING", "Kant read it."])


def test_without_a_lexicon_the_voice_gets_what_it_got_before(fake, monkeypatch, tmp_path):
    assert run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out") == 0
    assert [s for _, s in fake.spoken] == [sounds(t) for t, _ in fake.spoken]


def test_a_render_with_a_lexicon_speaks_the_stated_sounds(fake, monkeypatch, tmp_path, lexicon):
    assert run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out",
                    "--lexicon", lexicon) == 0
    said = [s for _, s in fake.spoken]
    assert "pleɪto wrote it." in said
    assert "i kænt go on." in said
    assert "kɑnt read it." in said


def test_a_lexicon_does_not_move_the_cuts(fake, monkeypatch, tmp_path):
    """Pieces are planned on the sounds before the rewrites, so a book is cut alike with and without."""
    longer = write_lexicon(tmp_path / "long.json", {**PLATO, "ipa": "pleɪto" * 5})
    script = book(tmp_path, "\n\n".join(["HEADING ONE", " ".join(["Plato wrote the whole of it down again."] * 24)]))
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "a") == 0
    plain = [t for t, _ in fake.spoken]
    fake.spoken.clear()
    run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "b", "--lexicon", longer)
    assert [t for t, _ in fake.spoken] == plain


def test_a_rewrite_that_makes_a_piece_too_long_fails_the_render(fake, monkeypatch, tmp_path, caplog):
    longer = write_lexicon(tmp_path / "long.json", {**PLATO, "ipa": "pleɪto" * 100})
    assert run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out",
                    "--lexicon", longer) == 1
    assert "too long" in caplog.text


def test_the_log_of_a_render_counts_what_was_changed_and_held_back(fake, monkeypatch, tmp_path, lexicon, caplog):
    caplog.set_level("INFO")
    run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out", "--lexicon", lexicon)
    line = next(r.getMessage() for r in caplog.records if "lexicon rewrites applied" in r.getMessage())
    assert "'Plato': 1" in line and "'Kant': 1" in line
    assert any("held back" in r.getMessage() for r in caplog.records)


def test_a_piece_at_the_length_where_the_library_cuts_it_is_too_long(fake, monkeypatch, tmp_path, caplog):
    """Kokoro._split_phonemes cuts from 509 sounds on when the last is a full stop, not only above 510."""
    padded = write_lexicon(tmp_path / "pad.json", {**PLATO, "ipa": "p" * (509 - len(" wrote it."))})
    assert run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out",
                    "--lexicon", padded) == 1
    assert "too long" in caplog.text


def test_a_chapter_with_a_piece_too_long_is_not_kept_as_done(fake, monkeypatch, tmp_path, caplog):
    """The same command again would otherwise resume it, end with 0 and never name the fault."""
    padded = write_lexicon(tmp_path / "pad.json", {**PLATO, "ipa": "p" * 600})
    render = ("--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out", "--lexicon", padded, "--stitch")
    monkeypatch.setattr(ks, "stitch_to_m4b", lambda *a: pytest.fail("a book with a fault must not be put together"))
    for _ in range(2):
        caplog.clear()
        assert run_main(monkeypatch, *render) == 1
        assert "too long" in caplog.text


@pytest.mark.parametrize("phonemes", [
    "", "a", "a" * 508, "a" * 509, "a" * 508 + ".", "a" * 700, "ab, " * 126, "ab, " * 130,
    '"no," sɛd hiː. ' * 30, '"no," sɛd hiː. ' * 34, '"no!" ' * 85, "a. " + "b" * 507, "b" * 507 + " a."])
def test_the_count_of_the_librarys_own_cuts(phonemes):
    kokoro_onnx = pytest.importorskip("kokoro_onnx")
    assert ks.library_cuts(phonemes) == len(kokoro_onnx.Kokoro._split_phonemes(None, phonemes))


def test_another_lexicon_does_not_resume_the_chapters_of_the_last(fake, monkeypatch, tmp_path, lexicon):
    """A resumed book would otherwise keep the old readings in its finished chapters, without a word."""
    render = ("--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out")

    def pieces_spoken(*more) -> int:
        fake.spoken.clear()
        assert run_main(monkeypatch, *render, *more) == 0
        return len(fake.spoken)

    all_of_it = pieces_spoken()
    assert pieces_spoken() == 0                                         # resumed, as before
    assert pieces_spoken("--lexicon", lexicon) == all_of_it
    assert pieces_spoken("--lexicon", lexicon) == 0
    other = write_lexicon(tmp_path / "other.json", KANT, {**PLATO, "say": "worded in another way"})
    assert pieces_spoken("--lexicon", other) == 0                       # the same sounds: nothing to do again
    assert pieces_spoken() == all_of_it


@pytest.mark.parametrize("mode", ["--repause", "--stitch-only"])
def test_a_lexicon_is_refused_where_nothing_is_synthesized(fake, monkeypatch, tmp_path, lexicon, mode, capsys):
    with pytest.raises(SystemExit) as stop:
        run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out", mode,
                 "--lexicon", lexicon)
    assert stop.value.code == 2
    assert "--lexicon" in capsys.readouterr().err


def test_a_faulty_lexicon_stops_before_any_audio(fake, monkeypatch, tmp_path):
    assert run_main(monkeypatch, "--input", book(tmp_path, TEXT), "--output-dir", tmp_path / "out",
                    "--lexicon", tmp_path / "none.json") == 1
    assert fake.spoken == []
    assert not (tmp_path / "out").exists()


# ── --check ─────────────────────────────────────────────────────────────────

@pytest.fixture
def no_model(monkeypatch, fake):
    def refuse(*args, **kwargs):
        raise AssertionError("the check must not load or download the voice model")
    monkeypatch.setattr(ks, "ensure_models", refuse)
    monkeypatch.setattr(ks, "load_kokoro", refuse)


def test_check_passes_when_every_word_is_mended(no_model, monkeypatch, tmp_path, lexicon, capsys):
    script = book(tmp_path, "HEADING ONE\n\nPlato wrote, and Plato taught.")
    before = sorted(tmp_path.rglob("*"))
    assert run_main(monkeypatch, "--check", "--input", script, "--lexicon", lexicon) == 0
    out = capsys.readouterr().out
    assert re.search(r"ok\s+Plato\s+2 /\s+2", out)
    assert "PIECES" in out and "MISMATCH" not in out
    assert re.search(r"Plato\s+pleɪto", out)            # the list of capitalised words, as they will be said
    assert sorted(tmp_path.rglob("*")) == before        # nothing written


def test_check_names_a_word_that_was_held_back(no_model, monkeypatch, tmp_path, lexicon, capsys):
    script = book(tmp_path, "HEADING ONE\n\nKant says you can't know it.")
    assert run_main(monkeypatch, "--check", "--input", script, "--lexicon", lexicon) == 1
    out = capsys.readouterr().out
    assert re.search(r"MISMATCH\s+Kant\s+1 /\s+0", out)
    assert "Kant says you can't know it." in out        # where to look


def test_check_does_not_fault_a_sound_alike_without_the_word(no_model, monkeypatch, tmp_path, lexicon, capsys):
    script = book(tmp_path, "HEADING ONE\n\nI can't know it.")
    assert run_main(monkeypatch, "--check", "--input", script, "--lexicon", lexicon) == 0
    assert "MISMATCH" not in capsys.readouterr().out


def test_check_names_a_piece_too_long_for_the_model(no_model, monkeypatch, tmp_path, capsys):
    longer = write_lexicon(tmp_path / "long.json", {**PLATO, "ipa": "pleɪto" * 100})
    script = book(tmp_path, "HEADING ONE\n\nPlato wrote it.")
    assert run_main(monkeypatch, "--check", "--input", script, "--lexicon", longer) == 1
    assert "TOO LONG" in capsys.readouterr().out


def test_check_names_a_capital_line_that_is_no_heading(no_model, monkeypatch, tmp_path, lexicon, capsys):
    script = book(tmp_path, "HEADING ONE\n\nPlato wrote it.\n\nSELF-EVIDENT\n\nIt is plain.")
    assert run_main(monkeypatch, "--check", "--input", script, "--lexicon", lexicon) == 1
    assert "SELF-EVIDENT" in capsys.readouterr().out


def test_check_works_without_a_lexicon(no_model, monkeypatch, tmp_path, capsys):
    script = book(tmp_path, "HEADING ONE\n\nPlato wrote it.")
    assert run_main(monkeypatch, "--check", "--input", script) == 0
    assert re.search(r"Plato\s+plɑto", capsys.readouterr().out)


def test_check_faults_a_script_that_has_nothing_to_render(no_model, monkeypatch, tmp_path, capsys):
    assert run_main(monkeypatch, "--check", "--input", book(tmp_path, "ONLY A HEADING")) == 1
    assert "no chapters" in capsys.readouterr().out


def test_a_missing_library_is_named_with_the_way_to_install_it(monkeypatch, tmp_path, lexicon, caplog):
    monkeypatch.setitem(sys.modules, "kokoro_onnx", None)
    monkeypatch.setitem(sys.modules, "kokoro_onnx.tokenizer", None)
    with pytest.raises(SystemExit) as stop:
        run_main(monkeypatch, "--check", "--input", book(tmp_path, "HEADING ONE\n\nPlato wrote."), "--lexicon", lexicon)
    assert stop.value.code == 1
    assert "install-kokoro.ps1" in caplog.text


# ── --say ───────────────────────────────────────────────────────────────────

def test_say_shows_the_sounds_before_and_after_the_lexicon(no_model, monkeypatch, lexicon, capsys):
    assert run_main(monkeypatch, "--say", "Plato spoke.", "They can go.", "--lexicon", lexicon) == 0
    out = capsys.readouterr().out
    assert sounds("Plato spoke.") in out and "pleɪto spoke." in out
    assert out.count(sounds("They can go.")) == 1       # the lexicon changes nothing: said once


def test_say_names_a_word_that_was_held_back(no_model, monkeypatch, lexicon, capsys):
    assert run_main(monkeypatch, "--say", "Kant says you can't know it.", "--lexicon", lexicon) == 0
    assert "held back" in capsys.readouterr().out


def test_say_needs_no_lexicon(no_model, monkeypatch, capsys):
    assert run_main(monkeypatch, "--say", "Plato spoke.") == 0
    assert sounds("Plato spoke.") in capsys.readouterr().out


# ── The shared lexicon ──────────────────────────────────────────────────────

# Words with two readings. A series can agree to use one of them; an ordinary book uses both.
TWO_READINGS = {"advocate", "animate", "constructs", "convicts", "determinate", "inserts", "interrupt", "perfects", "permit",
                "permits", "predicate", "presents", "proceeds", "recall", "recalls", "regress", "remit", "uses"}


def test_the_shared_lexicon_loads_and_fixes_no_word_with_two_readings():
    words = {e.word for e in lx.load_lexicon(SHARED)}
    assert len(words) > 100
    assert not words & TWO_READINGS
    assert not [w for w in words if "heading" in w]     # "IT" and "US" in capitals are words of their own


PLURALS = {"Epicureans", "Manichees"}


def test_the_shared_lexicon_against_the_real_tokenizer():
    """Each entry finds its own word as espeak says it: beside a quotation mark or a bracket, before a vowel, as a possessive."""
    pytest.importorskip("kokoro_onnx")
    tokenizer = ks.load_tokenizer()
    shared = lx.load_lexicon(SHARED)
    lx.require_known_sounds(shared, tokenizer.vocab)
    silent = []
    for entry in shared:
        texts = [f"They speak of {entry.word} here.", f'He said "{entry.word}" twice.', f"One of them ({entry.word}).",
                 f"They speak of {entry.word} again."]
        if entry.word[0].isupper():
            texts.append(f"They speak of {entry.word}{chr(39) if entry.word in PLURALS else chr(39) + 's'} book.")
        for text in texts:
            done = lx.rewrite(text, tokenizer.phonemize(text, "en-us"), [entry])
            if done.applied != {entry.word: 1}:
                silent.append(text)
    assert silent == []


def shared_reading(text: str) -> tuple[str, lx.Rewrite]:
    pytest.importorskip("kokoro_onnx")
    raw = ks.load_tokenizer().phonemize(text, "en-us")
    return raw, lx.rewrite(text, raw, lx.load_lexicon(SHARED))


@pytest.mark.parametrize("text", [
    "I can't do that today.",
    "The proceeds of the sale pay for building permits.", "The convicts presents their uses.",
    "The US economy needs it.", "They used to bend iron.",
    "The Kant-Laplace theory can't explain it.", "Post-Kant thought can't return.",
    "She bought a book of job interview questions.", "An interrupt handler must be short.",
    "She was born in Birmingham, England.", "Mr. Gilson locked the shop.", "John Barth wrote it.",
    "President Aquino signed the constitution.", "Marion Davies sang.", "Judas's kiss and Judah's crown."])
def test_the_shared_lexicon_leaves_an_ordinary_sentence_alone(text):
    raw, done = shared_reading(text)
    assert done.phonemes == raw


@pytest.mark.parametrize("text", ["Kant—a man who can't rest.", "“Kant” is a name, and he can't rest.",
                                  "They read (Kant) and can't rest."])
def test_the_shared_lexicon_never_changes_cant_for_kant(text):
    """A dash, a quotation mark or a bracket beside the name must not hide it: the counts would agree by chance."""
    raw, done = shared_reading(text)
    assert "Kant" not in done.applied
    assert done.phonemes.count("kˈɑːnt") == 0


@pytest.mark.parametrize("text", ["It is not what it used to be.", "There used to be a mill here."])
def test_used_to_be_is_mended_at_the_end_of_a_sentence_too(text):
    raw, done = shared_reading(text)
    assert done.applied == {"used to be": 1}


@pytest.mark.parametrize("text, word", [
    ("They read Karl Barth again.", "Karl Barth"), ("Thomas of Aquino's book.", "of Aquino"),
    ("They read Etienne Gilson again.", "Etienne Gilson"), ("He read the Book of Job.", "Book of Job"),
    ("THE BOOK OF JOB", "Book of Job")])
def test_a_narrowed_entry_still_mends_what_it_is_for(text, word):
    raw, done = shared_reading(text)
    assert done.applied == {word: 1}
