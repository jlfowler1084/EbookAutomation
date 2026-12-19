"""EB-415: a Kokoro audiobook must keep its pauses.

kokoro-onnx trims the silence off both ends of every piece it synthesizes, and
tools/kokoro_synth.py used to join pieces and chapters with nothing between them, so a
heading followed the last word of the previous section after about a tenth of a second.

These tests never load the model. A stand-in synthesizer returns a steady tone with short
quiet edges, as a trimmed Kokoro piece has. Every silent stretch in a written WAV is then
a join, so the pauses are measured from the audio itself, not from the tool's own record.
"""
import json
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import kokoro_synth as ks  # noqa: E402

SR = 24000
FRAME_MS = 10
FLOOR_DB = -45.0
LEAD_MS, TRAIL_MS = 40, 60      # the quiet a trimmed piece still has at its two ends


# ── Stand-ins and measurement ───────────────────────────────────────────────

class FakeTokenizer:
    """One phoneme per character."""

    def phonemize(self, text, lang="en-us", norm=True):
        return text


class FakeKokoro:
    """Returns one steady tone per piece: no silence inside a piece, a little at its ends."""

    def __init__(self):
        self.tokenizer = FakeTokenizer()
        self.texts = []

    def create(self, text, voice, speed=1.0, lang="en-us"):
        self.texts.append(text)
        voiced = SR * 30 * max(1, len(text.split())) // 1000        # 30 ms a word
        tone = 0.3 * np.sin(2 * np.pi * 220 * np.arange(voiced) / SR)
        quiet = lambda ms: np.zeros(SR * ms // 1000)                # noqa: E731
        return np.concatenate([quiet(LEAD_MS), tone, quiet(TRAIL_MS)]).astype(np.float32), SR


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (1, 2, SR)
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").astype(np.float64) / 32768.0


def silences(x: np.ndarray) -> list:
    """[(leading?, trailing?, ms), ...]: every run of silent 10 ms frames, in order."""
    n = SR * FRAME_MS // 1000
    m = len(x) // n
    rms = np.sqrt((x[: m * n].reshape(m, n) ** 2).mean(axis=1))
    quiet = 20 * np.log10(np.maximum(rms, 1e-7)) < FLOOR_DB
    runs, start = [], None
    for i, q in enumerate(list(quiet) + [False]):
        if q and start is None:
            start = i
        elif not q and start is not None:
            runs.append((start == 0, i == m, (i - start) * FRAME_MS))
            start = None
    return runs


def silences_ms(x: np.ndarray) -> list:
    """Lengths in ms of every silent run in x, edges included, in order."""
    return [ms for _, _, ms in silences(x)]


def burst(lead_ms=40, body_ms=500, trail_ms=70) -> np.ndarray:
    """One synthesized piece of a fixed shape: a tone with the short quiet edges the library leaves."""
    t = np.arange(int(SR * body_ms / 1000))
    tone = (0.1 * np.sin(2 * np.pi * 220 * t / SR)).astype(np.float32)
    return np.concatenate([np.zeros(int(SR * lead_ms / 1000), np.float32), tone,
                           np.zeros(int(SR * trail_ms / 1000), np.float32)])


def make_chapter(tmp_path: Path, name: str, kinds: list, first: bool, last: bool, pauses=None) -> Path:
    wav = tmp_path / name
    ks.write_chapter(wav, [(kind, burst()) for kind in kinds], SR, first, last, pauses or dict(ks.PAUSE_DEFAULTS))
    return wav


def gaps(path: Path) -> dict:
    """{'lead': ms, 'inner': [ms, ...], 'tail': ms} for one chapter WAV."""
    runs = silences(read_wav(path))
    return {
        "lead": next((ms for first, _, ms in runs if first), 0),
        "tail": next((ms for _, last, ms in runs if last), 0),
        "inner": [ms for first, last, ms in runs if not first and not last],
    }


def near(found_ms: int, target_ms: int, under: int = 20) -> bool:
    """The tool pads up to its target. A 10 ms grid loses up to one frame at each end of a
    silence, and a pause that spans two WAVs (under=30) is read on two grids."""
    return target_ms - under <= found_ms <= target_ms + 30


SENTENCE = "The quick brown fox jumps over the lazy dog near the quiet river bank today."   # 76 characters
LONG_PARA = " ".join([SENTENCE] * 8)                                                       # over one 400-phoneme piece
BOOK = "\n\n".join([
    "FIRST HEADING",
    "A short opening paragraph.",
    "A second short paragraph, with a clause.",
    "SECOND HEADING",
    LONG_PARA,
    "THIRD HEADING",
    "The last paragraph of the book.",
])


@pytest.fixture
def fake(monkeypatch):
    kokoro = FakeKokoro()
    monkeypatch.setattr(ks, "ensure_models", lambda model_dir: (Path("model"), Path("voices")))
    monkeypatch.setattr(ks, "load_kokoro", lambda *a, **k: kokoro)
    return kokoro


def run_main(monkeypatch, *argv) -> int:
    monkeypatch.setattr(sys, "argv", ["kokoro_synth.py", *[str(a) for a in argv]])
    return ks.main()


def render(monkeypatch, tmp_path: Path, text: str = BOOK, *extra) -> Path:
    script = tmp_path / "Book_balabolka.txt"
    script.write_text(text, encoding="utf-8")
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "out", *extra) == 0
    return tmp_path / "out" / "Book"


