"""Shared fixtures: isolated settings in ``tmp_path`` and deterministic synthetic draw data."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend.config import PROJECT_ROOT, Settings
from backend.games import GAME_CONFIG
from backend.storage import clear_cache, write_json_atomic

ADMIN_TOKEN = "t" * 40


@pytest.fixture(autouse=True)
def _clean_json_cache() -> None:
    clear_cache()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointing every directory at ``tmp_path`` with small, fast model budgets."""
    return Settings(
        data_dir=tmp_path / "data",
        dist_dir=tmp_path / "dist",
        frontend_dir=PROJECT_ROOT / "frontend",
        source_dir=tmp_path / "source",
        git_timeout_seconds=30,
        git_retries=1,
        seed=1234,
        lstm_epochs=1,
        max_train_draws=60,
        autoplay_plays=20,
        max_history=50,
        admin_token=ADMIN_TOKEN,
        rate_limit_per_minute=1000,
    )


def synthetic_records(game_type: str, count: int, seed: int = 0) -> list[dict[str, Any]]:
    """Generate ``count`` well-formed records in the stored (normalised) format."""
    rng = random.Random(seed)
    cfg = GAME_CONFIG[game_type]
    records = []
    for i in range(count):
        record: dict[str, Any] = {"draw_id": f"#{i:05d}", "date": f"2020-{1 + i // 28 % 12:02d}-{1 + i % 28:02d}"}
        if cfg["digit_game"]:
            record["numbers"] = [f"{rng.randint(0, 999):03d}" for _ in range(cfg["pick_count"])]
        elif game_type == "bingo18":
            dice = [rng.randint(1, 6) for _ in range(3)]
            record.update(numbers=dice, total=sum(dice), large_small="Nhỏ")
        else:
            record["numbers"] = sorted(rng.sample(range(1, cfg["max_number"] + 1), cfg["pick_count"]))
            if cfg["has_power"]:
                record["power"] = rng.randint(1, cfg["max_number"])
        records.append(record)
    return records


@pytest.fixture
def write_game(settings: Settings) -> Callable[..., list[dict[str, Any]]]:
    """Write synthetic history for a game into the settings data dir."""

    def _write(game_type: str, count: int = 80, seed: int = 0) -> list[dict[str, Any]]:
        records = synthetic_records(game_type, count, seed)
        write_json_atomic(settings.data_dir / f"{game_type}.json", records)
        return records

    return _write


@pytest.fixture
def settings_no_admin(settings: Settings) -> Settings:
    return replace(settings, admin_token=None)
