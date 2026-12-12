"""Load the `library` configuration block from config/settings.json."""
from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

# tools/book_filer/config.py -> parents[2] == repo root
_DEFAULT_SETTINGS = Path(__file__).resolve().parents[2] / "config" / "settings.json"
_VALID_MODES = ("copy", "hardlink")


@dataclass(frozen=True)
class LibraryConfig:
    library_root: Path
    calibre_library: Path
    audio_root: Path
    documents_root: Path
    materialize_mode: str
    trash_retention_days: int
    operational_folders: tuple[str, ...]
    scan_exclude: tuple[str, ...]
    max_path_length: int


def load_library_config(settings_path: Path | None = None) -> LibraryConfig:
    path = Path(settings_path) if settings_path else _DEFAULT_SETTINGS
    data = json.loads(path.read_text(encoding="utf-8"))
    lib = data["library"]

    mode = lib.get("materialize_mode", "copy")
    if mode not in _VALID_MODES:
        raise ValueError(
            f"materialize_mode must be one of {_VALID_MODES}, got {mode!r}"
        )

    return LibraryConfig(
        library_root=Path(lib["library_root"]),
        calibre_library=Path(lib["calibre_library"]),
        audio_root=Path(lib["audio_root"]),
        documents_root=Path(lib["documents_root"]),
        materialize_mode=mode,
        trash_retention_days=int(lib.get("trash_retention_days", 30)),
        operational_folders=tuple(lib["operational_folders"]),
        scan_exclude=tuple(lib.get("scan_exclude", ())),
        max_path_length=int(lib.get("max_path_length", 240)),
    )


