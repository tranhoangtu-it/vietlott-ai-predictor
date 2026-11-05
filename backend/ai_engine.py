"""Vietlott AI prediction engine.

Combines an LSTM network, Random Forest + Gradient Boosting, frequency statistics and a
digit-pattern model into an ensemble. Lottery draws are random: these models are for
education/research only and cannot predict outcomes.

Design notes:
* Every predictor takes an injectable ``numpy.random.Generator`` so runs are reproducible
  when ``VIETLOTT_SEED`` is set.
* ``confidence`` is always derived from data: for model-based methods it is the mean
  predicted probability of the chosen numbers; for statistical/digit methods it is the mean
  historical hit rate of the chosen numbers/digits. All values are percentages.
"""

from __future__ import annotations

import logging
from collections import Counter, deque
from collections.abc import Callable, Sequence
from datetime import datetime
from itertools import pairwise
from typing import Any, Literal

import numpy as np
import torch
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from torch import nn

from backend.config import Settings, load_settings
from backend.errors import InsufficientDataError
from backend.games import GAME_CONFIG, number_range, player_pick_count, validate_game_type
from backend.storage import load_data, save_data

logger = logging.getLogger(__name__)

Draw = list[int]
DigitDraw = list[str]
Prediction = dict[str, Any]
TrainStatus = Literal["full", "limited", "none"]

MIN_TRAIN_DRAWS = 30
RECENT_WINDOW = 20
TOP_PAIRS = 20
MAX_ENSEMBLE_CONFIDENCE = 60.0
BINGO_MAX_TRAIN_DRAWS = 5000


def make_rng(seed: int | None) -> np.random.Generator:
    """Create a NumPy generator and seed torch so the whole pipeline is reproducible."""
    if seed is not None:
        torch.manual_seed(seed)
    return np.random.default_rng(seed)


def _multi_hot(draw: Sequence[int], max_number: int) -> np.ndarray:
    vec = np.zeros(max_number, dtype=np.float32)
    for num in draw:
        if 1 <= num <= max_number:
            vec[num - 1] = 1.0
    return vec


def _pick_top(
    probs: np.ndarray,
    n_numbers: int,
    n_predictions: int,
    *,
    noise_scale: float,
    method: str,
    rng: np.random.Generator,
) -> list[Prediction]:
    """Sample ``n_numbers`` from the top ``2*n_numbers`` of noisy ``probs`` per prediction."""
    size = len(probs)
    n_numbers = min(n_numbers, size)
    predictions = []
    for i in range(n_predictions):
        adj = np.clip(probs + rng.normal(0, noise_scale * (i + 1), size), 0, 1)
        top = np.argsort(adj)[-min(n_numbers * 2, size) :]
        sel = rng.choice(top, size=n_numbers, replace=False)
        predictions.append(
            {
                "numbers": sorted(int(x) + 1 for x in sel),
                "confidence": round(float(np.mean(probs[sel])) * 100, 1),
                "method": method,
            }
        )
    return predictions


# ============================================================
# 1. LSTM Neural Network
# ============================================================
class LSTMLotteryModel(nn.Module):
    def __init__(self, input_size: int, hidden_size: int = 128, num_layers: int = 2, output_size: int = 55) -> None:
        super().__init__()
        self.lstm = nn.LSTM(input_size=input_size, hidden_size=hidden_size, num_layers=num_layers, batch_first=True, dropout=0.2)
        self.fc1 = nn.Linear(hidden_size, 64)
        self.relu = nn.ReLU()
        self.dropout = nn.Dropout(0.3)
        self.fc2 = nn.Linear(64, output_size)
        self.sigmoid = nn.Sigmoid()

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out, _ = self.lstm(x)
        out = self.fc2(self.dropout(self.relu(self.fc1(out[:, -1, :]))))
        return self.sigmoid(out)


