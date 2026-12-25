#!/usr/bin/env python3
"""
Kokoro TTS synthesizer for EbookAutomation pipeline.

Reads a _balabolka.txt file, splits on ALL-CAPS chapter headings, synthesizes
each chapter via Kokoro ONNX, and optionally stitches to a chaptered M4B.

Pauses (EB-415). kokoro-onnx trims the silence off both ends of every piece it
synthesizes. Joined as they come, the pieces run together: a heading follows the last
word of the section before it after about a tenth of a second, as if it were part of
the same sentence. So the heading and the text under it are synthesized as separate
pieces, each small enough that the library never splits one, and a stated amount of
silence goes at every join. The amounts are PAUSE_DEFAULTS; --pauses FILE overrides
them. Do not join pieces or chapters any other way, and judge a pause by measuring the
audio, never from the text.

Piece plans (--plan). Kokoro reads faster as a piece nears the model's 510-phoneme
limit: about 7% faster at 500 phonemes than at 300, and evenly below about 400.
  paragraph  every paragraph is its own piece (the default). The pace is even and
             paragraph breaks get paragraph_ms.
  long       sentences are packed across paragraphs up to the limit. About 5% faster;
             a paragraph break gets only the voice's own sentence pause.

Each chapter WAV gets a record of its pieces (chapter_NNN.pieces.json), so --repause can
change the pauses of a rendered book without synthesizing anything again.

Pronunciation (EB-509). --lexicon FILE mends words the voice says wrongly; the top of
tools/kokoro_lexicon.py explains the file and its guard. The text is cut into pieces on the
sounds before the lexicon, so a book is cut alike with and without one. --check says what a
lexicon does to a script, in seconds, without the voice model and without writing anything.

Usage:
    py -3.12 tools/kokoro_synth.py --input output/balabolka-txt/MyBook_balabolka.txt --output-dir output/audiobooks
    py -3.12 tools/kokoro_synth.py --input output/balabolka-txt/MyBook_balabolka.txt --output-dir output/audiobooks --stitch
    py -3.12 tools/kokoro_synth.py --list-voices
    py -3.12 tools/kokoro_synth.py --input ... --stitch-only   # stitch existing WAVs without re-synthesizing
    py -3.12 tools/kokoro_synth.py --input ... --pauses my_pauses.json --plan long
    py -3.12 tools/kokoro_synth.py --input ... --repause --pauses my_pauses.json --stitch
    py -3.12 tools/kokoro_synth.py --input ... --check --lexicon config/kokoro_lexicon.json
    py -3.12 tools/kokoro_synth.py --say "the uses of adversity" --lexicon config/kokoro_lexicon.json
    py -3.12 tools/kokoro_synth.py --input ... --output-dir ... --stitch --lexicon config/kokoro_lexicon.json
"""

import argparse
import json
import logging
import math
import re
import subprocess
import sys
import wave
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import NoReturn

import numpy as np

import batch_limits
import kokoro_lexicon as lx

log = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────

# Matches SAPI XML voice/silence/rate tags emitted by extract_tts_text.py
_SAPI_TAG_RE = re.compile(
    r'<voice[^>]*>|</voice>'
    r'|<silence\s+msec="\d+"\s*/?>'
    r'|<rate[^>]*>|</rate>',
    re.IGNORECASE,
)

DEFAULT_VOICE    = "af_heart"
DEFAULT_SPEED    = 1.0
DEFAULT_MODEL_DIR = Path(__file__).resolve().parent / "kokoro-models"
_PROGRESS_SUFFIX  = ".kokoro_progress.json"

# Direct download URLs — kokoro-onnx v0.5.0+ uses v1.0 model files
_MODEL_URL  = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
_VOICES_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
_MODEL_FILE  = "kokoro-v1.0.onnx"
_VOICES_FILE = "voices-v1.0.bin"

# Silence, in milliseconds, between the last sound of one piece and the first of the next.
# "module" is one input file: a book, or one module of a series.
PAUSE_DEFAULTS = {
    "module_lead_ms": 300,      # before the first word of the file
    "chapter_lead_ms": 200,     # at the start of every later chapter WAV; part of before_heading_ms
    "before_heading_ms": 1500,  # last word of a section -> the next heading
    "after_heading_ms": 800,    # a heading -> the first sentence under it
    "paragraph_ms": 700,        # between paragraphs
    "sentence_ms": 450,         # between two pieces of one paragraph (the voice's own sentence pause is about 410)
    "clause_ms": 150,           # inside a sentence, only when one sentence is too long for the model
    "module_tail_ms": 1200,     # after the last word of the file
}
_JOIN_PAUSE = {"para": "paragraph_ms", "sentence": "sentence_ms", "clause": "clause_ms"}   # "word": nothing added

MODEL_PHONEME_LIMIT = 510    # kokoro-onnx splits (and trims) anything longer
DEFAULT_PLAN = "paragraph"
# Phonemes per piece. "long" fills pieces close to the limit, with a margin for callers that
# rewrite phonemes after they are counted. "paragraph" stays where the pace is even.
PLAN_BUDGET = {"long": 490, "paragraph": 400}
FLOOR_DB = -45.0                 # a 10 ms frame quieter than this counts as silence
EDGE_FLOOR_DB = FLOOR_DB - 1.0   # the rule for a piece's own quiet edges: 1 dB stricter, see edge_ms
FRAME_MS = 10
_SIDECAR_SUFFIX = ".pieces.json"