# ── The measurement itself must be able to fail ─────────────────────────────

def test_the_measurement_finds_the_old_fault():
    """Pieces joined with nothing between them, as the tool used to: the pause is a tenth of a second."""
    kokoro = FakeKokoro()
    old_way = np.concatenate([kokoro.create(t, "v")[0] for t in ("End of one section.", "NEXT HEADING. It begins.")])
    runs = silences(old_way.astype(np.float64))
    inner = [ms for first, last, ms in runs if not first and not last]
    assert inner == [LEAD_MS + TRAIL_MS]
    assert not near(inner[0], ks.PAUSE_DEFAULTS["before_heading_ms"])


# ── Planning the pieces ─────────────────────────────────────────────────────

def test_the_heading_is_a_piece_of_its_own():
    pieces = ks.plan_chapter("A HEADING", "First paragraph.\n\nSecond paragraph.", len)
    assert pieces == [("heading", "A HEADING."), ("para", "First paragraph."), ("para", "Second paragraph.")]


def test_front_matter_has_no_spoken_heading():
    assert ks.plan_chapter("FRONT MATTER", "Some opening words.", len) == [("para", "Some opening words.")]


def test_a_long_paragraph_is_cut_at_sentence_ends():
    pieces = ks.plan_chapter("FRONT MATTER", LONG_PARA, len)
    assert [kind for kind, _ in pieces] == ["para", "sentence"]
    assert all(len(text) <= ks.PLAN_BUDGET["paragraph"] for _, text in pieces)
    assert all(text.endswith(".") for _, text in pieces)


def test_a_sentence_too_long_for_the_model_is_cut_at_clauses_and_then_at_words():
    clause = "word " * 30 + "end,"
    sentence = " ".join([clause] * 3) + " " + "tail " * 120 + "stop."
    pieces = ks.plan_chapter("FRONT MATTER", sentence, len)
    kinds = [kind for kind, _ in pieces]
    assert kinds[0] == "para" and "clause" in kinds and "word" in kinds
    assert all(len(text) <= ks.PLAN_BUDGET["paragraph"] for _, text in pieces)


