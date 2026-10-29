"""
Model evaluation on real draw history - walk-forward backtest of every prediction
strategy, z-test of mean matches against the hypergeometric expectation, an
out-of-sample check of "pick the best strategy", and randomness tests of the
draws themselves.

The statistics core is stdlib-only; ML strategies import ai_engine lazily.
Run: python backend/model_evaluation.py [--game power655] [--no-ml]
"""
import math
import random
from collections import Counter

# pool = numbers in the drum, drawn = main numbers drawn, pick = numbers on a ticket
GAME_SPECS = {
    'power655': {'pool': 55, 'drawn': 6, 'pick': 6},
    'mega645': {'pool': 45, 'drawn': 6, 'pick': 6},
    'power535': {'pool': 35, 'drawn': 5, 'pick': 5},
    'keno': {'pool': 80, 'drawn': 20, 'pick': 10},
}


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
def expected_matches(pool: int, drawn: int, pick: int) -> dict:
    """Mean and variance of matches for a random ticket (hypergeometric)."""
    p = drawn / pool
    mean = pick * p
    var = pick * p * (1 - p) * (pool - pick) / (pool - 1)
    return {'mean': mean, 'var': var}


def _two_sided_p(z: float) -> float:
    return math.erfc(abs(z) / math.sqrt(2))


def skill_test(matches: list, pool: int, drawn: int, pick: int) -> dict:
    """z-test: is the mean number of matches different from pure chance?"""
    n = len(matches)
    theory = expected_matches(pool, drawn, pick)
    mean = sum(matches) / n if n else 0.0
    se = math.sqrt(theory['var'] / n) if n else float('inf')
    z = (mean - theory['mean']) / se if n else 0.0
    return {
        'n': n,
        'mean_matches': round(mean, 4),
        'expected_matches': round(theory['mean'], 4),
        'lift_pct': round((mean / theory['mean'] - 1) * 100, 2),
        'z': round(z, 3),
        'p_value': round(_two_sided_p(z), 4),
    }


def chi_square_uniformity(draws: list, pool: int) -> dict:
    """Are all numbers drawn equally often? Wilson-Hilferty normal approximation."""
    counts = Counter(n for d in draws for n in d)
    total = sum(counts.values())
    expected = total / pool
    chi2 = sum((counts.get(n, 0) - expected) ** 2 / expected for n in range(1, pool + 1))
    df = pool - 1
    z = ((chi2 / df) ** (1 / 3) - (1 - 2 / (9 * df))) / math.sqrt(2 / (9 * df))
    hottest, coldest = max(counts, key=counts.get), min(range(1, pool + 1), key=lambda n: counts.get(n, 0))
    return {
        'chi2': round(chi2, 2), 'df': df, 'p_value': round(0.5 * math.erfc(z / math.sqrt(2)), 4),
        'hottest': {'number': hottest, 'count': counts[hottest]},
        'coldest': {'number': coldest, 'count': counts.get(coldest, 0)},
        'expected_count': round(expected, 1),
    }


def repeat_test(draws: list, pool: int) -> dict:
    """Do numbers from the previous draw reappear more (or less) than chance?"""
    matches = [len(set(prev) & set(cur)) for prev, cur in zip(draws, draws[1:])]
    drawn = len(draws[0])
    return skill_test(matches, pool, drawn, drawn)


# ---------------------------------------------------------------------------
# Strategies: fit(history) then pick(history, k) -> list of k numbers
# ---------------------------------------------------------------------------
class RandomStrategy:
    name = 'random'

    def __init__(self, pool: int, seed: int | str = 0):
        self.pool = pool
        self.rng = random.Random(seed)

    def fit(self, history: list) -> None:
        pass

    def pick(self, history: list, k: int) -> list:
        return sorted(self.rng.sample(range(1, self.pool + 1), k))


class FrequencyStrategy:
    """Most (hot) or least (cold) frequent numbers over the last `window` draws."""

    def __init__(self, pool: int, window: int = 100, hot: bool = True):
        self.pool, self.window, self.hot = pool, window, hot
        self.name = 'hot' if hot else 'cold'

    def fit(self, history: list) -> None:
        pass

    def pick(self, history: list, k: int) -> list:
        counts = Counter(n for d in history[-self.window:] for n in d)
        sign = -1 if self.hot else 1
        ranked = sorted(range(1, self.pool + 1), key=lambda n: (sign * counts.get(n, 0), n))
        return sorted(ranked[:k])


class OverdueStrategy:
    """Numbers with the longest gap since they last appeared."""
    name = 'overdue'

    def __init__(self, pool: int):
        self.pool = pool

    def fit(self, history: list) -> None:
        pass

    def pick(self, history: list, k: int) -> list:
        last_seen = {}
        for i, d in enumerate(history):
            for n in d:
                last_seen[n] = i
        ranked = sorted(range(1, self.pool + 1), key=lambda n: (last_seen.get(n, -1), n))
        return sorted(ranked[:k])


