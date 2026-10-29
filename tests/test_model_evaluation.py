"""Unit tests for backend/model_evaluation.py statistics and walk-forward loop (stdlib only)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

from model_evaluation import (  # noqa: E402
    RandomStrategy,
    FrequencyStrategy,
    chi_square_uniformity,
    expected_matches,
    repeat_test,
    select_and_validate,
    skill_test,
    walk_forward,
)


class _AlwaysTheseNumbers:
    name = 'fixed'

    def __init__(self, numbers):
        self.numbers = numbers

    def fit(self, history):
        pass

    def pick(self, history, k):
        return self.numbers[:k]


class StatsTest(unittest.TestCase):
    def test_expected_matches_is_hypergeometric_mean(self):
        self.assertAlmostEqual(expected_matches(pool=45, drawn=6, pick=6)['mean'], 36 / 45)

    def test_skill_test_neutral_when_mean_equals_expectation(self):
        mu = expected_matches(45, 6, 6)['mean']
        result = skill_test([mu] * 100, pool=45, drawn=6, pick=6)
        self.assertAlmostEqual(result['z'], 0.0)
        self.assertAlmostEqual(result['p_value'], 1.0)

    def test_skill_test_flags_large_excess(self):
        result = skill_test([3] * 200, pool=45, drawn=6, pick=6)
        self.assertGreater(result['z'], 10)
        self.assertLess(result['p_value'], 1e-6)

    def test_uniform_counts_have_high_p_value(self):
        draws = [[n] for n in range(1, 11)] * 50
        self.assertGreater(chi_square_uniformity(draws, pool=10)['p_value'], 0.99)

    def test_skewed_counts_have_low_p_value(self):
        draws = [[1]] * 500 + [[n] for n in range(2, 11)] * 5
        self.assertLess(chi_square_uniformity(draws, pool=10)['p_value'], 1e-6)

    def test_repeat_test_detects_identical_consecutive_draws(self):
        draws = [[1, 2, 3, 4, 5, 6]] * 100
        self.assertGreater(repeat_test(draws, pool=45)['z'], 10)


class WalkForwardTest(unittest.TestCase):
    def setUp(self):
        rng = random.Random(7)
        self.draws = [sorted(rng.sample(range(1, 46), 6)) for _ in range(120)]

    def test_matches_only_use_past_draws_and_count_correctly(self):
        result = walk_forward(self.draws, [_AlwaysTheseNumbers([1, 2, 3, 4, 5, 6])],
                              pick=6, test_size=20, retrain_every=10)
        expected = [len({1, 2, 3, 4, 5, 6} & set(d)) for d in self.draws[-20:]]
        self.assertEqual(result['fixed'], expected)

    def test_random_and_frequency_strategies_return_valid_tickets(self):
        for strategy in (RandomStrategy(45, seed=1), FrequencyStrategy(45, window=50, hot=True)):
            strategy.fit(self.draws)
            ticket = strategy.pick(self.draws, 6)
            self.assertEqual(len(set(ticket)), 6)
            self.assertTrue(all(1 <= n <= 45 for n in ticket))

    def test_select_and_validate_scores_winner_on_holdout_only(self):
        per_strategy = {'a': [1, 1, 0, 0], 'b': [0, 0, 2, 2]}
        result = select_and_validate(per_strategy, pool=45, drawn=6, pick=6)
        self.assertEqual(result['chosen'], 'a')
        self.assertEqual(result['holdout_mean'], 0.0)


if __name__ == '__main__':
    unittest.main()
