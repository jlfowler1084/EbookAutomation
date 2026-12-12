---
date: 2026-12-12
topic: eb403-spark-offload
ticket: EB-403
---

# EB-403: Use the DGX Spark pair for EbookAutomation LLM work

> **Revised by the plan review (2026-12-12).** Joe's decisions on the plan
> (`docs/plans/2026-12-12-001-feat-eb403-spark-measure-then-offload-plan.md`) change these requirements.
> Where they conflict with the text below, the plan wins:
> - **Build order.** Measurements go through the existing `LOCAL_LLM_*` overrides with identity read
>   before and after. Per-job targets are built only for task types whose evidence passed.
> - **R2.** It gates conversion text on the Spark by a paired margin, frozen in advance, against the
>   Blackwell on identical rows. It is opportunistic: it does not hold EB-402, and it writes no
>   intake-registry entry.
> - **R3.** Scan-simulated renders of the same pages decide, by paired per-page differences.
>   Born-digital renders are for reference only. VQA stays closed and unwired, so R7's vision knob
>   covers OCR only.
> - **R5.** The log records every model call (counts only), not just waits.
> - **R8 and R10 in production.** Jobs check identity at start and end. A mismatch fails the job and
>   nothing is published.

## Problem Frame

EbookAutomation (EA) sends all of its local text-model work to one machine: the Blackwell (RTX PRO 6000)
behind the `sb-chat` gateway on this PC. Vision work (VQA grading, VLM OCR) goes to the R9700 `sb-vision`.
Its 8K context window has forced several batch-shrinking workarounds (EB-350, EB-358, EB-392).

Since SB-258, SB-277 and SB-290, a second Qwen3.8-Flash-Next tier runs on two DGX Sparks, and
`qwen-spark-direct` admits this repository. EA has not used the Sparks yet. Joe wants two things from
them: to offload EA work in parallel, and to learn whether the Sparks' FP8 model helps quality.

| | Blackwell (RTX PRO 6000, this PC) | Spark pair (2x GB10) |
|---|---|---|
| Model served (checked 2026-12-12) | Flash-Next heretic-2, IQ4_XS | Flash-Next dealignai abliterated, FP8 (`sb-flash-unc`) |
| Decode per request (SB records) | about 85-95 tok/s | about 44 tok/s (MTP) |
| Concurrent requests | 2 slots | 3 (about 100 tok/s combined) |
| Context | 131,072 | 131,072 |
| How EA reaches it | `localhost:8000` gateway | operator SSH tunnel on `127.0.0.1:13000`, started by Joe |
| Images | no projector loaded | **accepted**: one test image read correctly, 2026-12-12 |

**What the brainstorm and its review established:**
- **The Sparks add capacity, not per-request speed.**
- **EA's text work is small today.**
  - The intake backlog is about an hour of model time, once. The pilot ran 338 rows in 36 minutes on
    the Blackwell.
  - After that, intake is about two new files a month, carded when Joe opens the review.
  - A conversion makes a few calls per book.
