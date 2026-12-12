"""EB-403 Unit 1: which build does each machine serve, and is it available right now?

Three named targets live in ``config/settings.json`` under ``llm.targets``:

* ``blackwell``: the local text gateway (llama.cpp behind ``/v1``), identified from ``/v1/models`` plus
  the backend's ``/props``. Its fingerprint is the same formula as ``book_filer.local_model``.
* ``r9700``: the LAN vision server, identified from ``/v1/models`` plus ``/props`` (the fields
  ``LocalVisionProvider.describe()`` reports).
* ``spark``: reached ONLY through the operator's SSH tunnel on loopback. Before the port is touched,
  SecondBrain's read-only tunnel check runs and must say ``owned_verified``. Then ``/tier-status`` must
  show a serving, provenance-verified, fresh, accepted build. Its identity is SecondBrain's hash: sha256
  of the compact, sorted-key JSON of eight fields.

This module only READS. It never starts, stops, repairs or ensures a tunnel, and never parks or unparks a
machine; a guard test (``tests/test_eb403_guards.py``) enforces that.

Every reader returns a :class:`TargetIdentity` and never raises on any server answer. Unavailable reasons
are fixed codes: no text from a server (status body, error body, tunnel script output) is copied into
them. Only a ``[a-z0-9_]{1,40}`` token (state names) is ever passed through, and anything else becomes
``unrecognized``.

Standard library plus ``requests`` only. Nothing here imports ``llm_providers`` or ``book_filer``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import ntpath
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

import requests
from requests.adapters import BaseAdapter, HTTPAdapter

logger = logging.getLogger(__name__)

TARGET_NAMES = ("blackwell", "r9700", "spark")

# SecondBrain's identity: ``launch_direct.py`` IDENTITY_FIELDS, hashed as compact sorted-key JSON.
SPARK_IDENTITY_FIELDS = (
    "checkpoint", "revision", "precision", "kv_precision", "context", "alias", "image_id", "source_revision",
)
R9700_IDENTITY_FIELDS = ("model_served", "n_ctx", "n_ctx_train", "total_slots", "model_path", "build_info")

HTTP_TIMEOUT = (5, 5)  # connect, read
STATUS_BODY_CAP = 64 * 1024
TUNNEL_TIMEOUT_S = 10
DEFAULT_MAX_STATUS_AGE_S = 30

_CODE_RE = re.compile(r"[a-z0-9_]{1,40}")
_RUN_ID_RE = re.compile(r"u\d{8}-\d{6}-[0-9a-f]{8}")  # one per launch, e.g. u20261025-221040-17cadc49
_MAX_FIELD_LEN = 200
_LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


class TargetConfigError(ValueError):
    """``llm.targets`` is missing or invalid. The message names the key, never a secret."""


# =========================================================================== config
@dataclass(frozen=True)
class TargetConfig:
    name: str
    base_url: str
    model: str
    props_url: str = ""
    status_url: str = ""
    timeouts: dict = field(default_factory=dict)
    accepted_checkpoints: tuple[str, ...] = ()
    max_status_age_s: float = DEFAULT_MAX_STATUS_AGE_S
    sb_root: str = ""
    tunnel_check_script: str = ""


def _text(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TargetConfigError(f"{what}: missing or not a string")
    return value.strip()


def _http_url(url: Any, what: str) -> str:
    url = _text(url, what)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise TargetConfigError(f"{what}: not an http(s) url")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise TargetConfigError(f"{what}: credentials in the url are not allowed")
    try:
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        raise TargetConfigError(f"{what}: malformed port") from None
    return url


def _loopback_url(url: Any, what: str) -> str:
    """Plain http to localhost, 127.0.0.1 or ::1 only (checked as text; nothing is resolved)."""
    url = _http_url(url, what)
    parts = urlsplit(url)
    if parts.scheme != "http":
        raise TargetConfigError(f"{what}: only plain http to loopback is allowed")
    if parts.hostname not in _LOOPBACK_HOSTS:
        raise TargetConfigError(f"{what}: host is not a loopback address")
    return url


def _host_port(url: str) -> tuple[str, int]:
    parts = urlsplit(url)
    return (parts.hostname or "").lower(), parts.port or 80


def _connect_url(url: str) -> str:
    """Rewrite ``localhost`` to the literal loopback address so the name is never looked up."""
    parts = urlsplit(url)
    if parts.hostname == "localhost":
        netloc = "127.0.0.1" + (f":{parts.port}" if parts.port else "")
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return url


def _timeouts(raw: Any, what: str) -> dict:
    if not isinstance(raw, dict) or not raw:
        raise TargetConfigError(f"{what}: timeouts missing")
    out = {}
    for kind, value in raw.items():
        if not isinstance(kind, str) or isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value <= 0:
            raise TargetConfigError(f"{what}: timeouts.{kind} must be a positive number")
        out[kind] = value
    return out


# --------------------------------------------------------------------------- tunnel-script path
def check_script_shape(script: Any, sb_root: Any) -> tuple[str, str]:
    """Validate the tunnel-check script path as TEXT: absolute, not UNC, under ``sb_root``.

    Nothing is resolved and no link is followed to make the path pass. Returns the normalised
    ``(script, sb_root)``. Case-insensitive, as Windows paths are.
    """
    script = _text(script, "tunnel_check_script")
    sb_root = _text(sb_root, "sb_root")
    for what, value in (("tunnel_check_script", script), ("sb_root", sb_root)):
        if value.startswith(("\\\\", "//")):
            raise TargetConfigError(f"{what}: UNC and device paths are not allowed")
        drive, _ = ntpath.splitdrive(value)
        if not drive or not ntpath.isabs(value):
            raise TargetConfigError(f"{what}: must be an absolute drive path")
        if "\x00" in value:
            raise TargetConfigError(f"{what}: invalid path")
    norm_script = ntpath.normpath(script)
    norm_root = ntpath.normpath(sb_root)
    root_cmp = ntpath.normcase(norm_root).rstrip("\\")
    if not ntpath.normcase(norm_script).startswith(root_cmp + "\\"):
        raise TargetConfigError("tunnel_check_script: must lie under sb_root")
    if not norm_script.lower().endswith(".ps1"):
        raise TargetConfigError("tunnel_check_script: must be a .ps1 file")
    return norm_script, norm_root


def _is_reparse_point(path: str) -> bool:
    """True for a symlink, a junction or any other reparse point. Raises OSError if the path is absent."""
    st = os.lstat(path)
    if getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        return True
    p = Path(path)
    if p.is_symlink():
        return True
    is_junction = getattr(p, "is_junction", None)
    return bool(is_junction and is_junction())


def check_script_filesystem(script: str, sb_root: str) -> str:
    """"" when the script exists as a regular file and nothing from it up to ``sb_root`` is a reparse point.

    Otherwise ``script_missing`` or ``script_reparse``. The check and the later run are not atomic; the
    script is read-only and SecondBrain's, so this is an availability guard, not a security boundary.
    """
    script, sb_root = ntpath.normpath(script), ntpath.normpath(sb_root)
    root_cmp = ntpath.normcase(sb_root)
    current = script
    while True:
        try:
            if _is_reparse_point(current):
                return "script_reparse"
        except OSError:
            return "script_missing"
        if ntpath.normcase(current) == root_cmp:
            break
        parent = ntpath.dirname(current)
        if not parent or parent == current:
            return "script_missing"  # walked off the top without meeting sb_root
        current = parent
    return "" if os.path.isfile(script) else "script_missing"


# --------------------------------------------------------------------------- load
def load_targets(settings: Any) -> dict[str, TargetConfig]:
    """Validate ``settings["llm"]["targets"]`` and return the three targets. Raises :class:`TargetConfigError`."""
    llm = settings.get("llm") if isinstance(settings, dict) else None
    raw = llm.get("targets") if isinstance(llm, dict) else None
    if not isinstance(raw, dict):
        raise TargetConfigError("llm.targets: missing")
    out: dict[str, TargetConfig] = {}
    for name in TARGET_NAMES:
        entry = raw.get(name)
        if not isinstance(entry, dict):
            raise TargetConfigError(f"llm.targets.{name}: missing")
        what = f"llm.targets.{name}"
        model = _text(entry.get("model"), f"{what}.model")
        timeouts = _timeouts(entry.get("timeouts"), f"{what}.timeouts")
        if name == "spark":
            out[name] = _load_spark(entry, model, timeouts)
            continue
        out[name] = TargetConfig(
            name=name,
            base_url=_http_url(entry.get("base_url"), f"{what}.base_url"),
            model=model,
            props_url=_http_url(entry.get("props_url"), f"{what}.props_url"),
            timeouts=timeouts,
        )
    return out


def _load_spark(entry: dict, model: str, timeouts: dict) -> TargetConfig:
    what = "llm.targets.spark"
    accepted = entry.get("accepted_checkpoints")
    if not isinstance(accepted, list) or not accepted or not all(
        isinstance(a, str) and a.count("@") == 1 and all(a.split("@")) for a in accepted
    ):
        raise TargetConfigError(f"{what}.accepted_checkpoints: must be a non-empty list of 'checkpoint@revision'")
    age = entry.get("max_status_age_s", DEFAULT_MAX_STATUS_AGE_S)
    if isinstance(age, bool) or not isinstance(age, (int, float)) or not math.isfinite(age) or age <= 0:
        raise TargetConfigError(f"{what}.max_status_age_s: must be a positive number")
    script, sb_root = check_script_shape(entry.get("tunnel_check_script"), entry.get("sb_root"))
    if check_script_filesystem(script, sb_root) == "script_reparse":
        raise TargetConfigError(f"{what}.tunnel_check_script: path crosses a reparse point")
    base_url = _loopback_url(entry.get("base_url"), f"{what}.base_url")
    status_url = _loopback_url(entry.get("status_url"), f"{what}.status_url")
    # Both hosts are already loopback spellings (localhost, 127.0.0.1, ::1) of the one tunnel endpoint,
    # so "same host" reduces to "same port".
    if _host_port(base_url)[1] != _host_port(status_url)[1]:
        raise TargetConfigError(f"{what}: status_url and base_url must use the same port")
    return TargetConfig(
        name="spark",
        base_url=base_url,
        model=model,
        status_url=status_url,
        timeouts=timeouts,
        accepted_checkpoints=tuple(accepted),
        max_status_age_s=age,
        sb_root=sb_root,
        tunnel_check_script=script,
    )


def load_targets_from_file(path: Path | None = None) -> dict[str, TargetConfig]:
    """Read ``config/settings.json`` (beside this repo's ``tools/``) and load its targets."""
    path = path or Path(__file__).resolve().parents[2] / "config" / "settings.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise TargetConfigError("settings file: unreadable or not valid JSON") from None
    return load_targets(settings)


# =========================================================================== result
@dataclass(frozen=True)
class TargetIdentity:
    machine: str
    available: bool
    reason: str = ""  # a fixed code; "" when available
    fields: dict = field(default_factory=dict)
    identity_sha: str = ""
    run_id: str | None = None
    age_s: float | None = None

    @classmethod
    def unavailable(cls, machine: str, reason: str) -> "TargetIdentity":
        return cls(machine=machine, available=False, reason=reason)


def same_build(a: TargetIdentity, b: TargetIdentity) -> bool:
    """True only when both are available and describe the same serving build.

    The identity hash must match. For the Spark the ``run_id`` must match too (a new one is a relaunch).
    For the Blackwell the gateway's tier and backend model must match as well, as in
    ``book_filer.local_model.identity_changed``. Two failed reads are never "the same".
    """
    if not (a.available and b.available) or a.machine != b.machine:
        return False
    if not a.identity_sha or a.identity_sha != b.identity_sha:
        return False
    if a.machine == "spark":
        return a.run_id is not None and a.run_id == b.run_id
    if a.machine == "blackwell":
        return all(a.fields.get(k) == b.fields.get(k) for k in ("tier", "backend_model"))
    return True


# =========================================================================== hashes
def spark_identity_sha(status: dict) -> str:
    """SecondBrain's ``model_identity_sha256``: sha256 of compact, sorted-key JSON of the eight fields."""
    payload = {k: status[k] for k in SPARK_IDENTITY_FIELDS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def blackwell_fingerprint(weights_file: str, quantisation: str, n_ctx: int, build: str) -> str:
    """Same formula as ``book_filer.local_model._fingerprint`` (re-implemented, not imported)."""
    payload = {"weights_file": weights_file, "quantisation": quantisation, "n_ctx": n_ctx, "build": build}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def r9700_identity_sha(fields: dict) -> str:
    payload = {k: fields.get(k) for k in R9700_IDENTITY_FIELDS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _code(value: Any, default: str = "unrecognized") -> str:
    return value if isinstance(value, str) and _CODE_RE.fullmatch(value) else default


# =========================================================================== http
def make_session(transport: BaseAdapter | None = None) -> requests.Session:
    """No process proxy/credential settings, no redirects. ``transport`` is for tests."""
    session = requests.Session()
    session.trust_env = False
    session.proxies = {}
    session.max_redirects = 0
    adapter = transport if transport is not None else HTTPAdapter(max_retries=0)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def _read_capped(resp: requests.Response, cap: int) -> bytes | None:
    declared = resp.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > cap:
        return None
    if getattr(resp, "_content", False) is not False:  # already loaded (a test transport)
        body = resp.content
        return body if len(body) <= cap else None
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_content(8192):
        total += len(chunk)
        if total > cap:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _get_json(session: requests.Session, url: str, cap: int = STATUS_BODY_CAP) -> tuple[dict | None, str]:
    """GET and parse a JSON object. Returns ``(data, "")`` or ``(None, reason_code)``. Never raises."""
    try:
        resp = session.get(_connect_url(url), timeout=HTTP_TIMEOUT, allow_redirects=False, stream=True)
    except requests.exceptions.TooManyRedirects:  # session.max_redirects is 0, so any 3xx lands here
        return None, "redirect_refused"
    except requests.exceptions.RequestException:
        return None, "unreachable"
    try:
        if resp.status_code != 200:
            return None, f"http_{resp.status_code}" if 100 <= resp.status_code <= 599 else "http_other"
        try:
            body = _read_capped(resp, cap)
        except requests.exceptions.RequestException:
            return None, "unreachable"
        if body is None:
            return None, "body_too_large"
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None, "not_json"
        return (data, "") if isinstance(data, dict) else (None, "not_object")
    finally:
        try:
            resp.close()
        except Exception:  # noqa: BLE001 - closing must never mask the answer
            pass


def _first_str(entry: dict, names: tuple[str, ...]) -> str:
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    for source in (entry, meta):
        for name in names:
            value = source.get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _match_entry(models: dict, alias: str) -> dict | None:
    data = models.get("data")
    entries = [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []
    entry = next((e for e in entries if e.get("id") == alias), None)
    if entry is None and len(entries) == 1:
        entry = entries[0]
    return entry


# =========================================================================== blackwell
def read_blackwell(cfg: TargetConfig, session: requests.Session) -> TargetIdentity:
    models, why = _get_json(session, f"{cfg.base_url.rstrip('/')}/models")
    if models is None:
        return TargetIdentity.unavailable(cfg.name, f"models_{why}")
    entry = _match_entry(models, cfg.model)
    if entry is None:
        return TargetIdentity.unavailable(cfg.name, "model_not_listed")
    tier = _first_str(entry, ("selected_tier", "tier", "sb_tier", "x_sb_tier")).lower()
    selection_id = _first_str(entry, ("selection_id", "sb_selection_id", "x_sb_selection_id"))
    backend_model = _first_str(entry, ("backend_model", "sb_backend_model", "x_sb_backend_model"))

    props, why = _get_json(session, cfg.props_url)
    if props is None:
        return TargetIdentity.unavailable(cfg.name, f"props_{why}")
    model_path = props.get("model_path")
    weights_file = re.split(r"[\\/]", model_path)[-1] if isinstance(model_path, str) and model_path else ""
    dgs = props.get("default_generation_settings")
    n_ctx = _positive_int(dgs.get("n_ctx")) if isinstance(dgs, dict) else None
    quantisation = props.get("model_ftype") if isinstance(props.get("model_ftype"), str) else ""
    build = props.get("build_info") if isinstance(props.get("build_info"), str) else ""
    if not weights_file:
        return TargetIdentity.unavailable(cfg.name, "weights_unknown")
    if n_ctx is None:
        return TargetIdentity.unavailable(cfg.name, "n_ctx_unknown")
    fields = {
        "tier": tier, "selection_id": selection_id, "backend_model": backend_model,
        "weights_file": weights_file, "quantisation": quantisation, "n_ctx": n_ctx, "build": build,
        "total_slots": _positive_int(props.get("total_slots")),
    }
    return TargetIdentity(cfg.name, True, "", fields, blackwell_fingerprint(weights_file, quantisation, n_ctx, build))


# =========================================================================== r9700
def read_r9700(cfg: TargetConfig, session: requests.Session) -> TargetIdentity:
    models, why = _get_json(session, f"{cfg.base_url.rstrip('/')}/models")
    if models is None:
        return TargetIdentity.unavailable(cfg.name, f"models_{why}")
    entry = _match_entry(models, cfg.model)
    if entry is None:
        return TargetIdentity.unavailable(cfg.name, "model_not_listed")
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    n_ctx = _positive_int(meta.get("n_ctx"))
    n_ctx_source = "models" if n_ctx else "unknown"

    props, why = _get_json(session, cfg.props_url)
    if props is None:
        return TargetIdentity.unavailable(cfg.name, f"props_{why}")
    if n_ctx is None:
        dgs = props.get("default_generation_settings")
        n_ctx = _positive_int(dgs.get("n_ctx")) if isinstance(dgs, dict) else None
        n_ctx_source = "props" if n_ctx else "unknown"
    if n_ctx is None:
        return TargetIdentity.unavailable(cfg.name, "n_ctx_unknown")
    model_path = props.get("model_path")
    if not isinstance(model_path, str) or not model_path:
        return TargetIdentity.unavailable(cfg.name, "model_path_unknown")
    build_info = props.get("build_info")
    fields = {
        "model_served": entry.get("id") if isinstance(entry.get("id"), str) else None,
        "n_ctx": n_ctx,
        "n_ctx_source": n_ctx_source,
        "n_ctx_train": _positive_int(meta.get("n_ctx_train")),
        "total_slots": _positive_int(props.get("total_slots")),
        "model_path": model_path,
        "build_info": build_info if isinstance(build_info, str) else None,
    }
    return TargetIdentity(cfg.name, True, "", fields, r9700_identity_sha(fields))


# =========================================================================== spark
TunnelRunner = Callable[[list, float], "tuple[int, str]"]


def _default_runner(args: list, timeout: float) -> tuple[int, str]:
    proc = subprocess.run(  # noqa: S603 - argument list, never a shell; read-only SecondBrain script
        args, capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, shell=False, stdin=subprocess.DEVNULL, check=False,
    )
    return proc.returncode, proc.stdout or ""


def _resolve_pwsh(which: Callable[[str], str | None]) -> str | None:
    found = which("pwsh")
    if not found or not os.path.isabs(found):
        return None
    # On Windows ``shutil.which`` also searches the current folder; refuse a pwsh found there.
    try:
        if os.path.normcase(os.path.dirname(os.path.abspath(found))) == os.path.normcase(os.getcwd()):
            return None
    except OSError:
        return None
    return found


def check_tunnel(
    cfg: TargetConfig,
    *,
    runner: TunnelRunner | None = None,
    which: Callable[[str], str | None] | None = None,
) -> tuple[bool, str]:
    """Run SecondBrain's read-only tunnel check. Returns ``(ok, reason)``; ``reason`` is "" when ok.

    Only ``state == "owned_verified"`` with a ``listener`` of ``127.0.0.1:<base_url port>`` passes. Nothing here starts, stops or repairs the tunnel.
    """
    fs = check_script_filesystem(cfg.tunnel_check_script, cfg.sb_root)
    if fs:
        return False, f"tunnel:{fs}"
    pwsh = _resolve_pwsh(which or shutil.which)
    if pwsh is None:
        return False, "tunnel:pwsh_missing"
    args = [pwsh, "-NoProfile", "-NonInteractive", "-File", cfg.tunnel_check_script]
    try:
        code, out = (runner or _default_runner)(args, TUNNEL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return False, "tunnel:timeout"
    except OSError:
        return False, "tunnel:launch_failed"
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    if not lines:
        return False, "tunnel:no_output"
    try:
        result = json.loads(lines[-1])
    except ValueError:
        return False, "tunnel:exit_nonzero" if code != 0 else "tunnel:not_json"
    if not isinstance(result, dict) or not isinstance(result.get("state"), str):
        return False, "tunnel:bad_schema"
    state = _code(result["state"])
    if state != "owned_verified":
        reason = result.get("reason")
        return False, f"tunnel:{state}:{_code(reason, 'unrecognized') if reason else 'none'}"
    if code != 0:
        return False, "tunnel:exit_nonzero"
    listener = result.get("listener")
    if not isinstance(listener, str):
        return False, "tunnel:listener_unverified"
    if listener != f"127.0.0.1:{_host_port(cfg.base_url)[1]}":
        return False, "tunnel:port_mismatch"
    return True, ""


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_spark_status(status: dict, cfg: TargetConfig) -> TargetIdentity:
    """Judge a ``/tier-status`` body. Reasons are fixed codes; no body text is copied into them."""
    name = cfg.name
    state = status.get("state")
    if state != "serving":
        return TargetIdentity.unavailable(name, f"state_{_code(state)}")
    if status.get("provenance_verified") is not True:
        return TargetIdentity.unavailable(name, "provenance_unverified")
    age = status.get("age_s")
    if not _is_number(age) or not math.isfinite(age) or age < 0:
        return TargetIdentity.unavailable(name, "age_invalid")
    if not age < cfg.max_status_age_s:
        return TargetIdentity.unavailable(name, "stale")

    for key in SPARK_IDENTITY_FIELDS:
        value = status.get(key)
        ok = _positive_int(value) is not None if key == "context" else (
            isinstance(value, str) and 0 < len(value) <= _MAX_FIELD_LEN)
        if not ok:
            return TargetIdentity.unavailable(name, "identity_incomplete")
    if f"{status['checkpoint']}@{status['revision']}" not in cfg.accepted_checkpoints:
        return TargetIdentity.unavailable(name, "checkpoint_not_accepted")
    if status["alias"] != cfg.model:
        return TargetIdentity.unavailable(name, "alias_mismatch")
    computed = spark_identity_sha(status)
    if "model_identity_sha256" in status and status["model_identity_sha256"] != computed:
        return TargetIdentity.unavailable(name, "identity_hash_mismatch")
    run_id = status.get("run_id")
    if not isinstance(run_id, str) or not _RUN_ID_RE.fullmatch(run_id):
        return TargetIdentity.unavailable(name, "run_id_invalid")
    fields = {k: status[k] for k in SPARK_IDENTITY_FIELDS}
    return TargetIdentity(name, True, "", fields, computed, run_id, float(age))


def read_spark(
    cfg: TargetConfig,
    session: requests.Session,
    *,
    runner: TunnelRunner | None = None,
    which: Callable[[str], str | None] | None = None,
) -> TargetIdentity:
    ok, reason = check_tunnel(cfg, runner=runner, which=which)
    if not ok:  # the port is not touched
        return TargetIdentity.unavailable(cfg.name, reason)
    status, why = _get_json(session, cfg.status_url, STATUS_BODY_CAP)
    if status is None:
        return TargetIdentity.unavailable(cfg.name, f"status_{why}")
    return validate_spark_status(status, cfg)


# =========================================================================== entry point
def read_identity(
    name: str,
    targets: dict[str, TargetConfig],
    *,
    session: requests.Session | None = None,
    tunnel_runner: TunnelRunner | None = None,
    which: Callable[[str], str | None] | None = None,
) -> TargetIdentity:
    """Read one target's identity. Never raises on a server answer or an unexpected fault."""
    cfg = targets.get(name)
    if cfg is None:
        return TargetIdentity.unavailable(str(_code(name)), "unknown_target")
    try:
        sess = session or make_session()
        if name == "spark":
            return read_spark(cfg, sess, runner=tunnel_runner, which=which)
        if name == "blackwell":
            return read_blackwell(cfg, sess)
        return read_r9700(cfg, sess)
    except Exception as exc:  # noqa: BLE001 - the contract is "never raises"
        logger.warning("identity read for %s failed unexpectedly: %s", name, type(exc).__name__)
        return TargetIdentity.unavailable(name, "internal_error")
