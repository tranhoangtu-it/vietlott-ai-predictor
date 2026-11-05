"""JSON storage helpers.

* Writes are atomic (temp file in the same directory + ``os.replace``) so a crash or a
  concurrent reader never observes a half-written file.
* Reads go through a small thread-safe cache keyed by ``(path, mtime_ns, size)`` so the API
  does not re-parse multi-megabyte files on every request, yet picks up rebuilt files
  immediately.
* File names are validated so callers cannot escape the data directory.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from backend.errors import StorageError

logger = logging.getLogger(__name__)

_SAFE_FILENAME = re.compile(r"^[a-z0-9_]+\.json$")
_CACHE_MAX_ENTRIES = 64


def safe_path(directory: Path, filename: str) -> Path:
    """Join ``filename`` onto ``directory`` after validating it is a plain, safe file name."""
    if not _SAFE_FILENAME.fullmatch(filename):
        raise StorageError(f"Unsafe data file name: {filename!r}")
    return directory / filename


def write_json_atomic(path: Path, data: Any, *, indent: int | None = 2) -> Path:
    """Serialise ``data`` to ``path`` atomically (UTF-8, non-ASCII preserved)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=indent, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    _JSON_CACHE.invalidate(path)
    return path


def read_json(path: Path) -> Any | None:
    """Parse JSON at ``path``; ``None`` if the file does not exist.

    Raises :class:`StorageError` if the file exists but is unreadable or corrupt.
    """
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StorageError(f"Cannot read JSON file {path.name}: {exc}") from exc


class _JsonCache:
    """LRU cache of parsed JSON documents invalidated by file mtime/size."""

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max_entries
        self._entries: OrderedDict[Path, tuple[tuple[int, int], Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, path: Path) -> Any | None:
        try:
            stat = path.stat()
        except FileNotFoundError:
            self.invalidate(path)
            return None
        signature = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._entries.get(path)
            if cached is not None and cached[0] == signature:
                self._entries.move_to_end(path)
                return cached[1]
        data = read_json(path)
        with self._lock:
            self._entries[path] = (signature, data)
            self._entries.move_to_end(path)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return data

    def invalidate(self, path: Path) -> None:
        with self._lock:
            self._entries.pop(path, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_JSON_CACHE = _JsonCache(_CACHE_MAX_ENTRIES)


def read_json_cached(path: Path) -> Any | None:
    """Like :func:`read_json` but served from an mtime-validated in-process cache.

    Callers must treat the returned object as read-only (it is shared between requests).
    """
    return _JSON_CACHE.get(path)


def clear_cache() -> None:
    """Drop every cached document (used by tests and after bulk rebuilds)."""
    _JSON_CACHE.clear()


def save_data(data_dir: Path, filename: str, data: Any) -> Path:
    """Persist ``data`` as ``data_dir/filename``."""
    path = write_json_atomic(safe_path(data_dir, filename), data)
    size = len(data) if isinstance(data, list | dict) else 1
    logger.info("saved data file", extra={"file": filename, "records": size})
    return path


def load_data(data_dir: Path, filename: str) -> Any | None:
    """Load ``data_dir/filename`` (cached); ``None`` if it has not been generated."""
    return read_json_cached(safe_path(data_dir, filename))