@pytest.mark.parametrize("plan", sorted(ks.PLAN_BUDGET))
def test_no_piece_is_over_the_model_limit_and_no_word_is_lost(plan):
    body = "\n\n".join([LONG_PARA, "Short one.", "no punctuation " * 200, LONG_PARA + " " + LONG_PARA])
    pieces = ks.plan_chapter("FRONT MATTER", body, len, plan=plan)
    assert max(len(text) for _, text in pieces) <= ks.PLAN_BUDGET[plan] < ks.MODEL_PHONEME_LIMIT
    assert " ".join(text for _, text in pieces).split() == body.split()


def test_the_long_plan_packs_sentences_across_paragraphs():
    body = "One short paragraph.\n\nAnother short paragraph.\n\nA third."
    assert ks.plan_chapter("FRONT MATTER", body, len, plan="long") == [
        ("para", "One short paragraph. Another short paragraph. A third.")]
    assert len(ks.plan_chapter("FRONT MATTER", body, len, plan="paragraph")) == 3


def test_line_breaks_inside_a_paragraph_are_flattened():
    assert ks.plan_chapter("T", "One line.\nSame paragraph.", len)[1] == ("para", "One line. Same paragraph.")


def test_the_long_plan_fills_each_piece_to_the_budget():
    body = "Aaaa bbbb cccc. Dddd eeee ffff.\n\nGggg hhhh iiii. Jjjj kkkk llll.\n\nMmmm nnnn oooo."
    assert ks.plan_chapter("TITLE", body, len, budget=50, plan="long") == [
        ("heading", "TITLE."),
        ("para", "Aaaa bbbb cccc. Dddd eeee ffff. Gggg hhhh iiii."),
        ("sentence", "Jjjj kkkk llll. Mmmm nnnn oooo.")]


def test_packing_never_exceeds_the_budget_and_keeps_the_order():
    lengths = [120, 80, 200, 40, 40, 300, 10, 150]
    groups = ks._pack(lengths, 320)
    assert [i for g in groups for i in g] == list(range(len(lengths)))
    assert all(sum(lengths[i] for i in g) + len(g) - 1 <= 320 for g in groups)


def test_packing_makes_one_group_when_everything_fits():
    assert ks._pack([100, 100, 100], 460) == [[0, 1, 2]]


def test_packing_balances_instead_of_leaving_a_stub():
    assert ks._pack([200, 200, 50], 420) == [[0], [1, 2]]                    # filling to the budget gives [200, 200] + [50]
    assert ks._pack([200, 200, 50], 420, balanced=False) == [[0, 1], [2]]


def test_sapi_tags_never_reach_the_model():
    body = '<voice required="Name=X">Spoken words.</voice> <silence msec="500"/> More words.'
    assert ks.plan_chapter("FRONT MATTER", body, len) == [("para", "Spoken words. More words.")]


# ── Assembling one chapter ──────────────────────────────────────────────────

def test_a_chapter_has_the_stated_pause_at_every_kind_of_join(tmp_path):
    p = ks.PAUSE_DEFAULTS
    wav = make_chapter(tmp_path, "chapter_001.wav", ["heading", "para", "sentence", "para"], first=False, last=False)
    assert silences_ms(read_wav(wav)) == [p["chapter_lead_ms"], p["after_heading_ms"], p["sentence_ms"],
                                          p["paragraph_ms"], p["before_heading_ms"] - p["chapter_lead_ms"]]


def test_the_pause_before_a_heading_is_the_tail_of_one_chapter_plus_the_lead_of_the_next(tmp_path):
    p = ks.PAUSE_DEFAULTS
    a = read_wav(make_chapter(tmp_path, "chapter_000.wav", ["heading", "para"], first=True, last=False))
    b = read_wav(make_chapter(tmp_path, "chapter_001.wav", ["heading", "para"], first=False, last=True))
    assert silences_ms(np.concatenate([a, b])) == [p["module_lead_ms"], p["after_heading_ms"], p["before_heading_ms"],
                                                   p["after_heading_ms"], p["module_tail_ms"]]