- **No record shows EA waiting on the Blackwell.** SecondBrain's log shows the Blackwell's gateway
  refusing requests (HTTP 503) every night between about 00:00 and 02:30 local time (about 280
  refusals a night to SB's inbox watcher, Dec 2-10). EA runs nothing in that window and logs none of its
  own waits.
- **"Is FP8 better?" cannot be answered directly.** Both machines serve abliterated variants made by
  different methods, so any test compares the two served models, not quantization alone.
- **SB-277 recorded that `sb-flash-unc` is weaker with thinking off** (a SportsBox task scored 6.5 versus
  9 for the official checkpoint). EA sends every text request with thinking off.

So the work is ordered:
1. **Measure.** Answer the quality questions on harnesses that have ground truth, and record EA's real
   waits.
2. **Offload by hand.** Let Joe send a job to a named machine.
3. **Automate.** Build automatic placement only if the wait log shows EA work actually waiting.

**Vision probe (2026-12-12, Joe-approved).** One generated 480x160 image ("SPARK 4721" and a blue circle)
went to `sb-flash-unc`, generation `u20261212-142949-586f7bde`. The answer was "The 4-digit number is 4721,
and the shape on the right is a blue circle". It came back HTTP 200 in 0.8 s, used 75 image tokens, and the
tier kept serving the same generation. This is the first recorded answer to SB-258 R13, which SB deferred.
It proves the path works. It does not prove OCR or grading quality.

## Requirements

**Phase 1: Measure**
- R1. **Request-shape probe.** Before any measurement sends real content, one request of each EA request
  shape goes to the Spark with synthetic content and no book text:
  - EB-366's strict `json_schema` response format, with a seed and thinking off;
  - `text_provider`'s `json_object` format.

  The record shows whether each shape was accepted and its output was valid.
- R2. **EB-366 Spark build, scored by the pilot's own rule.** The Spark build is measured the way the
  pilot already prescribes for a new build: run and score again against the same sealed key, naming the
  new build to `score`, and let the preregistered show rule decide. The frozen design surface and scorer
  v4 are unchanged.
  - The run sends only rows Joe cleared in the pilot. Private key rows are never sent to the Spark. The
    record says which rows the verdict therefore does not cover.
  - The result becomes the Spark build's entry in `config/book-intake-measured.json`, with a decision
    for each sampled source.
  - The measurement runs before EB-402 Phase 2 moves any of the key's files. If it cannot, planning
    must budget the content-hash resolver EB-402 deferred.
  - Purpose: evidence about the Spark's model on EA's one text task with ground truth. It does not
    route intake (R12).
- R3. **Objective OCR test.**
  - Pages: born-digital pages whose text layer is known, rendered to images the way VLM OCR renders
    scans. They come from library books, not intake piles, and the page set is fixed before any run.
  - Arms: the Spark, and the R9700 `sb-vision`. SB-231's 32K `sb-vision` is added as a third arm when it
    exists.
  - Metric: character error rate against the text layer, plus counts of refusals, truncations and
    timeouts.
  - Each arm runs twice, so its own run-to-run noise is shown beside the comparison.
  - The Spark arm runs in a quiet window, with no other Spark consumer active.
- R4. **Conversion side-by-side.** The 10-book baseline corpus is converted twice: text analysis pinned to
  the Blackwell, then pinned to the Spark. A diff report shows where the two differ: chapter and heading
  lists, TOC entries, paragraph rejoins and detected sub-headings. It has no pass or fail; Joe reads it.
  The existing baseline check cannot say which of two models is better, so it is not used as the gate.
- R5. **EA wait log.** Every EA model call that waits, is refused or skips because its machine was
  unavailable gets recorded:
  - fields: time, task type, target, outcome (waited, skipped, failed) and duration;
  - counts only, with no file names or book text.
- R6. **How results are stated.** Each measurement:
  - records the full served identity of every arm;
  - states the margin that counts as "no worse" before it runs;
  - names the abliteration confound;
  - says plainly whether the Spark is better, equal or worse, with run-to-run noise beside the result.

**Phase 2: Offload by hand**
- R7. **Named targets.** Two kinds of EA caller accept a target chosen per job by flag or environment:
  - text callers (conversion-time analysis in `extract_tts_text.py` and `Send-ToTextLLM`): `blackwell` or
    `spark`;
  - vision callers (VQA, VLM OCR): `r9700` or `spark`.

  Defaults stay as today. A conversion makes one choice at its start, and that choice also governs the
  `extract_tts_text.py` subprocess. One job never mixes two models.
- R8. **Availability.** A named target that is unavailable fails with a clear reason and never falls back
  silently. The Spark is available only when four things hold:
  - the tunnel is up and verified as SB's recorded operator tunnel (SB's `Get-SparkTunnelState`
    ownership test);
  - `/tier-status` says serving;
  - the report is fresh by SB's rule (under 30 seconds old);
  - provenance is verified with an accepted checkpoint.
- R9. **Hands off machine state.** EA never starts, stops or repairs the tunnel, and never parks or unparks
  either machine.
- R10. **Identity.** Every job report records the target and the full served identity:
  - Spark: alias, checkpoint, revision, source revision, image id, precision, KV precision, context and
    generation run id, all from `/tier-status`. The run id is recorded but is not part of the build's
    identity, so a restart on the same weights stays the same build (the rule `qwen-spark-direct` uses).
  - Blackwell: weights file, quantisation, build, context size.
