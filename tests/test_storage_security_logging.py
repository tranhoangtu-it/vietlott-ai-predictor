"""Storage, security primitives and logging."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

import pytest

from backend import storage
from backend.errors import StorageError
from backend.logging_setup import JsonFormatter, TextFormatter, configure_logging, mask_secrets, request_id_var
from backend.security import RateLimiter, bearer_token_matches, pages_headers_file


# ----------------------------------------------------------------------------- storage
def test_atomic_write_roundtrip_preserves_unicode(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "x.json"
    storage.write_json_atomic(path, {"name": "Giải Đặc biệt"})
    assert json.loads(path.read_text(encoding="utf-8")) == {"name": "Giải Đặc biệt"}
    assert [p.name for p in path.parent.iterdir()] == ["x.json"]  # no temp files left behind


def test_failed_write_keeps_previous_file_and_cleans_temp(tmp_path: Path) -> None:
    path = tmp_path / "x.json"
    storage.write_json_atomic(path, [1, 2, 3])

    class Unserialisable:
        def __str__(self) -> str:
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        storage.write_json_atomic(path, {"bad": Unserialisable()})
    assert json.loads(path.read_text(encoding="utf-8")) == [1, 2, 3]
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]


def test_read_missing_returns_none_and_corrupt_raises(tmp_path: Path) -> None:
    assert storage.read_json(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(StorageError):
        storage.read_json(bad)


@pytest.mark.parametrize("name", ["../secret.json", "..\\x.json", "a/b.json", "x.txt", "UPPER.json", "", ".json"])
def test_safe_path_rejects_traversal_and_odd_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(StorageError):
        storage.safe_path(tmp_path, name)


def test_cache_invalidates_when_file_changes(tmp_path: Path) -> None:
    storage.save_data(tmp_path, "a.json", [1])
    assert storage.load_data(tmp_path, "a.json") == [1]
    path = tmp_path / "a.json"
    path.write_text("[1, 2]", encoding="utf-8")  # external rewrite, different size
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10_000_000))
    assert storage.load_data(tmp_path, "a.json") == [1, 2]
    path.unlink()
    assert storage.load_data(tmp_path, "a.json") is None


def test_cache_is_bounded(tmp_path: Path) -> None:
    cache = storage._JsonCache(max_entries=3)
    for i in range(6):
        p = tmp_path / f"f{i}.json"
        p.write_text(str(i), encoding="utf-8")
        assert cache.get(p) == i
    assert len(cache._entries) == 3


# ----------------------------------------------------------------------------- security
class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_blocks_then_recovers() -> None:
    clock = FakeClock()
    limiter = RateLimiter(limit=2, window_seconds=10, clock=clock)
    assert limiter.check("a") == 0
    assert limiter.check("a") == 0
    retry = limiter.check("a")
    assert 0 < retry <= 10
    assert limiter.check("b") == 0  # independent key
    clock.now += 10.01
    assert limiter.check("a") == 0


def test_rate_limiter_bounds_memory() -> None:
    limiter = RateLimiter(limit=1, window_seconds=60, max_keys=5, clock=FakeClock())
    for i in range(50):
        limiter.check(f"client-{i}")
    assert len(limiter._hits) == 5


def test_rate_limiter_is_thread_safe() -> None:
    limiter = RateLimiter(limit=100, window_seconds=60)
    allowed = []
    lock = threading.Lock()

    def hammer() -> None:
        for _ in range(50):
            ok = limiter.check("shared") == 0
            with lock:
                allowed.append(ok)

    threads = [threading.Thread(target=hammer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(allowed) == 100  # exactly the budget, no lost updates


@pytest.mark.parametrize("bad", [dict(limit=0), dict(window_seconds=0), dict(max_keys=0)])
def test_rate_limiter_rejects_bad_config(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        RateLimiter(**{"limit": 1, **bad})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer secret-token", True),
        ("bearer secret-token", True),
        ("Bearer secret-token ", True),
        ("Bearer wrong", False),
        ("Basic secret-token", False),
        ("Bearer", False),
        ("", False),
        (None, False),
        ("secret-token", False),
    ],
)
def test_bearer_token_matching(header: str | None, expected: bool) -> None:
    assert bearer_token_matches(header, "secret-token") is expected


def test_pages_headers_file_contains_policies() -> None:
    text = pages_headers_file()
    assert text.startswith("/*\n")
    assert "Content-Security-Policy: default-src 'self'" in text
    assert "frame-ancestors 'none'" in text
    assert "Strict-Transport-Security" in text
    assert "/data/*" in text


# ----------------------------------------------------------------------------- logging
@pytest.mark.parametrize(
    "raw",
    ["Authorization: Bearer abc.def-123", "token=supersecret", "password: hunter2", "API_KEY=xyz"],
)
def test_mask_secrets(raw: str) -> None:
    masked = mask_secrets(raw)
    assert "***" in masked
    for secret in ("abc.def-123", "supersecret", "hunter2", "xyz"):
        assert secret not in masked


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, msg, (), None)
    for key, value in extra.items():
        setattr(record, key, value)
    record.request_id = request_id_var.get()
    return record


def test_json_formatter_includes_extras_and_masks() -> None:
    token = request_id_var.set("req-1")
    try:
        line = JsonFormatter().format(_record("hello token=abc", game="keno", detail="Bearer zzz"))
    finally:
        request_id_var.reset(token)
    payload = json.loads(line)
    assert payload["msg"] == "hello token=***"
    assert payload["game"] == "keno"
    assert payload["detail"] == "Bearer ***"
    assert payload["request_id"] == "req-1"
    assert payload["level"] == "INFO"


def test_text_formatter_appends_extras() -> None:
    line = TextFormatter().format(_record("saved", file="a.json"))
    assert "saved" in line and "file=a.json" in line


def test_configure_logging_is_idempotent() -> None:
    configure_logging("INFO", "json")
    configure_logging("WARNING", "text")
    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert root.level == logging.WARNING
