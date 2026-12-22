"""EB-406 Unit 6: one place that builds the pinned environment for every measurement harness.

A regression diff must never come from a model switch. Each harness (scan-bench, test_pipeline, batch_qa
and, later, the conversion side-by-side) therefore builds its child environment here:

* every model-routing variable is set explicitly, to the caller's value or to ``""``;
* every cloud key and paid-provider switch is ``""``;
* with the vision group, ``EBOOK_OCR_DEFAULT_TARGET`` is ``"none"`` (EB-416), so a harness's whole-book OCR
  is never moved to the configured default machine;
* nothing else in the environment changes.

The pins are empty strings, never deletions. ``load_dotenv(..., override=False)`` leaves an existing key
alone even when it is empty, so ``""`` stops ``.env`` refilling the variable, while a deleted key lets it
back in (the EB-392 lesson). An empty value counts as unset in both Python and PowerShell, so each
harness then resolves its target from ``config/settings.json``.

Standard library only. Nothing here reads ``.env`` or touches the network.
"""
from __future__ import annotations

import os
from collections.abc import Mapping

# The text gateway's routing. ``LOCAL_LLM_TEXT_TIMEOUT_S`` is the EB-406 knob (blank = config).
TEXT_PIN_VARS: tuple[str, ...] = (
    "LOCAL_LLM_TEXT_BASE_URL", "LOCAL_LLM_TEXT_MODEL", "LOCAL_LLM_TEXT_TIMEOUT_S",
)
# The vision server's routing (``visual_qa.resolve_local_vqa_target`` and ``--n-ctx``).
VISION_PIN_VARS: tuple[str, ...] = (
    "LOCAL_LLM_BASE_URL", "LOCAL_LLM_VISION_MODEL", "LOCAL_LLM_N_CTX",
)
# Cloud keys (scan_bench's existing list, which now imports it from here). EA reads only GEMINI_API_KEY for
# Gemini, but the google-genai SDK falls back to GOOGLE_API_KEY, so that one is blanked too.
CLOUD_KEY_VARS: tuple[str, ...] = (
    "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY",
)
# Switches that select a paid provider. Blank means "the configured provider", which is local.
PAID_SWITCH_VARS: tuple[str, ...] = (
    "EBOOK_TEXT_PROVIDER", "EBOOK_OCR_PROVIDER",
)
CLOUD_PIN_VARS: tuple[str, ...] = CLOUD_KEY_VARS + PAID_SWITCH_VARS

# EB-416: the machine Convert-ToKindle sends whole-book vision OCR to when a job names none
# (``llm.ocr.default_target``, the Spark). Unlike the routing variables, an empty value here means "use the
# config", which would hand a harness the Spark, so the vision group pins it to the explicit "none" instead.
OCR_DEFAULT_TARGET_VAR = "EBOOK_OCR_DEFAULT_TARGET"
OCR_DEFAULT_TARGET_PINNED = "none"

JOB_KIND_VAR = "EBOOK_LLM_JOB_KIND"
JOB_KINDS: tuple[str, ...] = ("production", "measurement", "bench")


def pinned_names(*, text: bool = True, vision: bool = True, cloud: bool = True) -> tuple[str, ...]:
    """The variable names ``pinned_env`` blanks for the same switches."""
    names: list[str] = []
    if text:
        names.extend(TEXT_PIN_VARS)
    if vision:
        names.extend(VISION_PIN_VARS)
    if cloud:
        names.extend(CLOUD_PIN_VARS)
    return tuple(names)


def pinned_env(
    base: Mapping[str, str] | None = None,
    *,
    text: bool = True,
    vision: bool = True,
    cloud: bool = True,
    overrides: Mapping[str, str] | None = None,
    job_kind: str | None = None,
) -> dict[str, str]:
    """A copy of ``base`` (default ``os.environ``) with the routing variables pinned. Never mutates ``base``.

    ``text`` / ``vision`` / ``cloud`` choose which groups are blanked to ``""``. ``overrides`` then sets
    explicit values for pinnable names only (an arm's text target, a harness's vision target); an unknown
    name is a ``ValueError`` so a typo cannot silently leave a variable unpinned. ``job_kind`` sets
    ``EBOOK_LLM_JOB_KIND`` (``production``, ``measurement`` or ``bench``) for the call log.
    """
    env = dict(os.environ if base is None else base)
    for name in pinned_names(text=text, vision=vision, cloud=cloud):
        env[name] = ""
    if vision:
        env[OCR_DEFAULT_TARGET_VAR] = OCR_DEFAULT_TARGET_PINNED   # a harness keeps today's OCR machine (R11)
    if overrides:
        allowed = set(TEXT_PIN_VARS) | set(VISION_PIN_VARS) | set(CLOUD_PIN_VARS) | {OCR_DEFAULT_TARGET_VAR}
        for name, value in overrides.items():
            if name not in allowed:
                raise ValueError(f"not a pinnable variable: {name!r}")
            env[name] = str(value)
    if job_kind is not None:
        if job_kind not in JOB_KINDS:
            raise ValueError(f"job_kind must be one of {JOB_KINDS}")
        env[JOB_KIND_VAR] = job_kind
    return env
