---
title: "Kokoro audiobooks lose their pauses: pieces and chapters joined with no silence"
date: 2026-12-19
category: docs/solutions/logic-errors
module: kokoro-tts-engine
problem_type: logic_error
component: tooling
severity: medium
symptoms:
  - A new section begins a tenth of a second after the last word of the one before it, as if in the same sentence
  - A short hitch about every 25 seconds inside a chapter
  - No pause between paragraphs
  - Adding blank lines or punctuation to the script changes nothing
root_cause: logic_error
resolution_type: code_fix
tags:
  - kokoro-onnx
  - tts
  - audiobook
  - pauses
  - silence
  - phoneme-limit
  - measurement
---

# Kokoro audiobooks lose their pauses: pieces and chapters joined with no silence

Ticket: EB-415. Found on the Summa audio series (EB-409).

## Problem

In an audiobook rendered by `tools/kokoro_synth.py` (which `Invoke-KokoroTTS` calls), a heading followed
the last word of the previous section after about a tenth of a second. Joe's report, after listening:
a new section "is introduced without any pause, like it's all in one single sentence".

Measured on the 121 modules that existed then (32 hours of audio):

| Where | Silence found | What a listener needs |
|---|---|---|
| Before a heading (854 section boundaries) | 120 ms at the median, never over 260 ms | 1 to 2 s |
| Where two chunks meet inside a chapter | 90 to 170 ms | the voice's own sentence pause, about 410 ms |
| Between paragraphs | the same as between sentences | more than between sentences |

## Root cause

The text was sound. The pauses were lost in two steps, and it takes both:

1. **kokoro-onnx trims every piece.** `Kokoro.create(trim=True)` (the default in 0.5.0) cuts the silence
   off both ends of each piece it synthesizes. The model leaves about 330 ms before the first sound and
   480 ms after the last; the trim leaves 30 to 90 ms.
2. **The tool joined the pieces with nothing between them.** `synthesize_chapter` concatenated its
   100-word chunks as they came. The heading was spoken inside the first chunk (`"{title}. {body}"`),
   and the chapter WAVs were stitched end to end. `_chunk_text` split on any whitespace, so a paragraph
   break was treated like a space.

So every join, whatever it stood for, had only the two trimmed edges: about a tenth of a second.

## Solution

The method was first proven in a wrapper for the Summa series, then moved into `tools/kokoro_synth.py`:

- **The heading is its own piece**, and so is each paragraph (`plan_chapter`). A paragraph too long for
  the model is cut at sentence ends, a sentence too long at clauses, and only then at words.
- **Pieces are sized by phoneme count**, counted with the model's own tokenizer (`phoneme_counter`), so
  the library never splits one itself. A split inside the library is another trimmed join with no pause.
- **Each join is padded up to a stated length** (`compute_pads`), counting the quiet the two pieces
  already have at their ends (`edge_ms`). The lengths are `PAUSE_DEFAULTS`; `--pauses FILE.json`
  overrides them.
- **The pause before a heading is split across two files**: most of it ends one chapter's WAV and
  `chapter_lead_ms` begins the next, so an M4B chapter marker lands just before its heading.
- **Each chapter WAV has a record of its pieces** (`chapter_NNN.pieces.json`). `--repause` rebuilds the
  WAVs with new pause lengths from that record in seconds, with no synthesis.

## Two things found on the way

**Kokoro's pace depends on the length of the piece.** It picks its style vector by token count. The pace
is even up to about 400 phonemes a piece, about 3% faster at 430 and 7% faster at 500. The old chunks were
packed close to the limit, so the old audio was the fast pace. `--plan paragraph` (the default) keeps
pieces at 400 phonemes or fewer; `--plan long` fills them to 490 and nearly keeps the old pace, but a
paragraph break then gets only the voice's own sentence pause. On the Summa series the running time grew
by 11% with `paragraph` and by 5% with `long`. The `speed` setting cannot undo this: durations round to
whole frames, so 1.07 gave 3.5%.

**A renderer and its checker must not share a threshold on different grids.** To pad a join the tool
measures how much quiet a piece already has. Counting whole 10 ms frames from the start of the piece is
not enough: a faint sound that lies across two frames is under the floor in both, and over it on a grid
5 ms along, where a checker's grid may fall. Five joins in 4,004 measured 350 to 380 ms against a target
of 450 for that reason. `edge_ms` now calls an edge silent only as far as no 10 ms window at any
alignment reaches a floor 1 dB under the checker's.

## Verification

**The method, on the whole Summa series** (134 modules, 37 hours, rendered by the wrapper before the
move): 947 of 947 section boundaries have 1.5 s, measured in the chapter WAVs and again in the finished
MP3s. Inside the chapters, 1,081 joins after a heading read 790 to 840 ms (target 800), 5,517 paragraph
joins 690 to 790 ms (target 700) and 2,455 sentence joins 440 to 510 ms (target 450). None is short.

**The code in `tools/kokoro_synth.py`**, on one module (10 minutes, 6 chapters, 48 pieces) with the real
model:

| Check | Result |
|---|---|
| Same audio as the wrapper produced | 6 of 6 chapter WAVs identical, sample for sample |
| Pause before a heading, in the chapter WAVs | 1,500 to 1,510 ms at 5 of 5 boundaries |
| Joins inside chapters | after a heading 790 ms (6 joins); paragraphs 690 to 710 (25); sentences 440 to 450 (11) |
| The finished M4B | five pauses of 1.49 to 1.50 s; 300 ms at the start, 1,200 ms at the end |
| M4B chapter marks | each 195 to 201 ms before its heading |
| `--repause` to 2,400 ms and 1,000 ms | boundaries 2,400 to 2,410 ms, paragraphs 990 to 1,010; the speech unchanged in 6 of 6 chapters; nothing synthesized |

**Tests.** `tests/test_kokoro_synth_pauses.py`, 43 tests, no model needed. With the padding taken out,
10 fail; with the heading put back inside the first piece, 8 fail; with a piece's quiet edges counted on
its own frame grid (the rule of the first full render), 5 fail.

## Prevention

- **Judge a pause by measuring the audio, never from the script.** The script cannot show this fault.
  `tests/test_kokoro_synth_pauses.py` measures the WAVs the tool writes, using a stand-in synthesizer
  that returns a steady tone with short quiet edges, so every silent stretch in a WAV is a join.
- **Make the measurement fail first.** One test builds audio the old way and must find the fault. The
  tests were also run against the code with each old fault put back (see Verification); they failed
  every time.
- **Measure the delivered file too**, not only the WAVs it was made from: an encoder can change a pause.
- **Do not join pieces or chapters any other way.** Anything that concatenates Kokoro output directly
  brings the fault back.

## Not covered

- `<silence msec="N"/>` tags in the input are removed, not turned into pauses.
- `split_into_chapters` drops a heading that has no text under it, for example a part title followed
  at once by a chapter title.
- Names that Kokoro mispronounces are corrected only in the Summa wrapper's lexicon.