# --------------------------------------------------------------------------- EB-366 intake settings
_REPO_ROOT = Path(__file__).resolve().parents[2]
_LOOPBACK_ADDRESSES = (ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1"))
DEFAULT_MODEL_BASE_URL = "http://localhost:8000/v1"
DEFAULT_MODEL_ALIAS = "sb-chat"
DEFAULT_PROPS_URL = "http://localhost:8082/props"
# EB-406: production intake never talks to the DGX Spark. The Spark is reached only through the operator's
# tunnel on this port (llm.targets.spark), and only by the measurement client behind
# ``book_intake_pilot.py --machine spark``.
SPARK_TUNNEL_PORT = 13000
DEFAULT_WORKING_ROOT = Path("data") / "book_intake"
DEFAULT_REVIEW_DIR = "review"  # under the working root: sheet, cards, decisions, batches, journals
DEFAULT_DOCUMENTS_SUBFOLDER = "From_Book_Library"
# the wrapper's default run folder joined to the lock name inbox.py uses
DEFAULT_SWEEP_LOCK = Path("data") / "batch_reports" / "book_inbox_sweep" / "inbox-sweep.lock"


def validate_loopback_url(url: str, what: str = "url") -> str:
    """Return ``url`` unchanged if it is a plain-http URL whose host is exactly localhost, 127.0.0.1 or ::1.

    Nothing is resolved or connected: the host is checked as text with the standard address
    parser, so shorthand forms (``0x7f.1``, ``2130706433``), IPv4-mapped addresses, LAN and
    link-local addresses, credentials in the authority and look-alike host names all fail here,
    before any request can be built. ``ValueError`` is raised for every refusal.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"{what}: empty url")
    parts = urlsplit(url)
    if parts.scheme != "http":
        raise ValueError(f"{what}: only plain http to loopback is allowed")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise ValueError(f"{what}: credentials in the url are not allowed")
    host = parts.hostname
    if not host:
        raise ValueError(f"{what}: no host")
    parts.port  # noqa: B018 - raises ValueError on a malformed port
    if host == "localhost":
        return url
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(f"{what}: host is not a loopback address") from None
    if addr not in _LOOPBACK_ADDRESSES:
        raise ValueError(f"{what}: host is not a loopback address")
    return url


def refuse_spark_port(url: str, what: str) -> None:
    """``ValueError`` for a url on the Spark tunnel port. The port is read as text; nothing is connected."""
    if urlsplit(url).port == SPARK_TUNNEL_PORT:
        raise ValueError(f"{what}: port {SPARK_TUNNEL_PORT} is the Spark tunnel; production intake never uses it")


def _endpoint(url: str) -> tuple[str, int] | None:
    """(host, port) with every loopback spelling folded to one host, or None for something unparseable."""
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port or 80
    except ValueError:
        return None
    if host in ("localhost", "127.0.0.1", "::1"):
        host = "loopback"
    return (host, port) if host else None


def spark_endpoints(data: dict) -> set[tuple[str, int]]:
    """The (host, port) pairs of ``llm.targets.spark`` (base and status urls) in a settings document."""
    spark = (((data.get("llm") or {}).get("targets") or {}).get("spark")) or {}
    found = set()
    for key in ("base_url", "status_url"):
        value = spark.get(key) if isinstance(spark, dict) else None
        endpoint = _endpoint(value) if isinstance(value, str) else None
        if endpoint:
            found.add(endpoint)
    return found


@dataclass(frozen=True)
class IntakeConfig:
    """The ``library.intake`` block: where the local model lives and where pilot files go."""

    model_base_url: str
    model_alias: str
    props_url: str
    download_source: str | None
    working_root: Path
    # EB-402 Stage 1
    review_dir: Path | None = None
    documents_subfolder: str = DEFAULT_DOCUMENTS_SUBFOLDER
    sweep_lock_path: Path = _REPO_ROOT / DEFAULT_SWEEP_LOCK
    bulk_threshold: int = 10
    misfile_target: float = 0.10
    warmup_checked_rows: int = 30
    warmup_batch_rows: int = 20
    legacy_folders: tuple[str, ...] | None = None  # None: the rule in intake_sources decides

    def __post_init__(self) -> None:
        validate_loopback_url(self.model_base_url, "model_base_url")
        validate_loopback_url(self.props_url, "props_url")
        refuse_spark_port(self.model_base_url, "model_base_url")
        refuse_spark_port(self.props_url, "props_url")
        if not self.model_alias or not isinstance(self.model_alias, str):
            raise ValueError("model_alias must be a non-empty string")

    def resolve_download_source(self) -> Path:
        """The configured download folder, or the user profile's Downloads folder, resolved when asked."""
        if self.download_source:
            return Path(self.download_source)
        return Path.home() / "Downloads"


def load_intake_config(settings_path: Path | None = None) -> IntakeConfig:
    """Load ``library.intake`` with code-supplied defaults. ``LibraryConfig`` is unaffected."""
    path = Path(settings_path) if settings_path else _DEFAULT_SETTINGS
    data = json.loads(path.read_text(encoding="utf-8"))
    block = (data.get("library") or {}).get("intake") or {}
    working = Path(block.get("working_root") or DEFAULT_WORKING_ROOT)
    if not working.is_absolute():
        working = _REPO_ROOT / working
    lock = Path(block.get("sweep_lock_path") or DEFAULT_SWEEP_LOCK)
    if not lock.is_absolute():
        lock = _REPO_ROOT / lock
    legacy = block.get("legacy_folders")
    if legacy is not None and not (isinstance(legacy, list) and all(isinstance(n, str) and n for n in legacy)):
        raise ValueError("legacy_folders must be a list of folder names")
    model_base_url = block.get("model_base_url", DEFAULT_MODEL_BASE_URL)
    props_url = block.get("props_url", DEFAULT_PROPS_URL)
    # The configured Spark may sit on another port than 13000. Whatever it is, intake must not point at it.
    spark = spark_endpoints(data)
    for what, url in (("model_base_url", model_base_url), ("props_url", props_url)):
        if _endpoint(url) in spark:
            raise ValueError(f"{what}: that is the configured Spark endpoint; production intake never uses it")
    return IntakeConfig(
        model_base_url=model_base_url,
        model_alias=block.get("model_alias", DEFAULT_MODEL_ALIAS),
        props_url=props_url,
        download_source=block.get("download_source") or None,
        working_root=working,
        review_dir=working / (block.get("review_dir") or DEFAULT_REVIEW_DIR),
        documents_subfolder=block.get("documents_subfolder") or DEFAULT_DOCUMENTS_SUBFOLDER,
        sweep_lock_path=lock,
        bulk_threshold=int(block.get("bulk_threshold", 10)),
        misfile_target=float(block.get("misfile_target", 0.10)),
        warmup_checked_rows=int(block.get("warmup_checked_rows", 30)),
        warmup_batch_rows=int(block.get("warmup_batch_rows", 20)),
        legacy_folders=None if legacy is None else tuple(legacy),
    )