- R11. **When the Spark may be chosen.** Each task type opens to the Spark only on its Phase 1 evidence:
  - VQA and OCR: only after R3 shows the Spark no worse than `sb-vision`.
  - Conversion analysis: opens once R1 passes and R4's report exists. Choosing it remains Joe's
    explicit decision per job.

  Scan-bench, other scored or preregistered runs, and the regression harnesses (`test_pipeline.py`,
  `validate_against_baseline.py`, `recapture_baselines.py`) stay pinned. A regression diff must never come
  from a model switch.

**Data handling**
- R12. **Intake stays on this PC.** EB-366 intake files never go to the Spark in any form, text or page
  image. That covers Downloads, the review pile and legacy folders. The production intake path refuses
  the Spark, and a test proves it. The only exception is R2's measurement on rows Joe cleared.
- R13. **Local only.** Under EB-366 R14, the Spark tunnel counts as a local endpoint for library-book work
  and for R2. No path to a cloud model is added. Local-only defaults and the paid-provider switches are
  unchanged.

**Phase 3: Automatic placement, only on evidence**
- R14. Automatic placement is designed only if R5's log shows EA work waiting or being skipped often
  enough for Joe to want it, and only for task types whose Phase 1 evidence passed. The first draft's
  design carries forward as the starting point:
  - placement once per job, held for the whole job;
  - a preference order per task type;
  - caps of 2 requests on the Spark and 1 on the Blackwell, to be confirmed with SecondBrain as the
    tier's owner;
  - intake still never placed on the Spark.

## Success Criteria

- R1's probe result is recorded for both request shapes.
- The Spark build has a registry decision for each sampled source, reached by the pilot's preregistered
  rule, recorded before EB-402 Phase 2 moves any key file.
- The OCR test gives each arm's character error rate with its run-to-run noise, and a plain verdict.
- The 10-book side-by-side report exists, and Joe has read it.
- The wait log has run for a period Joe picks, and Joe has made a yes or no call on Phase 3.
- With one flag, Joe can run a conversion's text analysis on the Spark, and (if R3 passed) a VQA or OCR
  run. The report names the machine and the served identity.
- Tests prove three things:
  - the production intake path cannot send to the Spark;
  - an unavailable named target fails with a reason and does not fall back;
  - no paid provider is reachable from the new paths at local defaults.

## Scope Boundaries

- No automatic placement until Joe's Phase 3 decision, and no splitting one batch across machines.
- No intake text or images to the Spark (R12).
- No VQA grader-versus-grader comparison. Grader scores cannot judge graders. If VQA on the Spark is
  wanted after R3, that needs its own ground truth (pages checked by hand).
- No changes to the SB-227 gateway, Spark serving, the `qwen-spark-direct` launcher, llm-routing or
  INFRA-603. EA does not start or stop the tunnel, park machines, or switch the Spark's checkpoint.
- Qwen coding sessions on the Sparks are out of this ticket. They are a separate EB ticket with their own
  pilot (see Next Steps).
- Not a general router for other projects. No new cloud or paid path.

## Key Decisions

- **Measure first, offload by hand, automate on evidence.** Joe first approved automatic per-job
  placement (options B and D). The review then showed that EA's text work is small, that nothing records
  EA waiting, and that the planned gates could not give verdicts. Joe chose this order instead. The
  automatic design is kept as Phase 3, behind the wait log.
- **Intake stays on this PC.** Stage 1 never sets a per-file private flag, and the piles hold personal
  documents. So every unsorted intake file is treated as private, which keeps Joe's rule that private files
  stay on this PC.
- **Each measurement uses ground truth.**
  - EB-366: the sealed key and its preregistered rule, not a new "no worse" test.
  - OCR: born-digital text layers, so the answer is objective.
  - Conversion: a side-by-side diff for Joe to read, because the old baseline check can only report pass
    or fail.

  Together these answer whether the Spark's served model is at least as good as the Blackwell's on EA's
  tasks. They cannot separate FP8 from the abliteration method.
- **Vision is the most promising use.** The 8K-context pain is the best-documented problem in the frame.
  The Spark accepts images with 131K context, and SB-231 is the cheaper alternative it is measured
  against.
- **The Spark tunnel counts as local under R14** for library books and the measurement. It is Joe's
  hardware behind an encrypted tunnel.
- **EA uses the tunnel only when it is already up and verified.** A tunnel started from a scheduled or
  elevated context cannot be validated by Joe's normal session.

