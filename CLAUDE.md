@.claude/preflight.md

# CLAUDE.md — EbookAutomation Project Context
<!-- This file contains EbookAutomation-specific rules only.
     Shared conventions are inherited from ~/.claude/CLAUDE.md -->
<!-- Global hooks inherited from: ~/.claude/settings.json -->
<!-- Project hooks in: .claude/settings.json -->

## Project Identity
EbookAutomation is a PowerShell + Python automation suite for:
- Converting ebooks to TTS-ready text for Balabolka
- Converting PDFs to Kindle-formatted KFX files via Calibre
- Generating podcast/audiobook MP3s
- FOH forum scraping and daily brief generation

**Location:** `F:\Projects\EbookAutomation\`
**Repo:** jlfowler1084/EbookAutomation (private), **Branch:** master

## Environment (Project-Specific Overrides)
- **Shell:** PowerShell 7 (`pwsh`). The module needs 7.0: Windows PowerShell 5.1 cannot parse it (`??`, the
  three-argument `Join-Path`; EB-459). Do NOT use bash syntax, `&` operator, or Unix-style paths
- **Python:** 3.12 (use `py -3.12 -m pip install`)

⚠️ This project runs on Windows with PowerShell as the primary shell. Use PowerShell syntax,
not bash/Unix syntax. Claude Code's default bash shell does NOT apply here.

## Testing
- Full suite: `python tools/test_pipeline.py`
- Single book: `python tools/test_pipeline.py "Oil Kings"`
- Quick (HTML only): `python tools/test_pipeline.py --quick`
- Columns: `pwsh -File tools/test_columns.ps1` (it imports the module, which Windows PowerShell 5.1 cannot load)
- `python -m pytest tests/` also runs every `tools/test_*.py` except `test_pipeline.py`, each in its own process
  (`tests/test_tools_test_files.py`, EB-471). Before, nothing ran them, and one had been failing unnoticed.
- `kfx_produced` in `test_pipeline.py` passes only on a `done -> <path>.kfx` line that names an existing file (EB-455).
  `Convert-ToKindle` creates its output folder just before Calibre, so a run from a fresh worktree makes its KFX.
- The harnesses take the converted file's path from `tools/kindle_output.py` (EB-478), not from the `done ->` line alone:
  PowerShell writes redirected output in code page 437, and a curly apostrophe in a title came out straight, so a good
  conversion counted as failed. Do not set the console's encoding instead: the module reads its Python helpers through
  it, and the harness would then test something else than production runs.
- A harness that puts a path in a `pwsh -Command` string quotes it with `tools/ps_quote.py` (`ps_quote`, a
  single-quoted literal), so `$`, a backtick or a curly quote in a book's name reaches PowerShell as it is. In a
  double-quoted path, `$(...)` in a file name ran as code (EB-392, EB-421: scan_bench, test_pipeline, batch_qa).
- The Kindle HTML extractor gives the same output on every run (EB-429), so one run of master is enough to compare a
  change against. pdfminer orders a page's text boxes by memory address when its distances tie, and pieces of one
  printed line share a height, so `extract_with_pdfminer_html` reads lines at one height from left to right. Before
  that, the order changed with the hash seed and with any change to the code run before it (Mexico: 5 runs, 5
  different files). Not checked: the plain-text pdfminer extractor (`TextConverter`), which writes pdfminer's own box
  order.
- The double-space and ligature-split counters (`extract_baseline_from_html`, read by the baselines, the scan-bench
  metrics and batch_qa's `DOUBLE_SPACES` and `LIGATURE_SPLITS_HIGH` flags) count what a reader sees (EB-388). A run of
  spaces counts only inside one text node of the body, outside `<pre>`: not a space on each side of an inline tag, not
  the `<head>`, not the indentation after a line break in the HTML source. A ligature split is counted with inline tags
  removed, so `Th<em>e` is one word. On the 45-book kit: double spaces 322 to 4, ligature splits 78 to 73. A scan-bench
  baseline promoted before EB-388 holds the old counts.
- `tools/check_header_bleed.py` counts running headers welded into paragraphs. A candidate phrase may not start inside
  a word (EB-389: BERT had 13 false welds); the real weld shapes are in `tests/fixtures/header_bleed_pilgrim_prefix.html`
  (6 of 6 still caught).

After ANY pipeline code change:
1. Run `test_pipeline.py` against all test cases
2. Verify endnote link count hasn't decreased
3. Verify no body text tagged as headings
4. Verify chapter detection count is correct
5. Verify PAGE markers survive all processing phases

### Feature Manifest Verification

A machine-readable feature manifest at `feature-manifest.json` catalogs all exported functions,
CLI modes, critical files, and config schema. Run the verification script before and after
major changes:

```powershell
powershell -File tools\verify-manifest.ps1 -Verbose
```

If verification fails, a function, file, or config key has been removed or truncated —
investigate before proceeding.

### Post-Edit Auto-Test Hook
PostToolUse hook runs `test_pipeline.py --quick` after edits to core pipeline files.
Hook script: `tools/hooks/post-edit-test.ps1` (configured in `.claude/settings.json`).

### Test Corpus

Rebuilt 2026-04-18 during SCRUM-274 Phase 1 preflight. Only Oil Kings and Mexico
Illicit survived the PC migration with converted artifacts; the other four slots
were re-filled with books from the 87-KFX inventory that match the same regression
focus. Stored in `output/kindle/`.

| Slot Focus | File | Regression Focus |
|------------|------|------------------|
| Endnote linking | `The Oil Kings_ How the U - Cooper, Andrew Scott.kfx` | Complex endnotes, dual numbering |
| OCR / text cleanup | `Mexico's Illicit Drug Networks and the State Reaction - Nathan P. Jones.kfx` | OCR artifacts, ligatures |
| Chapter detection (stylistic) | `The Return of the Gods - Jonathan Cahn.kfx` | Thematic chapter names, non-sequential structure |
| Heading vs body (dense + callouts) | `Atomic Habits Tiny Changes, Remarkable Results An Easy & Proven Way to Build Good Habits & Break Bad Ones - James Clear.kfx` | Dense formatting, callout boxes |
| Long chapters + footnotes | `Decline of the West Volumes 1 and 2 - Oswald Spengler.kfx` | TOC depth, footnote pairing on long-form historical prose |
| Simple structure canary | `Python in easy steps, 2nd Edition - Mike McGrath.kfx` | Short, regularly-structured chapters — baseline sanity |

### Baseline Coverage Policy (SCRUM-303 + SCRUM-304 + EB-217)

`tests/expected_baselines.json` covers the full CLAUDE.md 6-book test
corpus plus Dionysius (retained as the SCRUM-299 running-header regression
anchor), Genesis/Barton (EB-208, diverse-author edited collection),
Fate of Empires/Glubb (EB-160, two-column layout regression anchor), and
Sherlock Holmes/Doyle (EB-217, EPUB regression anchor) —
10 books total, with source files in `archive/`.

| Book | In CLAUDE.md corpus | Source file | In baseline |
|---|---|---|---|
| Oil Kings | yes | `archive/` (PDF) | yes |
| Mexico Illicit | yes | `archive/` (PDF) | yes |
| Return of the Gods | yes | `archive/` (PDF) | yes |
| Python in Easy Steps | yes | `archive/` (PDF) | yes |
| Atomic Habits | yes | `archive/` (PDF) | yes |
| Decline of the West | yes | `archive/` (PDF) | yes |
| Dionysius | no | `archive/` (PDF) | yes (regression anchor) |
| Genesis (Barton) | no | `archive/` (PDF) | yes (diverse-author edited collection) |
| Fate of Empires (Glubb) | no | `archive/` (PDF) | yes (two-column layout regression anchor — EB-160) |
| Sherlock Holmes (Doyle) | no | `archive/` (EPUB) | yes (EPUB regression anchor — EB-217) |

The baseline file's `__metadata__` block records the capture date, pipeline
commit SHA, and current corpus policy. Re-baseline with
`python tests/recapture_baselines.py` after intentional pipeline changes;
verify with `python tests/validate_against_baseline.py` before committing.

### Regression Prevention (Project-Specific)
The #1 time sink is fix-then-regression cycles. Changes to heading levels cascade into TOC
nesting and Calibre compatibility. A fix for one book has broken 4 others multiple times.

Before modifying heading detection, TOC generation, bookmark reconciliation, footnote
linking, or OCR cleanup: analyze current behavior across ALL test books first. Do NOT
edit code until you've reported the diagnosis and proposed a fix strategy.

## Directory Structure
```
EbookAutomation/
├── module/
│   ├── EbookAutomation.psm1 # Main PowerShell module
│   └── EbookAutomation.psd1 # Its manifest (FunctionsToExport, EB-399)
├── settings.json            # Pipeline configuration (paths, voices, options)
├── tools/
│   ├── extract_tts_text.py  # Core Python extraction engine
│   ├── test_pipeline.py     # Regression test harness
│   ├── test_columns.ps1     # Column detection tests
│   └── hooks/
│       └── post-edit-test.ps1  # Auto-test hook
├── inbox/                   # Drop PDFs here
├── processing/              # Active conversion workspace
├── archive/                 # Completed source PDFs
├── output/                  # Final KFX/MP3/TXT files
├── tests/
│   └── validate_against_baseline.py
├── prompts/                 # Session handoff prompts
├── docs/plans/              # CE implementation plans (archive)
├── docs/solutions/          # Knowledge compounding: bugs, best practices, workflow patterns — organized by category with YAML frontmatter (module, tags, problem_type) for targeted search
├── .mcp.json                # MCP server configuration
└── .claude/
    ├── settings.json        # Project hooks (regression test runner)
    ├── settings.local.json  # Local permissions
    ├── hooks/
    │   └── log-billing-events.sh  # (superseded by global version)
    └── skills/
        ├── custom-book/     # Audio series and courses written for Joe (EB-509)
        └── test-pipeline/SKILL.md
```

## Code Conventions
### PowerShell
- Use Verb-Noun naming: `Convert-PdfToHtml`, `Export-AudioBook`, `Test-Pipeline`
- Use `Write-EbookLog` for structured logging (not `Write-Host`)
- Export a public function in both lists, `Export-ModuleMember` in the `.psm1` and `FunctionsToExport` in the
  `.psd1` (EB-399), and add it to `feature-manifest.json`
- Use `[CmdletBinding()]` and `param()` blocks in all functions
- Use `$ErrorActionPreference = 'Stop'` in scripts
- Name every temp file or folder of the module with `Get-EbookTempPath`, and remove it at the end of the call (EB-477).
  The work folder was named by the clock, and of two conversions started in the same second one came out with the other
  book's text. `tests/Module.TempFiles.Tests.ps1` refuses a fixed temp name.

### Python
- Use `argparse` for CLI interfaces
- Use `tkinter` for GUI components
- For new Python code, follow the `python-core` global skill (`~/.claude/skills/python-core/SKILL.md`)

### Batch jobs share the PC with the local Flash model (EB-510)
This covers one-off scripts in a scratch folder too: such a script with 20 workers helped to use up the RAM on 2026-12-24.
- **Workers:** a script that opens books starts at most `batch_limits.worker_limit()` processes: (free GB - 16) / 2, at least
  1 and at most 8. The same job took 32 s with 8 workers and 27 s with 20, and reserved 15 GB instead of 36.
- **CPU:** a batch or a render runs inside `with batch_limits.below_normal_priority():` (`tools/batch_limits.py`). The processes
  it starts inherit that. Beside one render and seven extractions Flash generated 41 tokens per second with that load at normal
  priority and 88 with it below normal; alone it generates 108.
- `kokoro_synth.render_book` does this itself, so every render has it. A single conversion keeps normal priority.

## Key Components
### settings.json (Pipeline Config — NOT Claude Code settings)
Contains paths for Calibre, Balabolka, FFmpeg, inbox/output directories, voice settings.
**Do not confuse with `.claude/settings.json`** — they are completely different files.

### EbookAutomation.psm1
The module (`module/EbookAutomation.psm1`) lists its exports twice: `Export-ModuleMember` in the psm1 and
`FunctionsToExport` in `module/EbookAutomation.psd1`. A function in only one list is hidden when the module is
imported through its manifest, as the three BookFinder functions were (EB-399). `tests/test_module_export_parity.py`
fails when the two lists differ, and when `feature-manifest.json` lacks a BookFinder function. The manifest names
all 30 exported functions; `tools/verify-manifest.ps1` checks it against the code.

### extract_tts_text.py — Extraction Engine
Three extraction paths based on PDF characteristics:
1. **pdfminer** — default text extraction
2. **pypdf** — fallback for pdfminer failures
3. **PyMuPDF column-aware** — for multi-column layouts

Modes: `full` (default), `headings-only`, `toc-only`, `metadata`

- Pictures (`extract_pdf_images`) are saved as the page shows them (EB-144): a picture the page draws flipped or turned
  a quarter is turned back by its placement (PyMuPDF `get_image_info`), not by the page's /Rotate. Fate of Empires'
  cover had been saved upside down. One placed as is keeps its raw bytes; a skewed one is saved as before and counted
  in the log. Image masks (stencils) saved as raw bitmaps are EB-436.
- Code blocks (EB-348, EB-435, EB-363): a line set in a monospaced face is code: "mono" anywhere in the font's name
  (not Monotype, Monoton or Monofett) or a face on `_MONO_FONTS` (`_is_monospace_font`). A run of code lines becomes one
  `<pre>` that keeps its indentation and inner spacing, with no link markup inside. A scan's hidden OCR layer set in
  Courier is not code (EB-430). Python Crash Course: 0 code blocks, now 1,159, and 120 code lines are no longer `h3`.
  Open: a listing at a page turn (EB-446), text that is not a listing taken for code (EB-447), and the zero-heading
  bookmark fallback, which overwrites the first paragraph after a page anchor when the title is not printed on that page
  (EB-448; see "Titles in the back matter").
- Italic runs (`_merge_italic_runs`, EB-386): adjacent `<em>` runs merge with one space between them, except where the
  piece before is a ligature piece ("Th" alone, or a word ending in fi or fl) and the piece after starts in lower case
  and the two make a dictionary word: then the joint closes ("Th e" becomes "The"). STEP 1c mends such splits in plain
  text but skips a word that holds a tag. Mexico: 38 joints, ligature splits 22 to 1 (the one left is a web address
  whose text layer has the space). Not covered: the same split in a heading or in `<strong>`, and other italic words
  broken inside a multi-run phrase (EB-453).