# ── Chapter splitting ──────────────────────────────────────────────────────────

def _is_chapter_heading(line: str) -> bool:
    """True if line is an ALL-CAPS chapter heading (mirrors format_output() logic)."""
    if not line or len(line) > 120:
        return False
    if line != line.upper():
        return False
    alpha = [w for w in line.split() if len(w) >= 2 and w.isalpha()]
    return bool(alpha)


def split_into_chapters(text: str) -> list:
    """Split text into [(title, body), ...] on ALL-CAPS heading boundaries."""
    paragraphs = text.split("\n\n")
    chapters = []
    current_title = "FRONT MATTER"
    current_body: list = []

    for para in paragraphs:
        stripped = para.strip()
        if _is_chapter_heading(stripped):
            if current_body:
                chapters.append((current_title, "\n\n".join(current_body)))
            current_title = stripped
            current_body = []
        else:
            if stripped:
                current_body.append(stripped)

    if current_body:
        chapters.append((current_title, "\n\n".join(current_body)))

    return chapters


def strip_sapi_tags(text: str) -> str:
    """Remove SAPI XML voice/silence/rate tags so Kokoro receives plain text."""
    return _SAPI_TAG_RE.sub(" ", text).strip()


# ── Model management ────────────────────────────────────────────────────────────