def test_clause_and_word_joins_get_no_long_pause(tmp_path):
    wav = make_chapter(tmp_path, "chapter_001.wav", ["heading", "para", "clause", "word"], first=False, last=False)
    runs = silences_ms(read_wav(wav))
    assert runs[2] == ks.PAUSE_DEFAULTS["clause_ms"]
    assert runs[3] == 40 + 70                   # nothing added: only the quiet edges of the two pieces


def test_the_record_describes_the_wav_exactly(tmp_path):
    wav = make_chapter(tmp_path, "chapter_001.wav", ["heading", "para", "para"], first=False, last=False)
    side = ks.read_sidecar(wav)
    assert [piece["kind"] for piece in side["pieces"]] == ["heading", "para", "para"]
    assert len(side["pads"]) == len(side["pieces"]) + 1
    assert sum(side["pads"]) + sum(piece["samples"] for piece in side["pieces"]) == len(read_wav(wav))


# ── The pauses in the audio of a whole book ─────────────────────────────────

def test_a_rendered_book_has_its_stated_pauses(monkeypatch, tmp_path, fake):
    wav_dir = render(monkeypatch, tmp_path)
    p = ks.PAUSE_DEFAULTS
    one, two, three = (gaps(wav_dir / f"chapter_{i:03d}.wav") for i in range(3))

    assert near(one["lead"], p["module_lead_ms"])                                  # the book begins
    assert [near(g, t) for g, t in zip(one["inner"], [p["after_heading_ms"], p["paragraph_ms"]])] == [True, True]
    assert len(one["inner"]) == 2

    assert near(one["tail"] + two["lead"], p["before_heading_ms"], under=30)       # section -> next heading
    assert near(two["lead"], p["chapter_lead_ms"])                                 # a chapter marker sits just before its heading
    assert [near(g, t) for g, t in zip(two["inner"], [p["after_heading_ms"], p["sentence_ms"]])] == [True, True]
    assert len(two["inner"]) == 2

    assert near(two["tail"] + three["lead"], p["before_heading_ms"], under=30)
    assert near(three["tail"], p["module_tail_ms"])                                # the book ends


def test_every_piece_given_to_the_model_fits_it(monkeypatch, tmp_path, fake):
    render(monkeypatch, tmp_path)
    assert fake.texts[0] == "FIRST HEADING."
    assert max(len(t) for t in fake.texts) <= ks.PLAN_BUDGET[ks.DEFAULT_PLAN]
    spoken = " ".join(fake.texts).split()
    assert spoken == BOOK.replace("HEADING", "HEADING.").split()


def test_the_long_plan_keeps_the_heading_pauses(monkeypatch, tmp_path, fake):
    wav_dir = render(monkeypatch, tmp_path, BOOK, "--plan", "long")
    p = ks.PAUSE_DEFAULTS
    one, two = gaps(wav_dir / "chapter_000.wav"), gaps(wav_dir / "chapter_001.wav")
    assert [near(g, t) for g, t in zip(one["inner"], [p["after_heading_ms"]])] == [True]
    assert len(one["inner"]) == 1                                                  # the two paragraphs are one piece
    assert near(one["tail"] + two["lead"], p["before_heading_ms"], under=30)


def test_a_pauses_file_changes_the_amounts(monkeypatch, tmp_path, fake):
    pauses = tmp_path / "pauses.json"
    pauses.write_text(json.dumps({"before_heading_ms": 2400, "paragraph_ms": 1000}), encoding="utf-8")
    wav_dir = render(monkeypatch, tmp_path, BOOK, "--pauses", pauses)
    one, two = gaps(wav_dir / "chapter_000.wav"), gaps(wav_dir / "chapter_001.wav")
    assert near(one["tail"] + two["lead"], 2400, under=30)
    assert near(one["inner"][1], 1000)
    assert near(one["inner"][0], ks.PAUSE_DEFAULTS["after_heading_ms"])            # not named in the file: unchanged