- Pictures of a scan's own text (EB-184): `extract_pdf_images` leaves out a picture stored at 1 bit a pixel (an image
  mask, or 1 bit per component: JBIG2, CCITT) whose box holds 90% or more of its page's text-layer characters
  (`skip_page_text`; off for books laid out from OCR, whose pictures are EB-443's). Such a picture is a layered scan's
  text mask: saved, it showed as a black box with white letters. Kass: 755 pictures, now 51; its Kindle file 781.8 MB,
  now 3.38 MB. A page without a text layer keeps its pictures. Known limit: a 1-bit diagram whose labels are its
  page's only text is left out too. A scan with no text layer at all (Beale) routes to whole-book OCR, where pictures
  over 0.6 of the page are left out (`max_page_share`); its smaller text masks stay for now (EB-443, which EB-184 waits
  on).
- Calibre packs only the files the HTML links, so unused files in `images/` never reach the book; `Convert-ToKindle`
  logs both counts (EB-444). `batch_qa` flags `KINDLE_FILE_OVERSIZED` when the Kindle file is over 5 times its source,
  with `size_ratio`, `picture_bytes` and `picture_share`.

### Pipeline Architecture
`inbox/ → pre-flight analysis → extraction → HTML generation → heading classification → TOC generation → bookmark reconciliation → footnote linking → Calibre conversion → KFX output → optional TTS`

### Pre-Flight Analysis
Automatic PDF analysis before extraction. Override with `-SkipPreflight` or `-IgnoreRecommendation`.

## External Dependencies
| Tool | Purpose | Install |
|------|---------|---------|
| Calibre | KFX conversion | `winget install calibre` |
| Balabolka | TTS engine | Manual install |
| FFmpeg | Audio processing | `winget install ffmpeg` |
| Poppler | PDF utilities | `choco install poppler` |
| pdfplumber | Coordinate-based PDF text extraction for bookmark heading resolution (optional — degrades gracefully) | `pip install pdfplumber` |

Install all Python dependencies: `py -3.12 -m pip install -r requirements.txt`
Dev/test dependencies: `py -3.12 -m pip install -r dev-requirements.txt`

## TTS Voice Configuration
| Voice | Use Case |
|-------|----------|
| Microsoft Online Mark | Default male narrator |
| Microsoft Online Jenny | Default female narrator |
| Microsoft Online Guy | Alternative male |
Microsoft Online voices ONLY — do not suggest cloud TTS services.

## Kokoro audiobook pauses (EB-415)
`tools/kokoro_synth.py` (called by `Invoke-KokoroTTS`) puts a stated silence at every join. kokoro-onnx trims
the silence off both ends of each piece it synthesizes, so pieces joined as they come run together: a heading
follows the last word of the section before it after a tenth of a second. The heading and each paragraph are
synthesized as separate pieces under the model's 510-phoneme limit (`plan_chapter`), and each join is padded
up to its target, counting the quiet the pieces already have at their ends (`edge_ms`, `compute_pads`).
- The lengths are `PAUSE_DEFAULTS`: 1500 ms before a heading, 800 after it, 700 between paragraphs, 450 between
  two pieces of one paragraph, 300 at the start of the file and 1200 at its end. `--pauses FILE.json` overrides
  them. `--plan long` packs sentences across paragraphs: about 5% faster, with no paragraph pause.
- Each chapter WAV has a record of its pieces beside it (`chapter_NNN.pieces.json`). `--repause` applies new
  pause lengths from that record without synthesizing. A change of plan or of the text needs a new render.
- Judge a pause by measuring the audio, never from the text: blank lines and punctuation in the script do not
  make one. `tests/test_kokoro_synth_pauses.py` measures the WAVs the tool writes, with a stand-in synthesizer.
- Not covered: `<silence msec="N"/>` tags in the input are removed, not turned into pauses.

## Kokoro pronunciation lexicon (EB-509)
Kokoro gets its sounds from espeak-ng, and no spelling mends a word espeak says wrongly ("Aquinas", "failure"). A lexicon
rewrites the sounds instead (`tools/kokoro_lexicon.py`; its first lines give the file's format).
- `config/kokoro_lexicon.json` is the shared one. `Invoke-KokoroTTS` passes the file that `kokoro.lexicon` names in
  `config/settings.json`: empty turns it off, and a missing file is a WARN, not a failed audiobook. The Python tool uses
  one only when it is given (`--lexicon FILE`).
- `--check --input FILE --lexicon FILE` renders nothing and needs no voice model. It names each lexicon word that was not
  mended everywhere (`MISMATCH`), pieces that are too long, capital lines that are no heading, and how every
  capitalised word will sound. A name without an entry is only found by reading that list. Exit 1 on any fault.
  `--say "a word" "a sentence"` prints the sounds of single texts, before and after the lexicon.
- The guard: an entry acts on a piece only when its sound stands there no more often than its word. "Can't" sounds
  like "Kant" to espeak; before the guard, the Summa's lexicon changed 156 such places in 23 ordinary books. It counts and
  does not look at positions: a missed form of the word and a sound-alike in one piece cancel out.
- The shared file (166 entries) holds only words that are right in any book. A word with two readings (uses, proceeds,
  permit) belongs in a series' own file, where the scripts keep to one of them; such rules changed 473 places in the same
  books. So does a surname that two people say differently: Barth and Aquino are mended as "Karl Barth" and "of Aquino".
- A chapter with a piece that the lexicon made too long is not kept as done, and the book is not put together: the library
  would cut that piece without a pause (`library_cuts` counts as it does).
- Pieces are cut on the sounds before the lexicon, so a book is cut alike with and without it. A book that was started with
  another lexicon is rendered again from its first chapter, not resumed; `--repause` and `--stitch-only` refuse
  `--lexicon`.
- To add a word, add it at the end of the file: `tests/test_kokoro_lexicon.py` tries every entry against the real
  tokenizer, in quotation marks and brackets, before a vowel and as a possessive. How to write one: `.claude/skills/custom-book/references/pronunciation.md`.

## Custom books (EB-509)
Audio series and courses that are written for Joe from his own books (the Summa modules, the Spanish course on *Monte
Cristo*) are worked on with the `custom-book` skill (`.claude/skills/custom-book/`). Each series is a git repository of its
own under `output/`, without a remote, with a one-page `STATE.md` that says where it stands and what waits for Joe. Their
text, and anything from their sources, never enters this repository.

## Visual QA System
KFX → PDF (via Calibre) → PNG (via Poppler) → VLM grader (two-pass: detect, then score).
Checks: heading hierarchy, TOC accuracy, footnote rendering, page breaks, image placement.
**Default provider: `local`** (`config/settings.json` → `visual_qa.provider`) — a free, local
OpenAI-compatible VLM endpoint, $0 per book. `cloud` (OpenRouter, `cloud_model`
`qwen/qwen3-vl-30b-a3b-instruct`, needs `OPENROUTER_API_KEY`) and `claude` are alternate providers,
not the default. (The old "cloud/OpenRouter primary, SCRUM-281" wording was stale — corrected under EB-390.)

**Endpoint/model resolution — verify the *resolved* values, not just config (EB-390, EB-392):** one
shared resolver, `resolve_local_vqa_target()` in `tools/visual_qa.py` (used by `visual_qa.py` and
`tools/vqa_determinism_check.py`), decides the local base URL/model with precedence
cli > env > config > default — there is no hardcoded fallback anywhere in this code path any more.
`tools/scan_bench.py` does **not** call this resolver: it pins `provider.base_url`/`provider.model`
directly from `data/scan_bench/manifest.json`'s `provider` block (a fixed target for the whole
13-book corpus, by design — see `data/scan_bench/README.md`), then re-probes that same pinned
target per book via `LocalVisionProvider.describe()`/`probe_endpoint()` to detect drift; it never
reads `LOCAL_LLM_BASE_URL`/`LOCAL_LLM_VISION_MODEL` for target selection (`child_env()` only *sets*
those vars for child processes, from the manifest). `LOCAL_LLM_BASE_URL` overrides `visual_qa.local_base_url`;
`LOCAL_LLM_VISION_MODEL` overrides `visual_qa.local_model` (`visual_qa.py` loads `.env` at import via
`load_dotenv(..., override=False)` — a value already present in the process env, even an empty
string, wins over `.env`; an empty-string env value is otherwise treated as unset and falls through
to config). A missing `visual_qa.local_base_url` with no CLI/env override either is a hard error
(`VqaTargetError`, exit 3), not a silent fallback. Live state as of EB-392 (2026-09-05): the served
alias is `sb-vision` at `http://192.168.1.33:8080/v1` (config `visual_qa.local_model` /
`local_base_url`); `http://localhost:8000/v1` is the Flash **text** gateway (`sb-chat` lives there
too) — it answers `/v1/models` but 500s on a vision request, so pointing VQA at it is exactly the
EB-377 failure mode this resolver exists to prevent. Always confirm the *resolved* value — every VQA
report now carries a `provider_resolved` block (`base_url`, `model_requested`, `model_served`,
`n_ctx` + `n_ctx_source`, `n_ctx_train`, `total_slots`, `model_path`, `build_info`, `probe_ok`,
`batch_size_effective`, `max_tokens_effective`), and `visual_qa.py --provider local` logs the
resolved target and the probed server identity at startup — rather than trusting config or `.env` in
isolation.

**Adaptive context budget (EB-350/EB-392):** `sb-vision` serves `n_ctx` 32768 (SB-231), when it is
running at all (*R9700 node: on demand*); `LocalVisionProvider` probes `/v1/models` (`data[].meta.n_ctx`) and `/props`
(`total_slots`, `model_path`, `build_info`) and sizes batch size / output budget to fit whatever
window it finds, so an 8192 server degrades to smaller batches instead of silently overflowing into
`api_failure`. An explicit `--n-ctx` (or `LOCAL_LLM_N_CTX` env var) always wins over the probe —
`n_ctx_source: "cli"` — and the harness always sets it from its own preflight probe. When the probe
genuinely cannot determine a window, the provider assumes the smaller, safer 8192 rather than the old
silent 32768 default, and flags the report `coverage_reason: probe_failed_conservative_window` /
`evaluation_status: evaluated_degraded` so callers that never read `provider_resolved` still see the
degraded regime.

**Determinism (EB-361, EB-392):** the local VLM grader can vary even under single-slot serving.
The September 2026 32K, single-slot check also found unsupported formatting claims. Serve single-slot
and validate with `tools/vqa_determinism_check.py --provider local --runs 2
--tolerance 0` before treating VQA scores as findings (Calibration-Sessions discipline). The check also
compares each run's resolved `provider_resolved` (a fresh provider is constructed per run, so the probe
genuinely re-executes each time) and reports `could_not_assess` (exit 2) naming the field if `base_url`,
`n_ctx`, `total_slots`, or (when both runs expose it) `model_path`/`model_served` drifted mid-check — a
server change between the two runs is a reason scores can't be compared, not a determinism finding. A
report with `evaluation_status: evaluated_degraded` (real pages/scores, but the local provider's n_ctx
probe failed for that run) is evaluable for determinism, not rejected — the verdict carries a `degraded`
flag instead.
Repeatability does not establish accuracy: manually corroborate findings against page renders before
changing book content. Current local scores are diagnostic; the scan-bench trust gate remains enabled.

**`-ValidateVisual` (`EbookAutomation.psm1`):** still passes no provider/fallback flags to
`visual_qa.py` — it runs whatever `--provider`/`--fallback-enabled` `config/settings.json` currently
defaults to. It does not pin the resolver's inputs itself.

**Batch QA cost (EB-346):** `tools/batch_qa.py` (`vqa_report_cost`) reads a book's VQA cost from the report's
`token_usage` block: `total_estimated_cost_usd`, or else `estimated_cost_usd`. The report has no top-level
`cost_usd`, which batch QA used to read, so the book cost and the batch total had read 0.

**Claude fallback:** pages with known-fallback fingerprints are re-evaluated by Claude (`ANTHROPIC_API_KEY`)
when `visual_qa.fallback.enabled` is explicitly true. It defaults to **false**, including when
the fallback config block is missing. API keys alone do not enable cloud requests.
`--full` preserves the requested 20-page/150-DPI sample on large books; it is not every-page QA.
Text analysis defaults to `llm.text.provider: local` (`sb-chat`, localhost:8000), independently of
the vision target. OCR defaults to `llm.ocr.provider: local` (`sb-vision`). Explicit paid overrides
are `EBOOK_TEXT_PROVIDER=claude`, `EBOOK_OCR_PROVIDER=gemini`, and VQA `--provider` / `--fallback-enabled true`.
See `.env.example` for the full list of required env vars. Config: `config/settings.json` `visual_qa` block.
Baselines in `data/vqa_baseline_post_274/` are standardized to KFX→Calibre source (SCRUM-282).
`capture_pipeline` field in VQA baselines records the code branch that ran (`kfx-calibre` or `pdf-direct`); distinct from `source_format` in extraction-pipeline sidecars, which is extension-derived.
Use `compare_vqa_reports.py audit` to verify baseline page-sample parity against the current KFX corpus.
Audit exit codes (SCRUM-287): `0` all parity, `1` only `no_matching_kfx` skips, `2` real sampled-page drift, `3` infrastructure/data error (`conversion_error`, `schema_error`, or `load_error`) — investigate before triggering a Claude re-capture. Skip reasons surface per-row in the markdown table and summary.

## LLM targets (EB-403)
Three named machines live in `config/settings.json` `llm.targets`: `blackwell` (text gateway), `r9700`
(vision) and `spark`. `tools/llm_targets/identity.py` reads which build each one serves and whether it is
available now (reason codes only, never server text; it never raises on a server answer). The Spark is
reached only through Joe's operator SSH tunnel on `127.0.0.1:13000`. EA runs only SecondBrain's read-only
`Test-PilotTunnel.ps1` (accepting `owned_verified`) and never starts, stops or repairs the tunnel or parks
or unparks a machine; `tests/test_eb403_guards.py` enforces this. Spark identity is SecondBrain's sha256 over
eight fields, and `/tier-status` must be under 30 s old, serving and provenance-verified. Per-job Spark
targets exist only for task types that passed measurement (later stages).
`tools/llm_target_probe.py --target blackwell|r9700|spark` sends synthetic requests in each EA request
shape and writes a pass/fail record to `data/batch_reports/eb403-spark/` (run the known-good machines first).

## R9700 node: image by default, vision on demand (SB-301, SB-381)
SecondBrain's R9700 holds one model at a time: `sb-vision` (8080), `sb-reason` (8081) or the image server
`sb-image` (8082). Image is the default: it loads by itself after a reboot, and comes back when vision has done no
work for 30 minutes. **Claim vision before any local VQA run or `-OcrTarget r9700` job.** No EA code claims
it. From this workstation (the key accepts the cable address):

```powershell
$ssh = "$env:USERPROFILE\.ssh"
ssh -n -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=none `
    -o "UserKnownHostsFile=$ssh\known_hosts.r9700-linux" -o HostKeyAlias=192.168.1.33 `
    -i "$ssh\id_ed25519_r9700ctl_swap" r9700ctl@10.10.50.3 claim-vision
```

It prints one JSON line. `status` in place of `claim-vision` only reads the state.
- **Go only on exit 0 with `"resident":"vision"`.** Allow 210 s; a cold start takes about 50 s.
- **`held` (exit 10):** Joe has reserved the node, or a deploy is running. Stop and say so. Never work around it.
- **`busy` (exit 10):** another switch is running. Try again later.
- **`start-failed` (exit 12):** claim once more, then stop and report.
- **A claim stops whatever is running, a picture being drawn included.** `status` cannot show whether one is: a
  resident `image` is the normal state. Ask Joe before you claim, unless they started this vision job themselves.
- Nothing to do afterwards. A pause of over 30 minutes between two pages gives the card back to image, so claim
  vision again at the start of every run.

**The image server, for the illustration pipeline (not built yet).** Ming-Image-0.2-Design (MIT licence) behind the OpenAI images API:
- **Endpoint:** `http://10.10.50.3:8082/v1/images/generations`, by IP address only (a DNS name gets 403).
- **Key:** `Authorization: Bearer`, read from Bitwarden at run time. Never put it in argv, logs or manifests.
- **Batch:** run `claim-image`, and go only on exit 0 with `"resident":"image"`. When a connection drops, make one
  `status` call and fail with `taken-away` (another model is resident), `down` (nothing is) or `held` (a new
  claim was refused). Never fall back to a paid provider silently.
- **The seed goes inside the prompt text:** `<sd_cpp_extra_args>{"seed":4242}</sd_cpp_extra_args>`. As a JSON field it
  is ignored without an error. Send no steps, flow shift or sampler: the server already sets the ones Ming needs.
- **Clean up each picture:** flatten the RGBA PNG onto white, and crop the nonsense caption Ming often prints in the
  margin under an engraving. Add map and diagram labels in code. A new seed changes little; change the prompt.
- **Time:** 13 s for 1024x1024, 28 s for a 1216x1824 page.
- **Never resend after a client-side timeout.** The render continues, and the resend queues behind it.
- **Provenance:** one record per image, as SecondBrain's `docs/schemas/image-manifest.v1.md` defines.