class LSTMPredictor:
    METHOD = "LSTM Neural Network"

    def __init__(self, max_number: int, seq_length: int = 20, rng: np.random.Generator | None = None) -> None:
        self.max_number = max_number
        self.seq_length = seq_length
        self.rng = rng or np.random.default_rng()
        self.model: LSTMLotteryModel | None = None

    def prepare_data(self, draws: Sequence[Draw]) -> tuple[np.ndarray, np.ndarray]:
        matrix = np.array([_multi_hot(d, self.max_number) for d in draws], dtype=np.float32)
        n_samples = len(matrix) - self.seq_length
        if n_samples <= 0:
            empty = np.zeros((0, self.seq_length, self.max_number), dtype=np.float32)
            return empty, np.zeros((0, self.max_number), dtype=np.float32)
        x = np.stack([matrix[i : i + self.seq_length] for i in range(n_samples)])
        y = matrix[self.seq_length :]
        return x, y

    def train(self, draws: Sequence[Draw], epochs: int = 30, lr: float = 0.001, batch_size: int = 64) -> bool:
        """Train the network; returns ``False`` when there is not enough data."""
        if len(draws) < self.seq_length + 10:
            return False
        x, y = self.prepare_data(draws)
        x_t = torch.from_numpy(x)
        y_t = torch.from_numpy(y)

        self.model = LSTMLotteryModel(self.max_number, 128, 2, self.max_number)
        criterion = nn.BCELoss()
        optimizer = torch.optim.Adam(self.model.parameters(), lr=lr)

        self.model.train()
        for epoch in range(epochs):
            total_loss, n_batches = 0.0, 0
            idx = torch.randperm(len(x_t))
            for i in range(0, len(x_t), batch_size):
                batch = idx[i : i + batch_size]
                optimizer.zero_grad()
                loss = criterion(self.model(x_t[batch]), y_t[batch])
                loss.backward()
                optimizer.step()
                total_loss += loss.item()
                n_batches += 1
            if (epoch + 1) % 10 == 0:
                logger.info("lstm epoch", extra={"epoch": epoch + 1, "epochs": epochs, "loss": round(total_loss / n_batches, 4)})
        return True

    def predict(self, draws: Sequence[Draw], n_numbers: int = 6, n_predictions: int = 5) -> list[Prediction]:
        if self.model is None or not draws:
            return []
        self.model.eval()
        seq = [_multi_hot(d, self.max_number) for d in draws[-self.seq_length :]]
        padding = [np.zeros(self.max_number, dtype=np.float32)] * (self.seq_length - len(seq))
        batch = torch.from_numpy(np.array([padding + seq], dtype=np.float32))
        with torch.no_grad():
            probs = self.model(batch).numpy()[0]
        return _pick_top(probs, n_numbers, n_predictions, noise_scale=0.05, method=self.METHOD, rng=self.rng)


