"""Vietlott data collector.

Pulls real draw results from https://github.com/vietvudanh/vietlott-data (updated daily),
validates every record and stores normalised JSON per game in the data directory.

Resiliency:
* ``git`` runs without a shell, with a timeout, ``--`` before positional args, and bounded
  retries with exponential backoff.
* If refreshing an existing checkout fails, the cached checkout is used (stale-but-available)
  and a warning is logged; a failed *initial* clone raises :class:`DataSourceError`.
* Malformed JSONL lines or out-of-range values are skipped and counted instead of aborting
  the whole import.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from backend.config import Settings, load_settings, validate_source_dir
from backend.errors import DataSourceError
from backend.games import BINGO_DIE_MAX, DRAW_SCHEDULE, GAME_CONFIG, GAME_FILES
from backend.storage import save_data

logger = logging.getLogger(__name__)

Record = dict[str, Any]
Parser = Callable[[Path], list[Record]]

_DIGIT_PATTERNS = {3: re.compile(r"^\d{3}$")}
_BACKOFF_BASE_SECONDS = 2.0
_MAX3D_PRIZES = ("Giải Đặc biệt", "Giải Nhất", "Giải Nhì", "Giải ba")


# --------------------------------------------------------------------------------------
# Git synchronisation
# --------------------------------------------------------------------------------------
# Environment variables git legitimately needs (paths, proxies, CA bundles, Windows basics).
_GIT_ENV_ALLOW = frozenset(
    {
        "PATH", "HOME", "USERPROFILE", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL",
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
        "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "GIT_SSL_CAINFO",
    }
)  # fmt: skip


def _git_env() -> dict[str, str]:
    """Minimal environment: no inherited GIT_* overrides, no interactive credential prompts,
    no system-wide gitconfig."""
    env = {k: v for k, v in os.environ.items() if k in _GIT_ENV_ALLOW}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GCM_INTERACTIVE="never")
    return env


def _git_hardening(scheme: str) -> list[str]:
    """Per-command config that neutralises a tampered checkout and restricts transports."""
    return [
        "-c", "core.fsmonitor=false",
        "-c", f"core.hooksPath={os.devnull}",
        "-c", "protocol.allow=never",
        "-c", f"protocol.{scheme}.allow=always",
    ]  # fmt: skip


def _run_git(args: list[str], timeout: int, scheme: str = "https") -> None:
    git = shutil.which("git")
    if git is None:
        raise DataSourceError("git executable not found on PATH")
    try:
        subprocess.run(  # noqa: S603 - fixed executable, no shell, validated arguments
            [git, *_git_hardening(scheme), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise DataSourceError(f"git {args[0]} timed out after {timeout}s") from exc
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip().splitlines()
        detail = stderr[-1] if stderr else f"exit code {exc.returncode}"
        raise DataSourceError(f"git {args[0]} failed: {detail}") from exc


def remove_tree(path: Path) -> None:
    """``shutil.rmtree`` that also deletes read-only files (git objects on Windows)."""

    def _make_writable_and_retry(func: Callable[[str], object], target: str, _exc: BaseException) -> None:
        os.chmod(target, stat.S_IWRITE)
        func(target)

    shutil.rmtree(path, onexc=_make_writable_and_retry)


def _with_retries(action: Callable[[], None], retries: int, description: str) -> None:
    for attempt in range(1, retries + 1):
        try:
            action()
            return
        except DataSourceError as exc:
            if attempt == retries:
                raise
            delay = _BACKOFF_BASE_SECONDS * 2 ** (attempt - 1)
            logger.warning(
                "%s failed, retrying",
                description,
                extra={"attempt": attempt, "retries": retries, "delay_s": delay, "error": str(exc)},
            )
            time.sleep(delay)


def sync_source_repo(settings: Settings) -> Path:
    """Clone or refresh the upstream data repository; return its ``data`` directory."""
    validate_source_dir(settings)
    repo_dir = settings.source_dir
    timeout = settings.git_timeout_seconds
    scheme = urlparse(settings.source_repo_url).scheme or "https"
    if (repo_dir / ".git").is_dir():
        logger.info("refreshing upstream data repo", extra={"path": str(repo_dir)})

        def refresh() -> None:
            _run_git(["-C", str(repo_dir), "fetch", "--depth", "1", "origin"], timeout, scheme)
            _run_git(["-C", str(repo_dir), "reset", "--hard", "FETCH_HEAD"], timeout, scheme)

        try:
            _with_retries(refresh, settings.git_retries, "git refresh")
        except DataSourceError as exc:
            logger.warning("using cached upstream data (refresh failed)", extra={"error": str(exc)})
    else:
        logger.info("cloning upstream data repo", extra={"url": settings.source_repo_url})

        def clone() -> None:
            if repo_dir.exists():
                remove_tree(repo_dir)
            repo_dir.parent.mkdir(parents=True, exist_ok=True)
            _run_git(["clone", "--depth", "1", "--", settings.source_repo_url, str(repo_dir)], timeout, scheme)

        _with_retries(clone, settings.git_retries, "git clone")

    data_dir = repo_dir / "data"
    if not data_dir.is_dir():
        raise DataSourceError("upstream repository has no data/ directory")
    return data_dir


# --------------------------------------------------------------------------------------
# Validation helpers
# --------------------------------------------------------------------------------------
def _valid_numbers(values: Any, low: int, high: int, *, unique: bool = True) -> list[int] | None:
    """Return ``values`` as ints if every value is an int in ``[low, high]``; else ``None``."""
    if not isinstance(values, list) or not values:
        return None
    numbers: list[int] = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            return None
        numbers.append(value)
    if unique and len(set(numbers)) != len(numbers):
        return None
    return numbers


def _valid_digit_strings(values: Any, digits: int = 3) -> list[str]:
    """Keep only well-formed fixed-width digit strings (e.g. ``"015"``)."""
    if not isinstance(values, list):
        return []
    pattern = _DIGIT_PATTERNS[digits]
    return [v for v in values if isinstance(v, str) and pattern.fullmatch(v)]


def _clean_text(value: Any, max_length: int = 32) -> str:
    """Coerce identifiers/dates from upstream into short printable strings."""
    if value is None:
        return ""
    text = str(value).strip()
    return "".join(ch for ch in text if ch.isprintable())[:max_length]


def _draw_id(item: Record, *, prefix: bool = True) -> str:
    raw = _clean_text(item.get("id")) or "?"
    if prefix and not raw.startswith("#"):
        return f"#{raw}"
    return raw


def _iter_jsonl(filepath: Path) -> Iterator[Record]:
    """Yield JSON objects from a JSONL file, skipping (and counting) malformed lines."""
    skipped = 0
    with filepath.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if isinstance(item, dict):
                yield item
            else:
                skipped += 1
    if skipped:
        logger.warning("skipped malformed JSONL lines", extra={"file": filepath.name, "skipped": skipped})


def _base_record(item: Record, numbers: list[Any], *, prefix: bool = True) -> Record:
    return {"draw_id": _draw_id(item, prefix=prefix), "date": _clean_text(item.get("date"), 10), "numbers": numbers}


# --------------------------------------------------------------------------------------
# Parsers (one per upstream file format)
# --------------------------------------------------------------------------------------
def _parse_power(filepath: Path, main_count: int, max_number: int) -> list[Record]:
    """Power games: ``result = [main numbers..., power]`` (power optional)."""
    records = []
    for item in _iter_jsonl(filepath):
        result = item.get("result")
        if not isinstance(result, list) or len(result) < main_count:
            continue
        main = _valid_numbers(result[:main_count], 1, max_number)
        if main is None:
            continue
        power = 0
        if len(result) > main_count:
            power_values = _valid_numbers(result[main_count : main_count + 1], 1, max_number)
            if power_values is None:
                continue
            power = power_values[0]
        records.append({**_base_record(item, sorted(main)), "power": power})
    return records


def parse_power655(filepath: Path) -> list[Record]:
    """``{"date":"2017-08-01","id":"00001","result":[5,10,14,23,24,38,35]}``"""
    return _parse_power(filepath, 6, 55)


def parse_power535(filepath: Path) -> list[Record]:
    """``{"date":"2025-06-29","id":"00001","result":[4,11,14,22,25,4]}``"""
    return _parse_power(filepath, 5, 35)


def parse_mega645(filepath: Path) -> list[Record]:
    """``{"date":"2017-10-25","id":"00198","result":[12,17,23,25,34,38]}``"""
    records = []
    for item in _iter_jsonl(filepath):
        result = item.get("result")
        numbers = _valid_numbers(result[:6], 1, 45) if isinstance(result, list) and len(result) >= 6 else None
        if numbers is not None:
            records.append(_base_record(item, sorted(numbers)))
    return records


def parse_keno(filepath: Path) -> list[Record]:
    """``{"date":"2022-12-04","id":"#0110271","result":[3,8,10,...20 numbers]}``"""
    records = []
    for item in _iter_jsonl(filepath):
        result = item.get("result")
        numbers = _valid_numbers(result[:20], 1, 80) if isinstance(result, list) and len(result) >= 20 else None
        if numbers is not None:
            records.append(_base_record(item, sorted(numbers), prefix=False))
    return records


def parse_bingo18(filepath: Path) -> list[Record]:
    """``{"date":"2024-12-03","id":"0083123","result":[2,6,1],"total":9,"large_small":"Nhỏ"}``"""
    records = []
    for item in _iter_jsonl(filepath):
        result = item.get("result")
        dice = (
            _valid_numbers(result[:3], 1, BINGO_DIE_MAX, unique=False) if isinstance(result, list) and len(result) >= 3 else None
        )
        if dice is None:
            continue
        total = item.get("total")
        if isinstance(total, bool) or not isinstance(total, int):
            total = sum(dice)
        records.append({**_base_record(item, dice), "total": total, "large_small": _clean_text(item.get("large_small"), 16)})
    return records


def _sanitize_prizes(result: Record) -> dict[str, list[str]]:
    return {_clean_text(name, 64): _valid_digit_strings(values) for name, values in result.items() if isinstance(name, str)}


def _parse_digit_game(filepath: Path, build_numbers: Callable[[dict[str, list[str]]], list[str]]) -> list[Record]:
    records = []
    for item in _iter_jsonl(filepath):
        result = item.get("result")
        if not isinstance(result, dict):
            continue
        prizes = _sanitize_prizes(result)
        special = prizes.get("Giải Đặc biệt", [])
        first = prizes.get("Giải Nhất", [])
        numbers = build_numbers(prizes)
        if not numbers:
            continue
        records.append(
            {
                **_base_record(item, numbers),
                "prize_1st": special[0] if special else "",
                "prize_2nd": special[1] if len(special) > 1 else "",
                "prize_3rd": first[0] if first else "",
                "all_prizes": {k: v for k, v in prizes.items() if k in _MAX3D_PRIZES or v},
            }
        )
    return records


def parse_max3d(filepath: Path) -> list[Record]:
    """``{"date":"...","id":"...","result":{"Giải Đặc biệt":["015","517"],...}}``

    Main numbers = both special-prize numbers + the first "Giải Nhất" number.
    """
    return _parse_digit_game(filepath, lambda p: p.get("Giải Đặc biệt", []) + p.get("Giải Nhất", [])[:1])


def parse_max3dplus(filepath: Path) -> list[Record]:
    """Same structure as Max 3D; main numbers = special + 2 first + 2 second prizes (max 6)."""
    return _parse_digit_game(
        filepath,
        lambda p: (p.get("Giải Đặc biệt", []) + p.get("Giải Nhất", [])[:2] + p.get("Giải Nhì", [])[:2])[:6],
    )


PARSERS: dict[str, Parser] = {
    "power655": parse_power655,
    "mega645": parse_mega645,
    "max3d": parse_max3d,
    "max3dplus": parse_max3dplus,
    "keno": parse_keno,
    "bingo18": parse_bingo18,
    "power535": parse_power535,
}


# --------------------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------------------
def parse_source_dir(source_data_dir: Path) -> dict[str, list[Record]]:
    """Parse every known game file found in ``source_data_dir`` (sorted by date)."""
    all_data: dict[str, list[Record]] = {}
    for game_type, jsonl_file in GAME_FILES.items():
        filepath = source_data_dir / jsonl_file
        if not filepath.is_file():
            logger.warning("upstream file missing, skipping game", extra={"file": jsonl_file, "game": game_type})
            continue
        records = PARSERS[game_type](filepath)
        records.sort(key=lambda record: record.get("date", ""))
        all_data[game_type] = records
    return all_data


def frontend_game_config(all_data: dict[str, list[Record]]) -> dict[str, dict[str, Any]]:
    """Game config enriched with schedule and draw counts, as consumed by the frontend."""
    return {
        game_type: {**cfg, "schedule": DRAW_SCHEDULE.get(game_type, {}), "total_draws": len(all_data.get(game_type, []))}
        for game_type, cfg in GAME_CONFIG.items()
    }


def collect_all_data(settings: Settings | None = None) -> dict[str, list[Record]]:
    """Sync upstream repo, parse all games and persist ``<game>.json`` + ``game_config.json``."""
    settings = settings or load_settings()
    source_data_dir = sync_source_repo(settings)
    all_data = parse_source_dir(source_data_dir)
    if not all_data or not any(all_data.values()):
        raise DataSourceError("no valid draw records found in upstream data")

    for game_type, records in all_data.items():
        save_data(settings.data_dir, f"{game_type}.json", records)
    save_data(settings.data_dir, "game_config.json", frontend_game_config(all_data))

    for game_type, records in all_data.items():
        logger.info(
            "collected draws",
            extra={
                "game": game_type,
                "draws": len(records),
                "first_date": records[0]["date"] if records else None,
                "last_date": records[-1]["date"] if records else None,
            },
        )
    return all_data


if __name__ == "__main__":
    from backend.logging_setup import configure_logging

    _settings = load_settings()
    configure_logging(_settings.log_level, _settings.log_format)
    collect_all_data(_settings)