Full runbook: SecondBrain `.claude/sb-qwen-service/tools/r9700/README.md`.
It prints one stdout JSON line (`probe_finished`), `--identity-only` is the read-only identity check (no
request, no record), and exit codes are 0 pass, 1 shape failed, 2 could not assess or unavailable, 3 config
or infra error.
The call log (`%LOCALAPPDATA%\EbookAutomation\llm-calls.jsonl`; `EBOOK_LLM_CALL_LOG` overrides;
`llm.call_log.enabled`) covers the local-model calls EA makes for intake (`LocalModelClient`), text analysis
(`text_provider.request_text`), chapter structure (`Send-ToTextLLM`), dialogue speaker attribution
(`extract_tts_text._attribute_chapter_speakers`, task `dialogue_attribution`, EB-418) and vision
(`LocalVisionProvider`: OCR and VQA), one counts-only line per HTTP attempt (per call for attribution: the openai
client retries inside the call and does not show its attempts); `outcome: ok` means the server answered HTTP 200, not that
the answer was valid. A chapter-structure answer cut off at its budget is logged `failed` with status
`OutputTruncatedError` and its token counts (EB-410). `Get-ChapterStructure` sizes that budget and the wait to the
headings the model can see, the larger of the font candidates and the `<h1>`-`<h3>` tags in the text it sends
(`Get-ChapterStructureBudget`: 80 tokens each plus 1,024, from 4,096 up to 24,576; the wait at 40 tokens a second
plus 60 s). Measured on Python in Easy Steps: 103 entries in 7,003 tokens, 93 s on the Blackwell. `Send-ToTextLLM -TimeoutSec` can only lengthen the configured or
`LOCAL_LLM_TEXT_TIMEOUT_S` wait, never shorten it. Not logged: the paid cloud providers. `tools/llm_call_report.py` summarises it (exit 0, or 3 for an unreadable
`--log`/`--config`; `--json` carries `schema` and `log_exists`). Tests redirect the log through
`tests/conftest.py`.
Stage B (EB-406) measurement tools. All run from the main working tree. Each Spark run needs
`--quiet-attested-by NAME`, because `/tier-status` has no running-request field. Raw outputs stay under
`%LOCALAPPDATA%\EbookAutomation\eb403\`. Tracked records go to `data/batch_reports/eb403-spark/` and hold
counts, hashes and fixed codes only.
- **Pins.** `tools/llm_targets/pins.py` is the one pinned child environment for every harness: routing
  variables and cloud keys are set to `""`, never deleted.
- **Text identity.** `tools/llm_text_identity.py` records the resolved text target in scan-bench
  `run-meta.json` and baseline metadata.
- **R2.** `tools/book_intake_pilot.py --machine spark` runs the EB-366 key on the Spark with private rows
  withheld (`preflight`, `trial`, `run`, `repeat-check`, `score`). `compare --blackwell <fp> --spark <fp>`
  gives the gate. A clause it could not test gives "could not assess", not "pass".
- **R3.** `tools/ocr_bench.py` runs `draw`, `build`, `sample`, `run --arm r9700|spark`, `report` and
  `clean`. `draw` refuses to overwrite the frozen page set without `--force`. An interrupted run still
  writes a record, and `report` will not pair it.
- **R4.** `tools/conversion_side_by_side.py` runs `run`, `report` and `clean`. Every arm extracts with
  `--no-cache`. A `--book` subset exits 2 and never clears. Each arm's call-log lines (its endpoint, job kind
  `measurement`) are counted: a failed or skipped call, a null chapter list, or a list with no answered call makes
  the book "could not assess" (EB-418), so a failing model never passes for agreement. It refuses to start with
  the call log disabled.
- Exit codes are 0/1/2/3, as for scan-bench. `ocr_bench` and `conversion_side_by_side` print one JSON
  `*_finished` line per command and turn an unexpected error into exit 3, so 1 is always a verdict
  ("worse" or "closed"), never a crash. The pilot prints no JSON line yet.
Per-job Spark OCR (EB-407, Stage C). OCR passed R3 and conversion text failed R2, so only
`Convert-ToKindle -OcrTarget r9700|spark` exists; there is no `-TextTarget` and no `conversion_text` list, and
the resolver refuses that task with `not_cleared`. `r9700` logs the identity and changes no
routing. `spark` directs the vision OCR the conversion does anyway (it does not switch OCR on; Tesseract is
unaffected) and forces a fresh conversion. It needs a PDF input. Before any work, `tools/intake_input_check.py`
refuses an input under an intake source root, then `tools/llm_targets/cli.py resolve --task ocr --target spark`
must pass. The parent then sets `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_VISION_MODEL`, `LOCAL_LLM_N_CTX` (and pins
`EBOOK_OCR_PROVIDER=local`, so a `.env` cannot make the job paid) around the extraction children only and
restores them in `finally`, so `-ValidateVisual` never sees them. Just before Calibre, the first step that writes
to the output folder, `cli.py check` must still see the pinned identity hash and `run_id`; otherwise nothing is
published. PowerShell only calls the CLIs: it never computes a hash or reads `/tier-status`. Refusals are fixed
codes (`unavailable:<reason>`, `not_cleared`, `reopen_eligible`, `conflict:<switch>`, `changed:<field>`,
`intake_source:<why>`) and nothing ever falls back to another machine or to a cloud provider. A paid switch
(`EBOOK_OCR_PROVIDER=gemini`, `EBOOK_TEXT_PROVIDER=claude`, or `llm.ocr.provider` not `local`) with the Spark is a
`conflict`. Exit codes of `cli.py`: 0 allowed, 2 refused, 3 usage or config error; stdout is one JSON line.
Failures and saved pages (EB-413). Whole-book OCR (`local_vlm_ocr.extract_text_ocr`) asks a failed page once more,
then rejects the book. With either `-OcrTarget`, the child sees `EBOOK_OCR_TARGET` and stops (`DirectedOcrFailed`,
exit 1); PowerShell then logs `ocr-target end ... result=failed reason=<code>` and publishes nothing: no Tesseract, no
raw-PDF conversion. `result=ok` carries `pages=` and `reused=`; a warning says when no whole-book OCR ran. Without
`-OcrTarget` a failure still falls back to the other extractors. Each page is saved as it is read in
`%LOCALAPPDATA%\EbookAutomation\ocr-pages\` (book text, never tracked; `EBOOK_OCR_PAGE_DIR` overrides) by
`tools/ocr_page_store.py`, and reused only for the same file, DPI, prompt, model and serving build, so a rerun reads
only what is missing and a layout fix needs no new OCR. An explicit `-NoCache` reads every page again. Measurement
runs never use saved pages. A `bench` run (job kind `bench`, EB-420) does: it measures a route as production runs it,
and its call-log lines are counted apart from production and measurement (`arm_calls(..., job_kind="bench")`).
Layout of a book read by OCR (EB-412). `tools/ocr_page_layout.py` (`layout_book`, then `render_book_body`) decides the
layout of the whole book once, for either machine; `format_paragraphs_as_html` and `_link_endnotes` do not touch such a
book. It drops page headers, page numbers and printer's marks by how they repeat and count across pages, joins
paragraphs, words and notes cut by a page turn, builds the headings from the book's own printed contents, and links
notes both ways. It never asks a model. The text begins (the Kindle opens there, and before it only a plate is cut as a
picture) at the first part, chapter, section or introduction heading with at least half of the book's text after it
(`_start_of_reading`, EB-431): the next paper's heading on the last page of a paper reprinted alone starts nothing.
To change a rule, add an invented page to `tests/test_ocr_page_layout.py` (or
`_shapes.py`, for other shapes of book: index, verse, contents without page numbers; or `_endnotes.py`) first, then lay the saved
pages out again: no new OCR is needed. Do not change the OCR prompt for a layout fault; it was measured (EB-406), and a
new prompt makes every saved page unusable. The result's `ocr_layout` block holds counts and page numbers only, and the
log repeats them; read it first when a book looks wrong: `contents_entries` against `contents_matched`, `notes` against
`notes_linked`, `unaccounted_lines` (read, but neither printed nor left out for a named reason; should be 0),
`broken_off_pages` (a paragraph stops in mid-sentence there: look at the page), `pictures_cut`, and `picture_pages` (the
OCR saw a picture, a plate or a caption there, but no picture of that page is in the book: look at the page). A picture
inside a sentence whose own words the OCR read as lines (a bare mark such as "Fig. 2", or the model's note on a picture;
then the words inside the picture; then its title in capitals) becomes one caption, the mark and the title, which the
sentence goes on over; the words inside it are left out and counted as `dropped_picture_words` (`_map_words`, EB-425: the
Pivot's 4 maps, 33 lines). Without that evidence, without a title in capitals, or with lines on two pages, nothing changes. A line in capitals whose
words head other pages is the title they repeat only while at most half of those pages print it in capitals; otherwise it
is a page header (EB-432: the Pivot's title in capitals over its page number stayed on pages 9 and 11 because its first
page gives the title in small letters). The scanner's
stamp ("Digitized by ...") and the page scans themselves are kept out of the book's images (`extract_pdf_images`).
Pictures of a scan (EB-414): `tools/scan_pictures.py` (`cut_scan_pictures`) cuts them out of the page scans by fixed rules,
never by a model (the OCR's own image boxes were wrong on most pages), and `render_book_body` sets each just before its
caption. Every size is measured in the page's letter height. Page 1 (the cover) and pages with images of their own are
left alone; before the text begins only a plate (a quarter of the page or more) counts. A thin ruled frame round most of a
page's letters (an older page reprinted inside a rule) is left out like the scan's dark edge, and the pictures inside it are
found on their own (EB-424: the Pivot had 23 whole pages cut, now its 5 maps); on a page of under 300 letters the frame is a
plate's and stays. A scan of two book pages side by side (wider than high) is searched one page at a time (`_fold`,
EB-470): the dark fold between them had been cut as a picture on 223 of Origen's 290 pages, 184 of them page-sized (83.8 MB
of pictures, now 1.8). A fold is a column in the middle fifth of the scan that is ink on 70% of the rows or more; a picture
that crosses it is one picture. The same measure takes off a strip of the scanner's bed beside the book (EB-490: 337
pictures in a book of 654 double pages, now 8). When the pictures cut from most of a book's pages cover most of their
page, `ocr_layout.whole_page_pictures` names those pages and the log warns: look at them. To change a rule, add an invented
page to `tests/test_scan_pictures.py` first, then cut again: no OCR is needed. It needs numpy and scipy (optional; without
them no picture is cut and the log says so). Known limits: a ruled table could be taken for a picture, a crop can
carry the top of its caption, a reader's pencil lines tie lines of print into a picture (EB-489), and an empty page of
unevenly lit grey paper can be cut as one (EB-491). A contents page that the model loses in a long run of dots, or that
times out over them, is asked once more without them and with a frequency penalty (`local_vlm_ocr.lost_in_dots`); the first request never
changes. `Convert-ToKindle -Title -Author -Year` override the file's own details.
Pages without print (EB-465). Paper lets its other side show through, and on a blank page the model reads that print or
makes up a text from it (a page of 36 invented notes, the contents a second time). Once the pages are read,
`local_vlm_ocr._leave_out_invented_text` empties every page whose picture cannot hold the text the model gave
(`tools/blank_pages.py`): almost no mark as dark as print, few faint marks, and at most one for every ten letters. Two PDF
readers must agree (MuPDF, then Poppler at the picture the model saw), and every doubt keeps the text. On 3,730 pages of ten
books it found 13, each confirmed on the scan. The log names the pages, and so does `ocr_layout.blank_pages`. The saved
pages keep what the model said, so a book read before is checked the same way without new OCR.
- It takes about 0.05 s a page, 0.35 s where the scan is JPEG 2000 (three minutes for 500 pages).
- To change the rule, add an invented picture to `tests/test_ocr_blank_pages.py` first. Not covered: strong show-through
  (not told from print), a strip of the facing page, page repair (`remediate_pages_ocr`) and the paid Gemini route. Without
  numpy and scipy nothing is checked and the log says so.
- Contents: a page headed "Contents" that lists nothing gives way to a later one that does (`_lists_nothing`; the word had
  shown through on ARC31's dedication). A printed page number becomes a scan page only by way of a page within 50 printed
  pages that shows its own number (`_Evidence.page_of`, `_FAR`), and only numbers that grow through the book count, not the
  numbers of notes. Otherwise an entry finds its heading by title, or gets no link. `contents_matched` does not say that a
  link lands in the right place: compare the pages the links lead to. ARC31: 24 of 24 entries lead to their chapter, none
  before; A6: 9 of 9, 1 before.
Chapter levels of a book read by OCR (EB-466, EB-472). The printed contents says what is a part and what a chapter, also
where the page prints only the title: a heading that a contents entry leads to gets that entry's level
(`_level_by_contents`). On the ten saved books five are unchanged. ARC14: 28 of 29 entries find their heading (3 of 4
before), and its 25 chapters, numbered in words, stand as h2 under the three sections, now h1; they were h3, 15 of them
with the number as a heading of its own. A6: its 8 chapters are h1, not h3. ARC31: its 3 parts are h1 and its chapters
carry their number. Genesis: every chapter is found, and author names no longer run into the next entry.
- Numbers before a title ("One", "1.", "Twenty-one") count only while they go on by one (`_number_titles`), and a line
  above such a title ends there. Numbers that go on over "Section I" to "Section III" make parts of the sections and
  chapters of the titles. A number alone above a title is the chapter's only when the contents gives that title that number
  (`_numbers_chapter`); otherwise it may be a page number (Origen).
- A heading with the words of a title that stands elsewhere is h3 (the note headings of B5), and a title that the contents
  gives once is a page header after three pages with it as header; one given to every part ("Commentary") is not.
- Open: "Notes" and "Conclusion" inside a chapter are h1 (EB-486).
- To change a rule, add an invented book to `tests/test_ocr_page_layout_levels.py` first.
Titles and running heads of a book read by OCR (EB-469, `_is_header`). Of several lines with the same words the first is the
title and the later ones repeat it, whatever their letters. Before, a line in capitals was the title when most copies were
in small letters. ARC31 prints its running heads in capitals on left pages only, so its Epilogue, Bibliography and Index
lost their title or came again on every second page. On the ten saved books 57 running heads go, 8 titles come back and
six books are unchanged; every changed line was read.
- A copy on a half-title or title page (`title_pages`, a page of a few short lines) does not count as the first.
- A marked line that the contents gives, or a word such as "Index", is a title also when the page before ends without a full
  stop. It is not when a page number stands beside it or its title has had a page already (`titled`).
- "NOTES TO PAGES 23–31" at the top of a page is always a running head. "Epilogue:" over a second heading is one title when
  the contents gives both in one line.
- Left: a head whose number the pages around do not confirm (5 of some 5,000 pages). To change a rule, add an invented book
  to `tests/test_ocr_page_layout_running_heads.py` first.
Two book pages on one scan, read by OCR (EB-487, `tools/ocr_double_pages.py`). The right page's number and head stand in the
middle of such a scan, and the printed numbers grow by two a scan, so no rule for page numbers held. `book_pages` takes each
scan p apart into the pages 2p and 2p + 1 before the layout, and `by_scan` turns the numbers back into PDF pages after it.
Origen: 39 of 43 contents entries find their heading (it found no contents before), h1 220 to 48, 383 running heads out of
the text (1 before). The other nine saved books are unchanged. `ocr_layout.double_pages` and the log give the scans taken apart.
- Such a book is known by its page numbers alone: n and n + 1 on a scan, the same n - 2p on five scans or more, and on at
  least half of the scans that show a number. Without printed numbers it is laid out as before.
- The right page begins at its number or the head over it; else at a head known from scans nearby, at the head that also
  stands on top of the scan, where text goes on after the left page's footnotes, or at a title. A scan that shows none of
  these stays in one piece (Origen: 75 scans with text on both halves). All 181 cuts in Origen are right by the coordinates
  of the PDF's own text layer.
- To change a rule, add an invented scan to `tests/test_ocr_double_pages.py` first, then join the pages of ordinary saved
  books two by two and compare with their layout page by page: Origen alone shows neither footnotes nor heads with a full stop.
- Left: Greek and Latin versions side by side on some 80 pages of Origen come out column by column (EB-493).
Endnotes of a book read by OCR (EB-468, `_link_endnotes`). Before, a mark was linked only to a note on its own page or the
next. Now the marks left over are matched, all at once and in order, with the paragraphs that begin with a number
(`_pair_endnotes`): equal numbers, each note after its mark, and only a pair that every best match has. A numbered list
counts as notes only when most of it, and most of the marks between, find their partner. Endnotes stay where the book prints
them. On the saved pages of the five EB-420 books with endnotes, 61 notes were linked before and 2,731 now; marks without a
note fell from 2,703 to 26. A1, Wilson and ARC14 came out byte for byte the same.
- A misread mark (18 for 48, or 1, 2, 3 for 71, 72, 73) gets the number of its place, only between two sure marks of one
  unbroken count with as many marks as notes (`_fill_between`; counted as `repaired_note_marks`). Of 58, 55 were found on
  the scan and all 55 were right.
- `references_without_note` counts the marks that stay plain figures, `empty_notes` the notes that held only their own
  number (left out). The log says "N of M notes linked; K misread marks put right; J marks have no note"; the bench reads
  the words "N of M notes linked", so keep them.
- `_link_endnotes` in `extract_tts_text.py` (the text-layer linker) no longer runs on such a book even when no note was
  linked: it would only guess.
- A line that opens a page of notes ("10. Ibid., p. 77.") is no page header when the next numbered line goes on with the
  count (`_begins_list`); ARC31 had lost two notes. The layout no longer depends on Python's hash seed.
The Spark is the default OCR machine (EB-416, Joe's decision 2026-12-19 on the quality evidence: on the same scan it
linked 740 of 769 notes, the R9700 337 of 747, and on degraded pages the R9700 refused 13 of 32, the Spark none). With no
`-OcrTarget`, a PDF read whole by the local vision model (`-UseGemini`, `-UseVision`, or routed to OCR because it
has no text layer: EB-394) goes to `llm.ocr.default_target` (`spark`) and is checked exactly as `-OcrTarget spark`. A non-empty `EBOOK_OCR_DEFAULT_TARGET` overrides it, and `none`
turns it off. If the default is refused (Spark unavailable, build not cleared, input under an intake root), the conversion
stops with the reason and a hint to pass `-OcrTarget r9700`; it never moves to the R9700 by itself. An explicit
`-OcrTarget` wins. Page remediation (`-GeminiRemediate`, `-OcrPages`), a paid OCR provider and a direct Python run get no
default. `pins.pinned_env` sets `EBOOK_OCR_DEFAULT_TARGET=none` for every harness, so scan-bench and the regression tools
keep their own routing. `Invoke-ConvergeLoop` calls `Convert-ToKindle`, so its vision strategy uses the default too.
Clearing is Joe's decision: `llm.targets.spark.cleared_for.ocr` lists the approved builds (first entry approved
2026-12-16 on the R3 report), and no agent adds one without Joe's explicit yes. An entry is
`{"identity_sha256": "<64 hex>", "fields": {checkpoint, revision, precision, kv_precision, context (int), alias,
image_id, source_revision}, "evidence": ["<report path>", ...], "date": "YYYY-MM-DD", "cleared_by": "<name>"}`.
Entries are validated strictly: a malformed one, one with an unknown key, or one whose hash is not SecondBrain's
sha256 of its own eight fields clears nothing. A served build that differs from a cleared one only in `image_id`
or `source_revision` gives `reopen_eligible` (a passing R1 probe on the new hash is enough evidence to add it);
any other difference is `not_cleared` and needs the full measurement again.
Plan: `docs/plans/2026-12-12-001-feat-eb403-spark-measure-then-offload-plan.md`.

## Scan routing (EB-394)
`Convert-ToKindle` decides the route of a PDF before extraction (`Get-EbookSourceRoute`, which runs
`tools/classify_source.py`): `ocr` when at least 90% of the pages give under 50 characters of text (PyMuPDF), `text`
otherwise. On 63 bench and archive PDFs and 435 library PDFs it gave no false positive, and no book fell between 0.70
and 0.96. `EB394_LIVE=1 python -m pytest tests/test_classify_source_route.py` checks the real bench and baseline PDFs.
- Route `ocr`: the book is read whole by the local vision model (`--use-local-ocr`) on the default OCR machine (the
  Spark), with every check of `-OcrTarget spark`. A refusal stops the conversion with a fixed code and hints; it never
  falls back to Tesseract, another machine or a paid provider. Route refusals: `conflict:NoAutoOcr`, `route:not_pdf`,
  `route:paid_provider`, `route:no_target` (the default is `none`, as under the harness pins); the EB-407 and EB-416
  refusals apply as well. A file under an intake root (`F:\Books\_Needs_Review`) is refused on the Spark (R13): pass
  `-OcrTarget r9700`.
- `-UseOCR` on `Convert-ToKindle` forces the `ocr` route (on `Convert-ToTTS` it still means Tesseract). `-NoAutoOcr`
  turns routing off and sets `-NoCache`: the book converts from its text layer, with the extractor's Tesseract fallback
  (SCRUM-148) when it gives almost no text. `-UseGemini`, `-UseVision`, `-GeminiRemediate`, `-OcrPages` and
  `-DirectConversion` are the caller's own route (`reason=caller`). An explicit `-OcrTarget` on a book with a text
  layer keeps its EB-407 checks, and the route line notes `ocr_target_unused=`.
- The log line is `Kindle: route=<ocr|text> reason=<code> low_text_pages=N/M`. A refusal is `Kindle: route refused
  reason=<code>` or `Kindle: ocr-target refused ... reason=<code>`. If the pages cannot be counted, the route is `text`
  with `reason=classifier_failed` (WARN); a `text` book with some page-image pages gets a WARN that they are not read
  whole. The result carries `Route` and `RouteReason`.
- Callers: `Invoke-EbookPipeline` (a routed book whose OCR fails stays in the inbox with a strike; 3 strikes skip it),
  `Invoke-ConvergeLoop` (one whole-book OCR iteration for a routed book, without the preflight recipe; its `ocr`
  strategy is dropped for a book with a text layer), `batch_qa.py` (passes `-NoAutoOcr`: sweeps never read a book
  whole) and `scan_bench.py` (`run --ocr-target r9700|spark`).
- The extractor never starts a whole-book vision OCR by itself. OCR debris on a book with a text layer is a warning
  that names EB-420. Kindle-mode `--ocr` without `--html-extraction` runs the legacy pypdf extractor, not OCR.
- A scan that carries an OCR text layer routes `text` (Joe's decision on the EB-420 result, 2026-12-23), and the log
  says how to read it again (EB-479): `Kindle: hidden_text_share=N -- ... Convert-ToKindle -UseOCR reads all N pages
  again on the spark (about N min)`, one line, also from `Invoke-ConvergeLoop`. It comes when 90% or more of the
  characters on 25 sampled pages are drawn hidden (`tools/hidden_text.py`: render mode 3 or opacity 0;
  `classify.route_hidden_text_share`). Of the 63 bench and archive PDFs that is 26, and every other text-routed one has 0.
  Route, text and output do not change; the result carries `HiddenTextShare`. No line under `-NoAutoOcr`, `-UseOCR` or
  another route of the caller's own.
- Such a layer's font and line sizes come from the scan, not the type.
  Text in a monospace font that is all hidden on its page is not taken for code (`_hidden_monospace_pages`, EB-430): a
  layer set in Courier had come out as one `<pre>` a page (Phoenix 461, Wilson 517; now none, and Phoenix links 516
  notes, not 1). Courier that is drawn on the page stays code (Codex). For the line sizes see "A scan's fitted OCR
  layer" (EB-434).
- The scheduled pipeline task (`Install-EbookScheduledTask`) stops a run after `scheduler.time_limit_hours`, 8 by
  default (`Get-EbookTaskTimeLimit`; a value not above zero is ignored, never above 72), not the 1 hour it had (EB-422).
  A whole-book OCR takes about 14 s a page on the Spark (OCR and text check), so 8 hours is about 2,000 pages. A run
  stopped at the limit leaves the book in the inbox without a strike; the next run starts it again and reads only
  the pages not saved (EB-413). Processes the run started (the Python extractor, Calibre) may outlive the stop: not
  tested.
- The task is `\EbookAutomation\EbookAutomation-Pipeline` (EB-459; `scheduler.task_path` and `task_name`), in the
  folder ClaudeInfra's task standard (INFRA-404) gives this project, beside `EbookAutomation-PatternDBSync`. It runs
  `pwsh.exe` hidden from the project folder, logged on as S4U (session 0: it runs signed in or not, and no console
  window opens) unless `scheduler.logon_type` says `Interactive`; ClaudeInfra's weekly compliance audit expects S4U
  unless its task registry declares the task Interactive. Register it from PowerShell 7 started as Administrator
  (`Install-EbookScheduledTask`; `-Force` replaces it). Before EB-459 it could not be registered: at the root its name,
  `EbookAutomation`, was the folder's ("Cannot create a file when that file already exists", which it reported as
  missing administrator rights), and it ran `powershell.exe`, which cannot parse the module. Its first run
  (2026-12-22) made a KFX in session 0: Calibre's KFX step (Kindle Previewer) works there, so S4U needs no desktop.
  Should it ever fail there, the AZW3 fallback still makes the book, and `logon_type` `Interactive` is the switch. The
  first run comes one interval after registering, not at once: the trigger's start time has passed by then, and Task
  Scheduler does not count it as missed.
- Plan: `docs/plans/2026-12-19-001-feat-eb394-route-scans-to-whole-book-ocr-plan.md`.

## Text layer against whole-book OCR (EB-420)
Result (2026-12-23, `data/batch_reports/eb420-text-layer/conclusion.md`): could not assess by the frozen rules, so
routing stays as it is. In all 5 books measured by both routes, whole-book OCR had fewer wrong words (0 to 9 in 1,000,
against 16 to 101). Its faults lay elsewhere: unlinked endnotes (EB-468) and invented text on blank pages (EB-465) are
fixed; heading levels and running heads (EB-466, EB-469, EB-472) and a cut page fold (EB-470) are open. Routing by default is asked again after EB-466, EB-469 and EB-472, with a smaller new draw.

`tools/text_layer_bench.py` converts the same scans by both routes and judges them: `prepare`, `draw` (the set file
`data/batch_reports/eb420-text-layer/set.json`, pass marks included; `draw --freeze` seals the judging code and the
census), `census` (S0 to S3, and the hours a route-all rule would cost), `run --arm text|ocr`, `measure`,
`report [--interim]` and `clean`. Everything that decides a number or a verdict is in `tools/text_layer_judge.py`, the
one file the freeze digest covers: a change to it after the freeze needs a new dated freeze.
- Runs go from the main tree. A Spark run needs `--quiet-attested-by NAME`, and Joe attests each Spark phase himself.
  The first record of each route is the one scored; `--again` adds an attempt that is listed, never scored.
- `measure` aligns each route's words with the judge's sealed transcriptions (E, wrong words per 1,000) and counts
  contents entries found (F), false headings (P) and linked notes (N). A passage the aligner cannot place is listed in
  the local `absent/<id>.json` with three words to search for; the judge answers in `judgments/<id>.json`, whose digest
  is sealed at first use in the tracked `judgments-seal.json`.
- `report` gives exit 2 (`changed:<field>`) when the judging code, the census, or a book's set, reference,
  transcription, judgments or source digest differs from the freeze; otherwise 0 for the routing candidate, 1 for any
  other class, 2 for could not assess. Config errors are 3.
- The books file, references, transcriptions, run logs and absent lists hold book text and stay in
  `%LOCALAPPDATA%\EbookAutomation\eb420\`; the tracked files hold counts, page numbers, digests and codes.
- Plan: `docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`.

The question again, on six books no rule was made on (EB-494, Joe's decisions D1 to D4 of 2026-12-23): `tools/hidden_layer_bench.py`.
Three books for each kind of hidden layer, set in one font (EB-434's test) or in several; each kind gets its own answer:
`route` when OCR is ahead in all three, `leave` when the text layer is ahead in one or nothing is clearly better in two,
else `open`. Routing changes only by a ticket of its own, on Joe's word.
- Commands: `pool` (which PDFs of the library were not used for tuning; local), `books` (the seeded order, ids F1.. and S1..), `prepare`,
  `draw`, `freeze`, `headings --book ID [--score]`, `report`; `run`, `measure` and `clean` are `text_layer_bench.py`'s, with this
  set. The work folder is `%LOCALAPPDATA%\EbookAutomation\eb494\`, the tracked one `data/batch_reports/eb494-hidden-layer/`.
- The rules are in `tools/hidden_layer_judge.py` (the false headings and the answers) and in the frozen
  `text_layer_judge.py` (the rest); the freeze covers both, so change neither between the freeze and the last run.
- P counts false headings only: a judge compares 12 extra headings a route with the page, without knowing the route.
  A judged sheet is never drawn again.
- After a timeout, or when the Spark went away, one more run counts (`second_run_after` in the set file). The time limit
  is 600 s and 45 s a page.
- `report` refuses (`changed:<field>`, exit 2) also when the judged runs were made by different converter code
  (`pipeline_hash`): from the first scored run to the last, nothing that changes the extractor or the layout is merged.
- Plan: `docs/plans/2026-12-23-001-feat-eb494-hidden-layer-routing-new-draw-plan.md`.

## The clean-up pass before Calibre (EB-514)
`Convert-ToKindle` runs `tools/fix_engine.py` on the extractor's HTML or TXT (stray spaces, empty paragraphs, index entries cut in
two), then the content filter, then Calibre. The kit runs and the extractor's counts end before it, so for a long time nobody saw
that it broke notes: of the 16,684 references of the 50 kit books 899 led nowhere in the finished book. It also ended with an
error on two books (a backslash in the text) and took the indentation out of code. Look at a fault of the finished book here too.
- Its index step works from the first paragraph that looks like an index heading to the end of the book, which is often the notes
  or plain text. So `_joint` joins a line to the one before it only where that one stops short: a comma before more page numbers or
  a year, or a hyphen or dash inside a word or a range of pages. A verse reference in the line before is no sign: that rule had
  made 2,227 joins, nearly all wrong.
- A paragraph with a note's anchor is never joined to the one before it, and nothing is joined over a heading, a picture or the
  border of the footnotes. The tags of both pieces stay.
- `<pre>` blocks are taken out before the steps and put back after them (`_take_out`, `_put_back`): 1,078 changes to code before.
- 50-book kit: 320 joins (2,538 before, two books not counted), each of them read; every reference has its note, and no letter and
  no italics are lost. About a dozen right joins are not made any more, eight of them over the border of the footnotes.
- Three checks look behind the extractor now. `clean_up_faults` in `tools/test_pipeline.py` runs the pass on a book's HTML and
  compares note links, code and letters; `tests/validate_against_baseline.py` asks it for each of its ten books. The module warns when the
  pass fails (`the clean-up pass failed (exit N)`), and last of all `Get-EbookNoteLinkFault` looks at the HTML that Calibre is
  given: `note links in the HTML for Calibre: N lead nowhere (...), M ids stand twice`.
- Left: the space before a full stop goes everywhere, which mends "hello_world .py" and breaks "Using .NET" (EB-515).
- To change a rule, add a case to `tests/test_eb514_clean_up_pass.py` first, then run the pass on all 50 books and read the joins.

## Calibre time limit (EB-423)
Each Calibre step of `Convert-ToKindle` (the KFX or AZW3 conversion, the AZW3 fallback, and AZW3 to KFX) runs through
`Invoke-CalibreStep` with a time limit: 300 s plus 4 s a MB of what Calibre is given, the `images` folder beside an HTML
file included, and never more than a day (`Get-CalibreTimeLimit`; `kindle.calibre_timeout_base_s` and
`kindle.calibre_timeout_per_mb_s`; a value not above zero is ignored). The slowest of 455 logged conversions took 334.5 s for 172 MB, well inside its limit of 988 s.
Kindle Previewer, which Calibre's KFX Output runs, sometimes hangs in its own retry after "Enhanced Typesetting: Not
Supported". Before EB-423 the conversion then waited for ever.
- On the limit, `Stop-EbookProcessTree` stops the step and every process under it, deepest first, through WMI
  (Stop-Process can fail on Kindle Previewer). Stopping ebook-convert alone left Kindle Previewer running for days. A
  live check stopped ebook-convert, calibre-parallel and the `java.exe` converter under it, and nothing else. A
  half-written output file is removed.
- A KFX step that reaches its limit goes on to the AZW3 fallback (WARN). An AZW3 fallback that reaches it fails the book
  (ERROR). An AZW3 to KFX step that reaches it keeps the AZW3 (WARN). With `output_format` `azw3` the one step failing
  fails the book. The log line is `Kindle: Calibre (<step>) passed its time limit of N s; stopped it and the processes
  under it (...)`.
- Only processes started by the step are stopped: Calibre windows Joe has open are not under it.

## Page checks on two machines (EB-411)
Two checks of a converted page, each measured before it may be used. Only the text check is wired into conversions.
- `tools/text_qa.py` (Blackwell, `sb-chat`) reads the page's text and reports garble, boxes, stray codes, split or
  merged words, running headers, repeats and lost words. Each claim must quote the page; a claim whose quote is not
  there is dropped and counted.
- `tools/layout_qa.py` (Spark) reads the page image. The model only describes each block; `judge_blocks` decides
  what is a defect. To change what counts as one, change that function, not the prompt.
- In both, a failed, truncated or malformed answer is `status="failed"`, never a clean page (EB-410).

The text check runs on every book read by whole-book OCR (a `-UseGemini`/`-UseVision` PDF on the local vision model,
the Spark by default). Real converted scans showed it was worth that (EB-411 comment 20922): on The Pope and the Council
there were 9 claims, and the 5 compared with the scan were all real; on a 502-page second book there were 104 claims,
mostly real misread words, in 18 minutes. The layout check gave 132 false claims on one book, so it stays unwired.
- `Convert-ToKindle` runs `tools/text_check_book.py` last, after Calibre, the VQA and the EPUB copy, so it holds up
  nothing. It takes about 2 s a page. It is advisory: it never blocks or withdraws the book, and a check that fails or
  cannot run is a warning. `-NoTextCheck` skips it, and `Invoke-ConvergeLoop` always passes it. The log gives the
  claims by kind and their pages, the pages the machine did not answer (look at those), and the report's path. The
  result object carries the tool's JSON line as `TextCheck`.
- The tool renders the book with Calibre (a short-named copy, so a long file name cannot break it) and sends each
  page's text to `text_qa.check_page`. A page without text is not sent. It probes the text machine first, stops after
  5 failed pages in a row, and refuses a paid text provider (`EBOOK_TEXT_PROVIDER=claude`). It imports `visual_qa`,
  which loads `.env`, before it reads the provider. The reports (`.text-check.json` and `.md`) quote the book and stay
  in `%LOCALAPPDATA%\EbookAutomation\text-check\` (`EBOOK_TEXT_CHECK_DIR` overrides). Stdout is one
  `text_check_finished` line of counts and page numbers. Exit codes: 0 nothing claimed and every page answered;
  1 claims or unanswered pages; 2 could not assess (`unavailable`, `paid_provider`, `failures_in_a_row`,
  `no_page_answered`, `no_text`); 3 config or infra error. Page numbers are pages of Calibre's PDF, not of the scan.

`tools/qa_bench.py` (`draw`, `run`, `report`, `clean`) measures them on pages with planted defects: clean passages
from library EPUBs plus twins with one known defect, rendered by `visual_qa.convert_to_pdf`. The `dev` set is for
trying prompts. The `test` set uses other books and is committed with its pass marks before any scored run; do not
tune on it. Pages and answers hold book text and stay in `%LOCALAPPDATA%\EbookAutomation\eb411\`; the tracked files
in `data/batch_reports/eb411-qa/` hold digests and counts. Scored Spark runs need `--quiet-attested-by NAME`.
Exit codes are 0/1/2/3 as for `ocr_bench`.
- The first two complete test runs of an arm are the ones scored, and the report lists every run, so running again
  cannot turn a fail into a pass. Do not change the checks or the bench between two scored runs: a run records the
  digest of the code that judges it, and two digests give "could not tell".
- What counts as a find is read from the set file (`counts_as_found`), not from the code.
- The clean pages are plain prose. A pass allows the next step, counting false alarms on real converted pages (small
  notes, figures, tables, contents lists). It does not by itself connect a check to conversions.
- Calibre starts a new page at every `h1`/`h2`, and shrinks the whole document when one line is wider than the page.
  `draw` refuses a render where an item spills over or the body type is not 15 pt, the size of our real pages.

## Scan-Bench Harness (EB-392)
A fixed 13-book scan-quality benchmark corpus (`data/scan_bench/manifest.json`) that mirrors the
production PDF-to-KFX conversion path plus local-only VQA, so every later EB-391 phase is measured
against the same books the same way. Full operator runbook, manifest schema, and interpretation
guardrails: `data/scan_bench/README.md`. Five subcommands in `tools/scan_bench.py`: `preflight`
(refuses to start a run whose results could not be trusted), `run` (two-stage convert+grade
orchestration, resumable), `compare` (diff two runs/baselines), `report` (render a run's/baseline's
`report.md`), `promote` (copy an allowlisted run into `data/scan_bench/baselines/<label>/`).

Exit-code convention (eb370 0/1/2/3): 0 = all-success, 1 = WARN (expected partial for row 0), 2 =
FAIL (a guardrail — e.g. 100% failure in a stage, or `promote`'s validation gate refusing an
incomplete/interrupted run), 3 = infra/argparse error (`ArgumentParser.error()` is overridden to
exit 3, not argparse's default 2, which this tool reserves for FAIL).

Real captures must run from the main working tree (`F:\Projects\EbookAutomation\`), **never** a
worktree: `archive/`, `test-corpus/a2-pilot/`, `inbox/`, `processing/`, and `output/` are gitignored
data directories that only exist in the main tree, and junctioning them into a worktree has
previously destroyed the main tree's data on worktree cleanup (see the Project-Specific Mistakes
junction-hazard note above). Code lands via PR before the run.

Every real (non-`--dry-run`) `run` invocation prints a one-line JSON envelope to stdout at start
(`{"event": "run_started", "run_id": ..., "run_dir": ..., "label": ...}`) and finish
(`{"event": "run_finished", "run_id": ..., "exit_code": ..., "status_counts": {...}, "vqa_trusted":
...}`); a long run (a full 13-book pass, especially with VQA) should be launched in the background
and polled via `<run_dir>/run-summary.json` rather than waited on synchronously. `--run-label
<label>` (on `run --resume` and `promote`) or a bare label positional (on `compare`/`report`)
resolves to the newest run dir under `runs/` whose name ends with `-<label>`, so a single `--label`
from the original `run` invocation is enough to drive every later step without capturing the
generated run id by hand.

Since EB-394 the bench measures the production route: a real `run` needs `--ocr-target r9700|spark` (a Spark run
also needs `--quiet-attested-by NAME`), and the machine is recorded in `run-meta.json`. Each row records the
predicted and the logged route and any refusal (`convert_refused`); a routed row's timeout is
`convert_ocr_base_s` + `convert_ocr_per_page_s` per page. A run from before routing is not resumed for conversion,
and `compare` against one names the route gap. Run `preflight --ocr-target <machine>` first.

Raw runs (`data/scan_bench/runs/**`) are gitignored — everything a run produces (`kfx/`, `logs/`,
`vqa/`, `determinism/`, `run-meta.json`, `run-summary.json`) stays local. `promote` is the only path
from `runs/` into `data/scan_bench/baselines/<label>/`, which IS a tracked, PR-landed allowlist
(`run-meta.json`, `run-summary.json`, `report.md`, `manifest.snapshot.json`, VQA/determinism
report JSON — no `.kfx`, no `.intermediates/`) — see the Worktree Policy section above:
`data/scan_bench/baselines/**` is not exempt from worktree enforcement.

## Chapter detection (EB-383, EB-426, EB-427)
Fixes for books where the extractor found no chapters, each measured on the 10 baseline books and the 8 EB-383 books
(`processing/batch-2026-06-07`) before and after. 14 of the 18 came out the same as before.
- A chapter label on a line of its own ("Chapter II", "CHAPTER ONE", "Part 2", "Volume IV") is never joined to the line
  before or after it by the page-fragment rejoin (`_is_structural_label` in `rejoin_html_fragments`). Crowley had lost
  all 3 chapters that way; Decline gains one h3.
- A chapter title printed as a picture: `_mark_picture_titled_bookmarks` (end of `extract_bookmarks`) flags a bookmark
  `title_is_picture` when its page opens with a picture in the top fifth, at least 30% of the page wide, with the text
  starting below it. `format_paragraphs_as_html` then writes the bookmark's title as that page's `h1`, ahead of the page
  fallback (`bm_page_best_para`, which there picks the epigraph or an empty centred line). A paragraph that matches the
  bookmark, by `_match_bookmark` or by the same letters without the chapter label (merged words, "16:" prefix), keeps the
  page's own heading instead. Genesis 6: 0 of 99 chapter headings, now 99.
- The contents region (FIX 2) no longer stretches past the first pages to a late "Table of Contents" heading (Woodworker:
  536 words of body, now 34,840).
- The heading counter in `test_pipeline` (`extract_baseline_from_html`, `validate_html`) and `batch_qa` counts a heading
  written over two lines (`re.DOTALL`). Baseline counts moved by exactly what that adds on master's output.
- The chapter level (h1) is the largest heading size used on 3 pages or more, else the largest (F2, EB-427): Versluis's
  one 30 pt line no longer makes its 15 chapter titles h3. On the 45-book kit it finds chapters in Versluis (h1 0, now
  15), Israelology, Return of the Gods, Genesis (Barton), the Dead Sea calendar book, Codex Magica and Sarker. Known
  cost: on scans with an OCR layer, many lines that were already false h3 headings become h1 (h1 count: Kass 1 to 28,
  Phoenix 1 to 8, now 5, Pegis 1 to 9, Wilson 1 to 3; EB-434). Where the headings stand no longer matters to the notes
  (EB-450; see "Note entries").

## Note entries (EB-428, EB-440, EB-450, EB-497, EB-439, EB-501, EB-502, EB-503, EB-506, EB-507, EB-508, EB-511, EB-513)
- One-line note entries in a row (EB-428): in note contexts only (the footnote zone, or type more than 0.75 pt smaller
  than the body, from `_book_text_metrics`), a line that starts with the next note number followed by a letter, quote
  or bracket, at the notes' left edge, after a line that ends short, starts a new paragraph
  (`extract_with_pdfminer_html`). On the 45-book kit 14 books change and none loses a word: someAuthor links 9 more
  notes, r09 81 more (118 gained, 37 lost, all on the reference's own page), block1 one fewer; genesis6's numbered
  contents and endnotes stand one entry to a paragraph (2,563 more paragraphs). r09's title-case running
  headers, which this had put into sentences, go with EB-458.
- Notes whose first line is set in (EB-513, `_notes_called_for`). EB-428 looks at the notes' left edge only, so in a book that
  sets each note's first line in like a paragraph's it saw none. Such notes were told apart by luck: a short last line passed
  for a centred one. After a full last line the next note ran into the one before it and had no link. Now the raised numbers
  of a page and the numbers that its lines in small type begin with are matched all together, in order (`_sure_pairs`), and
  each line found begins a paragraph, wherever it stands.
  - Not such a line: one at the notes' left edge under a line that stops in mid-sentence ("1 Sam. 30:4"), and a piece of a
    printed row a word space behind the piece before it.
  - A note found this way is a footnote also above the bottom 15% of the page, and so is what stands under it in small type
    (`_called_note`). Otherwise the page's footnotes come out in two blocks, and only one of them is linked.
  - `rejoin_html_fragments` looks past a page number under short notes too; it had gone into the sentence ("Over the course
    108 of the").
  - 50-book kit: 10 books change, the other 40 are byte for byte the same. References linked: r09 1,522 of 1,523 (958 before),
    astrobiology 814 of 820 (631), Dionysius 552 of 553 (532), monumental 90 (85), Schurer 328 (324), csapp 12 (11). The 777 new
    links in the first five were compared with the PDF, by program or by eye: each mark and its note stand on one page. 22 page
    numbers are out of the sentences, and no other word is lost.
  - Known costs: one right link in monumental (page 298 has two notes 1, now in one block, and `_link_footnote_divs` takes a
    number once), and three lines of Hebrew in block1 (page 566) stand after the next note. In Phoenix (page 243), a
    poor scan, a paragraph breaks at a speck read as a raised 1.
  - To change a rule, add an invented page to `tests/test_eb513_notes_set_in.py` first, then compare the links one by one.
- Notes that begin with their number and a full stop, "12. text" (Strategy 5, `_link_inline_note_paragraphs`; EB-440, EB-450,
  EB-452). Each reference had got the next free note with its number, so one that could not be read shifted all that
  followed. Now the numbers are matched all together (`ocr_page_layout._sure_pairs`), in two ways: in order through the
  book, for notes after each chapter or at the back (`_pair_notes_in_order`), and page by page, with the notes that the next
  page prints before its own (`_pair_footnotes_by_page`). The pages count when they give three quarters as many pairs: such
  a book has footnotes, and only these are linked. Chapter headings play no part.
  - Under a tenth of the references there are no notes. Where the numbers fit two chapters equally well, neither is linked
    (one chapter's notes are missing), unless exactly one note stands before the next reference with the same number.
  - A number with another one behind it is no note: an index ("3. 5. 7, 9."), a date ("Aug. 5. 1919,"), an empty note.
  - 50-book kit: Mexico 713 of 714 references (593 before, 41 of them back into an earlier chapter), knock 523 (27; now 1,032, EB-501), codex 93
    (0), Versluis 548 (544), Wilsonianism 121 (94), unholy 36 (14, most of them wrong), r06 36 (29), genesis6 4,058 (4,060).
    Books with footnotes: block1 1,007, all on their own page or the next (1,477, of them 903 far away; about 9 right ones
    are lost), Schurer 287 (253).
    Ezekiel 2 and Origen lose 2 wrong links each. The other 37 books are unchanged.
  - Left: csapp has 13 wrong links from Strategy 3 where it had 50 (EB-500); a figure misread inside the notes is taken for a
    reference (unholy, about 8).
  - To change a rule, add an invented book to `tests/test_eb440_notes_in_order.py` first, then compare the links one by one:
    where they lead, not how many there are.
- Notes whose numbers are links in the PDF (EB-497). The line builder writes a PDF's links into the text and `_html_escape`
  escapes them, so such a note began with link markup and not with "12.". `_take_out_escaped_links` takes the markup out
  before the notes are linked (it ran after): genesis6 links 4,060 of 4,062 references (0 before), each in its own chapter's
  run. A note that opens in italics keeps its `<em>`, after the number.
- Notes under one "Notes" heading, numbered again for each chapter (EB-439, `_pair_collected_notes`). One anchor for each
  number led every chapter's reference 3 to the first chapter's note 3. Now references and entries are matched all at once
  and in order (`ocr_page_layout._sure_pairs`, as in a book read by OCR), and only a pair that every best match has is
  linked. Return of the Gods: 179 of 179, and each agrees with the PDF's own link. someAuthor 691 of 719 (at most 123 right
  before), Phoenix 358 (581, at most 69 right), Wilsonianism 94 (773, at most 47 right: its scan reads "10" as "1" and "0").
  Notes numbered once are linked by their number, as before.
- A count of links says nothing about where they lead: with EB-497 alone, Return of the Gods had 178 links, to 11 notes.
  Compare the pages, or the chapter's run. To change the rule, add an invented book to
  `tests/test_eb439_collected_notes_by_chapter.py` first.
- Notes in bold (EB-501). `<p><strong>12. text` is a note like a plain or italic one (`_NOTE_OPENS`,
  `_NOTE_PARA_START_PAT`). Before, such notes were not seen: their references stayed open, or went to the next numbered
  list. knock, with two notes of three in bold: 1,032 of 1,269 references linked (523 before). 17 links had been wrong (into
  the text, the epilogue's notes or the bibliography): 5 now reach their own note, 12 are open. The bold stays. "298."
  alone on a bold line is the end of a page reference. To change this, add a case to `tests/test_eb501_notes_in_bold.py`.
- Notes without a full stop behind their number ("12 Text"; EB-511). What may stand behind such a number is one rule for all
  four routes, `_NOTE_TEXT`: a letter, also one with an accent, a quotation mark, single ones too, a tag, or a numbered book of
  the Bible ("9 2 Peter 1.4."). Before, each route had its own copy, which knew only A-Z, double quotation marks and tags. An
  opening bracket stays out ("3 (1027a 8)." is the end of a sentence cut in two), and so does a single quotation mark with
  nothing right behind it (a speck). After a chapter (Strategy 2) no small letter opens a note.
  - 50-book kit: r09 958 references linked (904), astrobiology 631 (601); no link is lost or leads elsewhere, and the other 48
    books are byte for byte the same. All 84 new links were compared with the PDF: number and note stand on one page.
  - To change this, add a case to `tests/test_eb511_notes_opening_with_a_quote.py` first.
- When references reach another chapter's notes, look first for why their own notes were not seen. The matcher
  (`_sure_pairs`) was measured for this (EB-501): in the 13 books whose lists of notes can be told apart (5 read by OCR, 8
  from a text layer) no chapter reaches another one's list, now that knock's bold notes are seen. Its point for "the count
  begins again in both" decides 36 links in the OCR books, all right; without it they are lost, so it stays. With one chapter's notes taken out, wrong links follow in 75 of 123
  trials, with or without the point (70): it does not cause them.
- A numbered paragraph that no reference points to stays as printed (EB-457, `_link_endnotes_collected`). It had become
  a note whose link back led nowhere (572 links on the 50-book kit, now 0), and it may be no note at all: an index entry
  that begins with a year. Every reference that had a link keeps it.
- Notes after each chapter (Strategy 2, `_link_notes_by_chapter`, EB-502) is now the last route tried, for what the others do
  not know: "12 Text" without a full stop, or few notes. It pairs like them (`_pairs_in_order`, and at least a tenth of the
  references). Before, every raised figure of a chapter got the one note with its number: of its 60 links on the 50-book kit
  54 were wrong (dates, a second list, and Decline's 44: the numbers printed before the notes themselves). sarker has 18
  links, not 9; the 3 of its authors' own marks are wrong.
- No note link leads nowhere, and no id stands twice (EB-502): `note_link_faults` in `tools/test_pipeline.py`, checked by
  `validate_html` and `tests/validate_against_baseline.py`. Footnote blocks (Strategy 4) set the anchor also in a note in
  italics or bold (kass had 2 dead links). Notes numbered once: a note cited again gets the id `noteref_N_2`.
- A PDF's own links decide before any other route (Strategy 0, EB-503: `_read_note_links`, `_link_notes_by_the_pdf`), where they
  lead from a number in the text to the line that begins with it. The 60 letters and figures before the number find the
  reference in the converted book, those behind the number at the target find the note. No link where they do not agree or fit
  two places. A linked note that stands inside the paragraph of another begins a paragraph of its own, as printed.
  - The number is read by the characters under the link: PyMuPDF's words join a raised 21 to a figure before it ("300021").
  - 50-book kit: 4 PDFs have such links (Israelology: EB-506), the other 46 books are the same. Decline of the West 1,213
    references linked (0 before), 5 open: three have no link in the PDF, one link leads to the next note, one note is damaged.
    genesis6 4,059 (4,058): two new, one corrected, one wrong one gone (the book prints 14 where note 15 is meant, and the PDF
    has no link there). Return of the Gods 179, as before. Of the 4,057 pairs that the order of the numbers had given in
    genesis6 and the links name as well, 4,056 are the same.
  - Not read: links that name only a page (knock, someAuthor) and links from a note back to its reference (Versluis, Oil Kings).
  - A linked number that stands in the text as a plain figure is raised first (EB-506, `_raise_linked_marks`). Its height
    does not tell such a mark: a scan's text layer gives every letter one height (Israelology), or the mark is as large as the
    small type before it (genesis6). The link does, by at least 12 letters and figures before it, all the same. Only a number
    that stands right behind a word or a sign is a mark; "chapter 7" and "[7]" are not. Signs that begin on the mark's own
    spot do not count: that text layer has a stray "1 " or "* " under many a mark 2. They stay in the text.
  - Israelology 470 of 479 linked (0 before), genesis6 4,085 of 4,087 (4,059); the other 48 books are byte for byte the same.
    Each of the 497 raised marks was read, none is a year or a verse.
  - To change a rule, add an invented page to `tests/test_eb503_notes_by_the_pdfs_links.py` first.
- Marks told by their narrow type (EB-507, `_read_narrow_note_marks`). Israelology's text layer gives every letter one height
  but fits the width to the print: a mark is at most 0.85 of the usual width of its figure, nearly every other figure 0.92 or
  more. A narrow figure right behind a word is a mark when a line lower on the page begins with its number; it then goes the
  way of a PDF link (Strategy 0). Where the PDF links that number on the page, the link decides.
  - The lowest such line is the footnote. It must be written as the book writes its footnotes ("1 Text" or "1. Text"): twice
    the footnote's own number was lost, and a subheading "1. ..." had been linked and cut in two. No heading is a note.
  - The marks of a page count up, each number once; of two that do not, neither is taken (an "I" had been read as 1).
  - Only in a book with 20 such marks or more of which 9 in 10 have their footnote. Of the 50 kit books that is Israelology
    alone (0.98; the next with 20 marks or more has 0.69), so the rule is measured on one book. The other 49 are the same.
  - Israelology 983 references linked (470). With the PDF's links left out, 469 of the 470 were found again, each with the
    same footnote. Every new mark was compared with the scan, and where each leads was read. Left: 114 footnotes. On 43 pages
    the text layer gives the mark 1 as an apostrophe; for 25 the mark is read, but its words do not agree or fit two places.
  - In block1, ezekiel2, Kass and Schurer the width tells nothing; there the ink does (EB-508).
  - To change a rule, add an invented page to `tests/test_eb507_narrow_note_marks.py` first. Look at where the links lead too,
    and not only at the marks: the two wrong ones stood behind right marks.
- Marks of a scan told by their ink (EB-508, `tools/ink_note_marks.py`, read by `_read_ink_note_marks`). Only in a book whose
  text is hidden behind page pictures, and only on pages where a figure has a line below it that begins with its number: there
  the page is drawn at 300 dpi and the figure measured (`is_raised`). Its foot stands 0.33 to 0.95 of a small letter above the
  line, and it is higher than a raised letter would be. `pair_with_footnotes` then pairs the raised figures of a page with its
  footnotes in order: lines written the book's usual way, not in larger letters, and the number before or behind stands nearby.
  - The boxes of a text layer can lie beside the print. A number of two or three figures is looked for up to 0.7 of a figure to
    each side; one figure alone only at its own place, since beside it a neighbour's ink fits as well (15 wrong marks).
  - A book needs 20 marks and one for every ten pages. Four of the kit's 23 scans have 0.57 to 3.1 a page, the others 0.05 at
    most: two of 1,100 pages and more have 14 and 16 raised figures that are no marks.
  - Then the marks decide. A link that the numbers alone give (Strategies 1 to 5) stays only where its number fits the count
    between the marks around it and its note stands on its page or the next (`_links_that_fit`): Joe's decision 2026-12-24. A
    verse number rarely does. Books without such marks go the way they went before.
  - References linked: block1 2,654 (1,007), ezekiel2 899 (0), Kass 392 (219), Schurer 324 (287); the other 46 books are the
    same. Each of the 4,454 marks was compared with the scan: all are right. Of 46
    old links that are gone or lead elsewhere, two were right.
  - It takes 15 s to three and a half minutes a scan, nearly all of it drawing the pages, and numpy and scipy (optional;
    without them no mark is read this way and the log says so).
  - Left: some 185 marks of block1 whose place in the text is not found, 60 in ezekiel2, 47 notes of Kass whose number has a
    space in it ("1 0 ."), and one mark in block1 (page 239) that leads to the wrong one of two lines with its number.
  - To change a rule, add an invented page to `tests/test_eb508_note_marks_by_ink.py` first, then read the four books again and
    count the marks of the others too. Leave out one condition at a time: four of the first version's changed nothing or cost
    marks.

## Links of a PDF (EB-498)
A PDF's links to the web are links in the Kindle file; its links to its own pages are not (Joe's decision 2026-12-23: the
converter makes its own contents and note links). News and mail addresses are text too: a Kindle cannot open them.
- The line builder writes every web link into the text, and `_take_out_escaped_links` takes the markup out before the notes
  are linked. It now writes down where each web link stood, counted in characters of the text without white space and full
  stops, and `_put_in_web_links` puts the links back once the notes are linked. So the note linker works on the same HTML as
  without them. The first version left invisible marks in the text instead: a note that began with a web address was then
  no note (4 note links lost).
- A link whose words are not in their place any more is left out, with a warning (none on the kit). No link stands in a
  heading, because Calibre builds the contents list from them, or inside a note link.
- 50-book kit: 1,628 links in 17 PDFs, each to an address the PDF gives, and every address of 15 of them; nothing else in any
  book changed. Dionysius has 128 of 357: the others have no text under them, but for one in a heading. `-NoHyperlinks`
  takes the links out, and the note links with them.
- Not covered: books laid out by the column route (Sarker 28 addresses), which reads no links, and pages read by OCR.
- To change a rule, add a case to `tests/test_eb498_web_links.py` first, then compare whole books with the links taken out.

## Page links and the headings under them (EB-499)
A PDF's links to its own pages (a contents list, note numbers, "[Return]") are only counted; they never enter the text
(`extract_pdf_links`). Before, their markup went through the line joining and the heading step and came out only then: a
short line looked long, a title did not match its bookmark, and one line became two paragraphs. Some right headings had come
from that markup by chance, so five rules came with the change, all in `format_paragraphs_as_html`:
- Numbered "Section" bookmarks are the book's parts when there are two or more, no number comes twice, each has a chapter
  under it, and no numbered chapter stands before the first (`_sections_over_chapters`; genesis6: 8 sections over 98 chapters).
- The last page of the contents may hold entries only, even a single one: every line is a bookmark's title in the type of
  the entries before, and no bookmark leads to the page.
- A part whose page is nothing but a picture gets its bookmark's title as heading (Return of the Gods: 10 parts).
- A number in words alone in a heading's type ("o n e") is a chapter's number, written "one" (Versluis: 15 chapters).
- A chapter's own title in italics under its label ("Chapter 3") is the title and no epigraph, unless a bookmark names the
  label too (Dionysius: "CHAPTER XII", and its subject in italics under it).
- 50-book kit: the 11 PDFs that have page links change (24,355 links), the other 39 books are byte for byte the same. Note
  links: none lost, r09 3 more. Bookmarks that stand as a chapter heading: r09 14 (4), Return of the Gods 66 (55). Return of
  the Gods' contents list has 66 entries (115: number and title apart), r09's gives its chapters by name, not by number
  alone. r09 has some 360 words of its introduction back.
- Known cost: a number alone in a paragraph is dropped by an older rule (EB-212, `_strip_page_number_debris`). The markup had
  shielded two such numbers, a note mark that no note answers and a page reference. Two words are joined that were apart in
  2 places ("oil fields").
- To change a rule, add an invented book to `tests/test_eb499_page_links_and_headings.py` first. Its first test makes a PDF
  with page links and asks for the same HTML as without them.

## A scan's fitted OCR layer (EB-434)
Some scanners put the hidden text down in one font and set each line at whatever size fills its letter boxes. The size
then changes from line to line, and the extractor started a paragraph at each change and took the pieces for headings.
`_fitted_layer_type` finds such a book: 90% or more of its text hidden and one font on up to 30 sampled pages (55 of 435
library PDFs; 8 of the 51 kit books, folio apart, which goes by the column route). `tools/fitted_ocr_layer.py` then goes
by what the printer set, the line distance and the two ends of a line, before `extract_with_pdfminer_html` groups the
lines. Every other book comes out byte for byte as before.
- A run of lines at one distance is text: it gets the book's size (`even_out_sizes`), or, set closer in smaller type
  (notes), the middle size of its own lines. A short line amid the text (verse, a speech in a play) gets the size of the
  text next to it. A line much larger than its neighbours keeps its size: a heading.
- A paragraph begins after a line that ends short, or at a line set in or out where the page sets its paragraphs so.
- Short lines with white space round them (a title, a running head, a page number) are `_set_apart`:
  `rejoin_html_fragments` joins a sentence over them at a page turn, and never joins them to the text.
- A sentence that comes back amid the text is no running head: Pegis kept 138 of about 480 "We proceed thus to the ...
  Article" and now keeps all. Since EB-483 the place of a line decides that in every book (see "Repeated lines that are
  text").
- Master against this change: false headings (EB-420's P) ARC14 940 to 68, Wilson 535 to 171, ARC31 479 to 109, Phoenix
  83 to 17; sentences cut in two ARC14 2,774 to 23, Phoenix 5,452 to 84; wrong words in 1,000 ARC14 100.5 to 0, A6 56.1
  to 4.5, Wilson 21.7 to 3.1, Phoenix 82.4 to 45.1, ARC31 29.3 to 32.4 (its page 41: a running head now stands after the
  sentence). Six library books the rule was not made on: sentences cut in two 3,327 to 504, no real title lost.
- Phoenix linked 581 notes (517 before), but most led to the first chapter's note of that number; now 358 (EB-439).
- Hidden layers in several fonts (csapp, Kass, Origen), and sentences cut in notes, are EB-482's (the next section). Not
  covered: a list of plates, whose entries run together (EB-484).
- To change a rule, add invented lines to `tests/test_fitted_ocr_layer.py` first, or a page to
  `tests/test_eb434_fitted_ocr_layer.py`, then compare the eight books.

## Printed lines into paragraphs (EB-482)
The extractor began a paragraph wherever the type changed from one line to the next: another size, bold, slanted, a line in
the middle of the page. A hidden text layer in several fonts changes all that inside a sentence, and so does ordinary print
(a short last line, a title in italics, a raised number). The pieces were then taken for headings. `tools/printed_lines.py`
goes by the white space instead, in every PDF that `extract_with_pdfminer_html` lays out. The usual line distance and the
lines that repeat are learnt from the whole book (`learn`), so the paragraphs are made after the page loop (`_group_lines`).
- A line goes on with the paragraph above it (`goes_on`) when it stands at the usual distance under a full line, at the same
  left edge, in type of about the same size. A sentence that stops in the middle and goes on in small letters needs no full
  line. Bold type, a bullet, a number alone and a line that the book repeats begin something new. A note (EB-428), an entry of
  a list (EB-463) and a column (EB-387) still begin a paragraph, and lines that made one before still do.
- A line that shares its row with other text, or stands close under another line, is no heading (`no_heading`) unless its
  type is larger than the text's or a bookmark names it: a table's cell, an operator, a piece of a sentence.
- `rejoin_html_fragments` joins a sentence over the notes at the foot of its page, however long they are, and over a page
  number that stands alone.
- The number of a note goes over the page turn with its sentence, and says how many pages on it came from
  (`_FROM_LATER_PAGE`, taken out once the notes are linked). The routes for footnotes (Strategies 3 and 4) look for its note
  on that page, however much text stands between. A first version guessed instead: in monumental, whose notes count from 1 on
  every page, 20 numbers led to the next page's note.
- Strategies 4 and 5 are both tried, and the one that links more is taken (`_link_blocks_or_numbered_notes`): blocks of
  footnotes on a third of the pages had been enough to stop there.
- 50-book kit: five books are byte for byte the same, 45 change. Headings 9,112 to 6,636 (csapp 3,056 to 1,107), headings
  that a sentence runs through 1,213 to 496, sentences cut in two 15,609 to 8,953 (6,286 of them in r04), note links
  16,397 to 16,601 (Dionysius 532, 468 before; r09 904, 842; codex 166, 118). Every title that a bookmark gives and that
  was a heading still is one. What goes out of the text is page numbers, titles that stood there twice, and pages of a
  printed contents list that had been glued to another page (Dionysius, r07).
- Known costs: two short lines of r05 are lost, overwritten by a junk bookmark title (EB-448). Five right note links go
  in three poor scans (block1 2, Wilsonianism 2, Schurer 1), each beside a number that the scan misreads. A section title
  right under a speck of the scan is no heading (csapp 3.4.1), nor is the second line of a few titles (Israelology,
  Wilsonianism); "Appendix B" and its title are one heading in the Dead Sea calendar book. Not covered: a second line
  that is set in and begins with a capital still begins a paragraph; code and the labels of figures in csapp (some 560
  headings); r04, whose text stands in a form object, where this route does not find it.
- To change a rule, add invented lines to `tests/test_printed_lines.py` or a page to
  `tests/test_eb482_lines_into_paragraphs.py` first, then compare whole books: read the headings that go, count the letters
  (only page numbers and page heads may go), and look at where the note links lead.

## Joining split words (EB-462, EB-464, EB-474)
`_fix_ligature_splits` (STEP 1c, `tools/extract_tts_text.py`) puts the pieces of split words back together ("fi gures",
"re s u l t"). It runs on the text-layer Kindle HTML route only, not on books read by whole-book OCR or for TTS.
- A join never loses text (EB-462). Only a mark that stands where the word was broken may go; a piece with a letter
  outside A-Z, a figure, an apostrophe, a quote or a bracket behind its first letters is not joined to the next. Before,
  the text between the pieces was dropped: 1,154 places in 43 of 49 books.
- Whole words stay apart (EB-464). The joined string must be a dictionary word itself (not a word plus a suffix), a
  capital after a small letter starts a new word, and the last piece counts as its whole first word. A word may come in
  up to 8 pieces; with 4, letter-spaced scans kept words in pieces. About 2,500 places in 46 of 50 books.
- Common words stay apart (EB-474, Joe's decision 2026-12-23), also when they make a dictionary word together: "cut off",
  "every day". Common means 3 letters or more and 200,000 or more in pyspellchecker's list (`_COMMON_WORD_COUNT`). After
  two capitals or more a common word in small letters starts a new word ("VI and"); any other piece there is still
  joined. A mark at the break, such as a line-end hyphen, switches both rules off. 1,130 places in 45 of 50 books. Known
  cost: a word split into two common words with no mark ("some thing") stays split, at most about 100 places.
- A Kindle file made from a text layer before 2026-12-23 keeps these faults until the book is converted again.
- Changed spelling changes what a later step drops as a repeated running header, so compare whole books, not only the
  joins: `docs/solutions/best-practices/review-extraction-changes-by-paragraph-not-by-totals-2026-12-22.md`, section 10.
- The step puts a space after a dash before one to four small letters, to join the pieces of a split word behind it, and
  takes it out again (EB-467; `_DASH_GAP` marks it). A space that was in the text stays.

## Two-column pages in a single-column book (EB-387)
`detect_column_layout` routes a whole book. In a book it reads single-column, `_pages_in_two_columns` tests every page, and
`_column_reading_order` puts a page's lines in order: head, left column, right column, foot. A page that fails any of its
checks keeps the order by height. The log line is `Two-column pages read column by column (EB-387)`. A number alone on a
line inside a column joins the entry above it, and is never a heading or a page number. Schurer's index had come out
interleaved line by line; 19 of the 50 kit books change.
- No line of a column is "centred" (EB-463). The middle of the page is the gutter, so a short line beside it had passed for
  a centred one: that cut entries in two and made false headings.
- In a list set in columns (an index, a bibliography) each entry is a paragraph of its own (`_mark_list_entries`,
  `_starts_entry`): a line at the column's left edge begins one, a line set in goes on with it. A column is a list when at
  least half of its lines at the edge follow a line that ended early (the next word would still have fitted). It is not
  when most of them go on with a sentence: a caption beside a picture.
- An entry is never joined to the paragraph before it, "Book of ..." or "Part ..." in an index is no heading, and an entry
  that begins with a year is no note (`_ENTRY_NUMBER_KEPT` marks it until the notes are linked).
- A page head in capitals with its page number ("I N D E X / 2 2 9") is read without its spaces, with or without a stroke
  (EB-461, `_take_off_page_numbered_headers`); three pages or more must show it at the same distance from their number.
- To change a rule, add an invented page to `tests/test_eb387_two_column_pages.py` first.

## Titles over two columns, and titles that running headers repeat (EB-476)
Fate of Empires had lost both essay titles where the essays start. Two rules, both in `tools/extract_tts_text.py`:
- In a book laid out in two columns (`_extract_html_with_pymupdf_columns`), a line that stands above both columns comes
  out before them. It must be centred on the page (its middle within 5% of the page's), cross the page's middle, and not
  start where the right column starts: a short last line at the top of the right column also has its middle near the
  page's ("43:18-27.", three places in one kit book with the first version).
- The first copy of a line that a book repeats as its running header is the title, and is kept as a heading, when its
  type is at least 1.2 times (`_TITLE_OVER_HEADER`) both the body's and every other copy's (`_title_of_running_header`).
  Size alone is no sign: Pegis, a scan, has 126 header copies in larger type, and none of them is the first.
- On the 50-book kit 43 books are unchanged. Four get titles back (Fate of Empires 3, Israelology, Unholy and someAuthor
  one each); three only have lines moved. Fate of Empires' chapter alignment: 0 of 3 before, 3 of 3 now.

## Running heads told by their printed row (EB-458)
A page head in the type of the text, close above it, comes out of the line builder as the first words of the page's first
paragraph, a foot as the last words of the last one. `_note_edge_rows` keeps the first two and last two printed rows of
each page; `_take_off_running_heads` runs before every other step and takes the heads off, so a sentence goes on over the
page turn.
- A row is a head when it starts or ends with its page's own number: the PDF page less one offset, at one height and in one
  type size on 5 pages or more (`_running_head_rows`). Its words need not repeat. A row without that number, or with a misread
  one ("lO7", "1 Q$"), is a head when it stands where a numbered head with the same words stands, in type of the same size.
- Kept: a title in larger type, a label with its number ("Chapter 2"), a book of numbered items ("12 Drink Water"), a note
  that happens to have its page's number. A page number alone on its row is left to `_strip_page_number_debris`.
- 50-book kit: heads go in 25 books, and no word of the text is lost. Printed heads with a number inside a paragraph 664 to
  483, taken for headings 183 to 120; h2 562 to 475, h3 5,956 to 5,281. r09's title-case heads 175 to 0 (EB-441).
- With the false headings gone, a section's title can follow its chapter's directly. The rule that demotes a repeated title
  therefore asks for the same words in the same order ("A in the Light of B", "B in the Light of A": Genesis (Barton)).
- Not covered: books laid out by the column route, which has no printed rows, and a head whose words and number are both
  misread.
- To change a rule, add an invented page to `tests/test_eb458_running_head_rows.py` first, then list the rows it takes or
  leaves on the kit before a full run.

## Chapter labels, titles and "Ibid." among the running heads (EB-504)
The heading step (`format_paragraphs_as_html`, FIX 3) takes a short line on 5 pages or more for a running header and keeps its
first copy only, unless its place says that it is text (EB-483, the next section). It compares lines without the page number
at either end. Three kinds of real text are no longer lost that way:
- A label keeps its number (`_without_page_number`, `_NUMBERED_LABELS`: chapter, part, book, section and so on). "Chapter 1" to
  "Chapter 8" had all been "chapter", and only the first stayed. Only the page number comes off "92 Chapter 2".
- A chapter named like the book or its part (`own_titles`): a copy in type at least 1.2 times the text's and the header's usual
  one is the title when it stands on the page of the bookmark with its words, or, as the only such copy, directly under a
  chapter's number. Pegis, a scan, has a hundred large heads under its page numbers, and none of them is a title.
- A note that says only "Ibid." (idem, loc. cit., op. cit.) is not counted (`_SAYS_ONLY_IBID`).
- 50-book kit: 38 books unchanged, and no word is lost in any. r02 has 8 of 8 chapters in its contents list (1 before), r03 4
  more, Woodworker, Pegis and Israelology 1 more each; codex has 28 notes back and links 118 of its references (96).
- Not covered: the column route's own check for heads (3 pages or more) still takes the number off a label; no kit book has one.
- To change a rule, add an invented book to `tests/test_eb504_labels_titles_ibid.py` first.

## Repeated lines that are text (EB-483)
FIX 3 and the filter for frequent lines (`_mark_a2_running_headers`) counted how often a line comes back and never looked at
where it stands. So a book lost the title of a section that every chapter has ("Conclusion", "Second Article"), the numbers of
its sections and lines of its code. Now the place decides (`_text_among_copies`), in books laid out by columns too.
- A running head stands in the first two or last two printed rows and at one height on every page, within 3% of the page's
  height. When a line's words stand in that place on more than half of their pages, two kinds of copies elsewhere are text:
  those amid a page, and those that open or close one in type at least 1.2 times the heads' usual size, the title that the
  head repeats (in the head's own type it is the head, printed at the foot of that page). Otherwise all copies are, also
  those that happen to open a page. A head that a speck of the scan pushes into the third row is still one: the height tells
  it. A line whose place is not known counts as a head.
- A section title that always opens its page ("Summary") stands where a head does on every one of its pages. There EB-504's
  rule for titles decides (`own_titles`), and copies on the pages of their own bookmarks do not say how large the head is.
- A line with fewer than three letters is left to the old rule, for it is most often a speck or belongs to a figure. A line of
  code ("}") and numbers that count on (`_numbers_that_count_on`: "I", "II", "III") are text by the rule above.
- `_height` and `_amid_page` say where a paragraph stands; the line builder and the column route set them. EB-434's own
  exception for sentences is gone, since this rule covers it.
- 50-book kit, the two rules for titles that open a page left out: 25 books are byte for byte the same. The 25 others have
  2,239 more lines and paragraphs (some 30,250 letters), and nothing that stood there is lost. Pegis has 375 article
  titles back, astrobiology 14 "Conclusion" where 1 stood, matthes 22 "Summary" and its file names, r07 and csapp code,
  Decline its section numbers, folio its scene titles. h1 312 to 320, h2 1,440 to 1,476, h3 4,884 to 5,012. Note links:
  16,600 of 16,601 are the same; the one that went was a figure in csapp.
- Those two rules change 9 books more, and no note link: python has "Summary" at the end of all ten chapters (one before),
  matthes and r07 have 7 and 21 section titles as h2 that were plain paragraphs, matthes 5 "Try It Yourself" that a heading
  had overwritten, r06 its "Notes", kass the title of its introduction. The others are half-titles and title pages. Of
  1,664 bookmark titles 18 are missing from their page (90 before EB-483): 8 are only page heads there, 9 are misread in the
  scan or stand among the front lists of r09, one is a picture. h1 321, h2 1,513, h3 5,016.
- Known costs: 49 of the new h3 are code and figure labels in csapp, which has some 560 of that kind already (EB-482). A
  chapter's "I" can stand in one block with the subtitle above it (Decline, 13 places). Left: code that stands at one height
  in the second row (r07, 9 lines), and signs in csapp whose type is not monospaced.
- To change the rule, add an invented book to `tests/test_eb483_repeated_section_headings.py` first, then compare whole books
  and read both what comes back and what goes. Count too the bookmark titles that are missing from their own page: the first
  version passed every other check, and only that count showed the titles that open a page.

## Titles in the back matter (EB-495)
From the notes on, a paragraph that matches a bookmark was a heading only under a few words ("Notes", "Index"), because the
notes repeat the chapter titles. A title that stands on its own bookmark's page is one as well ("Acknowledgments", "Subject
Index"), unless an earlier bookmark has the same title (`back_matter_titles` in `format_paragraphs_as_html`).
- When several lines of the page have the title's words, the largest is the title. The others are page heads, and go.
- A title printed as a link back to the contents keeps its printed letters, without the link. Any other gets the
  bookmark's spelling, as headings do elsewhere ("Notes" for "NOTES").
- It does not make a book one with parts: Genesis (Barton) would have got a "Front Matter" heading from "Subject Index".
- The zero-heading fallback makes a title that stands on the page the heading and overwrites nothing (part of EB-448).
  Matthes: 30 paragraphs are back, and two headings stand on the page that the book's contents gives.
- On the 50-book kit 15 titles in 7 books are headings again (Atomic Habits 6, r09 3), one false one is gone, and 30
  books are unchanged.

## Chapter Alignment Verification
Cross-references detected chapters against source PDF TOC/bookmarks.
Flags: missed chapters, phantom chapters, misnumbered sequences.
`tools/chapter_alignment.py` reads headings with an `id` and over line breaks (EB-456); before, it read none and gave
every PDF 0%. A chapter whose heading is found and whose PDF page has under 50 characters beside the title (a picture or
part title page) is `not_compared`: named, but left out of the score (EB-473). A heading followed at once by a second one
takes that one and the text after it. With nothing to compare the score is None, not 0. Scores on 2026-12-23: Python 86%,
Oil Kings 76%, Fate of Empires 75% (0% before EB-476), Return of the Gods 73%, Atomic Habits 71%, Mexico 64%, Genesis
(Barton) 55%, Decline 38%, Dionysius 24%.

## Claude API Integration
Used for: heading classification, chapter boundary detection, content type identification.
Model: configurable via `CLAUDE_MODEL` env var. Default: haiku for classification, sonnet for analysis.

## Gemini API Integration
Tier 2.5 OCR: For PDFs where pdfminer/pypdf/pymupdf all fail (scanned pages, complex layouts).
Model: `gemini-2.0-flash` via `google-genai` SDK. API key in `.env`.

## Book Metadata System
Priority hierarchy: CLI args → embedded PDF metadata → filename parsing → user prompt.
Fields: title, author, series, series_number, publisher, year.

Embedded metadata that is not real counts as missing, so the file name gives the field. One rule,
`tools/junk_metadata.py`, serves both copies (`tools/pattern_db.py` and `tools/book_filer/metadata.py`): whole field,
trimmed, case ignored. A title is missing when it is a placeholder (`someTitle`, EB-376), untitled, unnamed, document,
`Document1` and the like, or `Microsoft Word - <name>` (also PowerPoint and Excel). An author is missing when it is a
placeholder (`someAuthor`), an account name (Administrator, Owner, User, ...), a software name, or a one-word handle
(one token, all lower case or with a digit or underscore); a capitalized single name such as Plato stays (EB-438). On
the 102 PDFs of `archive/` and `processing/` this changed one title. A change to what the filer derives needs a fresh
manifest and Joe's sign-off before the next apply: the signed GREEN verdict binds the manifest's digest, and the
actuator refuses a stale one.

A file name with one ` - ` is read as Author - Title (EB-167, EB-351: `_parse_metadata_from_filename` in
`tools/pattern_db.py`, and Pattern 2 of `Get-EbookMetadataFromFilename`). A name in the other order, Title - Author
(Year), is read in that order only when the PDF's own title and author confirm it (EB-460, Joe's decision 2026-12-23:
`_own_details_swap_the_filename`, called by `extract-metadata`); the file name's year stays. Without such details it still
comes out swapped. The filer calls neither function. For one book, pass `Convert-ToKindle -Title -Author -Year`.

`Send-ToKindle -Email` mails an EPUB or a KFX under the title and author the file itself holds (EB-475:
`Get-EbookOwnDetails`, by Calibre's `ebook-meta --to-opf`). `Convert-ToKindle` names its files Title - Author, so read by
name 62 of 93 converted files would have been mailed swapped. Without a title of its own the file goes by its name, and a
PDF always does. Give `ebook-meta` a copy under a neutral name: it fills missing details from the file name. Tests mock
the mail step; never send a real mail to check this.

`Send-ToKindle` returns `$true` for a book that was sent, else `$false` (EB-481); a mail the mail script could not deliver
still throws. `Invoke-EbookPipeline -SendToKindle` sends the file `Convert-ToKindle` returns (`OutputPath`), and
`-EmailToKindle` the EPUB beside it, unless that is older than the file. Before, it looked by the source file's name: of 96
recorded conversions it found the right file for 5, none for 77 and a QA report for 14. A send that fails shows as
`USB: FAILED` or `Email: FAILED` with a WARN; the book is still archived.
- `return` in the `begin` block of an advanced function does not stop the function: `process` runs all the same. The checks
  there set `$ready`. The device checks (Calibre closed, library, `calibredb`) are for USB only: mail goes out with Calibre
  open, as all 8 mails in the logs did.
- After a send without a Kindle the book is taken out of the Calibre library again. `calibredb add` gives no ID for a book
  the library already holds, so the next try would fail.
- Tests mock `Start-Process`. For a live check, set the module's `$script:ModuleRoot` to a folder with a stand-in
  `tools/send_to_kindle.py`; a Calibre library path must be under 75 characters.
- An EPUB that `Send-ToKindle -Email` builds for a KFX, from the saved HTML or from the KFX itself, gets the cover the
  KFX holds (EB-496). `Get-EbookOwnDetails -CoverPath` has the same run of `ebook-meta` write it to a temp file, which is
  named `.jpg` or `.png` by its first bytes (Calibre takes a cover's kind from the file's name) and given to Calibre as
  `--cover`, after the title and the authors. A cover of another kind, or one that cannot be opened, is left out with
  a WARN: a cover never stops a mail. The file is gone on every way out, before the mail step.
- The EPUB beside a KFX is `<stem>.epub` and the saved HTML `<stem>_kindle.html`, each by its exact name. Found by the
  start of the name, another book's EPUB was mailed (`<stem> - Part 2.epub`), or the `<stem>_compressed.epub` that an
  earlier send left there, with the cover the book had then. Known limit, as before: an EPUB that an earlier send built
  stays beside the KFX and is mailed again as it is, also after a new conversion that wrote no EPUB.
- `ebook-meta --get-cover` on an EPUB that declares no cover writes a drawing of its first page (Calibre 9.9). An AZW3
  that declares none gives its first picture, and only a KFX without a cover writes no file. So only a KFX is asked
  for its cover, and whether an EPUB holds one is read from its OPF.
- `ebook-meta` reads with `--to-opf` and `--get-cover` alone. Given `--disallow-rendered-cover` as well, it writes the
  file's own details back into the file it was asked to read (EB-496: a date on the first of a month a day later, an
  author in the form Calibre sorts by), and the option changes neither answer above. `Export-EbookOpf` and
  `tools/book_own_cover.py` passed it until 2026-12-24, on copies only, so no book was changed. To know that a call
  only reads, compare the file's digest before and after: its size stays the same.
- `Export-EbookOpf` types its list of options as `[string[]]`: an `if` gives back one string as a string, and `@` on a
  string hands the program its letters one by one.
- `-WhatIf` reaches every cmdlet the function calls, `Copy-Item` in `Get-EbookOwnDetails` included, so under it no
  details and no cover are read. A temp file that must be gone under `-WhatIf` too is removed with
  `[System.IO.File]::Delete`, not with `Remove-Item`.

## Cover contact sheet (EB-496, stage 1)
`tools/cover_sheet.py` shows the cover each converted book itself holds, so that Joe can tick the poor ones. It changes
no book and sends nothing anywhere: the Kindle folder is only read. Putting a cover into a book and finding a published
one are stage 2 (the next section); generating one is a later stage, not built. Both are sized by the
counts `take` prints. Joe's decisions for them
(2026-12-24: a published match needs the year, no first pages on the sheet) are in
`docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md`.
- `build [--new] [--own PATTERN] [--kindle-dir DIR]` reads every `.kfx` and `.azw3` file (`tools/book_own_cover.py`:
  Calibre's `ebook-meta` on a copy under a neutral name, by the rule of `Get-EbookOwnDetails`) and writes a sheet folder
  `<work>\<sheet>\`: `rows.json`, `covers\`, `proofs\proof-NN.png` and `sheet.html`. A file with a title or an author and
  no cover is ticked by the tool. A file Calibre cannot read is a row with a code, never "no cover". A file that changed
  while it was read, or that another program held, is left out (`left_out` in the line, exit 1) and named at the foot of
  the page. `--new` takes the files written since the newest sheet and those that sheet left out. Run it from the main
  tree, or give `--kindle-dir`: a worktree has no `output\kindle`.
- Joe's own books are on no page a session opens: files named `SB_*` and files named by `--own` are on no proof page,
  and a row he marks "My own book" is on no `ticked\` page. Neither `--own` nor his marks carry over to a later build:
  ask him before every build which files are his own.
- `guess [--sheet ID] --poor ID=REASON ... --look ID=MARK ...` records what the session saw on the proof pages and writes
  the page again. Reasons: `slip` (a library slip), `blank`, `text_page`, `other`; such a row starts ticked. Marks:
  `title_page` (a plain title page, Joe's call) and `unsure`; such a row is not ticked. A grey tile is a row without a
  picture and takes no word (`no_picture`). Each call replaces the whole guess: give every pair in one call, before Joe
  opens the page, with the `sheet` of the build line. A `--new` build with nothing new says `"sheet": null`: stop there.
- Joe's rule for the ticks (2026-12-23): everything that is not an actual cover image is replaced. That is a page of
  text, a title page (ticked as `text_page`; the mark `title_page` is no longer used), a bare binding (`blank`), a
  placeholder cover that a tool made and, since 2026-12-24, a whole jacket, back and front in one picture (both
  `other`). A document's own front page stays, marked `unsure`. On the first sheet (`20261223-1`: 92 books, 6 his
  own) he gave the rule in place of his own ticks: 43 are ticked, the 3 jackets among them.
- A sheet is answered by that rule unless Joe asks to look at it (his decision, 2026-12-24). `take --by-rule
  [--sheet ID] [--tick ID ...] [--untick ID ...] [--replace]` records it without the page: the answers are what the
  page would save untouched (the guess, or the answers taken before), with the rows he named set as he said. Record
  the guess first (`no_guess` otherwise), and give `--tick` and `--untick` only on his word. It never sets "I looked
  at every cover": the line says `source` `rule` and `looked_at_all` as it is, with exit 0. A save of his own in
  Downloads that these answers do not go back to is not overruled without `--replace` (`not_based_on_last`). The
  first sheet was saved from its page by a script, before this command; its `take` gave exit 1.
- The session is a hosted model (Joe's decision 2026-12-23), so on a real sheet it opens `proofs\` and `ticked\` only,
  never `rows.json`, `guess.json`, `sheet.html`, `answers.json` or an answers file in Downloads, and speaks of rows by
  id. When a file is refused, go by the code, not by the file.
- Joe opens `sheet.html`, ticks, and saves `cover-sheet-<sheet>-answers.json`. `take [--file F [--replace]]` reads the
  newest such file in Downloads (a copy the browser numbered, `... (1).json`, included), checks it strictly
  (`check_answers`), writes `answers.json`, `saves.json`, the page again and `ticked\ticked-NN.png` (proof pages of
  the ticked rows), and prints the counts. Exit 1: a save from the page is recorded, but "I looked at every cover"
  was not set. `ticked_pages_failed` (exit 3): recorded, but the ticked pages are not written; take the same file
  again.
- A save is taken only when it goes back to every other save of the sheet (the taken one, and those beside it in the
  folder): it was loaded from it, came later from the same open page, or reaches it through such steps. Otherwise
  `not_based_on_last`, and nothing is written; `take --file F --replace` is for when Joe means it. The overruled save
  makes every later plain `take` refuse again while it stays in Downloads: Joe deletes it, or `--replace` is given
  again. Deleting a save that a later one was loaded from breaks the chain too, unless `take` had recorded it.
- `take` lists every save it records in `saves.json` (its id, what it started from, its page and time; nothing of a
  book). Answers by rule are in no folder, and the next take writes over them, so the way back to a save in
  Downloads leads through that list. A listed save is only a step on the way: it never has to be reached, and it
  lets no overruled save through. A list that cannot be read is no list; the next take writes it again.
- Every save of one open page names what the page started from (`based_on`), never the save before it: the page cannot
  know whether a download was written, and a save that named a cancelled one went back to nothing.
- Refusals (exit 2, nothing written) are fixed codes. `build`: `nothing_readable`. `guess`: `no_sheet`, `unknown_sheet`,
  `unknown_id`, `not_on_proofs` (an own book), `no_picture`, `bad_word`, `duplicate_id`, `answers_taken`. `take`:
  `no_file`, `bad_file`, `unknown_sheet`, `changed:rows` (answers given on other rows than this sheet's), `incomplete`,
  `bad_value:<field>`, `not_based_on_last`; `take --by-rule` also `no_sheet`, `no_guess`, `unknown_id`,
  `duplicate_id`. Exit 3 is usage, config or infrastructure: `usage` (also `--by-rule` with `--file`, and `--sheet`,
  `--tick` or `--untick` without `--by-rule`), `no_kindle_folder`, `work_dir_refused`, `no_calibre`, `interrupted`,
  `error`.
- The sheets hold titles, file names and covers, so they stay in `%LOCALAPPDATA%\EbookAutomation\cover-sheet\`
  (`EBOOK_COVER_SHEET_DIR`, `--work-dir`). A work folder inside a git work tree or inside the Kindle folder is refused.
  Stdout is one JSON line of counts, ids and fixed codes. No line and no log entry holds a title, an author or a file
  name.
- The script that builds the answers file (`ANSWERS_JS` in `tools/cover_sheet_page.py`) is one text. The page runs it and
  the tests run it under Node, so the page and `take` cannot drift apart. To change the answers file, change the script,
  `check_answers` and `tests/test_cover_sheet_page.py` together. The page's own code (`_PAGE_JS`) is run under Node
  against a stand-in page by `tests/test_cover_sheet_page_script.py`: add a step there before changing what a button does.
- The Playwright plugin refuses `file:` pages. The page was checked in headless Edge over its DevTools port: the
  download, the load and its refusals, and the question on leaving all work. A browser driven with the DevTools download
  setting (`Browser.setDownloadBehavior`), headless or in a window, writes a second download over the first; Chrome's own
  download handling numbers it (checked in a Chrome window, 2026-12-23).
- Plan: `docs/plans/2026-12-23-002-feat-eb496-cover-contact-sheet-plan.md`.

## Cover change (EB-496, stage 2)
Stage 2 gives a converted book a better cover without an image model: Joe's own picture, the front cut out of a jacket,
or the published cover. Built (2026-12-24): the picture rule, the lookup and its rehearsal, the cover of a mail copy
built at send time (in `Send-ToKindle`; see "Book Metadata System"), the command that looks covers up, changes a book
and puts it back (`tools/cover_change.py`: `offer`, `find`, `apply`, `undo`, `result`), and the question a conversion
asks so that a chosen cover stays when its book is converted again (`chosen`).
**Five real books are changed**, on his go: the fronts cut from the three jackets and from `c032` (2026-12-24), and one
published cover (`c077`). The one real lookup (2026-12-25) asked about 27 of the 43 ticked books and found 4 covers; 3
were no actual cover and were put back. 38 books have no new cover.
- **A real step needs Joe's go, each time:** a change to his Kindle files, and a lookup with his titles. A rehearsal
  run sends requests to the real book sites: his go of 2026-12-24 covered three runs, and all are used.
- `tools/cover_picture.py` is the one rule for a file that may become a cover (`check`): a JPEG or a PNG of one frame,
  upright or square, not blank, at least 500 px on its long side (`MIN_LONG_SIDE`). It is written out again as this
  project's own JPEG, never enlarged, made smaller above 2,560 px. Codes: `not_a_picture`, `several_frames`, `too_large`,
  `too_small`, `landscape`, `blank`, `broken`; `cut` (a part of a picture) adds `bad_cut`. The floor was planned at
  1,000 px. It is 500 since Joe saw the invented test book mailed with covers 500 and 700 px high and said "the covers
  look fine"; he named no size, and nothing smaller was tried.
- `tools/cover_lookup_ask.py` makes the requests and nothing else. Open Library lists the works for the words of the
  main title and the author's family name, and each work's editions. An edition's cover is asked for by three routes,
  largest first: Google Books by the ISBN, Open Library's original by its cover id, Open Library's large size (500 px).
  - Google's Books API (`www.googleapis.com`) answers every request without a key with 429 and a quota of 0. That is
    Google's own limit: the API is not asked, and the limit is not worked around. A key of Joe's own is his decision.
    So a title goes to Open Library only, and Google sees the ISBN of an edition that matched.
  - Hosts: `openlibrary.org`, `covers.openlibrary.org`, `archive.org` and its hosts, `books.google.com`. A redirect is
    followed one step at a time and only to these. No key and no contact address is sent; the client name is
    `cover-lookup/1.0`; requests are 1.1 s apart.
  - Only a whole answer is "none". An answer without its list, one cut short, a throttled or a refused one is a failure
    code, and the lookup then says `could_not_ask:<code>`, never "none found".
- `tools/cover_lookup.py` holds the match and the outcome. An edition is the book's when the author's family name, the
  title's words (a subtitle may be missing on one side), the language where the site gives any, and the year agree: the
  same year (Joe's rule). Codes: `found`, `too_small`, `no_cover`, `year_differs`, `none_found`,
  `could_not_ask:<code>`, and `no_year` and `details_missing`, for which nothing is sent. At most two works are listed
  and three editions tried for a book. To change the match, add an invented case to `tests/test_cover_lookup.py`
  first. No test opens a connection: the real sites are covered by the rehearsal alone.
  - A search that lists no work is asked again with half its title words, down to two (a title written without its
    colon). A work's editions are read a hundred a page, up to five pages; a page that did not come is a failure.
  - Of the covers that pass, the largest is taken, and one of 1,000 px or more on its long side ends the trying.
  - An edition whose subtitle makes it a book about the book (`_ABOUT_THE_BOOK`: guide, notes, summary, solutions,
    instructor and the like) is not the book, unless the book's own title says so too. Nor is one that names a volume
    ("Volume 2", "Vol. II") where the other side names none. Two subtitles agree when one begins with three words of the
    other, a leading article not counted. C, C++ and C# are three words (`fold`).
  - A list that contradicts itself is no "none": an error beside it, or no entry where it counts some, is `unreadable`.
  - Measuring (`measure=True`, the rehearsal) decides first, as the plain lookup does, and asks the rest afterwards.
- The rehearsal: `cover_lookup.py rehearse [--only ID ...]` asks the sealed set of 21 invented queries
  (`data/batch_reports/eb496-cover-lookup/rehearsal-set.json`; never change it) and writes `rehearsal-N.json` beside
  it. The pictures go to `%LOCALAPPDATA%\EbookAutomation\cover-change\rehearsal\run-N\` (`EBOOK_COVER_CHANGE_DIR`,
  `--work-dir`; a folder inside a git work tree is refused). The session looks at the pages there and writes
  `rehearsal-N-judged.json` (right book, actual cover; `--help` gives the format); `verdict --run N` then writes
  `rehearsal-N.md`. Exit codes: 0 pass; 1 fail, or a query that could not be asked; 2 refused or could not assess
  (`set_not_committed`, `changed:set`, `changed:code`, `not_a_full_run`, `no_run`, `unknown_id`); 3 usage or
  infrastructure. A run is judged only by the code that made it: after any change to the three tools an older run
  answers `changed:code`, and the tables written before stand.
- Run 3 (2026-12-24) passed, with the lookup as it stands: of 10 recent titles 6 were found with the right book's actual
  cover (the mark is 3), no query got another book's cover, and the nonsense title matched nothing; 295 requests, every
  host on the list. A title written without its colon is found now (run 2 had found none). What the marks do not count:
  4 of the 15 pictures found are a title page or a cloth binding, one for each of the 4 old titles, because the largest
  picture is taken and scans are large; and half of the recent covers are exactly 500 px. Known limit: three editions are
  tried, those with an ISBN first, so a much-reprinted title can end as `no_cover` though a later edition has one.
- `tools/cover_file.py` changes one book and puts it back: its Kindle file and the EPUB beside it (`<stem>.epub`), as
  one change. `change` works on copies under names that say nothing. A copy takes the book's place only after four
  checks: it opens; its details are as before, as Calibre reads them and as the file stores them; the cover read back
  is the picture, byte for byte; and its unpacked form differs in the cover and the cover's page alone. `put_back`
  brings the book's first bytes back from `kept\<sha256><ext>`, with the old time stamp. Every swap is in the journal
  before it is made and never lands on an existing name; `settle` closes what a broken run left open.
  - Codes: `changed`, `put_back`, `set_aside`, `already_back`, `not_changed`, `epub_left`. Refusals: `changed:file`,
    `kept_changed`, `renamed`, `file_in_use`, `no_space`, `not_a_kfx`, `name_too_long`, `read_only`, `not_opened`,
    `details_changed`, `no_cover_to_replace`, `cover_page_kept`, `cover_degraded`, `copy_changed`, `writer_failed`,
    `text_changed`, `pictures_changed`, `contents_changed`, `timeout`; `busy` and `journal_unreadable` for the work
    folder.
  - A file that another program holds never closes a change (`file_in_use`). A change that had begun stays open in
    the journal, its book takes no other until a later command has closed it, and nothing is guessed from files
    that could not be read. Before, a scanner reading the file just written, or an EPUB open in a reader, closed a
    half-changed book as `changed:file` or left it without its name (found in review, on invented books).
  - Two books are refused before anything is written: one whose name leaves no room for the names this tool needs
    beside it (`name_too_long`: over 245 UTF-16 units), and one marked read-only (`read_only`), which Windows
    renames and will not remove.
  - The writers (`tools/cover_calibre.py`): a KFX by `tools/kfx_cover_only.py`, which runs under Calibre's own Python
    (`calibre-debug -e`) and calls the KFX Output plugin's library with the cover alone; an EPUB by `ebook-polish
    --cover`; an AZW3 by nothing (`not_a_kfx`). Never `ebook-meta --cover`: on a KFX it stores every detail Calibre
    read once more, and Calibre reads a date on the first of a month as the second (7 scratch copies of 7). Calibre's
    reading shows no change afterwards, which is why the stored details are compared as well.
  - Two files are compared in an unpacked form (`write_normal_form`), a KFX by the EPUB the KFX Input plugin makes of
    it. The time of the unpacking is left out, the cover's sizes on its page are written as names, the rest is byte
    for byte. To change what counts as the same, add an invented book to `tests/test_cover_calibre.py` first.
  - An EPUB is read in Python (`read_epub`: the zip and its OPF). One that names more than 50,000 files or more
    than 4 GB unpacked, or holds a member that cannot be unpacked, does not open; no error of the zip reaches
    the command.
  - `EB496_LIVE=1 python -m pytest tests/test_cover_calibre.py` builds an invented KFX (Kindle Previewer, about 20 s)
    and runs the real writers on it. Run it after a change to these three files, and after an update of Calibre or of
    its KFX plugins.
  - To change a step of the journal, add the broken run to `tests/test_cover_file.py` first.
    `tests/cover_file_fakes.py` holds the invented books and the stand-in for Calibre.
- `tools/cover_change.py` is the command; run it from the main tree. A book is named by its row on a contact sheet
  (`--row ID`, with `--sheet S` where one id names two books) or by its file name (`--file NAME`).
  - `offer --row ID --picture FILE` makes a picture the book's candidate (`own_choice`). `offer --row ID --cut-proof`
    writes the book's own cover under a grid into `cut\` and prints its size; `--cut L,T,R,B` (fractions of its width
    and height) takes that part (`cut`) and writes the whole and the part side by side. Both are refused for Joe's own
    books (`not_on_proofs`). No book is changed. For a book changed before, both show its **first** cover, not the one it
    holds now: do not judge a found cover by them.
  - `find [--sheet S] [--row ID ... | --file NAME ...] [--title T] [--author A] [--year Y]` looks up the published cover
    of every ticked book of the newest sheet (or of `--sheet`) and makes each one found the book's candidate
    (`published`). **It sends title words and an author's family name to the book sites.** No book is changed.
    - It goes by the title and the author in the sheet's answers and by the year and the language the file gives. The
      three options take their place for exactly one named book, on Joe's word.
    - Every sheet, and the answers on it, must be readable, or nothing is asked (`sheet_unreadable`): it may hold the
      mark that makes a book Joe's own, and marks do not carry over. The same holds for an `apply` of a found cover and
      for the pages of `offer`; `undo` goes on without it. A sheet without an answers file is just unanswered.
    - Never asked about, named or not: `own` (by any sheet's mark, on the KFX or on the AZW3 of the same name),
      `details_missing`, `no_year`, `not_ticked`, `not_opened`, and `changed:file` (the row's file is neither the one
      that lies there nor one it came from by this tool's changes). Left alone unless named: `has_candidate`, `found`,
      `withdrawn`, `published_not_a_cover`, and a book the sites gave a whole answer about for the same details. That answer
      counts in the line as if it were given now.
    - Three books in a row that could not be asked about end the asking (`blocked`); the rest are `not_asked`, and the
      next run asks them. Each answer is written to `lookups.json` as it comes, so a run that was stopped keeps it. An
      answer that cannot be written down ends the asking too, and a failure never replaces a whole answer to the sheet's details.
    - The line counts the books by code, `year_differs` and `too_small` by band, the lists that came back full, and what
      is left for stage 3 with and without `too_small`. Exit 0 when every book has a cover, a candidate or was taken
      back; 1 when some have none; 2 also for `no_answers` and `nothing_ticked`; 3 also for `lookups_unreadable`
      and `sheet_unreadable`.
    - Whether a book is ticked is what the newest sheet with answers that has it says, here and in `apply`. Its details
      are those of the sheet the cover was found on, or those Joe corrected on a later one; a later sheet that corrects
      nothing changes nothing, and a detail that the command gave is not compared (`given` in the candidate). A book
      that was put back stands on a sheet built from the changed file as `changed:file`: name it on the older sheet with
      `--sheet`.
    - To change it, add a case to `tests/test_cover_change_find.py` first.
  - `apply [--row ID ... | --file NAME ...] [--rehearse]` puts every candidate that was not withdrawn into its book and
    into the EPUB beside it; with names, the candidates of those books, withdrawn or not. `--rehearse` makes and
    checks the copies and swaps nothing: the same codes. A found cover (`published`) goes in only while its book is
    ticked, no sheet marks it as Joe's own and its details are as they were (`not_ticked`, `own`, `changed:details`).
    Other codes: `already_applied`, `withdrawn`, `no_candidate`, `picture_missing`, `mail_copy:<code>` (the EPUB
    stopped the book), and those of `cover_file.py`.
  - `undo (--row ID ... | --file NAME ... | --all) [--not-a-cover]` withdraws the cover and puts the first files back
    byte for byte. An EPUB built since with that cover is moved to `set_aside\` (`epub_set_aside`); any other stays
    (`epub_left`), and so does one that is open in a reader, until the next command. One that had to be left for
    another reason (read-only, or the run was broken off first) goes when its row is undone again
    (`already_back` with `epub_set_aside`). `epub_left` does not say why the EPUB stayed: undoing the row once
    more is safe, and an EPUB with another cover stays again. A withdrawn candidate is passed by until its book
    is named. `--all` is every sheet's books and takes no `--sheet`. `--not-a-cover` is said of a cover a book
    site gave, and can be said again while the file carries it still.
  - `result [--sheet S] [--log-dir DIR]` writes `result\<sheet>\result.html` for Joe: every ticked book, and every other
    book of the sheet with a cover offered or put in. It shows the cover before and now, where the new one came from
    (a published one with its edition) or why nothing changed, whether the EPUB beside the book carries it (`mail_ready`, `mail_copy_older`,
    `mail_copy_no_cover`, `mail_copy_other_cover`, `mail_copy_unread`, `no_mail_copy`), and whether the daily logs
    name the book as mailed before. A book stands as the folder shows it now: `put_back` (only while the first file
    lies under the name), `not_back` (withdrawn, and the undo did not finish), `changed_since` (converted again or
    replaced, also after a put-back), `missing`, `renamed`. On a sheet built from the file as it lies now, what
    was done to an earlier file under that name is not shown. Its line names the rows that carry a published cover
    (`published`): those are read by Joe's rule after a lookup. The words for every code are in
    `tools/cover_result_page.py`; the page holds no script, and every value on it is escaped.
  - `chosen --kindle-dir=DIR --name=FILE --to=FILE [--source-sha256=HEX] [--source-brings-cover]` is what
    `Convert-ToKindle` asks before Calibre runs (Unit 8; private helper `Get-EbookChosenCover`, 60 s): has the book it
    is about to write a chosen cover? On `"use": true` the stored picture, checked against its digest, is written to
    `--to`, a temp file of the module, and takes the place of page 1 in the Kindle file, in a `-ProduceEpub` copy and
    in the copy under `data\covers`. It is asked only for the Kindle folder of the settings (`paths.kindle`, compared
    as full paths without regard to case or a backslash at the end). No book is touched, and nothing that a broken
    run left open is closed.
    - A chosen cover is one that was put in and neither withdrawn nor put back (`cover_file.cover_for_conversion`).
      A cover that stands under the asked name stays with that file; the name is compared without its ending,
      because an AZW3 fallback writes the same name. Where none stands there, the records that hold the source
      decide, under any name, by what was done last: a cover put in is the book's, also under a new title; one
      taken back gives none, whatever an older record holds. A record holds the sources that conversions showed
      (`seen` lines in the journal) and the one the pattern database named at `apply` (a hint).
    - `"use": false` comes with a `reason`: `no_record`; `other_source` (the cover under this name belongs to a book
      whose source was seen, and this is another file; a hint alone refuses nothing, because the database can be
      behind); `source_has_cover` (the source brings a cover of its own, and the record does not hold that
      source); `ambiguous` (two records under one name hold different pictures); and, with exit 1,
      `picture_changed`. Exit 3: `journal_unreadable`, `usage`, `work_dir_refused`, `error`.
    - A source brings a cover when the extractor found one in an EPUB, and counts as bringing one when Calibre
      converts the file as it is (an EPUB given directly or after a failed extraction, a MOBI, a DOCX): the
      module cannot see into it. A PDF and a text file bring none.
    - A use shows which source makes the book, and that is noted (`source`: `noted`, `known`, `unknown` without a
      digest, `not_noted` while another command holds the work folder or has just changed the book; the cover goes
      out all the same). The note stays with the book's first file, over a new cover and an undo. It goes over to
      a new file under the name when the pattern database names, as that file's source, one that was seen before.
      Any other new file under the name is asked anew.
    - The cover stays through every later conversion. `undo` on a book that was converted again answers
      `changed:file` and puts nothing back, but it withdraws the cover: the next conversion keeps page 1. A book
      that got its cover under a new title has no record of its own: to take that cover back, undo the book it was
      chosen for.
    - The log: `Kindle: chosen cover used`; `Kindle: chosen cover not used reason=<code>`, a WARN when the answer
      failed (`picture_changed`, `journal_unreadable`, `error`, or the helper's own `timeout`, `no_interpreter`,
      `exit_N`, `unparseable`); `Kindle: chosen cover not asked for: ...` for another output folder. A cover never
      stops a conversion. The helper hands each value over as an argument of its own, in the `--name=value` form: a
      book's name may start with a dash or hold `$(`.
    - Not covered: a Kindle folder reached through a junction or a substituted drive letter is another folder; a
      conversion answered from the cache writes no file and asks nothing; the journal does not follow the file a
      conversion writes (`result` shows `changed_since`, `apply` says `changed:file`, and the way to another cover is
      a new sheet).
    - The journal cannot tell that two records are one book. A record under the asked name that saw no source
      answers for whatever is converted under that name, and of two files of one source each keeps its own cover.
      A source that brings a cover never becomes known by being converted (`source_has_cover` notes nothing):
      without the database's word at `apply`, its own cover comes back with every conversion. A conversion that
      the database did not record can leave a hint that carries the seen sources to another book's new cover,
      which is then refused for its own source (`other_source`).
    - The conversion takes the source's digest once, by the file's literal name, for this question and for the
      pattern database. Read as a pattern, `Vol [1].pdf` had given the database no digest, or that of `Vol 1.pdf`
      beside it. An output folder given from the current location is read from PowerShell's location, and the
      tool gets its full path.
    - To change the match, add a case to `tests/test_cover_change_chosen.py` first; the conversion's side is in
      `tests/Convert-ToKindle.ChosenCover.Tests.ps1`.
  - Exit codes: 0 done; 1 done, and some books were left with a code; 2 refused, nothing written (`no_sheet`,
    `unknown_sheet`, `unknown_id`, `not_on_a_sheet`, `no_candidates`, `nothing_to_undo`, `no_answers`, `no_file`,
    `picture:<code>`, `no_cover_to_cut`, `changed:file`, `busy`, `kept_changed`); 3 usage, config or infrastructure
    (`usage`, `work_dir_refused`, `candidates_unreadable`, `no_calibre`, `no_kindle_folder`, `error`), and a run in
    which a book ended with a fault of the tool's own (`error`, `journal_unreadable`, `no_kfx_output`): its line
    still names every book that was changed before the fault. An `apply` that could not write its tries into
    `candidates.json` exits 3 with `tries_noted: false`, and its line names the changed books all the same. Each
    command but `chosen` first closes what a broken run left (`settled` in the line), `result` included: it can
    finish a change. A change that meets a held file stays open (`file_in_use` among `settled`).
  - The pattern database (`data\ebook_patterns.db` of the project that owns the Kindle folder, or `--pattern-db FILE`)
    is only read: the change notes the source's SHA-256 when the database names exactly one for the file's path. An
    ordinary read-only open of a WAL database leaves a `-shm` and a `-wal` file beside it, so a database at rest is
    opened `immutable`; one whose log holds rows is opened as any reader opens it.
  - `candidates.json` holds what is offered, and for the result page why a book was left (`tried`); `lookups.json` holds
    what the lookup said of each book. Whether a cover was withdrawn is in the journal alone. What these files and a sheet's rows give is checked before it makes a
    path or a label: a file name is a bare name, `tried` a code, a picture a digest.
  - To change another command, add a case to `tests/test_cover_change_offer.py`, `test_cover_change_apply.py` or
    `test_cover_change_result.py` first; `tests/cover_change_fakes.py` holds the invented shelf.
- The session may open `rehearsal\` and `cut\` in that work folder, and nothing else of it: not `candidates.json`,
  `lookups.json`, `journal.jsonl`, `result\`, `kept\`, `set_aside\` or `pictures\`, which hold file names, titles and books. Stdout is
  one JSON line of counts, row ids and fixed codes. No line and no log entry holds a title, an author, a file name or
  a path.
- Plan: `docs/plans/2026-12-24-001-feat-eb496-cover-change-stage-2-plan.md` (the tables of runs 2 and 3 are under its Unit 9).

## Book intake decisions (EB-402)
`tools/book_intake.py decide` and `approve` write Joe's decisions on the review sheet to the decision record and move
nothing. Both refuse to start without a console, and their real runs are Joe's. `decide` takes the cells he typed and
judges each (token, shelf from the taxonomy, a typed name through `intake_dest.destination` in `tools/book_filer/`);
`approve [GROUP]` takes the rows of a group that need no decision of their own. Both rebuild the sheet; exit 1 with
"sheet out of date" means the record is complete and the sheet could not be rewritten. `tools/book_filer/move.py` has
a strict mode (`os.rename`, refused when the destination exists, fixed outcome codes) that nothing calls yet. A
session never opens the files under `data/book_intake/review/` (sheet, legend, decisions, batches, journals): they
hold real file names. Units 8-11 (the mover and the rest) are still to come.

## Kindle Email Delivery
Converts to KFX and emails to Kindle device via configured SMTP.
Config in `settings.json`: `kindle_email`, `smtp_server`, `smtp_port`.

## BookFinder downloads (EB-357, EB-442, EB-445)
`tools/book_downloader.py download` (wrapped by `Invoke-EbookBookDownload`) keeps its queue in `state.db` under
the output root (`F:\Books\_Inbox\BookFinder` by default). A dry run with `--ids`, `--json` or `--resume` (on the
wrapper, `-DryRun` with `-Ids`, `-File`, piped search results or `-Resume`) writes nothing, not even the folder or the
database: it reads a copy of the queue held in memory (`_open_queue_copy` opens the real `state.db` read-only) and
prints what a real run would download; for `--resume`, the failed rows of every session (EB-442). `--list`, `--stats`
and `--history` only read, so `--dry-run` with any of them is refused (exit 2; the wrapper logs an ERROR and does not
call Python). A real `--json` run downloads only the entries of its file (EB-445). An entry that an earlier session
left pending is that row (matched by md5, else URL, else title, author and format; only a row still pending or
downloading matches) and is fetched once; other pending rows stay queued for `--list` and `--ids`, and the dry run
makes the same selection. `--limit` does not cap an explicit selection (`--ids` or `--json`).

## FOH Daily Brief Generation
Scrapes FOH (Friends of Habersham) forum, summarizes with Claude, generates formatted brief.
Standalone feature — uses its own schedule and output path.

## Agent Framework
- **Structure Analysis Agent:** Pre-extraction PDF structure analysis (headings, TOC, footnotes)
- **QA Evaluation Agent:** Post-conversion quality checks against baseline metrics

## Cross-Repo TTS Coverage Rule (SB-8)
SecondBrain's autobook pipeline emits TTS-bound text via `Format-SBAutobookSSML`.
That output is consumed by this project's `Invoke-Balabolka`. The contract is enforced by
`tools/test_voice_tags.py` — the `TestSecondBrainTagFormat` class validates snapshot samples
against SAPI XML format rules: no colon-syntax pseudo-tags, no standalone tag lines, voices
restricted to the approved list (Microsoft Steffan/Aria/Jenny/Guy Online).

Any new SecondBrain TTS emission path must have a regression case added here before it ships.
Run `python tools/test_voice_tags.py` to verify.

## Worktree Policy — data/ Is NOT Broadly Exempt (EB-181)

Only `data/batch_reports/**` and `data/debug/**` are exempt from worktree enforcement.
All other `data/` subtrees — including VQA baselines (`data/vqa_baseline_*/**`), pilot
comparison outputs (`data/scrum*/**`), and gate result files — must be committed on a
worktree branch and land via PR. VQA baseline files feed the regression gate at runtime
and function as test fixtures; a silent update to master can cause false passes or mask
real pipeline regressions across the entire 6-book corpus. The SCRUM-306 audit found 9
violations in this category during the hook-unwired window (2026-04-09 to 2026-04-23),
including one unticketed "Stray Baseline" commit. This constraint is intentional — see
`docs/decisions/ADR-EB-181-data-exemption-scope.md` for the full rationale.

## Project-Specific Mistakes to Avoid
- Don't use Unix-style paths (`/home/...`) — use Windows paths (`C:\...`)
- Changes to regex phases affect downstream — always test full pipeline
- Ligature fixes can break endnote linking
- Heading classification changes can break Calibre TOC generation
- Don't suggest cloud TTS unless explicitly asked
- Don't confuse `settings.json` (pipeline config) with `.claude/settings.json` (Claude Code config)
- **Never use `mklink /J` junctions inside a worktree to give it access to gitignored data dirs (`archive/`, `output/`, `inbox/`, `processing/`).** Windows `rmdir /s` and `Remove-Item -Recurse` traverse junctions and delete the *target* contents. When ExitWorktree (or any recursive delete of the worktree directory) runs, the linked source data is destroyed. **Recovered from this on 2026-04-22 during SCRUM-301**: the SCRUM-303 worktree's junctions caused archive/output/inbox/processing in the main repo to be wiped on cleanup. Recovery was possible because PDFs were available in `F:\books`. Safer pattern: run pipeline scripts from the main working tree (`F:\Projects\EbookAutomation\`), and keep worktrees scoped to code-only edits. If you must run scripts from a worktree, set an environment override on `ARCHIVE_DIR`/`OUTPUT_DIR` rather than creating filesystem junctions.

## Stripe Verification (EB-273 + EB-291)
Three-layer verification for the billing chain (Stripe → webhook → mint → success page):
1. Mocked unit tests — `tests/test_web_payment.py`, `tests/test_web_webhook.py` (1200+ lines)
2. Signed-event pytest e2e — `tests/test_web_payment_e2e.py` (runs in CI via `.github/workflows/web-tests.yml`)
3. Manual Stripe CLI script — `tools/verify_stripe_e2e.ps1` (pre-deploy + customer-report triage)

Full architecture, env-var reference, and "I paid but no tokens" troubleshooting flowchart: `web_service/docs/stripe-verification.md`.

## MCP Servers

Stripe MCP (hosted at `https://mcp.stripe.com`, HTTP transport) is enabled via the `stripe/agent-toolkit` Claude plugin; auth via OAuth on first call, scoped through a Stripe Workbench restricted access key. Same trust model as the existing Atlassian MCP. Added 2026-05-13 under INFRA-390 for the EB-45 freemium web service.

Cloudflare MCP (hosted at `https://mcp.cloudflare.com/mcp`, HTTP transport) is wired in `.mcp.json` directly — not via a Claude Code plugin (the official `cloudflare` plugin is a separate skills/docs package, not an MCP server). Auth via OAuth on first call; ~2,500 endpoints incl. DNS, Workers, Zero Trust. Use to manage the leafbind.io zone, add subdomains, and tune cache rules. Added 2026-05-14 under INFRA-391.

Playwright and GitHub are Claude Code plugins (enabled at project scope in `.claude/settings.json` `enabledPlugins`, auto-discovered after restart). Playwright provides browser automation for visual QA on the deployed leafbind.io site; GitHub collapses the `gh` CLI shell-out loop into direct PR/issue/CI tool calls. Both added 2026-05-14 under INFRA-391.

Semrush MCP (hosted at `https://mcp.semrush.com/v1/mcp`, HTTP transport) is wired in `.mcp.json` directly. Auth via OAuth 2.1 on first call (browser redirect to Semrush login); queries consume API units from the authenticated Semrush account's plan. Tool surface covers Domain Analytics, Organic Research, Backlink Analytics, Keyword Reports, Keyword Gap, and Position Tracking. Use for EB-241 SEO keyword research (and future SEO work). Added 2026-05-16 for EB-241 Phase 1.

## Current Priorities
1. Stabilize 5-book regression suite — zero failures on all test cases
2. Column-aware extraction for multi-column PDFs
3. Gemini OCR fallback for scanned pages
4. Kindle email delivery pipeline
5. FOH daily brief automation
