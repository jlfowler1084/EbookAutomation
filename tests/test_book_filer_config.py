import sys
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from book_filer.config import LibraryConfig, load_library_config


def _write_settings(tmp_path: Path, materialize_mode: str = "copy") -> Path:
    data = {
        "log_level": "INFO",
        "library": {
            "library_root": "F:\\Books",
            "calibre_library": "F:\\Library\\Calibre",
            "audio_root": "F:\\Books\\Audio_Books",
            "documents_root": "F:\\Documents",
            "materialize_mode": materialize_mode,
            "trash_retention_days": 30,
            "operational_folders": ["_Inbox", "_Needs_Review", "_Quarantine"],
            "scan_exclude": ["Audio_Books"],
            "max_path_length": 240,
        },
    }
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_load_library_config_parses_fields(tmp_path):
    cfg = load_library_config(_write_settings(tmp_path))
    assert isinstance(cfg, LibraryConfig)
    assert cfg.library_root == Path("F:\\Books")
    assert cfg.documents_root == Path("F:\\Documents")
    assert cfg.materialize_mode == "copy"
    assert cfg.trash_retention_days == 30
    assert cfg.operational_folders == ("_Inbox", "_Needs_Review", "_Quarantine")
    assert cfg.max_path_length == 240


def test_load_library_config_rejects_bad_mode(tmp_path):
    with pytest.raises(ValueError, match="materialize_mode"):
        load_library_config(_write_settings(tmp_path, materialize_mode="symlink"))


# ---------------------------------------------------------------- EB-366 Unit 2: intake settings
import socket  # noqa: E402

from book_filer.config import IntakeConfig, load_intake_config  # noqa: E402


@pytest.fixture
def no_network(monkeypatch):
    """Every hostile-host test must fail at settings load with zero connection attempts."""
    attempts: list[str] = []

    def _boom(*a, **k):
        attempts.append("net")
        raise AssertionError("network access attempted during settings load")

    monkeypatch.setattr(socket.socket, "connect", _boom)
    monkeypatch.setattr(socket, "getaddrinfo", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)
    return attempts


def _write_intake_settings(tmp_path: Path, intake: dict | None, extra: dict | None = None) -> Path:
    data = {"library": {"library_root": r"F:\Books"}}
    if intake is not None:
        data["library"]["intake"] = intake
    data.update(extra or {})
    p = tmp_path / "settings.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_intake_defaults_when_block_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "profile"))
    monkeypatch.setenv("HOME", str(tmp_path / "profile"))
    cfg = load_intake_config(_write_intake_settings(tmp_path, None))
    assert isinstance(cfg, IntakeConfig)
    assert cfg.model_base_url == "http://localhost:8000/v1"
    assert cfg.model_alias == "sb-chat"
    assert cfg.props_url == "http://localhost:8082/props"
    assert cfg.working_root.name == "book_intake" and cfg.working_root.parent.name == "data"
    assert cfg.working_root.is_absolute()


def test_download_source_default_resolves_from_user_profile_at_run_time(tmp_path, monkeypatch):
    settings = _write_intake_settings(tmp_path, {"download_source": None})
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "first"))
    monkeypatch.setenv("HOME", str(tmp_path / "first"))
    cfg = load_intake_config(settings)
    assert cfg.resolve_download_source() == tmp_path / "first" / "Downloads"
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "second"))
    monkeypatch.setenv("HOME", str(tmp_path / "second"))
    assert cfg.resolve_download_source() == tmp_path / "second" / "Downloads"  # resolved when asked, not at load


def test_intake_block_overrides_defaults(tmp_path):
    cfg = load_intake_config(
        _write_intake_settings(
            tmp_path,
            {
                "model_base_url": "http://127.0.0.1:9000/v1",
                "model_alias": "other-alias",
                "props_url": "http://[::1]:9082/props",
                "download_source": str(tmp_path / "dl"),
                "working_root": str(tmp_path / "work"),
            },
        )
    )
    assert cfg.model_base_url == "http://127.0.0.1:9000/v1"
    assert cfg.model_alias == "other-alias"
    assert cfg.props_url == "http://[::1]:9082/props"
    assert cfg.resolve_download_source() == tmp_path / "dl"
    assert cfg.working_root == tmp_path / "work"


def test_relative_working_root_resolves_against_the_repo_root(tmp_path):
    cfg = load_intake_config(_write_intake_settings(tmp_path, {"working_root": "data/elsewhere"}))
    assert cfg.working_root.is_absolute()
    assert cfg.working_root.parts[-2:] == ("data", "elsewhere")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:8000/v1",  # a public host name
        "http://8.8.8.8:8000/v1",  # a public address
        "https://api.anthropic.com/v1",
        "http://192.168.1.83:8000/v1",  # LAN address: deliberately not allowed
        "http://[::ffff:8.8.8.8]:8000/v1",  # IPv4-mapped public address
        "http://0x7f.1:8000/v1",  # shorthand hex form of loopback
        "http://2130706433:8000/v1",  # decimal form of 127.0.0.1
        "http://169.254.169.254/v1",  # link-local
    ],
)
def test_hostile_model_hosts_fail_at_settings_load_with_zero_network_calls(tmp_path, no_network, url):
    with pytest.raises(ValueError):
        load_intake_config(_write_intake_settings(tmp_path, {"model_base_url": url}))
    assert no_network == []


