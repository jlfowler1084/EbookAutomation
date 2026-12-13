# R3 OCR bench: notes recorded before any Spark arm ran (EB-406, 2026-12-12)

Page set `7a732ee6` (committed `b24e922`): 32 pages from 9 books. One arm has run:
`ocr-r9700-20261212T233530Z` (R9700, `sb-vision`, n_ctx 32768). No Spark arm has run. Everything
below was written before any Spark transcription existed.

## 1. Fate of Empires (Glubb): the reference is in a different reading order

The clean condition is the known-good check. On Glubb's 4 pages (29, 33, 40 and 41), the R9700's
transcriptions share 98 to 100% of their words with the reference, yet score CER 0.71 to 0.74. On
every other clean page that read, CER is 0.000 to 0.086.

So on Glubb the words are right and the order is not. Glubb is the two-column layout anchor, and the
draw's two-column exclusion did not detect these pages. The effect is to pull paired differences on
those pages toward zero, whichever machine is better.

## 2. What changes: nothing in the frozen gate; one sensitivity check is added

- **The gate is unchanged:** the verdict is still taken on all 32 degraded pages under the frozen
  margin.
- **A sensitivity check is added, declared now:** the same margin is applied to the degraded pages
  without Glubb's 4.
- **If the two verdicts differ,** R3 is recorded as **could not tell**. If they agree, the verdict
  stands, with both results shown.

## 3. Refusals are counted as the frozen rule says

The R9700 returned no text on 13 of 32 degraded pages and 3 of 32 clean pages. Every one of those
transcriptions is empty (0 bytes): either a blank reply or the page marker alone. The production
prompt allows the marker alone ("Return that marker alone if the page has no text").

These are production-path outcomes, not a scoring fault. They count as failures, with CER capped at
1.0, for either machine.

## 4. Follow-up

The draw's two-column detection should catch Glubb's layout before any future page set is drawn
(local todo 011). This page set is not redrawn.

## 5. Result of the declared check (added after the report `ocr-20261213T005656Z`)

- **Frozen gate, all 32 degraded pages:** no worse.
  - Pair 1: mean difference −31.2 pp, upper bound −15.6 pp, 0 tail pages, failures Spark 0 / R9700 13.
  - Pair 2: −31.2 pp, upper bound −15.6 pp, 0 tail pages, failures Spark 0 / R9700 13.
- **Declared check, without Glubb's 4 pages (28 pages):** no worse.
  - Pair 1: −31.8 pp, upper bound −14.0 pp, 0 tail pages, failures Spark 0 / R9700 9.
  - Pair 2: −31.8 pp, upper bound −14.0 pp, 0 tail pages, failures Spark 0 / R9700 9.
- **The two verdicts agree,** so the verdict stands.
- **What drives it:** the R9700 returned no text on 13 degraded pages, the same pages in both of its
  runs. The Spark read all 32 in both runs.
- **Pages both machines read (19, without Glubb):** the Spark is +0.19 / +0.18 pp worse on average
  (worse on 10 of 19 pages, at most +1.8 / +3.1 pp). That is within every clause of the margin.
