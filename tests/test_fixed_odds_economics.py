"""Unit tests for backend/fixed_odds_economics.py — exact odds for fixed-prize games, stdlib only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

from fixed_odds_economics import (  # noqa: E402
    bingo18_bets,
    bingo18_realized,
    keno_level10_value,
    max3d_realized,
    max3d_value,
)


def _bet(bets, key):
    return next(b for b in bets if b['bet'] == key)


class Bingo18Test(unittest.TestCase):
    def test_sum_10_wins_27_of_216_outcomes(self):
        bet = _bet(bingo18_bets(), 'sum_10')
        self.assertAlmostEqual(bet['p_win'], 27 / 216)
        self.assertAlmostEqual(bet['return_ratio'], 44_000 * 27 / 216 / 10_000)

    def test_single_number_pays_by_count(self):
        # P(one 1)=75/216, P(two 1s)=15/216, P(three 1s)=1/216
        expected = (12_000 * 75 + 20_000 * 15 + 30_000 * 1) / 216 / 10_000
        self.assertAlmostEqual(_bet(bingo18_bets(), 'single')['return_ratio'], expected)

    def test_every_bet_returns_less_than_stake(self):
        self.assertTrue(all(b['return_ratio'] < 1 for b in bingo18_bets()))

    def test_realized_return_counts_real_payouts(self):
        draws = [[1, 2, 3], [6, 6, 6]]  # sums 6 and 18
        realized = {b['bet']: b for b in bingo18_realized(draws)}
        self.assertAlmostEqual(realized['sum_18']['realized_return'], 1_200_000 / 2 / 10_000)
        self.assertAlmostEqual(realized['any_triple']['realized_return'], 200_000 / 2 / 10_000)


class Max3DTest(unittest.TestCase):
    def test_theoretical_return_close_to_sum_of_tier_odds(self):
        # ~ (2*1e6 + 4*350k + 6*210k + 8*100k) / 1000 / 10k
        self.assertAlmostEqual(max3d_value()['return_ratio'], 0.546, places=2)

    def test_realized_return_pays_every_distinct_winning_set(self):
        draw = {'Giải Đặc biệt': ['015', '015'], 'Giải Nhất': ['001'], 'Giải Nhì': [], 'Giải ba': []}
        # all 1000 tickets cost 10M; '015' wins 1M once (duplicate set pays one holder once), '001' wins 350k
        self.assertAlmostEqual(max3d_realized([draw])['realized_return'], (1_000_000 + 350_000) / 10_000_000)


class KenoTest(unittest.TestCase):
    def test_level10_includes_zero_match_prize_and_is_below_stake(self):
        value = keno_level10_value()
        self.assertLess(value['return_ratio'], 1)
        zero = next(t for t in value['tiers'] if t['matches'] == 0)
        self.assertEqual(zero['prize'], 10_000)


if __name__ == '__main__':
    unittest.main()
