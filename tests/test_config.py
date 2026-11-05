"""Configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.config import DEFAULT_SOURCE_REPO_URL, Settings, load_settings
from backend.errors import ConfigError


def test_defaults_are_safe() -> None:
    settings = load_settings({})
    assert settings.source_repo_url == DEFAULT_SOURCE_REPO_URL
    assert settings.admin_token is None
    assert not settings.admin_enabled
    assert settings.cors_origins == ()
    assert settings.host == "127.0.0.1"  # not exposed on all interfaces by default
    assert settings.seed is None


def test_overrides_are_parsed(tmp_path: Path) -> None:
    env = {
        "VIETLOTT_DATA_DIR": str(tmp_path / "d"),
        "VIETLOTT_SEED": "42",
        "VIETLOTT_LSTM_EPOCHS": " 5 ",
        "VIETLOTT_ADMIN_TOKEN": "x" * 32,
        "VIETLOTT_CORS_ORIGINS": "https://a.example, http://localhost:3000",
        "VIETLOTT_LOG_LEVEL": "debug",
        "VIETLOTT_LOG_FORMAT": "JSON",
        "VIETLOTT_PORT": "8080",
    }
    settings = load_settings(env)
    assert settings.data_dir == (tmp_path / "d").resolve()
    assert settings.seed == 42
    assert settings.lstm_epochs == 5
    assert settings.admin_enabled
    assert settings.cors_origins == ("https://a.example", "http://localhost:3000")
    assert settings.log_level == "DEBUG"
    assert settings.log_format == "json"
    assert settings.port == 8080


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("VIETLOTT_PORT", "0"),
        ("VIETLOTT_PORT", "70000"),
        ("VIETLOTT_PORT", "abc"),
        ("VIETLOTT_LSTM_EPOCHS", "-1"),
        ("VIETLOTT_SEED", "1.5"),
        ("VIETLOTT_GIT_RETRIES", "99"),
        ("VIETLOTT_LOG_LEVEL", "LOUD"),
        ("VIETLOTT_LOG_FORMAT", "xml"),
        ("VIETLOTT_ADMIN_TOKEN", "short"),
        ("VIETLOTT_CORS_ORIGINS", "*"),
        ("VIETLOTT_CORS_ORIGINS", "javascript:alert(1)"),
        ("VIETLOTT_CORS_ORIGINS", "https://a.example/path"),
    ],
)
def test_invalid_values_fail_fast(name: str, value: str) -> None:
    with pytest.raises(ConfigError, match=name):
        load_settings({name: value})


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/vietvudanh/vietlott-data.git",  # plain http
        "file:///etc/passwd",
        "ext::sh -c touch% /tmp/pwned",  # git remote-helper command execution
        "https://169.254.169.254/latest/meta-data",  # SSRF to cloud metadata
        "https://evil.example/repo.git",
        "https://user:pass@github.com/x/y.git",  # embedded credentials
        "--upload-pack=touch /tmp/pwned",
    ],
)
def test_untrusted_repo_urls_are_rejected(url: str) -> None:
    with pytest.raises(ConfigError, match="VIETLOTT_SOURCE_REPO_URL"):
        load_settings({"VIETLOTT_SOURCE_REPO_URL": url})


def test_default_source_dir_is_private_per_user() -> None:
    settings = load_settings({})
    assert Path.home() in settings.source_dir.parents
    assert settings.trusted_proxies == 0


@pytest.mark.parametrize("target", ["data", "home", "root"])
def test_source_dir_must_not_overlap_managed_dirs(tmp_path: Path, target: str) -> None:
    from backend.config import PROJECT_ROOT

    env = {"VIETLOTT_DATA_DIR": str(tmp_path / "data")}
    env["VIETLOTT_SOURCE_DIR"] = {"data": str(tmp_path / "data" / "sub"), "home": str(Path.home()), "root": str(PROJECT_ROOT)}[
        target
    ]
    with pytest.raises(ConfigError, match="VIETLOTT_SOURCE_DIR"):
        load_settings(env)


def test_admin_token_hidden_from_repr() -> None:
    settings = Settings(admin_token="s" * 40)
    assert "s" * 40 not in repr(settings)


def test_settings_are_immutable() -> None:
    settings = Settings()
    with pytest.raises(AttributeError):
        settings.port = 1  # type: ignore[misc]
