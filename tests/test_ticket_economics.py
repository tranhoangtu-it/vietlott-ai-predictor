"""Unit tests for backend/ticket_economics.py — exact lottery math, stdlib only."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

from ticket_economics import (  # noqa: E402
    TICKET_PRICE,
    break_even_jackpot,
    estimate_tickets_sold,
    expected_jackpot_share,
    net_prize,
    ticket_value,
    tier_probabilities,
)


class TierProbabilitiesTest(unittest.TestCase):
    def test_mega645_jackpot_is_one_in_8_million(self):
        p = tier_probabilities('mega645')
        self.assertEqual(round(1 / p['jackpot']), math.comb(45, 6))  # 8,145,060

    def test_power655_jackpot2_uses_bonus_number(self):
        p = tier_probabilities('power655')
        total = math.comb(55, 6)
        self.assertAlmostEqual(p['jackpot'], 1 / total)
        self.assertAlmostEqual(p['jackpot2'], 6 / total)
        self.assertAlmostEqual(p['first'], 6 * 48 / total)

    def test_power535_special_ball_tiers(self):
        p = tier_probabilities('power535')
        total = math.comb(35, 5)
        self.assertAlmostEqual(p['jackpot'], 1 / total / 12)
        self.assertAlmostEqual(p['first'], 1 / total * 11 / 12)
        no_prize = sum(math.comb(5, k) * math.comb(30, 5 - k) for k in range(3)) / total * 11 / 12
        self.assertAlmostEqual(sum(p.values()) + no_prize, 1.0)

    def test_power535_sales_estimated_from_consolation_winners(self):
        p = tier_probabilities('power535')['consolation']
        self.assertAlmostEqual(estimate_tickets_sold('power535', 18_005), 18_005 / p)

    def test_probabilities_of_all_match_counts_sum_to_one(self):
        # mega645 tiers 3..6 plus the 0..2 "no prize" mass must equal 1
        p = tier_probabilities('mega645')
        no_prize = sum(math.comb(6, k) * math.comb(39, 6 - k) for k in range(3)) / math.comb(45, 6)
        self.assertAlmostEqual(sum(p.values()) + no_prize, 1.0)


class TaxTest(unittest.TestCase):
    def test_small_prize_is_untaxed(self):
        self.assertEqual(net_prize(500_000), 500_000)

    def test_ten_percent_on_amount_over_ten_million(self):
        self.assertEqual(net_prize(40_000_000), 37_000_000)


class SalesAndSharingTest(unittest.TestCase):
    def test_estimate_tickets_sold_from_third_prize_winners(self):
        p3 = tier_probabilities('mega645')['third']
        self.assertAlmostEqual(estimate_tickets_sold('mega645', 1000), 1000 / p3)

    def test_share_is_one_when_nobody_else_plays(self):
        self.assertAlmostEqual(expected_jackpot_share(0), 1.0)

    def test_share_shrinks_with_more_expected_co_winners(self):
        self.assertAlmostEqual(expected_jackpot_share(1.0), 1 - math.exp(-1))
        self.assertLess(expected_jackpot_share(2.0), expected_jackpot_share(1.0))


class TicketValueTest(unittest.TestCase):
    def test_mega645_ev_is_negative_at_minimum_jackpot(self):
        v = ticket_value('mega645', jackpot=12_000_000_000)
        self.assertLess(v['expected_value'], 0)
        self.assertAlmostEqual(v['expected_return'] - TICKET_PRICE, v['expected_value'])

    def test_break_even_jackpot_gives_zero_ev(self):
        j = break_even_jackpot('mega645')
        self.assertAlmostEqual(ticket_value('mega645', jackpot=j)['expected_value'], 0, places=4)

    def test_sharing_raises_break_even_jackpot(self):
        self.assertGreater(break_even_jackpot('mega645', tickets_sold=5_000_000),
                           break_even_jackpot('mega645'))

    def test_unknown_game_raises(self):
        with self.assertRaises(ValueError):
            tier_probabilities('keno')


if __name__ == '__main__':
    unittest.main()
