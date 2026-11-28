"""
End-to-end test of generate_autoplay on synthetic draws.
scraper/ai_engine are replaced with stubs so the test runs without torch/numpy
or network access.
"""
import importlib
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'backend'))

# Synthetic Power 6/55-like draws: draw i is {i%50+1 .. i%50+6}
SYNTHETIC_DRAWS = [
    {'draw_id': f'#{i:04d}', 'date': '2026-01-01', 'numbers': [i % 50 + k for k in range(1, 7)]}
    for i in range(80)
]


class _FixedPredictor:
    """Always predicts 1..6, regardless of history."""
    def __init__(self, *args):
        pass

    def predict(self, draws, *args, **kwargs):
        return [{'numbers': [1, 2, 3, 4, 5, 6]}]


def _install_stubs():
    scraper = types.ModuleType('scraper')
    scraper.load_data = lambda filename: SYNTHETIC_DRAWS if filename == 'power655.json' else None
    scraper.save_data = lambda data, filename: None
    scraper.DATA_DIR = ''
    scraper.GAME_CONFIG = {'power655': {'max_number': 55, 'pick_count': 6, 'digit_game': False}}
    ai_engine = types.ModuleType('ai_engine')
    ai_engine.StatisticalPredictor = _FixedPredictor
    ai_engine.DigitPredictor = _FixedPredictor
    sys.modules['scraper'] = scraper
    sys.modules['ai_engine'] = ai_engine


class GenerateAutoplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved = {name: sys.modules.get(name) for name in ('scraper', 'ai_engine', 'ai_autoplay_engine')}
        _install_stubs()
        sys.modules.pop('ai_autoplay_engine', None)
        cls.engine = importlib.import_module('ai_autoplay_engine')

    @classmethod
    def tearDownClass(cls):
        for name, module in cls._saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def test_result_keeps_existing_keys_and_adds_baseline(self):
        result = self.engine.generate_autoplay('power655', n_plays=20)
        for key in ('game_type', 'strategy', 'ticket_price', 'total_plays', 'total_spent',
                    'total_won', 'profit', 'roi', 'win_rate', 'best_match', 'plays'):
            self.assertIn(key, result)
        self.assertEqual(result['baseline']['strategy'], 'Random pick')
        self.assertEqual(result['baseline']['total_plays'], result['total_plays'])

    def test_ai_scoring_matches_known_draws(self):
        result = self.engine.generate_autoplay('power655', n_plays=20)
        # Plays cover draws 60..79 → numbers start at i%50+1 = 11..30, never overlapping 1..6
        self.assertEqual(result['total_plays'], 20)
        self.assertEqual(result['best_match'], 0)
        self.assertEqual(result['profit'], -20 * self.engine.TICKET_PRICE)
        self.assertEqual(result['plays'][-1]['cumulative_profit'], result['profit'])

    def test_baseline_is_reproducible(self):
        first = self.engine.generate_autoplay('power655', n_plays=20)['baseline']
        second = self.engine.generate_autoplay('power655', n_plays=20)['baseline']
        self.assertEqual(first, second)

    def test_insufficient_data_returns_none(self):
        self.assertIsNone(self.engine.generate_autoplay('mega645', n_plays=20))


if __name__ == '__main__':
    unittest.main()
