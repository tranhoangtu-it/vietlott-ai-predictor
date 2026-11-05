"""AI auto-play engine: backtests predictions against real historical Vietlott draws.

For each of the last ``n_plays`` draws, a prediction is generated using *only* the draws
before it, then scored against the actual result with the prize table below.

Number games use :class:`~backend.ai_engine.RollingStatistics`, so the backtest is O(n) in
the history length (Keno/Bingo have ~100k draws; re-analysing the full history per play was
O(n²)).
"""

from __future__ import annotations

import logging
from typing import Any

import numpy as np

from backend.ai_engine import DigitPredictor, RollingStatistics, StatisticalPredictor, make_rng
from backend.config import Settings, load_settings
from backend.errors import InsufficientDataError
from backend.games import GAME_CONFIG, number_range, player_pick_count, validate_game_type
from backend.storage import load_data, save_data

logger = logging.getLogger(__name__)

# Prize table (VND) keyed by match count.
PRIZE_TABLE: dict[str, dict[int, int]] = {
    "power655": {6: 30_000_000_000, 5: 40_000_000, 4: 500_000, 3: 50_000},
    "mega645": {6: 12_000_000_000, 5: 10_000_000, 4: 300_000, 3: 30_000},
    "keno": {10: 2_000_000_000, 9: 500_000_000, 8: 50_000_000, 7: 5_000_000, 6: 500_000, 5: 50_000, 4: 10_000},
    "max3d": {3: 1_000_000_000, 2: 10_000_000, 1: 100_000},
    "max3dplus": {3: 1_000_000_000, 2: 10_000_000, 1: 100_000},
    "bingo18": {3: 2_000_000_000, 2: 500_000, 1: 20_000},
    "power535": {6: 30_000_000_000, 5: 40_000_000, 4: 500_000, 3: 50_000},
}

TICKET_PRICE = 10_000  # VND per play
MIN_DRAWS = 50
WARMUP_DRAWS = 30


def lookup_prize(game_type: str, matches: int) -> int:
    """Prize amount for ``matches``; 0 if no prize."""
    return PRIZE_TABLE.get(game_type, {}).get(matches, 0)


def count_matches_digit(predicted: list[Any], actual: list[Any]) -> int:
    """Exact string match count for digit games."""
    actual_set = {str(a) for a in actual}
    return sum(1 for n in predicted if str(n) in actual_set)


def count_matches_regular(predicted: list[Any], actual: list[Any]) -> int:
    """Intersection count for regular number games."""
    return len(set(predicted) & set(actual))


def _valid_rows(game_type: str, data: list[Any]) -> list[tuple[dict[str, Any], list[Any]]]:
    """Pair each well-formed record with its validated numbers."""
    is_digit = bool(GAME_CONFIG[game_type]["digit_game"])
    low, high = (0, 0) if is_digit else number_range(game_type)
    rows = []
    for record in data:
        if not isinstance(record, dict) or not isinstance(record.get("numbers"), list):
            continue
        nums = record["numbers"]
        if is_digit:
            clean: list[Any] = [str(n) for n in nums if str(n).isdigit()]
        else:
            clean = [n for n in nums if isinstance(n, int) and not isinstance(n, bool) and low <= n <= high]
        if clean:
            rows.append((record, clean))
    return rows


class _Strategy:
    """Produces one prediction per draw from history strictly before that draw."""

    def __init__(self, game_type: str, rng: np.random.Generator) -> None:
        cfg = GAME_CONFIG[game_type]
        self.is_digit = bool(cfg["digit_game"])
        self.pick = player_pick_count(game_type)
        self.label = "Digit Pattern AI" if self.is_digit else "Statistical AI (Hot/Cold/Overdue)"
        if self.is_digit:
            self._digit = DigitPredictor(int(cfg["max_number"]), self.pick, rng)
            self._history: list[list[Any]] = []
        else:
            max_number = number_range(game_type)[1]
            self._stat = StatisticalPredictor(max_number, rng)
            self._rolling = RollingStatistics(max_number)

    def observe(self, numbers: list[Any]) -> None:
        if self.is_digit:
            self._history.append(numbers)
        else:
            self._rolling.update(numbers)

    def predict(self) -> list[Any]:
        if self.is_digit:
            return list(self._digit.predict(self._history, n_predictions=1)[0]["numbers"])
        return list(self._stat.predict_from_analysis(self._rolling.analysis(), self.pick, 1)[0]["numbers"])