# ============================================================
# 2. Random Forest + Gradient Boosting
# ============================================================
class MLPredictor:
    METHOD = "Random Forest + Gradient Boosting"
    WINDOW = 10
    MIN_POSITIVE_LABELS = 5

    def __init__(self, max_number: int, rng: np.random.Generator | None = None) -> None:
        self.max_number = max_number
        self.rng = rng or np.random.default_rng()
        self.rf_models: dict[int, RandomForestClassifier] = {}
        self.gb_models: dict[int, GradientBoostingClassifier] = {}

    def window_features(self, recent: Sequence[Draw]) -> list[float]:
        """Feature vector describing a window of consecutive draws."""
        window = len(recent)
        freq = Counter(n for d in recent for n in d)
        features = [freq.get(n, 0) / window for n in range(1, self.max_number + 1)]

        for n in range(1, self.max_number + 1):
            gap = next((j for j, d in enumerate(reversed(recent)) if n in d), window)
            features.append(gap / window)

        sums = [sum(d) for d in recent]
        features.extend([float(np.mean(sums)), float(np.std(sums))])

        def consecutive(draw: Sequence[int]) -> int:
            ordered = sorted(draw)
            return sum(1 for a, b in pairwise(ordered) if b - a == 1)

        half = self.max_number // 2
        features.append(float(np.mean([consecutive(d) for d in recent])))
        features.append(float(np.mean([sum(1 for n in d if n % 2 == 1) / len(d) for d in recent])))
        features.append(float(np.mean([sum(1 for n in d if n > half) / len(d) for d in recent])))
        return features

    def extract_features(self, draws: Sequence[Draw]) -> tuple[np.ndarray, np.ndarray]:
        """Training matrix: features of each window and the multi-hot draw that followed it."""
        features, labels = [], []
        for i in range(self.WINDOW, len(draws)):
            features.append(self.window_features(draws[i - self.WINDOW : i]))
            labels.append(_multi_hot(draws[i], self.max_number))
        return np.array(features), np.array(labels)

    def train(self, draws: Sequence[Draw]) -> bool:
        x, y = self.extract_features(draws)
        if len(x) < 10:
            return False
        self.rf_models, self.gb_models = {}, {}
        for idx in range(self.max_number):
            ys = y[:, idx]
            # Need both classes with a minimum of positives for a meaningful classifier.
            if ys.sum() > self.MIN_POSITIVE_LABELS and ys.sum() < len(ys):
                rf = RandomForestClassifier(n_estimators=100, max_depth=10, random_state=42, n_jobs=-1)
                rf.fit(x, ys)
                self.rf_models[idx] = rf
                gb = GradientBoostingClassifier(n_estimators=50, max_depth=5, random_state=42)
                gb.fit(x, ys)
                self.gb_models[idx] = gb
        logger.info("ml models trained", extra={"numbers_modelled": len(self.rf_models)})
        return bool(self.rf_models)

    def predict(self, draws: Sequence[Draw], n_numbers: int = 6, n_predictions: int = 5) -> list[Prediction]:
        if not self.rf_models or len(draws) < self.WINDOW:
            return []
        # Features of the most recent window (including the latest draw) predict the next draw.
        last = np.array([self.window_features(draws[-self.WINDOW :])])
        rf_p = np.zeros(self.max_number)
        gb_p = np.zeros(self.max_number)
        for idx, model in self.rf_models.items():
            rf_p[idx] = model.predict_proba(last)[0][1]
        for idx, model in self.gb_models.items():
            gb_p[idx] = model.predict_proba(last)[0][1]
        combined = 0.6 * rf_p + 0.4 * gb_p
        return _pick_top(combined, n_numbers, n_predictions, noise_scale=0.03, method=self.METHOD, rng=self.rng)


# ============================================================
# 3. Statistical Analysis
# ============================================================
def _hot_cold(freq: Counter[int], max_number: int) -> tuple[list[int], list[int]]:
    sorted_freq = sorted(freq.items(), key=lambda x: x[1], reverse=True)
    top_n = max(int(max_number * 0.2), 6)
    return [n for n, _ in sorted_freq[:top_n]], [n for n, _ in sorted_freq[-top_n:]]


def _frequency_table(freq: Counter[int], total: int, max_number: int) -> dict[int, dict[str, float]]:
    return {n: {"count": freq.get(n, 0), "percentage": round(freq.get(n, 0) / total * 100, 2)} for n in range(1, max_number + 1)}


def _pairs(draw: Sequence[int]) -> list[tuple[int, int]]:
    ordered = sorted(draw)
    return [(ordered[i], ordered[j]) for i in range(len(ordered)) for j in range(i + 1, len(ordered))]


