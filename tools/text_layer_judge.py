"""EB-420: the judging code of the text-layer bench: what counts, and how a book and a run are judged.

Everything that decides a verdict lives in this file and nowhere else, so ``draw --freeze`` can seal it with one
digest (``text_layer_bench.judging_code_sha256``): the normalisation, the heading matcher, the note counter, the
aligner, the measures and the verdict function. A change here after the freeze needs a new dated freeze and an
entry in ``data/batch_reports/eb420-text-layer/deviations.md`` naming both digests.

It reads no file and asks no model: callers pass text and numbers in, and get numbers and fixed codes back.
Plan: ``docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md``.
"""
from __future__ import annotations
