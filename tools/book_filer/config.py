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
DEFAULT_WORKING_ROOT = Path("data") / "book_intake"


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


@dataclass(frozen=True)
class IntakeConfig:
    """The ``library.intake`` block: where the local model lives and where pilot files go."""

    model_base_url: str
    model_alias: str
    props_url: str
    download_source: str | None
    working_root: Path

    def __post_init__(self) -> None:
        validate_loopback_url(self.model_base_url, "model_base_url")
        validate_loopback_url(self.props_url, "props_url")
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
    return IntakeConfig(
        model_base_url=block.get("model_base_url", DEFAULT_MODEL_BASE_URL),
        model_alias=block.get("model_alias", DEFAULT_MODEL_ALIAS),
        props_url=block.get("props_url", DEFAULT_PROPS_URL),
        download_source=block.get("download_source") or None,
        working_root=working,
    )
