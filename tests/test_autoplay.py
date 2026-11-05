"""Backtest engine."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from backend import ai_autoplay_engine as ap
from backend.config import Settings
from backend.errors import UnknownGameError
from backend.storage import load_data, write_json_atomic


def test_match_counting_and_prizes() -> None:
    assert ap.count_matches_regular([1, 2, 3], [3, 2, 9]) == 2
    assert ap.count_matches_digit(["015", "517", "999"], ["015", "517"]) == 2
    assert ap.count_matches_digit([15], ["15"]) == 1
    assert ap.lookup_prize("power655", 6) == 30_000_000_000
    assert ap.lookup_prize("power655", 2) == 0
    assert ap.lookup_prize("unknown", 6) == 0


def test_backtest_uses_only_past_draws(
    settings: Settings, write_game: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    records = write_game("mega645", 60)
    observed: list[int] = []
    original_observe = ap._Strategy.observe
    original_predict = ap._Strategy.predict

    def observe(self: ap._Strategy, numbers: list[Any]) -> None:
        observed.append(1)
        original_observe(self, numbers)

    def predict(self: ap._Strategy) -> list[Any]:
        # At play k the strategy must have seen exactly the draws before it.
        assert len(observed) == 40 + len(plays_seen)
        plays_seen.append(1)
        return original_predict(self)

    plays_seen: list[int] = []
    monkeypatch.setattr(ap._Strategy, "observe", observe)
    monkeypatch.setattr(ap._Strategy, "predict", predict)
    result = ap.generate_autoplay("mega645", n_plays=20, settings=settings)
    assert result is not None
    assert result["total_plays"] == 20
    assert [p["draw_id"] for p in result["plays"]] == [r["draw_id"] for r in records[-20:]]


def test_backtest_accounting_is_consistent(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("keno", 120)
    result = ap.generate_autoplay("keno", n_plays=50, settings=settings)
    assert result is not None
    plays = result["plays"]
    assert result["total_spent"] == 50 * ap.TICKET_PRICE
    assert result["total_won"] == sum(p["prize"] for p in plays)
    assert result["profit"] == result["total_won"] - result["total_spent"]
    assert plays[-1]["cumulative_profit"] == result["profit"]
    assert result["best_match"] == max(p["matches"] for p in plays)
    assert all(len(p["ai_numbers"]) == 10 for p in plays)  # keno player picks 10
    assert result["win_rate"] == round(sum(p["prize"] > 0 for p in plays) / 50 * 100, 2)


def test_short_history_is_skipped(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("mega645", 49)
    assert ap.generate_autoplay("mega645", settings=settings) is None
    assert ap.generate_autoplay("power655", settings=settings) is None  # no file at all


def test_n_plays_larger_than_history_keeps_warmup(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("mega645", 55)
    result = ap.generate_autoplay("mega645", n_plays=1000, settings=settings)
    assert result is not None and result["total_plays"] == 55 - ap.WARMUP_DRAWS


def test_invalid_arguments(settings: Settings) -> None:
    with pytest.raises(UnknownGameError):
        ap.generate_autoplay("nope", settings=settings)
    with pytest.raises(ValueError):
        ap.generate_autoplay("mega645", n_plays=0, settings=settings)


def test_corrupt_rows_are_ignored(settings: Settings, write_game: Callable[..., Any]) -> None:
    records = write_game("mega645", 60)
    write_json_atomic(
        settings.data_dir / "mega645.json", [*records[:30], "junk", {"numbers": "x"}, {"numbers": [0, 99]}, *records[30:]]
    )
    result = ap.generate_autoplay("mega645", n_plays=10, settings=settings)
    assert result is not None and result["total_plays"] == 10


def test_digit_game_backtest(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("max3d", 70)
    result = ap.generate_autoplay("max3d", n_plays=10, settings=settings)
    assert result is not None
    assert result["strategy"] == "Digit Pattern AI"
    assert all(len(p["ai_numbers"]) == 3 for p in result["plays"])


def test_generate_all_saves_files_and_strips_plays(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("mega645", 60)
    write_game("bingo18", 60)
    summary = ap.generate_all_autoplay(settings=settings)
    assert set(summary) == {"mega645", "bingo18"}
    assert all("plays" not in s for s in summary.values())
    saved = load_data(settings.data_dir, "mega645_autoplay.json")
    assert len(saved["plays"]) == settings.autoplay_plays


def test_seeded_backtest_is_reproducible(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("power655", 80)
    first = ap.generate_autoplay("power655", n_plays=15, settings=settings)
    second = ap.generate_autoplay("power655", n_plays=15, settings=settings)
    assert first == second
