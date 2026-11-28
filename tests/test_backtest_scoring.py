"""Unit tests for backend/backtest_scoring.py (stdlib only, no torch needed)."""
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

from backtest_scoring import (  # noqa: E402
    TICKET_PRICE,
    count_matches,
    lookup_prize,
    random_pick,
    summarize,
)


class CountMatchesTest(unittest.TestCase):
    def test_regular_game_counts_set_intersection(self):
        self.assertEqual(count_matches([1, 2, 3, 4, 5, 6], [4, 5, 6, 7, 8, 9], is_digit=False), 3)

    def test_digit_game_counts_each_predicted_number_found(self):
        self.assertEqual(count_matches(['015', '517', '015'], ['015', '999'], is_digit=True), 2)

    def test_empty_prediction_has_no_matches(self):
        self.assertEqual(count_matches([], [1, 2, 3], is_digit=False), 0)


class LookupPrizeTest(unittest.TestCase):
    def test_known_match_count_returns_prize(self):
        self.assertEqual(lookup_prize('power655', 3), 50_000)

    def test_unknown_game_or_match_returns_zero(self):
        self.assertEqual(lookup_prize('power655', 2), 0)
        self.assertEqual(lookup_prize('unknown', 6), 0)


class RandomPickTest(unittest.TestCase):
    def test_regular_pick_is_sorted_unique_and_in_range(self):
        nums = random_pick(random.Random(1), max_number=55, pick_count=6, is_digit=False)
        self.assertEqual(len(nums), 6)
        self.assertEqual(len(set(nums)), 6)
        self.assertEqual(nums, sorted(nums))
        self.assertTrue(all(1 <= n <= 55 for n in nums))

    def test_digit_pick_is_zero_padded_strings(self):
        nums = random_pick(random.Random(1), max_number=999, pick_count=3, is_digit=True)
        self.assertEqual(len(nums), 3)
        self.assertTrue(all(isinstance(n, str) and len(n) == 3 and n.isdigit() for n in nums))

    def test_same_seed_gives_same_pick(self):
        a = random_pick(random.Random('power655'), 55, 6, False)
        b = random_pick(random.Random('power655'), 55, 6, False)
        self.assertEqual(a, b)


class SummarizeTest(unittest.TestCase):
    def test_summary_totals_roi_and_win_rate(self):
        result = summarize(prizes=[0, 50_000, 0, 0], matches=[1, 3, 0, 2])
        self.assertEqual(result['total_plays'], 4)
        self.assertEqual(result['total_spent'], 4 * TICKET_PRICE)
        self.assertEqual(result['total_won'], 50_000)
        self.assertEqual(result['profit'], 10_000)
        self.assertEqual(result['roi'], 25.0)
        self.assertEqual(result['win_rate'], 25.0)
        self.assertEqual(result['best_match'], 3)

    def test_empty_summary_is_all_zero(self):
        result = summarize(prizes=[], matches=[])
        self.assertEqual(result['total_plays'], 0)
        self.assertEqual(result['roi'], 0.0)
        self.assertEqual(result['win_rate'], 0.0)
        self.assertEqual(result['best_match'], 0)


if __name__ == '__main__':
    unittest.main()