@pytest.mark.parametrize("content", [
    {"paragraf_ms": 700},                                   # unknown setting
    {"paragraph_ms": 700.5},                                # not a whole number
    {"paragraph_ms": True},
    {"paragraph_ms": -1},
    {"before_heading_ms": 100, "chapter_lead_ms": 200},     # the lead is part of the pause before a heading
])
def test_a_bad_pauses_file_is_refused(tmp_path, content):
    path = tmp_path / "pauses.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(ValueError):
        ks.load_pauses(path)


def test_a_bad_pauses_file_stops_the_run_before_any_synthesis(monkeypatch, tmp_path, fake):
    script = tmp_path / "Book_balabolka.txt"
    script.write_text(BOOK, encoding="utf-8")
    pauses = tmp_path / "pauses.json"
    pauses.write_text('{"paragraf_ms": 700}', encoding="utf-8")
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "out", "--pauses", pauses) == 1
    assert fake.texts == []


def test_a_missing_pauses_file_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ks.load_pauses(tmp_path / "no_such_file.json")


def test_no_pauses_file_gives_the_defaults():
    assert ks.load_pauses(None) == ks.PAUSE_DEFAULTS
    assert ks.load_pauses(None) is not ks.PAUSE_DEFAULTS


# ── A quiet edge is judged strictly ─────────────────────────────────────────

def faint_tail_piece() -> np.ndarray:
    """Speech, 85 ms of quiet, one faint 10 ms sound at -44 dBFS lying across two frames, 85 ms of quiet.

    Five real joins had this shape (2026-12-18): on the piece's own frame grid the faint
    sound is split in two and each half is under the floor; on a grid shifted by 5 ms it
    is one frame over the floor.
    """
    n = SR // 100
    faint = (10 ** (-44 / 20) * np.where(np.arange(n) % 2, -1.0, 1.0)).astype(np.float32)
    return np.concatenate([burst(lead_ms=20, body_ms=300, trail_ms=85), faint, np.zeros(int(SR * 0.085), np.float32)])


def frame_grid_edges(x: np.ndarray, sr: int) -> tuple:
    """The rule the first full render used: whole 10 ms frames counted from the start of the piece."""
    n = sr // 100
    m = len(x) // n
    y = x[: m * n].astype(np.float64)
    if np.issubdtype(x.dtype, np.integer):
        y /= 32768.0
    quiet = np.sqrt((y.reshape(m, n) ** 2).mean(axis=1)) < 10 ** (FLOOR_DB / 20)
    return int(np.argmax(~quiet)) * 10, int(np.argmax(~quiet[::-1])) * 10


def least_silence_at_join(wav: Path, join_index: int) -> int:
    """The shortest silent run any 10 ms frame grid finds around one join of a chapter WAV, in ms."""
    x = read_wav(wav)
    side = ks.read_sidecar(wav)
    middle = sum(side["pads"][:join_index]) + sum(piece["samples"] for piece in side["pieces"][:join_index])
    middle += side["pads"][join_index] // 2
    n = SR // 100
    least = None
    for shift in range(0, n, 24):
        y = x[shift:]
        m = len(y) // n
        quiet = np.sqrt((y[: m * n].reshape(m, n) ** 2).mean(axis=1)) < 10 ** (FLOOR_DB / 20)
        a = b = (middle - shift) // n
        if not quiet[a]:
            return 0
        while a > 0 and quiet[a - 1]:
            a -= 1
        while b < m - 1 and quiet[b + 1]:
            b += 1
        run = (b - a + 1) * 10
        least = run if least is None else min(least, run)
    return least


def test_a_faint_sound_near_the_end_counts_as_sound_wherever_the_frames_fall():
    lead, trail = ks.edge_ms(faint_tail_piece(), SR)
    assert lead == 20
    assert 85 <= trail < 100           # the frame-grid rule said 180: it took the faint sound for silence
    assert frame_grid_edges(faint_tail_piece(), SR)[1] == 180