@pytest.mark.parametrize(
    "url",
    [
        "http://192.168.1.83:8082/props",
        "http://example.com/props",
        "http://[::ffff:8.8.8.8]/props",
        "http://0x7f.1/props",
    ],
)
def test_non_loopback_props_url_fails_at_settings_load(tmp_path, no_network, url):
    with pytest.raises(ValueError):
        load_intake_config(_write_intake_settings(tmp_path, {"props_url": url}))
    assert no_network == []


@pytest.mark.parametrize(
    "url",
    [
        "ftp://127.0.0.1/v1",
        "file:///etc/hosts",
        "http://user:pw@127.0.0.1:8000/v1",
        "http://evil.example@127.0.0.1:8000/v1",
        "http://127.0.0.1.evil.example/v1",
        "http://localhost.evil.example/v1",
        "http://localhost./v1",
        "//127.0.0.1/v1",
        "127.0.0.1:8000/v1",
        "",
    ],
)
def test_malformed_or_disguised_urls_are_rejected(tmp_path, no_network, url):
    with pytest.raises(ValueError):
        load_intake_config(_write_intake_settings(tmp_path, {"model_base_url": url}))
    assert no_network == []


@pytest.mark.parametrize("url", ["http://localhost:8000/v1", "http://LOCALHOST:8000/v1", "http://127.0.0.1:8000/v1", "http://[::1]:8000/v1"])
def test_the_three_loopback_forms_are_accepted(tmp_path, url):
    assert load_intake_config(_write_intake_settings(tmp_path, {"model_base_url": url})).model_base_url == url


def test_direct_construction_validates_too(tmp_path):
    with pytest.raises(ValueError):
        IntakeConfig(
            model_base_url="http://example.com/v1",
            model_alias="sb-chat",
            props_url="http://localhost:8082/props",
            download_source=None,
            working_root=tmp_path,
        )


def test_shipped_settings_json_loads_and_is_loopback():
    cfg = load_intake_config()  # the repo's real config/settings.json
    assert cfg.model_base_url.startswith("http://localhost:")
    assert cfg.props_url.startswith("http://localhost:")
    assert load_library_config().library_root  # LibraryConfig is untouched by the new block


# ---------------------------------------------------------------- EB-406: production intake never reaches the Spark
def _intake_settings_with_spark(tmp_path: Path, intake: dict, spark_base: str = "http://127.0.0.1:13000/v1",
                                spark_status: str = "http://127.0.0.1:13000/tier-status") -> Path:
    path = _write_intake_settings(tmp_path, intake)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["llm"] = {"targets": {"spark": {"base_url": spark_base, "status_url": spark_status}}}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _intake(**over) -> IntakeConfig:
    base = dict(model_base_url="http://127.0.0.1:8000/v1", model_alias="sb-chat", props_url="http://127.0.0.1:8082/props",
                download_source=None, working_root=Path("w"))
    base.update(over)
    return IntakeConfig(**base)


@pytest.mark.parametrize("url", ["http://127.0.0.1:13000/v1", "http://localhost:13000/v1", "http://[::1]:13000/v1"])
def test_intake_config_refuses_the_spark_tunnel_port_for_the_model_url(url):
    with pytest.raises(ValueError, match="Spark tunnel"):
        _intake(model_base_url=url)


def test_intake_config_refuses_the_spark_tunnel_port_for_the_props_url():
    with pytest.raises(ValueError, match="Spark tunnel"):
        _intake(props_url="http://127.0.0.1:13000/props")


def test_intake_config_still_accepts_the_other_loopback_ports():
    assert _intake(model_base_url="http://127.0.0.1:13001/v1").model_base_url.endswith(":13001/v1")


def test_load_intake_config_refuses_a_url_equal_to_the_configured_spark_url_on_another_port(tmp_path):
    # the tunnel moved to 9999, so the port rule alone no longer catches it
    settings = _intake_settings_with_spark(tmp_path, {"model_base_url": "http://127.0.0.1:9999/v1"},
                                           spark_base="http://127.0.0.1:9999/v1", spark_status="http://127.0.0.1:9999/tier-status")
    with pytest.raises(ValueError, match="Spark endpoint"):
        load_intake_config(settings)


def test_the_spark_endpoint_is_matched_across_loopback_spellings_and_for_the_props_url(tmp_path):
    spark = dict(spark_base="http://127.0.0.1:9999/v1", spark_status="http://127.0.0.1:9999/tier-status")
    with pytest.raises(ValueError, match="Spark endpoint"):
        load_intake_config(_intake_settings_with_spark(tmp_path, {"model_base_url": "http://localhost:9999/v1"}, **spark))
    with pytest.raises(ValueError, match="Spark endpoint"):
        load_intake_config(_intake_settings_with_spark(tmp_path, {"props_url": "http://localhost:9999/props"}, **spark))


def test_the_configured_spark_does_not_stop_the_blackwell_urls_from_loading(tmp_path):
    cfg = load_intake_config(_intake_settings_with_spark(tmp_path, {}))
    assert cfg.model_base_url == "http://localhost:8000/v1"


def test_the_shipped_settings_keep_intake_off_the_spark():
    cfg = load_intake_config()  # the repo's real config, which names the Spark under llm.targets
    assert ":13000" not in cfg.model_base_url and ":13000" not in cfg.props_url