class ModelStrategy:
    """Adapter for the ai_engine predictors (statistical / random_forest / lstm)."""

    def __init__(self, name: str, pool: int, train_window: int = 1000, seed: int = 42):
        self.name, self.pool, self.train_window, self.seed = name, pool, train_window, seed
        self.predictor = None

    def fit(self, history: list) -> None:
        import numpy as np
        import ai_engine
        np.random.seed(self.seed)
        if self.name == 'lstm':
            import torch
            torch.manual_seed(self.seed)
            self.predictor = ai_engine.LSTMPredictor(self.pool)
            self.predictor.train(history[-self.train_window:], epochs=30)
        elif self.name == 'random_forest':
            self.predictor = ai_engine.MLPredictor(self.pool)
            self.predictor.train(history[-self.train_window:])
        else:
            self.predictor = ai_engine.StatisticalPredictor(self.pool)

    def pick(self, history: list, k: int) -> list:
        recent = history[-self.train_window:] if self.name == 'statistical' else history[-60:]
        preds = self.predictor.predict(recent, k, 1)
        return [int(n) for n in preds[0]['numbers']] if preds else []


def build_strategies(pool: int, include_ml: bool) -> list:
    strategies = [RandomStrategy(pool, seed=f'eval-{pool}'), FrequencyStrategy(pool, hot=True),
                  FrequencyStrategy(pool, hot=False), OverdueStrategy(pool)]
    if include_ml:
        strategies += [ModelStrategy('statistical', pool), ModelStrategy('random_forest', pool),
                       ModelStrategy('lstm', pool)]
    return strategies


# ---------------------------------------------------------------------------
# Walk-forward backtest
# ---------------------------------------------------------------------------
def walk_forward(draws: list, strategies: list, pick: int, test_size: int, retrain_every: int) -> dict:
    """For each of the last `test_size` draws, every strategy sees only earlier draws.
    Returns {strategy_name: [matches per test draw]}."""
    start = len(draws) - test_size
    results = {}
    for strategy in strategies:
        matches = []
        for i in range(start, len(draws)):
            history = draws[:i]
            if (i - start) % retrain_every == 0:
                strategy.fit(history)
            ticket = strategy.pick(history, pick)
            matches.append(len(set(ticket) & set(draws[i])))
        results[strategy.name] = matches
    return results


def select_and_validate(per_strategy: dict, pool: int, drawn: int, pick: int) -> dict:
    """Pick the strategy with the best first half, then score it on the unseen second half.
    This is the honest version of 'use the best model'."""
    half = len(next(iter(per_strategy.values()))) // 2
    chosen = max(per_strategy, key=lambda name: (sum(per_strategy[name][:half]), name == 'random'))
    selection = per_strategy[chosen][:half]
    holdout = per_strategy[chosen][half:]
    test = skill_test(holdout, pool, drawn, pick)
    return {
        'chosen': chosen,
        'selection_mean': round(sum(selection) / len(selection), 4) if selection else 0.0,
        'holdout_mean': round(sum(holdout) / len(holdout), 4) if holdout else 0.0,
        'holdout_z': test['z'],
        'holdout_p_value': test['p_value'],
    }


def evaluate_game(game_type: str, draws: list, test_size: int = 300, retrain_every: int = 100,
                  include_ml: bool = True) -> dict:
    """Full evaluation report for one game on its real draw history."""
    spec = GAME_SPECS[game_type]
    pool, drawn, pick = spec['pool'], spec['drawn'], spec['pick']
    draws = [d[:drawn] for d in draws if len(d) >= drawn]
    test_size = min(test_size, len(draws) - 100)

    per_strategy = walk_forward(draws, build_strategies(pool, include_ml), pick, test_size, retrain_every)
    strategies = [{'name': name, **skill_test(m, pool, drawn, pick)} for name, m in per_strategy.items()]
    return {
        'game_type': game_type,
        'total_draws': len(draws),
        'test_draws': test_size,
        'retrain_every': retrain_every,
        'ticket_size': pick,
        'expected_matches': round(expected_matches(pool, drawn, pick)['mean'], 4),
        'strategies': strategies,
        'selection': select_and_validate(per_strategy, pool, drawn, pick),
        'randomness': {
            'uniformity': chi_square_uniformity(draws, pool),
            'repeat_from_previous_draw': repeat_test(draws, pool),
        },
    }


def evaluate_all(include_ml: bool = True, games: list | None = None) -> dict:
    """Evaluate every supported game from data/<game>.json and save <game>_evaluation.json."""
    from scraper import load_data, save_data
    reports = {}
    for game_type in games or GAME_SPECS:
        records = load_data(f'{game_type}.json')
        if not records:
            print(f'  [{game_type}] no data, skipped')
            continue
        draws = [r['numbers'] for r in records if isinstance(r.get('numbers'), list)]
        # Keno has ~90k draws: test on the most recent 2000, sparse retraining
        sizes = {'test_size': 2000, 'retrain_every': 500} if game_type == 'keno' else {}
        use_ml = include_ml and game_type != 'keno'
        print(f'Evaluating {game_type} ({len(draws)} real draws, ML={use_ml}) ...')
        report = evaluate_game(game_type, draws, include_ml=use_ml, **sizes)
        save_data(report, f'{game_type}_evaluation.json')
        reports[game_type] = report
        for s in report['strategies']:
            print(f"  {s['name']:<14} mean={s['mean_matches']:.3f} (chance {s['expected_matches']:.3f}) "
                  f"z={s['z']:+.2f} p={s['p_value']:.3f}")
    return reports


if __name__ == '__main__':
    import argparse
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    parser = argparse.ArgumentParser(description='Walk-forward evaluation on real Vietlott draws')
    parser.add_argument('--game', action='append', help='Game type (repeatable); default all')
    parser.add_argument('--no-ml', action='store_true', help='Skip statistical/RF/LSTM strategies')
    args = parser.parse_args()
    evaluate_all(include_ml=not args.no_ml, games=args.game)
