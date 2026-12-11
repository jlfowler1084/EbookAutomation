# EB-366 intake pilot: preregistration

Rendered by the harness from the recorded design freeze. It holds rule text, digests and counts only.

## Digests

- design freeze: `4018c3f78668e9754467818b780ae45e0bdbba5925f8f573caa23bf5a40c8c65`
- manifest: `d6352dc1a18e14ecac1e387b8519e9daae46911a6af5825fcfd1b52220162ca6`
- taxonomy file: `266529be13a83761f4675a9d1277d2368275cf584b0191057e042a37eff1f3ab` (version 2)
- prompt version: `intake-card-v2`; template digests: with-name `debfeea2e204e4168386e6ca0c3b1561088b217f31a78f446261bdc29e58dcf6`, text-only `b7c457eb0252190aea59de0e89cb6eb9471bc5c0dc3d67c2982a146512e9dc69`
- answer schema: `c29f0c78a8b8e66f541afce3f6f24aa45ef4197de08d3825473f20e06aed725e`
- reader `textprobe-v1`, grounding `grounding-v1`, scoring `pilot-score-v4`
- sealed answer key: `2a6b14f366b55800ebe3dc20eae36766311682b134ddd34022976693665992a3`

## Counts

- listed entries: 926
- rows by role: pilot 50, dev 15, reserve 248, key 71, shelved 217
- frame states per source: downloads: in_frame 71, skipped_by_lister 11, unsupported_format 203, settling 3, duplicate 2, was_trial_control 2; review: in_frame 313, unsupported_format 1, fragment_member 57, duplicate 33, was_trial_control 5; shelf: in_frame 217, unsupported_format 4, was_trial_control 4
- Downloads rows also shelved: 0

## Limits fixed by the freeze

- epub_entry_bytes: 4194304
- epub_max_entries: 10000
- evidence_chars: 80000
- evidence_front_pages: 30
- evidence_tail_pages: 5
- front_chars: 24000
- front_pages: 12
- max_file_bytes: 314572800
- max_result_bytes: 4194304
- min_letters: 200
- time_limit_s: 60

## Request settings fixed by the freeze

Every request the run sends carries exactly these; they are read from the same definitions the client sends from.

- attempt_cap: 3
- max_tokens: 1024
- seed: 366
- temperature: 0
- thinking: False

## Decision rules

Each source is judged alone. All rules read the sealed key; amendments made afterwards are shown as an upper bound and never decide.

1. **Show suggestions** (per source). Over rows where a suggestion would be shown (a valid card of record whose kind is library material): show when the share right as shown is at least 70% with a Wilson lower bound of at least 55%; and at most 15% of that source's true non-library rows were shown as library material; and the shelved-book miss rate is at most 20%. Otherwise do not show. An inconclusive result means do not show. If the review pile's share reaches the first bar but its lower bound does not, one further draw may be labelled and pooled, once.
2. **A class safe to skim.** Only the class: kind is book with title and author both grounded. It qualifies with at least 30 rows and a lower bound of at least 85% right as shown.
3. **A varied second read or a second model.** Not tested.
4. **Numeric targets.** Joe's tolerable misfile rate, recorded before any model output exists: 10%.

Qualifiers: with fewer than 10 scorable opaque-named rows in a source, the result does not cover opaque-named files in that source. Blind labels must agree with the reader's on at least 13 of 15 rows, or the key is not used for decisions until the reader's rows are re-checked. The decisions hold for the weights that were measured.