def generate_autoplay(
    game_type: str, n_plays: int = 200, settings: Settings | None = None, rng: np.random.Generator | None = None
) -> dict[str, Any] | None:
    """Backtest predictions for ``game_type``; ``None`` when history is too short."""
    validate_game_type(game_type)
    if n_plays < 1:
        raise ValueError("n_plays must be >= 1")
    settings = settings or load_settings()
    rng = rng or make_rng(settings.seed)
    data = load_data(settings.data_dir, f"{game_type}.json")
    rows = _valid_rows(game_type, data if isinstance(data, list) else [])
    if len(rows) < MIN_DRAWS:
        logger.warning("insufficient data for autoplay", extra={"game": game_type, "draws": len(rows), "required": MIN_DRAWS})
        return None

    strategy = _Strategy(game_type, rng)
    start_idx = max(WARMUP_DRAWS, len(rows) - n_plays)
    for _, numbers in rows[:start_idx]:
        strategy.observe(numbers)

    plays: list[dict[str, Any]] = []
    total_won = cumulative_profit = best_match = wins = 0
    for record, actual_nums in rows[start_idx:]:
        try:
            ai_numbers = strategy.predict()
        except InsufficientDataError as exc:
            logger.warning(
                "autoplay prediction skipped", extra={"game": game_type, "draw": record.get("draw_id"), "error": str(exc)}
            )
            ai_numbers = []
        strategy.observe(actual_nums)

        matches = (count_matches_digit if strategy.is_digit else count_matches_regular)(ai_numbers, actual_nums)
        prize = lookup_prize(game_type, matches)
        total_won += prize
        cumulative_profit += prize - TICKET_PRICE
        best_match = max(best_match, matches)
        wins += prize > 0
        plays.append(
            {
                "draw_id": record.get("draw_id", ""),
                "date": record.get("date", ""),
                "ai_numbers": ai_numbers,
                "actual_numbers": record.get("numbers", []),
                "actual_power": record.get("power"),
                "matches": matches,
                "prize": prize,
                "cost": TICKET_PRICE,
                "cumulative_profit": cumulative_profit,
            }
        )

    total_plays = len(plays)
    total_spent = total_plays * TICKET_PRICE
    profit = total_won - total_spent
    return {
        "game_type": game_type,
        "strategy": strategy.label,
        "ticket_price": TICKET_PRICE,
        "total_plays": total_plays,
        "total_spent": total_spent,
        "total_won": total_won,
        "profit": profit,
        "roi": round(profit / total_spent * 100, 2) if total_spent else 0.0,
        "win_rate": round(wins / total_plays * 100, 2) if total_plays else 0.0,
        "best_match": best_match,
        "plays": plays,
    }


def generate_all_autoplay(n_plays: int | None = None, settings: Settings | None = None) -> dict[str, dict[str, Any]]:
    """Backtest every game, save ``<game>_autoplay.json`` and return summaries (without plays)."""
    settings = settings or load_settings()
    n_plays = n_plays or settings.autoplay_plays
    rng = make_rng(settings.seed)
    results: dict[str, dict[str, Any]] = {}
    for game_type in GAME_CONFIG:
        result = generate_autoplay(game_type, n_plays=n_plays, settings=settings, rng=rng)
        if result is None:
            continue
        save_data(settings.data_dir, f"{game_type}_autoplay.json", result)
        results[game_type] = {k: v for k, v in result.items() if k != "plays"}
        logger.info(
            "autoplay backtest done",
            extra={"game": game_type, "plays": result["total_plays"], "roi": result["roi"], "win_rate": result["win_rate"]},
        )
    return results


if __name__ == "__main__":
    import argparse

    from backend.logging_setup import configure_logging

    parser = argparse.ArgumentParser(description="Vietlott AI autoplay backtester")
    parser.add_argument("--game", default="all", choices=["all", *GAME_CONFIG], help="Game type or 'all'")
    parser.add_argument("--plays", type=int, default=None, help="Number of plays to backtest")
    args = parser.parse_args()
    _settings = load_settings()
    configure_logging(_settings.log_level, _settings.log_format)
    if args.game == "all":
        generate_all_autoplay(n_plays=args.plays, settings=_settings)
    else:
        generate_autoplay(args.game, n_plays=args.plays or _settings.autoplay_plays, settings=_settings)