## Dependencies / Assumptions

- **Spark tier state belongs to SecondBrain.**
  - It currently serves `sb-flash-unc` under Joe's owner override `9257a4b5`, which is not an
    acceptance PASS. SB can withdraw it or switch checkpoints at any time, and a switch makes a measured
    build stale.
  - The pair is on Wi-Fi only, with the head reserved at 192.168.1.127 (SB-289).
  - Joe's tunnel is mostly up while he works at the desk, so the Spark is often unavailable to EA at
    other times.
- **Speed figures and prefix caching.** The speed figures come from SB-268 and SB-277 records. Prefix
  caching was off in the October records. The Blackwell's 2 slots and both served models were checked on
  2026-12-12.
- **EB-402 measured-set registry.** EB-402 Stage 1 Phase 1 (PR #244, on master since 2026-12-12) keeps
  the registry `config/book-intake-measured.json`. A card set is keyed by design surface plus
  served-build fingerprint, and an unregistered set's cards are flagged and kept out of section approval.
  Stage 1 builds every row with the private flag off.
- **EB-402 Phase 2 moves the key's files.** Its handoff prompts are committed. Once the files move, the
  pilot's `run` cannot find them, which is why R2's ordering matters.
- **Target selection lives in four places today:**
  - `tools/llm_providers/text_provider.py`;
  - `Send-ToTextLLM` in `module/EbookAutomation.psm1`, which duplicates the same precedence;
  - EB-366's self-contained, loopback-only client `tools/book_filer/local_model.py`, which requires tier
    `flash` plus llama.cpp `/props`;
  - the VQA resolver in `tools/visual_qa.py`.

  Today the EB-366 client and the VQA context probe both expect llama.cpp `/props`, which the Spark's
  SGLang does not serve.
- **Unverified:** whether the Spark (SGLang with MTP speculative decoding) accepts EA's structured-output
  request bodies unchanged (R1). To the EB-366 client, a 4xx is a harness fault that stops the run.
- **NEW DEPENDENCY:** EbookAutomation becomes an occasional, operator-driven consumer of the SecondBrain
  Spark tier, alongside Joe's `qwen-spark-direct` sessions. The SB-277 consumer inventory may be stale on
  whether Hermes and Plex use the tier.

## Outstanding Questions

### Resolve Before Planning

None.

### Deferred to Planning

- [Affects R2][Needs research] Whether scoring the Spark build on cleared rows only fits the pilot's
  preregistration. Twelve of the 16 private key rows were judged non-library, so leaving them out weakens
  the "non-library shown as library" check. Record it as a departure if it does not fit.
- [Affects R2][Technical] The smallest change that lets the EB-366 client accept the Spark identity
  (`/tier-status` instead of `/props` and gateway tier headers) for the measurement only, while the
  production path still refuses the Spark (R12).
- [Affects R3, R2][Technical] How a quiet window is verified before a Spark measurement, and what happens
  if another consumer appears mid-run.
- [Affects R3][Technical] The OCR page set: which born-digital books, how many pages, render DPI, and how
  character error rate is normalised (whitespace, ligatures, hyphenation).
- [Affects R5][Technical] Where the wait log lives, how long it is kept, and what counts as a wait.
- [Affects R7][Technical] How a conversion's target choice reaches the `extract_tts_text.py` subprocess,
  with `Send-ToTextLLM` and `text_provider.py` sharing one rule instead of two copies.
- [Affects R7, R8][Technical] Timeouts per target. The 120-second text timeout is sized for the Blackwell,
  and a 4,096-token answer takes about 93 seconds of decode on the Spark, before prefill.
- [Affects R8][Technical] The flash-tier requirement applies only where EB-366 needs it. Conversion
  analysis keeps accepting whatever `sb-chat` serves.
- [Affects R10][Technical] Whether Spark answers carry any per-answer identity signal, or identity is
  re-read from `/tier-status` between requests.
- [Needs research] The Spark's prefill time for a typical prompt (an intake prompt is about 24,000
  characters; chapter detection about 9,000 words).

## Next Steps

-> `/ce:plan` for structured implementation planning. File one sub-ticket per phase under EB-403. Add a
note to SB-258 recording the R13 vision result. Qwen coding sessions are carried by their own EB ticket.
