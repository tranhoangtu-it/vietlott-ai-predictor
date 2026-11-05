"""Prediction engine: invariants, reproducibility, edge cases and the real training pipeline."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from conftest import synthetic_records

from backend import ai_engine
from backend.ai_engine import (
    DigitPredictor,
    EnsemblePredictor,
    LSTMPredictor,
    MLPredictor,
    RollingStatistics,
    StatisticalPredictor,
    make_rng,
    train_and_predict_all,
)
from backend.config import Settings
from backend.errors import InsufficientDataError, UnknownGameError
from backend.games import GAME_CONFIG
from backend.storage import load_data


def draws_for(game_type: str, count: int, seed: int = 0) -> list[list[Any]]:
    return [r["numbers"] for r in synthetic_records(game_type, count, seed)]


def assert_valid_numbers(pred: dict[str, Any], n: int, max_number: int) -> None:
    nums = pred["numbers"]
    assert len(nums) == n
    assert len(set(nums)) == n, "numbers must be unique"
    assert nums == sorted(nums)
    assert all(isinstance(x, int) and 1 <= x <= max_number for x in nums)
    assert 0 <= pred["confidence"] <= 100


# ----------------------------------------------------------------------------- statistical
@pytest.mark.parametrize(("game_type", "pick"), [("power655", 6), ("mega645", 6), ("keno", 10), ("power535", 5), ("bingo18", 3)])
def test_statistical_predictions_respect_game_rules(game_type: str, pick: int) -> None:
    max_number = GAME_CONFIG[game_type]["max_number"]
    predictor = StatisticalPredictor(max_number, np.random.default_rng(0))
    preds = predictor.predict(draws_for(game_type, 120), pick, 10)  # cycles through every strategy twice
    assert len(preds) == 10
    for pred in preds:
        assert_valid_numbers(pred, pick, max_number)
        assert pred["method"] == "Statistical Analysis"


def test_statistical_confidence_is_data_derived_not_random() -> None:
    draws = draws_for("mega645", 200)
    analysis = StatisticalPredictor(45).analyze(draws)
    for pred in StatisticalPredictor(45, np.random.default_rng(5)).predict_from_analysis(analysis, 6, 5):
        expected = np.mean([analysis["frequency"][n]["percentage"] for n in pred["numbers"]])
        assert pred["confidence"] == round(float(expected), 1)


def test_predict_from_analysis_accepts_json_string_keys() -> None:
    analysis = StatisticalPredictor(45).analyze(draws_for("mega645", 60))
    json_like = {**analysis, "frequency": {str(k): v for k, v in analysis["frequency"].items()}}
    preds = StatisticalPredictor(45, np.random.default_rng(1)).predict_from_analysis(json_like, 6, 2)
    assert all(p["confidence"] > 0 for p in preds)


def test_pick_larger_than_universe_is_capped() -> None:
    preds = StatisticalPredictor(6, np.random.default_rng(0)).predict([[1, 2, 3]] * 30, n_numbers=10, n_predictions=5)
    for pred in preds:
        assert_valid_numbers(pred, 6, 6)


def test_analyze_empty_history_raises() -> None:
    with pytest.raises(InsufficientDataError):
        StatisticalPredictor(45).analyze([])


def test_analysis_contents() -> None:
    draws = [[1, 2, 3, 4, 5, 6]] * 10 + [[40, 41, 42, 43, 44, 45]] * 25
    analysis = StatisticalPredictor(45).analyze(draws)
    assert analysis["frequency"][1] == {"count": 10, "percentage": round(10 / 35 * 100, 2)}
    assert analysis["hot_numbers"][:6] == [40, 41, 42, 43, 44, 45]
    assert 1 in analysis["overdue_numbers"]  # not in the last 20 draws
    assert analysis["pairs"][0] == {"pair": [40, 41], "count": 25}
    assert analysis["sum_range"]["max"] == 255
    assert analysis["decade_distribution"]["41-45"] == 125
    assert set(analysis["odd_even"]) == {"3"}


def test_rolling_statistics_matches_full_analysis() -> None:
    """The O(n) backtest must see exactly what the full re-analysis would."""
    draws = draws_for("keno", 300, seed=3)
    rolling = RollingStatistics(80)
    full = StatisticalPredictor(80)
    for i, draw in enumerate(draws, start=1):
        rolling.update(draw)
        if i in (1, 19, 20, 21, 150, 300):
            expected = full.analyze(draws[:i])
            got = rolling.analysis()
            for key in ("frequency", "hot_numbers", "cold_numbers", "overdue_numbers", "pairs"):
                assert got[key] == expected[key], (key, i)


def test_rolling_statistics_requires_data() -> None:
    with pytest.raises(InsufficientDataError):
        RollingStatistics(45).analysis()


def test_seeded_runs_are_reproducible() -> None:
    draws = draws_for("power655", 100)

    def run(seed: int) -> list[dict[str, Any]]:
        return StatisticalPredictor(55, make_rng(seed)).predict(draws, 6, 5)

    assert run(42) == run(42)
    assert run(42) != run(43)


# ----------------------------------------------------------------------------- digit games
def test_digit_predictor_outputs_valid_numbers() -> None:
    draws = draws_for("max3dplus", 100)
    preds = DigitPredictor(999, 6, np.random.default_rng(0)).predict(draws, 4)
    assert len(preds) == 4
    for pred in preds:
        assert len(pred["numbers"]) == 6
        assert all(len(n) == 3 and n.isdigit() for n in pred["numbers"])
        assert 0 < pred["confidence"] <= 100


def test_digit_analysis_ignores_garbage_and_pads() -> None:
    analysis = DigitPredictor(999, 3).analyze([["7", "abc", "1234", "015"]])
    assert [x["number"] for x in analysis["top_numbers"]] == ["007", "015"]
    assert analysis["digit_frequency"]["0"] == {"0": 2}


def test_digit_analysis_without_valid_numbers_raises() -> None:
    with pytest.raises(InsufficientDataError):
        DigitPredictor(999, 3).analyze([["x"], []])


# ----------------------------------------------------------------------------- ML / LSTM
def test_ml_prediction_uses_latest_window_including_last_draw() -> None:
    draws = draws_for("mega645", 60)
    ml = MLPredictor(45, np.random.default_rng(0))
    assert ml.train(draws)
    captured: list[list[list[int]]] = []
    original = ml.window_features
    ml.window_features = lambda recent: captured.append(list(recent)) or original(recent)  # type: ignore[method-assign]
    preds = ml.predict(draws, 6, 2)
    assert captured == [draws[-10:]], "prediction must be based on the newest window only"
    for pred in preds:
        assert_valid_numbers(pred, 6, 45)


def test_ml_untrained_or_short_history_returns_nothing() -> None:
    ml = MLPredictor(45)
    assert ml.predict(draws_for("mega645", 30)) == []
    assert not ml.train(draws_for("mega645", 15))


def test_window_features_shape_and_values() -> None:
    ml = MLPredictor(10)
    feats = ml.window_features([[1, 2, 3]] * 9 + [[4, 5, 6]])
    assert len(feats) == 10 + 10 + 2 + 3
    assert feats[0] == 0.9  # number 1 in 9 of 10 draws
    assert feats[10] == 0.1  # gap for number 1 = 1 draw ago


def test_lstm_trains_and_predicts() -> None:
    draws = draws_for("power655", 60)
    lstm = LSTMPredictor(55, seq_length=10, rng=make_rng(0))
    assert lstm.predict(draws) == []  # untrained
    assert lstm.train(draws, epochs=2)
    preds = lstm.predict(draws, 6, 3)
    assert len(preds) == 3
    for pred in preds:
        assert_valid_numbers(pred, 6, 55)
        assert pred["method"] == "LSTM Neural Network"


def test_lstm_short_history_is_padded_and_too_short_to_train() -> None:
    lstm = LSTMPredictor(45, seq_length=20)
    assert not lstm.train(draws_for("mega645", 25))
    x, y = lstm.prepare_data(draws_for("mega645", 5))
    assert x.shape == (0, 20, 45) and y.shape == (0, 45)


# ----------------------------------------------------------------------------- ensemble
def test_unknown_game_is_rejected(settings: Settings) -> None:
    with pytest.raises(UnknownGameError):
        EnsemblePredictor("../../etc/passwd", settings)


def test_load_data_filters_corrupt_records(settings: Settings, write_game: Callable[..., Any]) -> None:
    from backend.storage import write_json_atomic

    write_json_atomic(
        settings.data_dir / "mega645.json",
        [
            {"numbers": [1, 2, 3, 4, 5, 6]},
            {"numbers": [0, 99, "x", True]},
            {"numbers": []},
            "junk",
            {"nope": 1},
            {"numbers": [7, 50]},
        ],
    )
    assert EnsemblePredictor("mega645", settings).load_data() == [[1, 2, 3, 4, 5, 6], [7]]


def test_train_status_none_and_limited(settings: Settings, write_game: Callable[..., Any]) -> None:
    assert EnsemblePredictor("mega645", settings).train_all() == "none"
    assert EnsemblePredictor("mega645", settings).predict() == {"predictions": {}, "analysis": {}}
    write_game("mega645", 10)
    ensemble = EnsemblePredictor("mega645", settings)
    assert ensemble.train_all() == "limited"
    result = ensemble.predict(limited=True)
    assert result["limited_data"] is True
    for pred in result["predictions"]["ensemble"]:
        assert_valid_numbers(pred, 6, 45)
        assert pred["confidence"] == round(100 * 6 / 45, 1)


def test_limited_digit_game_random_predictions(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("max3d", 5)
    result = EnsemblePredictor("max3d", settings).predict(limited=True)
    for pred in result["predictions"]["ensemble"]:
        assert all(len(n) == 3 and n.isdigit() for n in pred["numbers"])


@pytest.mark.slow
def test_full_pipeline_trains_every_game(settings: Settings, write_game: Callable[..., Any]) -> None:
    for game_type in GAME_CONFIG:
        write_game(game_type, 70, seed=len(game_type))
    results = train_and_predict_all(settings)
    assert set(results) == set(GAME_CONFIG)
    stored = load_data(settings.data_dir, "predictions.json")
    assert set(stored) == set(GAME_CONFIG)
    keno = results["keno"]["predictions"]
    assert set(keno) == {"ensemble", "lstm", "ml", "statistical"}
    for pred in keno["ensemble"]:
        assert_valid_numbers(pred, 10, 80)
        assert pred["confidence"] <= ai_engine.MAX_ENSEMBLE_CONFIDENCE
    assert results["max3d"]["predictions"]["digit_ai"]
    for game_type in GAME_CONFIG:
        assert load_data(settings.data_dir, f"{game_type}_analysis.json")


def test_ensemble_vote_with_no_model_output_still_valid(settings: Settings) -> None:
    ensemble = EnsemblePredictor("mega645", settings, np.random.default_rng(0))
    preds = ensemble._ensemble_vote([], [], [], 3, 6)
    for pred in preds:
        assert_valid_numbers(pred, 6, 45)
        assert pred["confidence"] == 0


def test_random_module_not_used_for_predictions() -> None:
    """Global RNG state must not influence seeded predictions (no hidden np.random.* calls)."""
    draws = draws_for("mega645", 80)
    np.random.seed(1)
    random.seed(1)
    first = StatisticalPredictor(45, make_rng(9)).predict(draws, 6, 5)
    np.random.seed(2)
    random.seed(2)
    assert StatisticalPredictor(45, make_rng(9)).predict(draws, 6, 5) == first