def test_plain_edges_are_measured_exactly():
    assert ks.edge_ms(burst(lead_ms=40, trail_ms=70), SR) == (40, 70)
    assert ks.edge_ms(burst(lead_ms=33, trail_ms=57), SR) == (33, 57)


def test_no_frame_grid_finds_less_silence_at_a_join_than_was_set(tmp_path):
    wav = tmp_path / "chapter_001.wav"
    pieces = [("heading", burst()), ("para", faint_tail_piece()), ("sentence", burst())]
    ks.write_chapter(wav, pieces, SR, False, False, dict(ks.PAUSE_DEFAULTS))
    assert least_silence_at_join(wav, 2) >= ks.PAUSE_DEFAULTS["sentence_ms"] - 20


def test_silence_alone_is_quiet_from_end_to_end():
    assert ks.edge_ms(np.zeros(SR, dtype=np.float32), SR) == (1000, 1000)


# ── Changing the pauses of a rendered book ──────────────────────────────────

def test_repause_changes_the_pauses_without_synthesizing(monkeypatch, tmp_path, fake):
    wav_dir = render(monkeypatch, tmp_path)
    synthesized = len(fake.texts)
    before = [read_wav(wav_dir / f"chapter_{i:03d}.wav") for i in range(3)]

    pauses = tmp_path / "pauses.json"
    pauses.write_text(json.dumps({"before_heading_ms": 2400, "paragraph_ms": 1000}), encoding="utf-8")
    script = tmp_path / "Book_balabolka.txt"
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "out", "--repause", "--pauses", pauses) == 0

    assert len(fake.texts) == synthesized
    one, two = gaps(wav_dir / "chapter_000.wav"), gaps(wav_dir / "chapter_001.wav")
    assert near(one["tail"] + two["lead"], 2400, under=30)
    assert near(one["inner"][1], 1000)
    for i, old in enumerate(before):                              # the speech itself is untouched
        new = read_wav(wav_dir / f"chapter_{i:03d}.wav")
        assert np.array_equal(old[old != 0], new[new != 0])


def test_repause_with_the_same_settings_changes_nothing(tmp_path):
    wav = make_chapter(tmp_path, "chapter_001.wav", ["heading", "para", "sentence", "para"], first=False, last=False)
    before = wav.read_bytes()
    ks.repause_chapter(wav, first=False, last=False, pauses=dict(ks.PAUSE_DEFAULTS))
    assert wav.read_bytes() == before


def test_repause_applies_new_settings_and_keeps_the_speech(tmp_path):
    wav = make_chapter(tmp_path, "chapter_001.wav", ["heading", "para", "sentence", "para"], first=False, last=False)
    x0 = read_wav(wav)
    new = dict(ks.PAUSE_DEFAULTS, before_heading_ms=2000, paragraph_ms=500, after_heading_ms=1000)
    ks.repause_chapter(wav, first=False, last=False, pauses=new)
    x1 = read_wav(wav)
    assert silences_ms(x1) == [new["chapter_lead_ms"], 1000, new["sentence_ms"], 500, 2000 - new["chapter_lead_ms"]]
    assert np.array_equal(x0[x0 != 0], x1[x1 != 0])     # every non-silent sample survives, in order


def test_repause_measures_the_edges_again(tmp_path, monkeypatch):
    """A chapter rendered under the frame-grid rule is put right by a repause alone."""
    wav = tmp_path / "chapter_001.wav"
    target = ks.PAUSE_DEFAULTS["sentence_ms"]
    pieces = [("heading", burst()), ("para", faint_tail_piece()), ("sentence", burst())]
    monkeypatch.setattr(ks, "edge_ms", frame_grid_edges)
    ks.write_chapter(wav, pieces, SR, False, False, dict(ks.PAUSE_DEFAULTS))
    monkeypatch.undo()
    assert ks.read_sidecar(wav)["pieces"][1]["trail_ms"] == 180
    assert least_silence_at_join(wav, 2) < target - 20              # the fault, as a checker saw it
    x0 = read_wav(wav)
    ks.repause_chapter(wav, first=False, last=False, pauses=dict(ks.PAUSE_DEFAULTS))
    x1 = read_wav(wav)
    assert ks.read_sidecar(wav)["pieces"][1]["trail_ms"] < 100
    assert least_silence_at_join(wav, 2) >= target - 20
    assert np.array_equal(x0[x0 != 0], x1[x1 != 0])


