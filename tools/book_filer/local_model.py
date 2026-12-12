"""EB-366 Unit 2: a self-contained, local-only client for the intake model.

Book text may only ever go to a loopback address. This module therefore:

* takes its target from an :class:`~book_filer.config.IntakeConfig` (validated at
  construction) and nothing else: no process-level switch, key or proxy setting is
  consulted, and the HTTP session is built with ``trust_env = False``;
* refuses redirects, and connects to ``localhost`` as the literal address
  ``127.0.0.1`` so the name is never looked up;
* does not import the shared text-provider package, which resolves its own target and
  carries switches that send text to cloud models.

The served build is identified from the gateway's model entry plus the backend's
``/props`` and re-checked against the gateway's response headers on every answer.
The three headers (tier, selection id, backend model) only catch a tier change: swapping
weights inside the flash tier leaves all three unchanged (the backend model is the fixed
alias ``sb-flash`` and the selection id is kept while the tier is). Weights identity is
therefore re-read from ``/props`` by the caller after every answer (see the pilot's run).
Weights identity and context size live on ``/props``; tier, selection id and backend
model come from the gateway. A server text body is never copied into an exception,
because error bodies can echo request content.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import requests
from requests.adapters import BaseAdapter, HTTPAdapter

from .config import IntakeConfig, validate_loopback_url

logger = logging.getLogger(__name__)

SEED = 366
TEMPERATURE = 0
THINKING = False
MAX_TOKENS = 1024  # the answer is a small JSON object
DEFAULT_MAX_ATTEMPTS = 3  # per request: the client gives up on one request after this many failed tries


def request_settings() -> dict:
    """What every request is sent with. The design freeze records exactly this, so it cannot describe
    a request the client does not make."""
    return {"max_tokens": MAX_TOKENS, "temperature": TEMPERATURE, "seed": SEED, "thinking": THINKING,
            "attempt_cap": DEFAULT_MAX_ATTEMPTS}

REQUIRED_TIER = "flash"
CONNECT_TIMEOUT_S = 5
READ_TIMEOUT_S = 100  # below the gateway's own 120 s backend limit
PROBE_TIMEOUT = (3, 10)

STATUS_COMPLETED = "completed"
STATUS_INVALID = "invalid_output"
STATUS_NOT_ASSESSED = "not_assessed"
STATUS_IDENTITY_CHANGED = "identity_changed"


class HarnessFault(RuntimeError):
    """A fault in the harness itself (rejected request, redirect, unknown identity). Stops the run.

    The message is built from the status code or a fixed phrase only, never from server text.
    """


# =========================================================================== identity
@dataclass(frozen=True)
class Identity:
    known: bool
    reason: str = ""
    tier: str = ""
    selection_id: str = ""
    backend_model: str = ""
    weights_file: str = ""
    quantisation: str = ""
    n_ctx: int | None = None
    build: str = ""
    total_slots: int | None = None
    fingerprint: str = ""

    @classmethod
    def unknown(cls, reason: str) -> "Identity":
        return cls(known=False, reason=reason)


def identity_changed(before: Identity, after: Identity) -> bool:
    """True when two probes do not describe the same served build.

    An unknown identity is never "the same": two failed probes cannot show nothing changed.
    """
    if not (before.known and after.known):
        return True
    return (before.fingerprint, before.tier, before.backend_model) != (after.fingerprint, after.tier, after.backend_model)


def _fingerprint(weights_file: str, quantisation: str, n_ctx: int, build: str) -> str:
    payload = {"weights_file": weights_file, "quantisation": quantisation, "n_ctx": n_ctx, "build": build}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _first_str(entry: dict, names: tuple[str, ...]) -> str:
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    for source in (entry, meta):
        for name in names:
            value = source.get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _positive_int(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


# =========================================================================== answers
@dataclass(frozen=True)
class ModelAnswer:
    status: str
    text: str = ""
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reason: str = ""
    attempts_used: int = 0
    tier: str = ""
    selection_id: str = ""
    backend_model: str = ""


def _connect_url(url: str) -> str:
    """Rewrite ``localhost`` to the literal loopback address so the name is never looked up."""
    parts = urlsplit(url)
    if parts.hostname == "localhost":
        netloc = "127.0.0.1" + (f":{parts.port}" if parts.port else "")
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


class LocalModelClient:
    def __init__(
        self,
        config: IntakeConfig,
        *,
        transport: BaseAdapter | None = None,
        sleep=time.sleep,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_503_wait_s: int = 300,
        seed: int | None = None,
        call_recorder: Callable[[dict], None] | None = None,
    ) -> None:
        self._config = config
        self._call_recorder = call_recorder  # optional callable(dict); counts only, never part of a request
        self._base = _connect_url(validate_loopback_url(config.model_base_url, "model_base_url")).rstrip("/")
        self._props_url = _connect_url(validate_loopback_url(config.props_url, "props_url"))
        self._alias = config.model_alias
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._max_503_wait_s = max_503_wait_s
        self._seed = SEED if seed is None else seed

        session = requests.Session()
        session.trust_env = False  # no proxy, certificate-bundle or credential settings from the process
        session.proxies = {}
        session.max_redirects = 0
        session.mount("http://", transport if transport is not None else HTTPAdapter(max_retries=0))
        self._session = session

    def _record_call(self, outcome: str, seconds: float, status=None, prompt_tokens=None, completion_tokens=None) -> None:
        """Hand one call's counts to the optional recorder. It can never break a request."""
        recorder = self._call_recorder
        if recorder is None:
            return
        try:
            parts = urlsplit(self._base)
            recorder({
                "endpoint": f"{parts.hostname}:{parts.port or 80}",
                "outcome": outcome,
                "seconds": seconds,
                "status": status,
                "prompt_tokens": prompt_tokens or None,
                "completion_tokens": completion_tokens or None,
            })
        except Exception:  # noqa: BLE001 - a recorder fault is dropped
            pass

    # ------------------------------------------------------------------ probe
    def _get_json(self, url: str) -> tuple[dict | None, str]:
        validate_loopback_url(url, "probe url")
        try:
            resp = self._session.get(url, timeout=PROBE_TIMEOUT, allow_redirects=False)
        except requests.exceptions.RequestException as exc:
            return None, type(exc).__name__
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        try:
            data = resp.json()
        except ValueError:
            return None, "bad json"
        return (data, "") if isinstance(data, dict) else (None, "unexpected json")

    def probe_identity(self) -> Identity:
        """Ask the gateway and the backend which build is serving. Never cached; never raises."""
        models, why = self._get_json(f"{self._base}/models")
        if models is None:
            return Identity.unknown(f"gateway models: {why}")
        entries = [e for e in (models.get("data") or []) if isinstance(e, dict)]
        entry = next((e for e in entries if e.get("id") == self._alias), None)
        if entry is None and len(entries) == 1:
            entry = entries[0]
        if entry is None:
            return Identity.unknown("gateway lists no entry for the alias")
        tier = _first_str(entry, ("selected_tier", "tier", "sb_tier", "x_sb_tier")).lower()
        selection_id = _first_str(entry, ("selection_id", "sb_selection_id", "x_sb_selection_id"))
        backend_model = _first_str(entry, ("backend_model", "sb_backend_model", "x_sb_backend_model"))
        if tier != REQUIRED_TIER:
            return Identity.unknown(f"tier is {tier or 'not reported'}, flash required")

        props, why = self._get_json(self._props_url)
        if props is None:
            return Identity.unknown(f"backend props: {why}")
        model_path = props.get("model_path")
        weights_file = re.split(r"[\\/]", model_path)[-1] if isinstance(model_path, str) and model_path else ""
        dgs = props.get("default_generation_settings")
        n_ctx = _positive_int(dgs.get("n_ctx")) if isinstance(dgs, dict) else None
        quantisation = props.get("model_ftype") if isinstance(props.get("model_ftype"), str) else ""
        build = props.get("build_info") if isinstance(props.get("build_info"), str) else ""
        if not weights_file:
            return Identity.unknown("backend reports no weights file")
        if n_ctx is None:
            return Identity.unknown("backend reports no context size")
        return Identity(
            known=True,
            tier=tier,
            selection_id=selection_id,
            backend_model=backend_model,
            weights_file=weights_file,
            quantisation=quantisation,
            n_ctx=n_ctx,
            build=build,
            total_slots=_positive_int(props.get("total_slots")),
            fingerprint=_fingerprint(weights_file, quantisation, n_ctx, build),
        )

    # ------------------------------------------------------------------ completion
    def _body(self, system: str, user: str, schema: dict, max_tokens: int) -> dict:
        return {
            "model": self._alias,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": TEMPERATURE,
            "seed": self._seed,
            "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": THINKING},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "intake_card", "strict": True, "schema": schema},
            },
        }

    @staticmethod
    def _retry_after(resp: requests.Response) -> int:
        try:
            wait = int(float(resp.headers.get("Retry-After", "")))
        except (TypeError, ValueError):
            wait = 5
        return max(1, min(wait, 60))

    @staticmethod
    def _headers_match(expected: Identity, resp: requests.Response) -> bool:
        tier = resp.headers.get("X-SB-Tier", "").strip().lower()
        selection = resp.headers.get("X-SB-Selection-Id", "").strip()
        backend = resp.headers.get("X-SB-Backend-Model", "").strip()
        if expected.tier and tier != expected.tier:
            return False
        if expected.selection_id and selection != expected.selection_id:
            return False
        if expected.backend_model and backend != expected.backend_model:
            return False
        return True

    def complete(
        self,
        system: str,
        user: str,
        schema: dict,
        *,
        max_tokens: int,
        expected_identity: Identity,
    ) -> ModelAnswer:
        """One structured request. The attempt cap is per request: a later session's request for the same row
        starts fresh, and the run keeps the row's running total for the report."""
        if not expected_identity.known:
            raise HarnessFault("model identity is unknown; refusing to ask")
        url = f"{self._base}/chat/completions"
        validate_loopback_url(url, "chat url")
        body = self._body(system, user, schema, max_tokens)

        attempts_used = 0
        waited = 0
        while True:
            started = time.monotonic()
            try:
                resp = self._session.post(
                    url, json=body, timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S), allow_redirects=False
                )
            except requests.exceptions.TooManyRedirects as exc:
                self._record_call("failed", time.monotonic() - started, type(exc).__name__)
                raise HarnessFault("redirect refused") from None  # session.max_redirects is 0
            except requests.exceptions.RequestException as exc:
                attempts_used += 1
                logger.debug("intake model request failed: %s", type(exc).__name__)
                self._record_call("failed", time.monotonic() - started, type(exc).__name__)
                if attempts_used >= self._max_attempts:
                    return ModelAnswer(
                        STATUS_NOT_ASSESSED, reason=f"transport: {type(exc).__name__}", attempts_used=attempts_used
                    )
                self._sleep(min(2 * attempts_used, 10))
                continue

            status = resp.status_code
            if status == 503:  # leased, restarting or faulted: waiting, not an attempt
                wait = self._retry_after(resp)
                if waited + wait > self._max_503_wait_s:
                    self._record_call("skipped", waited, status)
                    return ModelAnswer(STATUS_NOT_ASSESSED, reason="gateway busy", attempts_used=attempts_used)
                self._record_call("waited", wait, status)
                self._sleep(wait)
                waited += wait
                continue
            if 300 <= status < 400:
                self._record_call("failed", time.monotonic() - started, status)
                raise HarnessFault(f"redirect refused (HTTP {status})")
            if 400 <= status < 500 and status not in (408, 429):
                self._record_call("failed", time.monotonic() - started, status)
                raise HarnessFault(f"request rejected (HTTP {status})")
            if status >= 400:  # 408, 429, 5xx
                attempts_used += 1
                self._record_call("failed", time.monotonic() - started, status)
                if attempts_used >= self._max_attempts:
                    return ModelAnswer(STATUS_NOT_ASSESSED, reason=f"HTTP {status}", attempts_used=attempts_used)
                self._sleep(min(2 * attempts_used, 10))
                continue

            attempts_used += 1
            tier = resp.headers.get("X-SB-Tier", "").strip().lower()
            selection_id = resp.headers.get("X-SB-Selection-Id", "").strip()
            backend_model = resp.headers.get("X-SB-Backend-Model", "").strip()
            elapsed = time.monotonic() - started
            if not self._headers_match(expected_identity, resp):
                self._record_call("ok", elapsed)
                return ModelAnswer(
                    STATUS_IDENTITY_CHANGED,
                    reason="response headers differ from the probed identity",
                    attempts_used=attempts_used,
                    tier=tier,
                    selection_id=selection_id,
                    backend_model=backend_model,
                )
            answer = self._parse(resp, attempts_used, tier, selection_id, backend_model)
            self._record_call("ok", elapsed, None, answer.prompt_tokens, answer.completion_tokens)
            return answer

    @staticmethod
    def _parse(resp: requests.Response, attempts_used: int, tier: str, selection_id: str, backend_model: str) -> ModelAnswer:
        common = dict(attempts_used=attempts_used, tier=tier, selection_id=selection_id, backend_model=backend_model)
        try:
            data = resp.json()
            choice = data["choices"][0]
            content = choice["message"]["content"]
            finish = choice.get("finish_reason") or ""
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return ModelAnswer(STATUS_INVALID, reason="unparseable response", **common)
        tokens = dict(
            prompt_tokens=_positive_int(usage.get("prompt_tokens")) or 0,
            completion_tokens=_positive_int(usage.get("completion_tokens")) or 0,
        )
        text = content if isinstance(content, str) else ""
        if finish == "length":
            return ModelAnswer(STATUS_INVALID, text=text, finish_reason=finish, reason="truncated", **tokens, **common)
        if not text.strip():
            return ModelAnswer(STATUS_INVALID, text="", finish_reason=finish, reason="empty", **tokens, **common)
        return ModelAnswer(STATUS_COMPLETED, text=text, finish_reason=finish, **tokens, **common)
