"""Unit tests for backend/bankroll_risk.py."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

from bankroll_risk import kelly_fraction, simulate_bankroll_ruin  # noqa: E402
from ticket_economics import break_even_jackpot  # noqa: E402


class KellyFractionTest(unittest.TestCase):
    def test_minimum_jackpot_has_zero_kelly_stake(self):
        self.assertEqual(kelly_fraction('mega645', jackpot=12_000_000_000), 0.0)
        self.assertEqual(kelly_fraction('power655', jackpot=30_000_000_000), 0.0)

    def test_positive_ev_jackpot_gives_strictly_positive_bounded_kelly(self):
        be = break_even_jackpot('mega645')
        frac = kelly_fraction('mega645', jackpot=be * 2)
        self.assertGreater(frac, 0.0)
        self.assertLess(frac, 1.0)

    def test_higher_jackpot_increases_kelly_fraction(self):
        be = break_even_jackpot('mega645')
        f_low = kelly_fraction('mega645', jackpot=be * 1.5)
        f_high = kelly_fraction('mega645', jackpot=be * 3.0)
        self.assertGreater(f_high, f_low)

    def test_invalid_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            kelly_fraction('unknown', jackpot=10_000_000_000)
        with self.assertRaises(ValueError):
            kelly_fraction('mega645', jackpot=-1)


class BankrollSimulationTest(unittest.TestCase):
    def test_same_seed_is_reproducible(self):
        a = simulate_bankroll_ruin('mega645', budget_vnd=1_000_000, draws=50, trials=200, seed=123)
        b = simulate_bankroll_ruin('mega645', budget_vnd=1_000_000, draws=50, trials=200, seed=123)
        self.assertEqual(a, b)

    def test_negative_ev_game_shows_high_loss_probability_and_valid_quantiles(self):
        res = simulate_bankroll_ruin('mega645', budget_vnd=500_000, draws=60, tickets_per_draw=1, trials=500, seed=7)
        self.assertGreater(res['prob_net_loss'], 0.5)
        self.assertLessEqual(res['p05_final_vnd'], res['median_final_vnd'])
        self.assertLessEqual(res['median_final_vnd'], res['p95_final_vnd'])

    def test_small_budget_experiences_ruin_when_budget_below_total_stake(self):
        res = simulate_bankroll_ruin('mega645', budget_vnd=50_000, draws=20, tickets_per_draw=1, trials=300, seed=9)
        self.assertGreater(res['prob_ruin'], 0.8)

    def test_power535_requires_explicit_jackpot_and_invalid_budget_raises(self):
        with self.assertRaises(ValueError):
            simulate_bankroll_ruin('power535', budget_vnd=1_000_000)
        with self.assertRaises(ValueError):
            simulate_bankroll_ruin('mega645', budget_vnd=0)


if __name__ == '__main__':
    unittest.main()
