import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app import app  # noqa: E402


class AppApiTests(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()

    def test_status_returns_200(self):
        resp = self.client.get('/api/status')
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload['status'], 'running')
        self.assertIn('power655', payload['data_available'])

    def test_invalid_game_type_rejected_with_400(self):
        for method, path in [
            ('get', '/api/history/unknown'),
            ('get', '/api/predictions/badgame'),
            ('get', '/api/analysis/invalid_game'),
            ('post', '/api/quick-predict/unknown'),
        ]:
            resp = getattr(self.client, method)(path)
            self.assertEqual(resp.status_code, 400, f'Expected 400 for {path}, got {resp.status_code}')

    def test_history_pagination_validation(self):
        bad_resp = self.client.get('/api/history/power655?page=abc')
        self.assertEqual(bad_resp.status_code, 400)

        zero_per_page = self.client.get('/api/history/power655?per_page=0')
        self.assertIn(zero_per_page.status_code, (200, 404))
        if zero_per_page.status_code == 200:
            self.assertGreaterEqual(zero_per_page.get_json()['per_page'], 1)

    def test_economics_endpoint_returns_ev_and_kelly(self):
        resp = self.client.get('/api/economics')
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload['ticket_price'], 10000)
        self.assertIn('power655', payload['games'])
        self.assertIn('mega645', payload['games'])
        self.assertEqual(payload['games']['power655']['kelly_fraction'], 0.0)
        self.assertLess(payload['games']['power655']['expected_value'], 0.0)

    def test_bankroll_risk_endpoint_and_validation(self):
        resp = self.client.get(
            '/api/bankroll-risk/power655?bankroll=200000&tickets_per_draw=2&max_draws=20&simulations=100&seed=7'
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload['game_type'], 'power655')
        self.assertEqual(payload['budget_vnd'], 200000)
        self.assertEqual(payload['draws'], 20)
        self.assertEqual(payload['tickets_per_draw'], 2)
        self.assertIn('prob_ruin', payload)
        self.assertIn('median_final_vnd', payload)

        bad_game = self.client.get('/api/bankroll-risk/max3d')
        self.assertEqual(bad_game.status_code, 400)
        bad_bankroll = self.client.get('/api/bankroll-risk/mega645?bankroll=-100')
        self.assertEqual(bad_bankroll.status_code, 400)

    def test_fixed_odds_endpoint(self):
        resp = self.client.get('/api/fixed-odds')
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload['stake_vnd'], 10000)
        self.assertLess(payload['keno_level10']['return_ratio'], 1.0)
        self.assertLess(payload['max3d']['return_ratio'], 1.0)
        bets = payload['bingo18']['bets']
        self.assertGreaterEqual(len(bets), 20)
        self.assertTrue(all(b['return_ratio'] < 1.0 for b in bets))


if __name__ == '__main__':
    unittest.main()
