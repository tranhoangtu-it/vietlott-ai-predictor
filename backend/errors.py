"""Exception hierarchy for the Vietlott predictor.

Every error raised intentionally by the application derives from ``VietlottError`` so
callers (CLI, Flask handlers) can map failures to exit codes / HTTP responses in one place
without leaking internal details.
"""

from __future__ import annotations


class VietlottError(Exception):
    """Base class for all application errors."""

    #: HTTP status used when the error reaches the API boundary.
    http_status: int = 500
    #: Stable machine-readable code returned to API clients.
    code: str = "internal_error"
    #: Safe, user-facing message (never contains internal details).
    public_message: str = "Internal server error"


class ConfigError(VietlottError):
    """Invalid or missing configuration (environment variables)."""

    code = "config_error"


class UnknownGameError(VietlottError):
    """A game type that is not part of the registry was requested."""

    http_status = 404
    code = "unknown_game"
    public_message = "Unknown game type"


class DataNotFoundError(VietlottError):
    """Requested data (draw history, predictions, analysis) has not been generated yet."""

    http_status = 404
    code = "data_not_found"
    public_message = "No data available"


class InsufficientDataError(VietlottError):
    """Not enough historical draws to run an analysis or model."""

    http_status = 422
    code = "insufficient_data"
    public_message = "Not enough historical data"


class DataSourceError(VietlottError):
    """The upstream data repository could not be fetched or parsed."""

    http_status = 502
    code = "data_source_error"
    public_message = "Upstream data source unavailable"


class StorageError(VietlottError):
    """Reading or writing a local data file failed (corrupt JSON, I/O error)."""

    code = "storage_error"
