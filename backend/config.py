"""Centralised, validated configuration.

All tunables are read from environment variables (12-factor style) exactly once, validated,
and exposed as an immutable :class:`Settings` object. Invalid values fail fast with a
:class:`~backend.errors.ConfigError` naming the offending variable.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from backend.errors import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_SOURCE_REPO_URL = "https://github.com/vietvudanh/vietlott-data.git"
ALLOWED_SOURCE_HOSTS = frozenset({"github.com"})
LOG_FORMATS = frozenset({"text", "json"})
LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
MIN_ADMIN_TOKEN_LENGTH = 32


@dataclass(frozen=True)
class Settings:
    """Immutable runtime configuration."""

    data_dir: Path = PROJECT_ROOT / "data"
    dist_dir: Path = PROJECT_ROOT / "dist"
    frontend_dir: Path = PROJECT_ROOT / "frontend"
    source_repo_url: str = DEFAULT_SOURCE_REPO_URL
    # Per-user cache (not a shared /tmp path another local user could pre-seed with a .git).
    source_dir: Path = Path.home() / ".cache" / "vietlott-predictor" / "vietlott-data"
    git_timeout_seconds: int = 120
    git_retries: int = 3
    seed: int | None = None
    lstm_epochs: int = 30
    max_train_draws: int = 2000
    autoplay_plays: int = 200
    max_history: int = 1000
    admin_token: str | None = field(default=None, repr=False)
    cors_origins: tuple[str, ...] = ()
    rate_limit_per_minute: int = 30
    trusted_proxies: int = 0
    host: str = "127.0.0.1"
    port: int = 5000
    log_level: str = "INFO"
    log_format: str = "text"

    @property
    def admin_enabled(self) -> bool:
        """Admin (mutating) endpoints are only enabled when a token is configured."""
        return self.admin_token is not None


def _get_int(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _get_optional_int(env: Mapping[str, str], name: str) -> int | None:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return None
    return _get_int(env, name, 0, 0, 2**32 - 1)


def _get_path(env: Mapping[str, str], name: str, default: Path) -> Path:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    return Path(raw.strip()).expanduser().resolve()


def _get_choice(env: Mapping[str, str], name: str, default: str, choices: frozenset[str], upper: bool) -> str:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().upper() if upper else raw.strip().lower()
    if value not in choices:
        raise ConfigError(f"{name} must be one of {sorted(choices)}, got {raw!r}")
    return value


def _validate_repo_url(url: str) -> str:
    """Only allow HTTPS URLs on trusted hosts so a poisoned env var cannot point git at
    arbitrary protocols (``ext::``, ``file://``) or internal hosts (SSRF)."""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ConfigError("VIETLOTT_SOURCE_REPO_URL must use https://")
    if parsed.hostname not in ALLOWED_SOURCE_HOSTS:
        raise ConfigError(f"VIETLOTT_SOURCE_REPO_URL host must be one of {sorted(ALLOWED_SOURCE_HOSTS)}")
    if parsed.username or parsed.password:
        raise ConfigError("VIETLOTT_SOURCE_REPO_URL must not embed credentials")
    return url


def _get_admin_token(env: Mapping[str, str]) -> str | None:
    raw = env.get("VIETLOTT_ADMIN_TOKEN")
    if raw is None or raw.strip() == "":
        return None
    token = raw.strip()
    if len(token) < MIN_ADMIN_TOKEN_LENGTH:
        raise ConfigError(f"VIETLOTT_ADMIN_TOKEN must be at least {MIN_ADMIN_TOKEN_LENGTH} characters")
    return token


def _get_cors_origins(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = env.get("VIETLOTT_CORS_ORIGINS", "")
    origins = tuple(o.strip() for o in raw.split(",") if o.strip())
    for origin in origins:
        if origin == "*":
            raise ConfigError("VIETLOTT_CORS_ORIGINS must list explicit origins, '*' is not allowed")
        parsed = urlparse(origin)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"}:
            raise ConfigError(f"Invalid origin in VIETLOTT_CORS_ORIGINS: {origin!r}")
    return origins


def _is_same_or_ancestor(candidate: Path, path: Path) -> bool:
    candidate, path = candidate.resolve(), path.resolve()
    return candidate == path or candidate in path.parents


def validate_source_dir(settings: Settings) -> None:
    """The source checkout may be deleted and re-cloned, so it must never contain (or live
    inside) a directory holding other data; a misconfigured path would otherwise be wiped."""
    source = settings.source_dir
    for label, path in (
        ("VIETLOTT_DATA_DIR", settings.data_dir),
        ("VIETLOTT_DIST_DIR", settings.dist_dir),
        ("frontend", settings.frontend_dir),
    ):
        if _is_same_or_ancestor(source, path) or _is_same_or_ancestor(path, source):
            raise ConfigError(f"VIETLOTT_SOURCE_DIR must not overlap the {label} directory ({path})")
    for label, path in (("project root", PROJECT_ROOT), ("home directory", Path.home())):
        if _is_same_or_ancestor(source, path):
            raise ConfigError(f"VIETLOTT_SOURCE_DIR must not be the {label} or one of its parents ({path})")


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build :class:`Settings` from ``env`` (defaults to ``os.environ``)."""
    env = os.environ if env is None else env
    defaults = Settings()
    repo_url = env.get("VIETLOTT_SOURCE_REPO_URL", "").strip() or DEFAULT_SOURCE_REPO_URL
    settings = Settings(
        data_dir=_get_path(env, "VIETLOTT_DATA_DIR", defaults.data_dir),
        dist_dir=_get_path(env, "VIETLOTT_DIST_DIR", defaults.dist_dir),
        frontend_dir=defaults.frontend_dir,
        source_repo_url=_validate_repo_url(repo_url),
        source_dir=_get_path(env, "VIETLOTT_SOURCE_DIR", defaults.source_dir),
        git_timeout_seconds=_get_int(env, "VIETLOTT_GIT_TIMEOUT", defaults.git_timeout_seconds, 5, 3600),
        git_retries=_get_int(env, "VIETLOTT_GIT_RETRIES", defaults.git_retries, 1, 10),
        seed=_get_optional_int(env, "VIETLOTT_SEED"),
        lstm_epochs=_get_int(env, "VIETLOTT_LSTM_EPOCHS", defaults.lstm_epochs, 1, 1000),
        max_train_draws=_get_int(env, "VIETLOTT_MAX_TRAIN_DRAWS", defaults.max_train_draws, 50, 1_000_000),
        autoplay_plays=_get_int(env, "VIETLOTT_AUTOPLAY_PLAYS", defaults.autoplay_plays, 1, 100_000),
        max_history=_get_int(env, "VIETLOTT_MAX_HISTORY", defaults.max_history, 1, 1_000_000),
        admin_token=_get_admin_token(env),
        cors_origins=_get_cors_origins(env),
        rate_limit_per_minute=_get_int(env, "VIETLOTT_RATE_LIMIT_PER_MINUTE", defaults.rate_limit_per_minute, 1, 100_000),
        trusted_proxies=_get_int(env, "VIETLOTT_TRUSTED_PROXIES", defaults.trusted_proxies, 0, 5),
        host=env.get("VIETLOTT_HOST", "").strip() or defaults.host,
        port=_get_int(env, "VIETLOTT_PORT", defaults.port, 1, 65535),
        log_level=_get_choice(env, "VIETLOTT_LOG_LEVEL", defaults.log_level, LOG_LEVELS, upper=True),
        log_format=_get_choice(env, "VIETLOTT_LOG_FORMAT", defaults.log_format, LOG_FORMATS, upper=False),
    )
    validate_source_dir(settings)
    return settings