class StatisticalPredictor:
    METHOD = "Statistical Analysis"

    def __init__(self, max_number: int, rng: np.random.Generator | None = None) -> None:
        self.max_number = max_number
        self.rng = rng or np.random.default_rng()

    def analyze(self, draws: Sequence[Draw]) -> dict[str, Any]:
        if not draws:
            raise InsufficientDataError("cannot analyse an empty draw history")
        freq: Counter[int] = Counter(n for d in draws for n in d)
        total = len(draws)
        hot, cold = _hot_cold(freq, self.max_number)
        recent_set = {n for d in draws[-RECENT_WINDOW:] for n in d}
        pair_counter: Counter[tuple[int, int]] = Counter(p for d in draws for p in _pairs(d))

        sums = [sum(d) for d in draws]
        odd_counter = Counter(sum(1 for n in d if n % 2 == 1) for d in draws)
        decades: dict[str, int] = {}
        for n in range(1, self.max_number + 1):
            start = (n - 1) // 10 * 10 + 1
            label = f"{start}-{min(start + 9, self.max_number)}"
            decades[label] = decades.get(label, 0) + freq.get(n, 0)

        return {
            "frequency": _frequency_table(freq, total, self.max_number),
            "hot_numbers": hot,
            "cold_numbers": cold,
            "overdue_numbers": [n for n in range(1, self.max_number + 1) if n not in recent_set],
            "pairs": [{"pair": list(p), "count": c} for p, c in pair_counter.most_common(TOP_PAIRS)],
            "sum_range": {
                "mean": round(float(np.mean(sums)), 1),
                "std": round(float(np.std(sums)), 1),
                "min": int(min(sums)),
                "max": int(max(sums)),
                "median": round(float(np.median(sums)), 1),
            },
            "odd_even": {str(k): round(v / total * 100, 1) for k, v in sorted(odd_counter.items())},
            "decade_distribution": decades,
        }

    def predict(self, draws: Sequence[Draw], n_numbers: int = 6, n_predictions: int = 5) -> list[Prediction]:
        return self.predict_from_analysis(self.analyze(draws), n_numbers, n_predictions)

    def _strategies(self, analysis: dict[str, Any], n: int) -> list[Callable[[], set[int]]]:
        rng = self.rng
        hot: list[int] = analysis["hot_numbers"]
        overdue: list[int] = analysis["overdue_numbers"]
        pairs: list[dict[str, Any]] = analysis["pairs"]
        universe = np.arange(1, self.max_number + 1)
        odds, evens = universe[universe % 2 == 1], universe[universe % 2 == 0]

        def choose(pool: Sequence[int] | np.ndarray, k: int) -> set[int]:
            k = min(k, len(pool))
            return {int(x) for x in rng.choice(pool, size=k, replace=False)} if k > 0 else set()

        return [
            lambda: choose(hot[: n * 2], n),
            lambda: choose(hot[:15], n // 2 + 1) | choose(overdue[:15], n // 2),
            lambda: choose(odds, (n + 1) // 2) | choose(evens, n // 2),
            lambda: choose(universe, n),
            lambda: {int(x) for x in pairs[int(rng.integers(0, min(5, len(pairs))))]["pair"]} if pairs else set(),
        ]

    def predict_from_analysis(self, analysis: dict[str, Any], n_numbers: int = 6, n_predictions: int = 5) -> list[Prediction]:
        """Generate predictions from a pre-computed analysis (hot/cold/overdue/pairs/frequency)."""
        n_numbers = min(n_numbers, self.max_number)
        strategies = self._strategies(analysis, n_numbers)
        # Keys are ints in memory but strings once the analysis went through JSON.
        frequency = {int(k): v for k, v in analysis["frequency"].items()}
        predictions = []
        for i in range(n_predictions):
            selected = list(strategies[i % len(strategies)]())[:n_numbers]
            missing = [n for n in range(1, self.max_number + 1) if n not in selected]
            if len(selected) < n_numbers:
                fill = self.rng.choice(missing, size=n_numbers - len(selected), replace=False)
                selected.extend(int(x) for x in fill)
            numbers = sorted(int(x) for x in selected)
            hit_rates = [frequency.get(n, {}).get("percentage", 0.0) for n in numbers]
            predictions.append({"numbers": numbers, "confidence": round(float(np.mean(hit_rates)), 1), "method": self.METHOD})
        return predictions


class RollingStatistics:
    """Incrementally maintained subset of :meth:`StatisticalPredictor.analyze`.

    Produces exactly the fields :meth:`StatisticalPredictor.predict_from_analysis` needs, in
    O(draw size²) per update instead of re-scanning the whole history, which turns the
    backtest from O(n²) into O(n).
    """

    def __init__(self, max_number: int) -> None:
        self.max_number = max_number
        self.total = 0
        self._freq: Counter[int] = Counter()
        self._pairs: Counter[tuple[int, int]] = Counter()
        self._recent: deque[Draw] = deque(maxlen=RECENT_WINDOW)

    def update(self, draw: Draw) -> None:
        self.total += 1
        self._freq.update(draw)
        self._pairs.update(_pairs(draw))
        self._recent.append(draw)

    def analysis(self) -> dict[str, Any]:
        if self.total == 0:
            raise InsufficientDataError("no draws observed yet")
        hot, cold = _hot_cold(self._freq, self.max_number)
        recent_set = {n for d in self._recent for n in d}
        return {
            "frequency": _frequency_table(self._freq, self.total, self.max_number),
            "hot_numbers": hot,
            "cold_numbers": cold,
            "overdue_numbers": [n for n in range(1, self.max_number + 1) if n not in recent_set],
            "pairs": [{"pair": list(p), "count": c} for p, c in self._pairs.most_common(TOP_PAIRS)],
        }


# ============================================================
# 4. Digit-game Predictor (Max 3D, 3D+)
# ============================================================
class DigitPredictor:
    METHOD = "Digit Pattern AI"

    def __init__(self, max_val: int, pick_count: int, rng: np.random.Generator | None = None) -> None:
        self.max_val = max_val
        self.pick_count = pick_count
        self.digits = len(str(max_val))
        self.rng = rng or np.random.default_rng()

    def _normalise(self, value: object) -> str | None:
        text = str(value).zfill(self.digits)
        return text if len(text) == self.digits and text.isdigit() else None

    def analyze(self, draws: Sequence[DigitDraw]) -> dict[str, Any]:
        all_nums = [s for d in draws for n in d if (s := self._normalise(n)) is not None]
        if not all_nums:
            raise InsufficientDataError("no valid digit numbers to analyse")
        digit_freq: dict[int, Counter[str]] = {pos: Counter() for pos in range(self.digits)}
        for num in all_nums:
            for pos, ch in enumerate(num):
                digit_freq[pos][ch] += 1
        digit_sums = [sum(int(c) for c in num) for num in all_nums]
        return {
            "digit_frequency": {str(k): dict(v.most_common()) for k, v in digit_freq.items()},
            "top_numbers": [{"number": n, "count": c} for n, c in Counter(all_nums).most_common(20)],
            "last_digit_freq": dict(Counter(n[-1] for n in all_nums).most_common()),
            "digit_sum": {"mean": round(float(np.mean(digit_sums)), 1), "std": round(float(np.std(digit_sums)), 1)},
            "total_draws": len(draws),
        }

    def predict(self, draws: Sequence[DigitDraw], n_predictions: int = 5) -> list[Prediction]:
        return self.predict_from_analysis(self.analyze(draws), n_predictions)

    def predict_from_analysis(self, analysis: dict[str, Any], n_predictions: int = 5) -> list[Prediction]:
        """Generate predictions from a pre-computed (possibly cached) digit analysis."""
        position_probs: list[tuple[list[str], np.ndarray]] = []
        for pos in range(self.digits):
            freq: dict[str, int] = analysis["digit_frequency"][str(pos)]
            values = list(freq)
            counts = np.array([freq[v] for v in values], dtype=float)
            position_probs.append((values, counts / counts.sum()))

        predictions = []
        for i in range(n_predictions):
            nums, hit_rates = [], []
            for _ in range(self.pick_count):
                chars = []
                for values, base in position_probs:
                    # Noise keeps the predictions varied; scale grows with the prediction index.
                    probs = base + self.rng.uniform(0, 0.05 * (i + 1), len(base))
                    probs = probs / probs.sum()
                    choice = int(self.rng.choice(len(values), p=probs))
                    chars.append(values[choice])
                    hit_rates.append(float(base[choice]))
                nums.append("".join(chars))
            predictions.append({"numbers": nums, "confidence": round(float(np.mean(hit_rates)) * 100, 1), "method": self.METHOD})
        return predictions


# ============================================================
# 5. Ensemble Predictor
# ============================================================
class EnsemblePredictor:
    METHOD = "Ensemble (LSTM + RF + GB + Statistical)"

    def __init__(
        self, game_type: str = "power655", settings: Settings | None = None, rng: np.random.Generator | None = None
    ) -> None:
        self.game_type = validate_game_type(game_type)
        self.settings = settings or load_settings()
        self.rng = rng or make_rng(self.settings.seed)
        cfg = GAME_CONFIG[game_type]
        self.is_digit_game: bool = bool(cfg["digit_game"])
        self.pick_count: int = int(cfg["pick_count"])
        self.max_number: int = int(cfg["max_number"]) if self.is_digit_game else number_range(game_type)[1]
        self.player_pick = player_pick_count(game_type)

        self.digit_predictor = DigitPredictor(self.max_number, self.pick_count, self.rng) if self.is_digit_game else None
        self.lstm_predictor = None if self.is_digit_game else LSTMPredictor(self.max_number, rng=self.rng)
        self.ml_predictor = None if self.is_digit_game else MLPredictor(self.max_number, rng=self.rng)
        self.stat_predictor = None if self.is_digit_game else StatisticalPredictor(self.max_number, rng=self.rng)

    def load_data(self) -> list[Any]:
        """Load validated draws: lists of ints (number games) or digit strings (digit games)."""
        data = load_data(self.settings.data_dir, f"{self.game_type}.json")
        if not isinstance(data, list):
            return []
        draws: list[Any] = []
        for item in data:
            nums = item.get("numbers") if isinstance(item, dict) else None
            if not isinstance(nums, list) or not nums:
                continue
            if self.is_digit_game:
                draws.append([str(n) for n in nums])
                continue
            ints = [n for n in nums if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= self.max_number]
            if ints:
                draws.append(ints)
        return draws

    def _save_analysis(self, analysis: dict[str, Any]) -> None:
        save_data(self.settings.data_dir, f"{self.game_type}_analysis.json", analysis)

    def train_all(self) -> TrainStatus:
        """Train models; ``limited`` = some data but too little to train, ``none`` = no data."""
        draws = self.load_data()
        if len(draws) < MIN_TRAIN_DRAWS:
            if draws:
                logger.warning("limited data, random predictions only", extra={"game": self.game_type, "draws": len(draws)})
                return "limited"
            logger.warning("no data for game", extra={"game": self.game_type})
            return "none"

        logger.info("training game", extra={"game": self.game_type, "draws": len(draws)})
        if self.digit_predictor is not None:
            self._save_analysis(self.digit_predictor.analyze(draws))
            return "full"

        assert self.lstm_predictor and self.ml_predictor and self.stat_predictor  # number games
        max_train = BINGO_MAX_TRAIN_DRAWS if self.game_type == "bingo18" else self.settings.max_train_draws
        train_draws = draws[-max_train:]
        self.lstm_predictor.train(train_draws, epochs=self.settings.lstm_epochs)
        self.ml_predictor.train(train_draws)
        self._save_analysis(self.stat_predictor.analyze(draws))
        return "full"

    def _random_predictions(self, n_predictions: int) -> list[Prediction]:
        preds = []
        for _ in range(n_predictions):
            if self.is_digit_game:
                width = len(str(self.max_number))
                nums: list[Any] = [
                    str(int(self.rng.integers(0, self.max_number + 1))).zfill(width) for _ in range(self.pick_count)
                ]
                confidence = 100 / (self.max_number + 1)
            else:
                k = min(self.player_pick, self.max_number)
                nums = sorted(int(x) for x in self.rng.choice(np.arange(1, self.max_number + 1), size=k, replace=False))
                confidence = 100 * k / self.max_number
            preds.append({"numbers": nums, "confidence": round(confidence, 1), "method": "Random (insufficient data)"})
        return preds

    def predict(self, n_predictions: int = 5, limited: bool = False) -> dict[str, Any]:
        draws = self.load_data()
        if not draws:
            return {"predictions": {}, "analysis": {}}
        base = {
            "game_type": self.game_type,
            "total_draws": len(draws),
            "last_draw": draws[-1],
            "recent_draws": draws[-10:],
            "generated_at": datetime.now().isoformat(),
        }
        if limited:
            return {
                **base,
                "limited_data": True,
                "predictions": {"ensemble": self._random_predictions(n_predictions)},
                "analysis": {},
            }

        if self.digit_predictor is not None:
            digit_preds = self.digit_predictor.predict(draws, n_predictions)
            return {
                **base,
                "predictions": {"digit_ai": digit_preds, "ensemble": digit_preds},
                "analysis": self.digit_predictor.analyze(draws),
            }

        assert self.lstm_predictor and self.ml_predictor and self.stat_predictor  # number games
        pick = self.player_pick
        lstm_preds = self.lstm_predictor.predict(draws, pick, 3)
        ml_preds = self.ml_predictor.predict(draws, pick, 3)
        analysis = self.stat_predictor.analyze(draws)
        stat_preds = self.stat_predictor.predict_from_analysis(analysis, pick, 3)
        return {
            **base,
            "predictions": {
                "ensemble": self._ensemble_vote(lstm_preds, ml_preds, stat_preds, n_predictions, pick),
                "lstm": lstm_preds,
                "ml": ml_preds,
                "statistical": stat_preds,
            },
            "analysis": analysis,
        }

    def _ensemble_vote(
        self,
        lstm_preds: list[Prediction],
        ml_preds: list[Prediction],
        stat_preds: list[Prediction],
        n_predictions: int,
        pick: int,
    ) -> list[Prediction]:
        mn = self.max_number
        scores = np.zeros(mn)
        weights = {"lstm": 0.4, "ml": 0.35, "stat": 0.25}
        for preds, key in ((lstm_preds, "lstm"), (ml_preds, "ml"), (stat_preds, "stat")):
            for p in preds:
                for num in p["numbers"]:
                    if 1 <= num <= mn:
                        scores[num - 1] += weights[key]
        if scores.max() > 0:
            scores /= scores.max()

        pick = min(pick, mn)
        predictions = []
        for i in range(n_predictions):
            adj = np.clip(scores + self.rng.normal(0, 0.1 * (i + 1), mn), 0, 1)
            top = np.argsort(adj)[-min(pick * 2, mn) :]
            sel = self.rng.choice(top, size=pick, replace=False)
            predictions.append(
                {
                    "numbers": sorted(int(x) + 1 for x in sel),
                    "confidence": round(min(float(np.mean(scores[sel])) * 100, MAX_ENSEMBLE_CONFIDENCE), 1),
                    "method": self.METHOD,
                }
            )
        return predictions


# ============================================================
# Main Pipeline
# ============================================================
def train_and_predict_all(settings: Settings | None = None) -> dict[str, Any]:
    """Train every game and write ``predictions.json``; returns predictions per game."""
    settings = settings or load_settings()
    rng = make_rng(settings.seed)
    results: dict[str, Any] = {}
    for game_type in GAME_CONFIG:
        ensemble = EnsemblePredictor(game_type, settings, rng)
        status = ensemble.train_all()
        if status == "limited":
            results[game_type] = ensemble.predict(limited=True)
        elif status == "full":
            results[game_type] = ensemble.predict()
    save_data(settings.data_dir, "predictions.json", results)
    logger.info("predictions saved", extra={"games": len(results)})
    return results


if __name__ == "__main__":
    from backend.logging_setup import configure_logging

    _settings = load_settings()
    configure_logging(_settings.log_level, _settings.log_format)
    train_and_predict_all(_settings)