def test_repause_refuses_a_wav_that_does_not_match_its_record(monkeypatch, tmp_path, fake):
    wav_dir = render(monkeypatch, tmp_path)
    wav = wav_dir / "chapter_001.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(np.zeros(SR, dtype="<i2").tobytes())
    with pytest.raises(ValueError):
        ks.repause_chapter(wav, False, False, ks.load_pauses(None))

    # The whole book is checked before any chapter is rewritten: the sound chapters keep their old pauses.
    first_chapter = (wav_dir / "chapter_000.wav").read_bytes()
    pauses = tmp_path / "pauses.json"
    pauses.write_text(json.dumps({"paragraph_ms": 1000}), encoding="utf-8")
    script = tmp_path / "Book_balabolka.txt"
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "out", "--repause", "--pauses", pauses) == 1
    assert (wav_dir / "chapter_000.wav").read_bytes() == first_chapter


# ── Resuming ────────────────────────────────────────────────────────────────

def test_a_finished_chapter_is_not_synthesized_again(monkeypatch, tmp_path, fake):
    render(monkeypatch, tmp_path)
    synthesized = len(fake.texts)
    render(monkeypatch, tmp_path)
    assert len(fake.texts) == synthesized


def test_a_chapter_rendered_before_the_fix_is_synthesized_again(monkeypatch, tmp_path, fake):
    """Its WAV has no record of its pieces, so it has no stated pauses either."""
    wav_dir = render(monkeypatch, tmp_path)
    (wav_dir / "chapter_001.pieces.json").unlink()
    synthesized = len(fake.texts)
    render(monkeypatch, tmp_path)
    assert len(fake.texts) > synthesized
    assert (wav_dir / "chapter_001.pieces.json").exists()


# ── Failures ────────────────────────────────────────────────────────────────

def test_a_chapter_that_fails_fails_the_run_and_leaves_no_wav(monkeypatch, tmp_path, fake):
    create = fake.create

    def failing(text, voice, speed=1.0, lang="en-us"):
        if "SECOND" in text:
            raise RuntimeError("the model refused")
        return create(text, voice, speed, lang)

    fake.create = failing
    script = tmp_path / "Book_balabolka.txt"
    script.write_text(BOOK, encoding="utf-8")
    assert run_main(monkeypatch, "--input", script, "--output-dir", tmp_path / "out") == 1
    wav_dir = tmp_path / "out" / "Book"
    assert [(wav_dir / f"chapter_{i:03d}.wav").exists() for i in range(3)] == [True, False, True]


def test_a_piece_the_library_rejects_is_halved_and_still_spoken(monkeypatch, tmp_path, fake):
    """kokoro-onnx 0.5.0 raises IndexError at exactly its phoneme limit; the piece is retried in halves."""
    create = fake.create

    def picky(text, voice, speed=1.0, lang="en-us"):
        if len(text.split()) > 6:
            fake.texts.append(None)
            raise IndexError("index 510 is out of bounds")
        return create(text, voice, speed, lang)

    fake.create = picky
    text = "ONLY HEADING\n\nOne two three four five six seven eight nine ten eleven twelve thirteen."
    wav_dir = render(monkeypatch, tmp_path, text)
    spoken = " ".join(t for t in fake.texts if t).split()
    assert spoken == "ONLY HEADING. One two three four five six seven eight nine ten eleven twelve thirteen.".split()
    assert (wav_dir / "chapter_000.wav").exists()