def _download_file(url: str, dest: Path) -> None:
    """Download a file with progress logging using urllib."""
    import urllib.request
    log.info("Downloading %s ...", dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)

    def _progress(count, block, total):
        if total > 0 and count % 100 == 0:
            pct = min(100, count * block * 100 // total)
            log.info("  %s: %d%%", dest.name, pct)

    urllib.request.urlretrieve(url, dest, reporthook=_progress)
    log.info("  Saved: %s (%.1f MB)", dest, dest.stat().st_size / 1_048_576)


def ensure_models(model_dir: Path) -> tuple:
    """Ensure model files exist, downloading if necessary. Returns (model_path, voices_path)."""
    model_path  = model_dir / _MODEL_FILE
    voices_path = model_dir / _VOICES_FILE

    if not model_path.exists():
        _download_file(_MODEL_URL, model_path)
    if not voices_path.exists():
        _download_file(_VOICES_URL, voices_path)

    return model_path, voices_path


# ── Synthesis ──────────────────────────────────────────────────────────────────

def _exit_without_library() -> NoReturn:
    log.error(
        "kokoro-onnx not installed.\n"
        "Run: scripts\\install-kokoro.ps1  (or: py -3.12 -m pip install kokoro-onnx soundfile)"
    )
    sys.exit(1)


def load_kokoro(model_path: Path, voices_path: Path, device: str = "auto"):
    """Load Kokoro model.

    kokoro-onnx v0.5.0+ manages GPU detection internally via onnxruntime-gpu
    presence; passing providers= to the constructor is no longer supported.
    The --device flag now sets ONNX_PROVIDER env var for cpu/gpu override.
    """
    try:
        from kokoro_onnx import Kokoro
    except ImportError:
        _exit_without_library()

    import os
    if device == "gpu":
        os.environ["ONNX_PROVIDER"] = "CUDAExecutionProvider"
        log.info("Kokoro: forcing GPU via ONNX_PROVIDER=CUDAExecutionProvider")
    elif device == "cpu":
        os.environ["ONNX_PROVIDER"] = "CPUExecutionProvider"
        log.info("Kokoro: forcing CPU via ONNX_PROVIDER=CPUExecutionProvider")
    else:
        # auto: clear any prior forced provider; kokoro picks GPU if onnxruntime-gpu installed
        os.environ.pop("ONNX_PROVIDER", None)
        try:
            import onnxruntime as ort
            available = ort.get_available_providers()
            if "CUDAExecutionProvider" in available:
                log.info("Kokoro: GPU detected (CUDAExecutionProvider available)")
            else:
                log.info("Kokoro: CPU only (CUDAExecutionProvider not available)")
        except Exception:
            pass

    return Kokoro(str(model_path), str(voices_path))


def load_tokenizer():
    """Kokoro's own tokenizer without the voice model: enough to say how a text will sound."""
    try:
        from kokoro_onnx.tokenizer import Tokenizer
    except ImportError:
        _exit_without_library()
    return Tokenizer()


def library_cuts(phonemes: str) -> int:
    """How many pieces Kokoro._split_phonemes makes of these sounds. It trims each one, so its joins have no pause.

    Counted as the library counts, because the length does not tell: it adds a space after a
    punctuation mark, also before a closing quotation mark, and it cuts 509 sounds already.
    """
    cuts, piece = 0, ""
    for part in re.split(r"([.,!?;])", phonemes):
        part = part.strip()
        if not part:
            continue
        if len(piece) + len(part) + 1 >= MODEL_PHONEME_LIMIT:
            cuts, piece = cuts + 1, part
        else:
            piece += part if part in ".,!?;" or not piece else " " + part
    return cuts + bool(piece)


# Kokoro's ONNX model has a 510-phoneme hard limit (~100-150 English words).
# A chapter is planned as pieces under that limit, cut at sentence boundaries where it can be.
_SENT_SPLIT_RE   = re.compile(r'(?<=[.!?])\s+')
_CLAUSE_SPLIT_RE = re.compile(r'(?<=[;,:])\s+')


def phoneme_counter(kokoro):
    """measure(text) -> how many phonemes the model is given for text. Cached."""
    phonemize = kokoro.tokenizer.phonemize
    cache: dict = {}

    def measure(text: str) -> int:
        if text not in cache:
            cache[text] = len(phonemize(text, "en-us"))
        return cache[text]

    return measure


def _pack(lengths: list, budget: int, balanced: bool = True) -> list:
    """Group consecutive items so that no group exceeds budget.

    Returns lists of indices. Joining two items costs one more (the space between them).
    balanced=True makes the groups as even as it can; False fills each group to the budget.
    """
    total = sum(lengths) + max(0, len(lengths) - 1)
    k = max(1, math.ceil(total / budget)) if balanced else 1
    target = total / k
    groups, cur, cur_len = [], [], 0
    for i, n in enumerate(lengths):
        add = n + (1 if cur else 0)
        if cur and (cur_len + add > budget or (len(groups) < k - 1 and cur_len + add / 2 > target)):
            groups.append(cur)
            cur, cur_len, add = [], 0, n
        cur.append(i)
        cur_len += add
    if cur:
        groups.append(cur)
    return groups


def _halve(text: str, measure, budget: int) -> list:
    """Split text at the middle word until every part fits the budget."""
    words = text.split()
    if measure(text) <= budget or len(words) < 2:
        return [text]
    mid = len(words) // 2
    return _halve(" ".join(words[:mid]), measure, budget) + _halve(" ".join(words[mid:]), measure, budget)


def _units(para: str, measure, budget: int) -> list:
    """[(kind of join before it, text, length), ...]: sentences, or smaller only when a sentence is too long."""
    units = []
    for sentence in _SENT_SPLIT_RE.split(para):
        sentence = sentence.strip()
        if not sentence:
            continue
        if measure(sentence) <= budget:
            units.append(("sentence", sentence, measure(sentence)))
            continue
        join = "sentence"
        for clause in _CLAUSE_SPLIT_RE.split(sentence):
            clause = clause.strip()
            if not clause:
                continue
            for part in _halve(clause, measure, budget):
                units.append((join, part, measure(part)))
                join = "word"
            join = "clause"
    return units


def plan_chapter(title: str, body: str, measure, budget: int = 0, plan: str = DEFAULT_PLAN) -> list:
    """[(kind, text), ...]: the pieces the model is asked for, in order.

    kind says how a piece joins the one before it: "heading" (the spoken title, always its
    own piece), "para" (starts a paragraph, or the body in the long plan), "sentence"
    (follows a sentence end), "clause" or "word" (continues a sentence too long for the
    model). measure(text) is its phoneme count. budget 0 means the plan's own budget.
    """
    budget = budget or PLAN_BUDGET[plan]
    pieces = []
    if title != "FRONT MATTER":
        pieces.append(("heading", f"{title}."))
    paras = [" ".join(strip_sapi_tags(p).split()) for p in body.split("\n\n")]
    paras = [p for p in paras if p]
    if plan == "paragraph":
        runs = [(_units(p, measure, budget), True) for p in paras]
    else:
        runs = [([u for p in paras for u in _units(p, measure, budget)], False)] if paras else []
    for units, balanced in runs:
        for gi, group in enumerate(_pack([u[2] for u in units], budget, balanced)):
            kind = "para" if gi == 0 else units[group[0]][0]
            pieces.append((kind, " ".join(units[i][1] for i in group)))
    return pieces


# ── Pauses ─────────────────────────────────────────────────────────────────────

def load_pauses(path) -> dict:
    """PAUSE_DEFAULTS, overridden by the JSON file at path (None: the defaults alone)."""
    pauses = dict(PAUSE_DEFAULTS)
    if path is None:
        return pauses
    path = Path(path)
    if not path.exists():
        raise ValueError(f"pauses file not found: {path}")
    settings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(settings, dict):
        raise ValueError(f"{path.name}: expected an object of pause settings")
    for key, value in settings.items():
        if key not in PAUSE_DEFAULTS:
            raise ValueError(f"{path.name}: unknown pause setting {key!r}; known: {sorted(PAUSE_DEFAULTS)}")
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{path.name}: {key} must be a whole number of milliseconds, got {value!r}")
        pauses[key] = value
    if pauses["before_heading_ms"] < pauses["chapter_lead_ms"]:
        raise ValueError(f"{path.name}: before_heading_ms must be at least chapter_lead_ms")
    return pauses


def edge_ms(x: np.ndarray, sr: int) -> tuple:
    """(leading ms, trailing ms) of silence left at the two ends of one piece, rounded down.

    Strict on purpose. An edge is silent only as far as no 10 ms window reaches
    EDGE_FLOOR_DB, wherever the window starts. A checker that lays its own 10 ms grid over
    the finished WAV can then never find less silence at a join than was set here. Counting
    whole frames from the start of the piece is not enough: a faint sound that lies across
    two of those frames is under the floor in both, and over it on a grid 5 ms along.
    """
    n = sr * FRAME_MS // 1000
    if len(x) < n:
        return 0, 0
    y = x.astype(np.float64)
    if np.issubdtype(x.dtype, np.integer):
        y /= 32768.0
    energy = np.concatenate([[0.0], np.cumsum(y * y)])
    loud = np.flatnonzero((energy[n:] - energy[:-n]) / n >= 10 ** (EDGE_FLOOR_DB / 10))   # by window start
    if len(loud) == 0:
        whole = len(x) * 1000 // sr
        return whole, whole
    # Before the first loud window ends, and after the last one starts, every window is quiet.
    return int((loud[0] + n - 1) * 1000 // sr), int((len(x) - loud[-1] - 1) * 1000 // sr)


def compute_pads(meta: list, sr: int, first: bool, last: bool, pauses: dict) -> list:
    """Samples of silence to put before each piece, and one more after the last piece.

    Each join is padded up to its target, counting the quiet edges the pieces already
    have. The long pause before a heading is split: most of it ends this chapter's WAV
    and chapter_lead_ms starts the next, so a chapter marker lands just before its heading.
    """
    def samples(ms):
        return int(round(max(0, ms) * sr / 1000))

    pads = []
    for j, piece in enumerate(meta):
        if j == 0:
            target = pauses["module_lead_ms"] if first else pauses["chapter_lead_ms"]
            have = piece["lead_ms"]
        else:
            prev = meta[j - 1]
            if prev["kind"] == "heading":
                target = pauses["after_heading_ms"]
            else:
                target = pauses[_JOIN_PAUSE[piece["kind"]]] if piece["kind"] in _JOIN_PAUSE else 0
            have = prev["trail_ms"] + piece["lead_ms"]
        pads.append(samples(target - have))
    tail = pauses["module_tail_ms"] if last else pauses["before_heading_ms"] - pauses["chapter_lead_ms"]
    pads.append(samples(tail - meta[-1]["trail_ms"]))
    return pads


def _sidecar_path(wav_path: Path) -> Path:
    return wav_path.with_suffix(_SIDECAR_SUFFIX)


def read_sidecar(wav_path: Path) -> dict:
    """The record of one chapter WAV: its pieces, the silence before each, and the pauses asked for."""
    return json.loads(_sidecar_path(wav_path).read_text(encoding="utf-8"))


def _write_pcm16(wav_path: Path, samples: np.ndarray, sr: int) -> None:
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.astype("<i2", copy=False).tobytes())


def _read_pcm16(wav_path: Path) -> tuple:
    with wave.open(str(wav_path), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise ValueError(f"{wav_path.name} is not 16-bit mono")
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2"), wf.getframerate()


def _write_wav_and_sidecar(wav_path: Path, pcm: list, meta: list, sr: int, first: bool, last: bool, pauses: dict) -> list:
    pads = compute_pads(meta, sr, first, last, pauses)
    parts = []
    for pad, piece in zip(pads, pcm):
        parts += [np.zeros(pad, np.int16), piece]
    parts.append(np.zeros(pads[-1], np.int16))
    _write_pcm16(wav_path, np.concatenate(parts), sr)
    side = {"sr": sr, "first": first, "last": last, "pauses": pauses, "pieces": meta, "pads": pads}
    _sidecar_path(wav_path).write_text(json.dumps(side, indent=1), encoding="utf-8", newline="\n")
    return pads


def write_chapter(wav_path: Path, pieces: list, sr: int, first: bool, last: bool, pauses: dict) -> list:
    """Write one chapter WAV from [(kind, float audio), ...] with the stated pauses, plus its sidecar.

    Returns the silence put before each piece and after the last, in samples.
    """
    meta, pcm = [], []
    for kind, audio in pieces:
        lead, trail = edge_ms(audio, sr)
        meta.append({"kind": kind, "samples": int(len(audio)), "lead_ms": lead, "trail_ms": trail})
        pcm.append(np.round(np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16))
    return _write_wav_and_sidecar(wav_path, pcm, meta, sr, first, last, pauses)


def _checked_sidecar(wav_path: Path) -> dict:
    """The chapter's sidecar, or ValueError when the WAV is not the one it describes."""
    side = read_sidecar(wav_path)
    expected = sum(side["pads"]) + sum(piece["samples"] for piece in side["pieces"])
    with wave.open(str(wav_path), "rb") as wf:
        found, sr = wf.getnframes(), wf.getframerate()
    if sr != side["sr"] or found != expected:
        raise ValueError(f"{wav_path.name} does not match its sidecar ({found} samples, sidecar says {expected})")
    return side


def repause_chapter(wav_path: Path, first: bool, last: bool, pauses: dict) -> list:
    """Rebuild one chapter WAV with new pauses from its own speech. Nothing is synthesized."""
    side = _checked_sidecar(wav_path)
    x, sr = _read_pcm16(wav_path)
    pcm, meta, pos = [], [], 0
    for pad, piece in zip(side["pads"], side["pieces"]):
        pos += pad
        audio = x[pos: pos + piece["samples"]]
        lead, trail = edge_ms(audio, sr)    # measured again: the sidecar may hold an older rule's figures
        pcm.append(audio)
        meta.append(dict(piece, lead_ms=lead, trail_ms=trail))
        pos += piece["samples"]
    return _write_wav_and_sidecar(wav_path, pcm, meta, sr, first, last, pauses)


def _synth_with_retry(
    kokoro, chunk: str, voice: str, speed: float, depth: int = 0
) -> tuple[np.ndarray, int]:
    """Synthesize a text chunk, halving it recursively if it exceeds the phoneme limit.

    kokoro-onnx v0.5.0 has a bug where truncating to exactly 510 phonemes then
    causes an off-by-one IndexError. Binary-split and retry to work around it.
    Depth limit of 7: a piece of up to 128 words is down to single words by then.
    """
    if depth > 7:
        raise RuntimeError(f"Chunk still too long after {depth} splits: {chunk[:80]!r}")
    try:
        return kokoro.create(chunk, voice=voice, speed=speed, lang="en-us")
    except IndexError:
        words = chunk.split()
        mid = len(words) // 2
        left_samples,  sr       = _synth_with_retry(kokoro, " ".join(words[:mid]), voice, speed, depth + 1)
        right_samples, right_sr = _synth_with_retry(kokoro, " ".join(words[mid:]), voice, speed, depth + 1)
        assert sr == right_sr, f"sample rate mismatch in binary split: {sr} vs {right_sr}"
        return np.concatenate([left_samples, right_samples]), sr


def synthesize_chapter(kokoro, title: str, body: str, wav_path: Path, voice: str, speed: float, *,
                       first: bool, last: bool, pauses: dict | None = None,
                       plan: str = DEFAULT_PLAN, measure=None) -> bool:
    """Synthesize one chapter to a WAV file with its stated pauses. Returns True on success.

    The heading and the text under it are planned as separate pieces within the model's
    510-phoneme limit (plan_chapter), each piece is synthesized on its own, and
    write_chapter joins them with the silence each join calls for. first and last say
    whether this is the first or the last chapter of the file: the pause at the start
    and at the end of a chapter depends on it. A piece the library still rejects is
    halved until it succeeds.
    """
    pauses = pauses if pauses is not None else load_pauses(None)
    measure = measure or phoneme_counter(kokoro)
    budget = PLAN_BUDGET[plan]
    try:
        planned = plan_chapter(title, body, measure, plan=plan)
        if not planned:
            log.warning("Empty chapter after tag-strip — skipping: %s", wav_path.name)
            return False

        pieces, sample_rate = [], None
        for kind, text in planned:
            if measure(text) > budget:
                log.warning("  A piece is over the %d-phoneme budget (%d); the library may split it, "
                            "and that join gets no stated pause: %s", budget, measure(text), text[:60])
            samples, sample_rate = _synth_with_retry(kokoro, text, voice, speed)
            pieces.append((kind, np.asarray(samples, dtype=np.float32).reshape(-1)))

        pads = write_chapter(wav_path, pieces, sample_rate, first, last, pauses)
        speech_s = sum(len(audio) for _, audio in pieces) / sample_rate
        log.info("  OK  %s  (%.1f s speech + %.1f s pauses, %.1f MB, %d piece%s)",
                 wav_path.name, speech_s, sum(pads) / sample_rate, wav_path.stat().st_size / 1_048_576,
                 len(pieces), "" if len(pieces) == 1 else "s")
        return True
    except Exception as exc:
        log.error("Synthesis failed for %s: %s", wav_path.name, exc)
        return False


# ── Progress tracking ──────────────────────────────────────────────────────────

def _progress_path(wav_dir: Path, stem: str) -> Path:
    return wav_dir / f"{stem}{_PROGRESS_SUFFIX}"


def load_progress(progress_file: Path, lexicon_id: str = "") -> set:
    """The chapters already rendered with this lexicon. With another one they are rendered again."""
    if progress_file.exists():
        try:
            saved = json.loads(progress_file.read_text("utf-8"))
            completed = set(saved.get("completed", []))
        except Exception:
            return set()
        if completed and saved.get("lexicon", "") != lexicon_id:
            log.info("%d chapters were rendered with another lexicon — synthesizing them again", len(completed))
            return set()
        return completed
    return set()


def save_progress(progress_file: Path, completed: set, lexicon_id: str = "") -> None:
    progress_file.write_text(json.dumps({"completed": sorted(completed), "lexicon": lexicon_id}, indent=2), "utf-8")


# ── M4B stitching ─────────────────────────────────────────────────────────────

def stitch_to_m4b(wav_files: list, output_m4b: Path, ffmpeg: str = "ffmpeg") -> bool:
    """Stitch [(title, wav_path), ...] into a chaptered M4B. Returns True on success."""
    if not wav_files:
        log.error("No WAV files supplied for stitching")
        return False

    concat_txt  = output_m4b.with_suffix(".concat.txt")
    meta_txt    = output_m4b.with_suffix(".ffmeta")

    try:
        # Build concat list
        with open(concat_txt, "w", encoding="utf-8") as f:
            for _, wav_path in wav_files:
                f.write(f"file '{wav_path.as_posix()}'\n")

        # Accumulate chapter timestamps (milliseconds)
        timestamps = [0]
        for _, wav_path in wav_files:
            with wave.open(str(wav_path), "rb") as wf:
                ms = int(wf.getnframes() / wf.getframerate() * 1000)
            timestamps.append(timestamps[-1] + ms)

        # Write ffmetadata chapter markers
        with open(meta_txt, "w", encoding="utf-8") as f:
            f.write(";FFMETADATA1\n")
            for i, (title, _) in enumerate(wav_files):
                safe = title.replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
                f.write(
                    f"\n[CHAPTER]\nTIMEBASE=1/1000\n"
                    f"START={timestamps[i]}\nEND={timestamps[i + 1]}\ntitle={safe}\n"
                )

        # ffmpeg: concat → AAC → M4B with embedded chapters
        cmd = [
            ffmpeg, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(meta_txt),
            "-map_metadata", "1",
            "-c:a", "aac", "-b:a", "64k",
            str(output_m4b),
        ]
        log.info("Stitching %d chapters → %s", len(wav_files), output_m4b.name)
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            log.error("ffmpeg failed:\n%s", result.stderr[-3000:])
            return False

        log.info("M4B written: %s  (%.1f MB)", output_m4b, output_m4b.stat().st_size / 1_048_576)
        return True

    finally:
        for f in (concat_txt, meta_txt):
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass


# ── A whole book ───────────────────────────────────────────────────────────────

def _read_book(input_path: Path, output_dir: Path) -> tuple:
    """(stem, the folder of its chapter WAVs, [(title, body), ...]) for one _balabolka.txt file."""
    stem    = input_path.stem.replace("_balabolka", "")
    wav_dir = output_dir / stem
    wav_dir.mkdir(parents=True, exist_ok=True)
    chapters = split_into_chapters(input_path.read_text(encoding="utf-8"))
    log.info("Chapters detected: %d  |  Source: %s", len(chapters), input_path.name)
    if not chapters:
        log.error("No chapters found — is this a _balabolka.txt file?")
    return stem, wav_dir, chapters


def _stitch_existing(chapters: list, wav_dir: Path, m4b_path: Path, ffmpeg: str) -> int:
    """Stitch the chapter WAVs already in wav_dir. Returns an exit code."""
    wav_files = []
    for i, (title, _) in enumerate(chapters):
        wp = wav_dir / f"chapter_{i:03d}.wav"
        if wp.exists():
            wav_files.append((title, wp))
        else:
            log.warning("Missing WAV chapter_%03d — excluded from stitch", i)
    if not wav_files:
        log.error("No WAV files found under %s", wav_dir)
        return 1
    return 0 if stitch_to_m4b(wav_files, m4b_path, ffmpeg) else 1


@batch_limits.below_normal_priority()
def render_book(kokoro, input_path: Path, output_dir: Path, voice: str, speed: float, *,
                pauses: dict | None = None, plan: str = DEFAULT_PLAN, measure=None,
                stitch: bool = False, ffmpeg: str = "ffmpeg", lexicon: Sequence[lx.Entry] = ()) -> int:
    """Synthesize every chapter of one _balabolka.txt file, and stitch them if asked. Returns an exit code.

    measure(text) is the phoneme count used to plan the pieces; by default it asks the
    loaded model's own tokenizer. A caller that rewrites phonemes can pass its own.
    lexicon rewrites the sounds of each piece after the pieces are planned.
    The render runs at below-normal CPU priority, so the local Flash model gets the CPU first (EB-510).
    """
    if not lexicon:
        return _render_chapters(kokoro, input_path, output_dir, voice, speed, pauses, plan, measure, stitch, ffmpeg)

    measure = measure or phoneme_counter(kokoro)       # taken before the lexicon goes in
    with lx.applied(kokoro.tokenizer, lexicon) as tally:
        rc = _render_chapters(kokoro, input_path, output_dir, voice, speed, pauses, plan, measure, stitch, ffmpeg,
                              lx.digest(lexicon), tally)
    log.info("lexicon rewrites applied: %s", dict(tally.applied))
    if tally.held:
        log.info("lexicon held back, because the word is not in that piece as often as its sound: %s", dict(tally.held))
    return rc


def _cut_by_the_lexicon(grown: Sequence[tuple[str, str, str]]) -> bool:
    """Name each piece that the library cuts only because the lexicon made it longer. True when there is one."""
    cut = [(text, after) for text, before, after in grown if library_cuts(after) > library_cuts(before)]
    for text, after in cut:
        log.error("the lexicon made a piece too long for the model (%d phonemes); it was split without a "
                  "stated pause: %s", len(after), text[:70])
    return bool(cut)


def _render_chapters(kokoro, input_path: Path, output_dir: Path, voice: str, speed: float,
                     pauses: dict | None, plan: str, measure, stitch: bool, ffmpeg: str,
                     lexicon_id: str = "", tally: lx.Tally | None = None) -> int:
    stem, wav_dir, chapters = _read_book(input_path, output_dir)
    if not chapters:
        return 1
    pauses = pauses if pauses is not None else load_pauses(None)
    measure = measure or phoneme_counter(kokoro)

    progress_file = _progress_path(wav_dir, stem)
    completed     = load_progress(progress_file, lexicon_id)
    wav_files     = []
    all_ok        = True

    for i, (title, body) in enumerate(chapters):
        wav_path = wav_dir / f"chapter_{i:03d}.wav"
        wav_files.append((title, wav_path))

        if i in completed and wav_path.exists():
            if _sidecar_path(wav_path).exists():
                log.info("[%d/%d] RESUME  %s", i + 1, len(chapters), title[:70])
                continue
            # A WAV with no record of its pieces was joined without stated pauses (before EB-415).
            log.info("[%d/%d] rendered before the pause fix — synthesizing again", i + 1, len(chapters))

        log.info("[%d/%d] %s", i + 1, len(chapters), title[:70])
        ok = synthesize_chapter(kokoro, title, body, wav_path, voice, speed,
                                first=i == 0, last=i == len(chapters) - 1,
                                pauses=pauses, plan=plan, measure=measure)
        if tally:
            if _cut_by_the_lexicon(tally.grown):
                ok = False                      # not kept as done, or the next run would resume it without a word
            tally.grown.clear()
        if ok:
            completed.add(i)
            save_progress(progress_file, completed, lexicon_id)
        else:
            all_ok = False

    if not all_ok:
        log.warning("Some chapters failed — M4B stitch skipped")
        return 1

    sides = [read_sidecar(wav_path) for _, wav_path in wav_files]
    log.info("plan: %s   pieces: %d   silence added: %.1f s", plan,
             sum(len(side["pieces"]) for side in sides),
             sum(sum(side["pads"]) / side["sr"] for side in sides))

    if stitch:
        m4b_path = output_dir / f"{stem}.m4b"
        if not stitch_to_m4b(wav_files, m4b_path, ffmpeg):
            return 1
        progress_file.unlink(missing_ok=True)  # clean up sidecar on full success

    log.info("Complete. %d chapters synthesized.", len(chapters))
    return 0


def repause_book(input_path: Path, output_dir: Path, pauses: dict, *,
                 stitch: bool = False, ffmpeg: str = "ffmpeg") -> int:
    """Apply pauses to a book that is already rendered, without synthesizing. Returns an exit code.

    Every chapter is checked against its sidecar before any is rewritten, so a book is
    never left with new pauses in some chapters and old ones in the rest.
    """
    stem, wav_dir, chapters = _read_book(input_path, output_dir)
    if not chapters:
        return 1
    wavs = [wav_dir / f"chapter_{i:03d}.wav" for i in range(len(chapters))]
    try:
        for wav_path in wavs:
            _checked_sidecar(wav_path)
        for i, wav_path in enumerate(wavs):
            repause_chapter(wav_path, i == 0, i == len(wavs) - 1, pauses)
    except (OSError, ValueError, KeyError, wave.Error) as exc:
        log.error("Cannot repause %s: %s (render it again instead)", input_path.name, exc)
        return 1
    log.info("Pauses applied to %d chapters; nothing synthesized.", len(wavs))
    if stitch:
        return _stitch_existing(chapters, wav_dir, output_dir / f"{stem}.m4b", ffmpeg)
    return 0


# ── Checking a script without rendering it ─────────────────────────────────────

def check_scripts(paths: Sequence[Path], lexicon: Sequence[lx.Entry] = (), plan: str = DEFAULT_PLAN) -> int:
    """Print what the voice will be given for the scripts. Returns 1 when something needs a look.

    The scripts are cut into pieces and turned into sounds as a render does it, with no voice
    model. Reported as faults: a lexicon word not mended everywhere it stands (MISMATCH), a piece
    over the model's limit (TOO LONG), and a line in capitals that is not taken for a heading. A
    passing check does not say that every word is right: read the list of capitalised words.
    """
    tokenizer = load_tokenizer()
    measure = phoneme_counter(SimpleNamespace(tokenizer=tokenizer))
    in_text, mended, kinds, names = Counter(), Counter(), Counter(), set()
    faults, places, longest = [], {}, 0

    for path in paths:
        text = path.read_text(encoding="utf-8")
        for para in text.split("\n\n"):
            line = para.strip()
            if (line and "\n" not in line and line == line.upper() and any(c.isalpha() for c in line)
                    and not _is_chapter_heading(line)):
                faults.append(f"ALL-CAPS line is not detected as a heading in {path.name}: {line[:70]}")
        chapters = split_into_chapters(text)
        if not chapters:
            faults.append(f"no chapters in {path.name}: there is nothing to render")
        for title, body in chapters:
            for kind, piece in plan_chapter(title, body, measure, plan=plan):
                kinds[kind] += 1
                done = lx.rewrite(piece, tokenizer.phonemize(piece, "en-us"), lexicon)
                longest = max(longest, len(done.phonemes))
                if library_cuts(done.phonemes) > 1:
                    faults.append(f"TOO LONG for the model ({len(done.phonemes)} phonemes) in {path.name}: {piece[:70]}")
                mended.update(done.applied)
                for entry in lexicon:
                    found = sum(1 for _ in entry.text_re.finditer(piece))
                    in_text[entry.word] += found
                    if found != done.applied.get(entry.word, 0):
                        places.setdefault(entry.word, []).append(piece[:120])
            names.update(re.findall(r"\b[A-Z][a-z]+(?:'s)?\b", body))
            names.update(title.split())

    print(f"\nPLAN     {plan}")
    print("PIECES   " + "  ".join(f"{k}={kinds[k]}" for k in ("heading", "para", "sentence", "clause", "word"))
          + f"  longest={longest} phonemes (limit {MODEL_PHONEME_LIMIT})")
    print("\nLEXICON  (occurrences in script / rewrites applied)")
    for entry in lexicon:
        if in_text[entry.word]:
            state = "MISMATCH" if entry.word in places else "ok "
            print(f"  {state} {entry.word:18} {in_text[entry.word]:>3} / {mended[entry.word]:>3}   say: {entry.say}")
        for piece in places.get(entry.word, [])[:3]:
            print(f"           in: {piece}")
    print("\nCAPITALISED WORDS -> phonemes after lexicon")
    for name in sorted(names):
        print(f"  {name:22} {lx.rewrite(name, tokenizer.phonemize(name, 'en-us'), lexicon).phonemes}")
    for fault in faults:
        print(f"\nFAULT    {fault}")
    return 1 if faults or places else 0


def say_texts(texts: Sequence[str], lexicon: Sequence[lx.Entry] = ()) -> None:
    """Print the sounds the voice gets for each text, and what the lexicon makes of them."""
    tokenizer = load_tokenizer()
    for text in texts:
        plain = tokenizer.phonemize(text, "en-us")
        done = lx.rewrite(text, plain, lexicon)
        print(f"\n{text}\n  {plain}")
        if done.phonemes != plain:
            print(f"  {done.phonemes}   <- with the lexicon")
        for word, sounds in done.held.items():
            print(f"  held back: {word} (its sound stands here {sounds} times, more often than the word)")


# ── Entry point ────────────────────────────────────────────────────────────────

def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)-5s] %(message)s",
        datefmt="%H:%M:%S",
    )

    ap = argparse.ArgumentParser(description="Kokoro TTS synthesizer — EbookAutomation pipeline")
    ap.add_argument("--input",       help="Path to _balabolka.txt input file")
    ap.add_argument("--output-dir",  help="Output directory for chapter WAVs / final M4B")
    ap.add_argument("--voice",       default=DEFAULT_VOICE,
                    help=f"Kokoro voice ID (default: {DEFAULT_VOICE})")
    ap.add_argument("--speed",       type=float, default=DEFAULT_SPEED,
                    help="Speech speed multiplier (default: 1.0)")
    ap.add_argument("--model-dir",   default=str(DEFAULT_MODEL_DIR),
                    help="Directory holding kokoro-v0.19.onnx + voices.bin")
    ap.add_argument("--device",      choices=["auto", "cpu", "gpu"], default="auto",
                    help="Inference device (default: auto)")
    ap.add_argument("--plan",        choices=sorted(PLAN_BUDGET), default=DEFAULT_PLAN,
                    help=f"How the text is cut into pieces for the model (default: {DEFAULT_PLAN}); "
                         "see the top of this file")
    ap.add_argument("--pauses",      help="JSON file of pause lengths in milliseconds, overriding the defaults: "
                                          + ", ".join(sorted(PAUSE_DEFAULTS)))
    ap.add_argument("--lexicon",     help="JSON file of pronunciation fixes (see tools/kokoro_lexicon.py); "
                                          "the shared one is config/kokoro_lexicon.json")
    ap.add_argument("--check",       action="store_true",
                    help="Render nothing; report the pieces, what the lexicon changes, and how names will sound")
    ap.add_argument("--say",         nargs="+", metavar="TEXT",
                    help="Render nothing; print how each word or sentence will sound, before and after --lexicon")
    ap.add_argument("--stitch",      action="store_true",
                    help="Stitch per-chapter WAVs to a chaptered M4B after synthesis")
    ap.add_argument("--stitch-only", action="store_true",
                    help="Skip synthesis; stitch existing WAVs in --output-dir/<stem>/")
    ap.add_argument("--repause",     action="store_true",
                    help="Skip synthesis; apply the pause lengths to the chapter WAVs already rendered "
                         "(add --stitch to rebuild the M4B)")
    ap.add_argument("--ffmpeg",      default="ffmpeg",
                    help="ffmpeg executable (default: ffmpeg from PATH)")
    ap.add_argument("--list-voices", action="store_true",
                    help="Print available Kokoro voices and exit")
    args = ap.parse_args()

    model_dir = Path(args.model_dir)

    # ── list-voices ────────────────────────────────────────────────────────────
    if args.list_voices:
        model_path, voices_path = ensure_models(model_dir)
        kokoro = load_kokoro(model_path, voices_path, args.device)
        voices = kokoro.get_voices()
        print(f"Available voices ({len(voices)}):")
        for v in voices:
            print(f"  {v}")
        return 0

    if not args.say and (not args.input or not (args.output_dir or args.check)):
        ap.error("--input and --output-dir are required (unless --list-voices or --say; --check needs only --input)")

    if args.lexicon and (args.repause or args.stitch_only):
        ap.error("--lexicon needs a new render: --repause and --stitch-only use the speech as it is")

    if not args.say and not Path(args.input).exists():
        log.error("Input not found: %s", args.input)
        return 1

    try:
        lexicon = lx.load_lexicon(args.lexicon) if args.lexicon else []
        if lexicon:
            lx.require_known_sounds(lexicon, load_tokenizer().vocab)
    except lx.LexiconError as exc:
        log.error("Lexicon: %s", exc)
        return 1

    # ── say, check ─────────────────────────────────────────────────────────────
    if args.say or args.check:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # both print IPA
    if args.say:
        say_texts(args.say, lexicon)
        return 0

    input_path = Path(args.input)
    if args.check:
        return check_scripts([input_path], lexicon, args.plan)

    output_dir = Path(args.output_dir)

    try:
        pauses = load_pauses(args.pauses)
    except ValueError as exc:
        log.error("Pauses: %s", exc)
        return 1

    # ── stitch-only ────────────────────────────────────────────────────────────
    if args.stitch_only:
        stem, wav_dir, chapters = _read_book(input_path, output_dir)
        if not chapters:
            return 1
        return _stitch_existing(chapters, wav_dir, output_dir / f"{stem}.m4b", args.ffmpeg)

    # ── repause ────────────────────────────────────────────────────────────────
    if args.repause:
        return repause_book(input_path, output_dir, pauses, stitch=args.stitch, ffmpeg=args.ffmpeg)

    # ── synthesis ─────────────────────────────────────────────────────────────
    model_path, voices_path = ensure_models(model_dir)
    kokoro = load_kokoro(model_path, voices_path, args.device)
    return render_book(kokoro, input_path, output_dir, args.voice, args.speed,
                       pauses=pauses, plan=args.plan, stitch=args.stitch, ffmpeg=args.ffmpeg, lexicon=lexicon)


if __name__ == "__main__":
    sys.exit(main())
