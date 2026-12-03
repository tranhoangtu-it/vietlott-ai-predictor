import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_evaluation_endpoint_and_validation(self):
        bad = self.client.get('/api/evaluation/unknown')
        self.assertEqual(bad.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [{'numbers': [((i * 7 + j) % 55) + 1 for j in range(6)]} for i in range(120)]
            Path(tmpdir, 'power655.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                resp = self.client.get('/api/evaluation/power655?test_size=20&retrain_every=10')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['game_type'], 'power655')
                self.assertEqual(payload['source'], 'computed')
                self.assertIn('strategies', payload)
                self.assertIn('randomness', payload)

    def test_backtest_ticket_validation_and_scoring(self):
        bad_game = self.client.post('/api/backtest-ticket/max3d', json={'numbers': [1, 2, 3, 4, 5, 6]})
        self.assertEqual(bad_game.status_code, 400)

        bad_dup = self.client.post('/api/backtest-ticket/mega645', json={'numbers': [1, 1, 2, 3, 4, 5]})
        self.assertEqual(bad_dup.status_code, 400)

        bad_range = self.client.post('/api/backtest-ticket/mega645', json={'numbers': [1, 2, 3, 4, 5, 99]})
        self.assertEqual(bad_range.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'numbers': [1, 7, 15, 28, 39, 52]},
                {'numbers': [2, 8, 16, 29, 40, 53]},
            ]
            Path(tmpdir, 'power655.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                ok = self.client.post('/api/backtest-ticket/power655', json={'numbers': [1, 7, 15, 28, 39, 52]})
                self.assertEqual(ok.status_code, 200)
                payload = ok.get_json()
                self.assertEqual(payload['ticket'], [1, 7, 15, 28, 39, 52])
                self.assertEqual(payload['draws_tested'], 2)
                self.assertEqual(payload['summary']['best_match'], 6)
                self.assertGreater(payload['summary']['total_won'], 0)
                self.assertIn('skill_test', payload)

                ok_get = self.client.get('/api/backtest-ticket/power655?numbers=1,7,15,28,39,52')
                self.assertEqual(ok_get.status_code, 200)

    def test_summary_endpoint_reports_draw_counts_and_economics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, 'power655.json').write_text(
                json.dumps([
                    {'id': '00100', 'date': '2026-11-26', 'numbers': [1, 2, 3, 4, 5, 6]},
                    {'id': '00101', 'date': '2026-11-28', 'numbers': [7, 8, 9, 10, 11, 12]},
                ]),
                encoding='utf-8',
            )
            Path(tmpdir, 'predictions.json').write_text(json.dumps({'power655': {}}), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                resp = self.client.get('/api/summary')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['games']['power655']['draws'], 2)
                self.assertEqual(payload['games']['power655']['latest']['id'], '00101')
                self.assertEqual(payload['games']['mega645']['draws'], 0)
                self.assertTrue(payload['artifacts']['predictions'])
                self.assertFalse(payload['artifacts']['economics'])
                self.assertIn('break_even_jackpot', payload['economics_min_jackpot']['power655'])

    def test_export_history_csv_endpoint_and_validation(self):
        bad_game = self.client.get('/api/history/keno/export')
        self.assertEqual(bad_game.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, 'power655.json').write_text(
                json.dumps([
                    {'draw_id': '00100', 'date': '2026-11-26', 'numbers': [1, 2, 3, 4, 5, 6], 'power': 12},
                    {'draw_id': '00101', 'date': '2026-11-28', 'numbers': [7, 8, 9, 10, 11, 12], 'power': 33},
                    {'draw_id': '00102', 'date': '2026-11-29', 'numbers': [13, 14, 15, 16, 17, 18], 'power': 44},
                ]),
                encoding='utf-8',
            )
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                bad_limit = self.client.get('/api/history/power655/export?limit=0')
                self.assertEqual(bad_limit.status_code, 400)

                bad_limit_str = self.client.get('/api/history/power655/export?limit=abc')
                self.assertEqual(bad_limit_str.status_code, 400)

                resp = self.client.get('/api/history/power655/export?limit=2')
                self.assertEqual(resp.status_code, 200)
                self.assertIn('text/csv', resp.content_type)
                self.assertIn('power655_history.csv', resp.headers.get('Content-Disposition', ''))
                lines = resp.get_data(as_text=True).strip().splitlines()
                self.assertEqual(len(lines), 3)
                self.assertEqual(lines[0], 'draw_id,date,numbers,power,large_small,total')
                self.assertTrue(lines[1].startswith('00102,2026-11-29,13 14 15 16 17 18,44,,93'))
                self.assertTrue(lines[2].startswith('00101,2026-11-28,7 8 9 10 11 12,33,,57'))

    def test_gaps_endpoint_computes_overdue_and_frequency(self):
        bad_game = self.client.get('/api/gaps/max3d')
        self.assertEqual(bad_game.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            # 3 draws oldest->newest; number 1 last drawn at index 0 -> gap 2; number 45 drawn latest -> gap 0
            draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                {'draw_id': '002', 'numbers': [2, 3, 4, 5, 6, 7]},
                {'draw_id': '003', 'numbers': [10, 11, 12, 13, 14, 45]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                resp = self.client.get('/api/gaps/mega645')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['total_draws'], 3)
                self.assertEqual(payload['pool'], 45)
                by_num = {item['number']: item for item in payload['numbers']}
                self.assertEqual(by_num[1]['gap_draws'], 2)
                self.assertEqual(by_num[1]['count'], 1)
                self.assertEqual(by_num[45]['gap_draws'], 0)
                self.assertEqual(by_num[44]['gap_draws'], 3)
                self.assertEqual(payload['most_frequent'][0]['number'], 2)
                self.assertEqual(payload['most_frequent'][0]['count'], 2)

    def test_pairs_endpoint_computes_cooccurrence_and_keno_fast_path(self):
        self.assertEqual(self.client.get('/api/pairs/max3d').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            mega_draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                {'draw_id': '002', 'numbers': [1, 2, 3, 10, 11, 12]},
                {'draw_id': '003', 'numbers': [1, 2, 20, 21, 22, 23]},
            ]
            keno_draws = [
                {'draw_id': 'k001', 'numbers': list(range(1, 21))},
                {'draw_id': 'k002', 'numbers': [1, 2, 3, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(mega_draws), encoding='utf-8')
            Path(tmpdir, 'keno.json').write_text(json.dumps(keno_draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/pairs/mega645?top=0').status_code, 400)
                self.assertEqual(self.client.get('/api/pairs/mega645?top=abc').status_code, 400)

                resp = self.client.get('/api/pairs/mega645?top=2')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['total_draws'], 3)
                self.assertGreater(payload['expected_pair_pct'], 0)
                self.assertEqual(payload['top_pairs'][0]['pair'], [1, 2])
                self.assertEqual(payload['top_pairs'][0]['count'], 3)
                self.assertGreater(payload['top_pairs'][0]['lift_ratio'], 1.0)
                self.assertEqual(len(payload['top_triplets']), 2)
                self.assertEqual(payload['top_triplets'][0]['triplet'], [1, 2, 3])
                self.assertEqual(payload['top_triplets'][0]['count'], 2)

                keno_resp = self.client.get('/api/pairs/keno?top=3')
                self.assertEqual(keno_resp.status_code, 200)
                keno_payload = keno_resp.get_json()
                self.assertEqual(keno_payload['drawn'], 20)
                self.assertEqual(len(keno_payload['top_pairs']), 3)
                self.assertEqual(keno_payload['top_pairs'][0]['pair'], [1, 2])
                self.assertEqual(keno_payload['top_pairs'][0]['count'], 2)
                self.assertEqual(keno_payload['top_triplets'], [])

    def test_analysis_and_quick_predict_fallback_without_torch(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            mega_draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                {'draw_id': '002', 'numbers': [1, 2, 7, 8, 9, 10]},
                {'draw_id': '003', 'numbers': [2, 11, 12, 13, 14, 15]},
            ]
            max3d_draws = [
                {'draw_id': 'm01', 'numbers': ['123', '456', '789']},
                {'draw_id': 'm02', 'numbers': ['123', '007', '999']},
            ]
            Path(tmpdir, 'power655.json').write_text(json.dumps(mega_draws), encoding='utf-8')
            Path(tmpdir, 'mega645.json').write_text(json.dumps(mega_draws), encoding='utf-8')
            Path(tmpdir, 'max3d.json').write_text(json.dumps(max3d_draws), encoding='utf-8')

            with (
                patch('backend.app.DATA_DIR', tmpdir),
                patch('scraper.DATA_DIR', tmpdir),
                patch.dict(sys.modules, {'ai_engine': None, 'torch': None}),
            ):
                p655 = self.client.get('/api/analysis/power655')
                self.assertEqual(p655.status_code, 200)
                a655 = p655.get_json()
                self.assertEqual(a655['total_draws'], 3)
                self.assertIn('hot_numbers', a655)
                self.assertIn('pairs', a655)
                self.assertIn('sum_range', a655)
                self.assertIn('decade_distribution', a655)

                m3d = self.client.get('/api/analysis/max3d')
                self.assertEqual(m3d.status_code, 200)
                am3d = m3d.get_json()
                self.assertEqual(am3d['total_draws'], 2)
                self.assertEqual(am3d['top_numbers'][0]['number'], '123')
                self.assertEqual(am3d['top_numbers'][0]['count'], 2)
                self.assertIn('digit_frequency', am3d)

                qp = self.client.post('/api/quick-predict/mega645')
                self.assertEqual(qp.status_code, 200)
                qp_payload = qp.get_json()
                self.assertEqual(qp_payload['game_type'], 'mega645')
                self.assertEqual(len(qp_payload['predictions']), 5)
                for item in qp_payload['predictions']:
                    self.assertEqual(len(item['numbers']), 6)
                    self.assertEqual(len(set(item['numbers'])), 6)
                    self.assertEqual(item['method'], 'Statistical Analysis')

    def test_check_ticket_endpoint_scoring_limit_and_validation(self):
        self.assertEqual(self.client.get('/api/check-ticket/max3d?numbers=1,2,3,4,5,6').status_code, 400)
        self.assertEqual(self.client.get('/api/check-ticket/power655').status_code, 400)
        self.assertEqual(self.client.get('/api/check-ticket/power655?numbers=1,1,2,3,4,5').status_code, 400)
        self.assertEqual(self.client.get('/api/check-ticket/power655?numbers=1,2,3,4,5,99').status_code, 400)
        self.assertEqual(self.client.get('/api/check-ticket/power655?numbers=1,2,3,4,5,6&limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'date': '2026-11-24', 'numbers': [1, 2, 3, 4, 5, 6]},
                {'draw_id': '002', 'date': '2026-11-26', 'numbers': [1, 2, 3, 20, 21, 22]},
                {'draw_id': '003', 'date': '2026-11-28', 'numbers': [10, 11, 12, 13, 14, 15]},
            ]
            Path(tmpdir, 'power655.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing_mega = self.client.get('/api/check-ticket/mega645?numbers=1,2,3,4,5,6')
                self.assertEqual(missing_mega.status_code, 404)

                res = self.client.get('/api/check-ticket/power655?numbers=6,5,4,3,2,1')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['ticket'], [1, 2, 3, 4, 5, 6])
                self.assertEqual(data['draws_checked'], 3)
                self.assertEqual(data['winning_draws_count'], 2)
                self.assertEqual(data['total_cost_vnd'], 30_000)
                self.assertEqual(data['total_prize_vnd'], 30_000_050_000)
                self.assertEqual(data['tier_counts']['6'], 1)
                self.assertEqual(data['tier_counts']['3'], 1)
                self.assertEqual(data['winning_draws'][0]['draw_id'], '002')
                self.assertEqual(data['winning_draws'][0]['match_count'], 3)

                limited = self.client.get('/api/check-ticket/power655?numbers=1,2,3,4,5,6&limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['draws_checked'], 2)
                self.assertEqual(lim_data['winning_draws_count'], 1)
                self.assertEqual(lim_data['total_prize_vnd'], 50_000)

    def test_streaks_endpoint_computes_streaks_droughts_and_repeats(self):
        self.assertEqual(self.client.get('/api/streaks/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/streaks/mega645?top=0').status_code, 400)
        self.assertEqual(self.client.get('/api/streaks/mega645?top=abc').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                {'draw_id': '002', 'numbers': [1, 7, 8, 9, 10, 11]},
                {'draw_id': '003', 'numbers': [2, 12, 13, 14, 15, 16]},
                {'draw_id': '004', 'numbers': [2, 17, 18, 19, 20, 21]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/streaks/power655')
                self.assertEqual(missing.status_code, 404)

                res = self.client.get('/api/streaks/mega645?top=3')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['longest_active_streaks'][0]['number'], 2)
                self.assertEqual(data['longest_active_streaks'][0]['current_hit_streak'], 2)
                self.assertEqual(data['longest_active_streaks'][0]['max_hit_streak'], 2)
                droughts = data['longest_historical_droughts']
                self.assertEqual([row['number'] for row in droughts], [22, 23, 24])
                self.assertEqual(droughts[0]['max_gap_draws'], 4)
                self.assertIsNotNone(data['consecutive_repeats'])
                self.assertEqual(data['consecutive_repeats']['mean_matches'], 0.6667)

    def test_distribution_endpoint_computes_sum_parity_and_spread(self):
        self.assertEqual(self.client.get('/api/distribution/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/distribution/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/distribution/mega645?limit=abc').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 2, 10, 20, 30, 40]},
                {'draw_id': '002', 'numbers': [3, 5, 11, 25, 35, 45]},
                {'draw_id': '003', 'numbers': [2, 4, 24, 26, 42, 44]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/distribution/power655').status_code, 404)

                res = self.client.get('/api/distribution/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['sum_stats']['min'], 103)
                self.assertEqual(data['sum_stats']['max'], 142)
                self.assertEqual(data['sum_stats']['median'], 124.0)
                self.assertEqual(data['sum_stats']['expected_mean'], 138.0)
                self.assertEqual(data['spread_stats']['min'], 39)
                self.assertEqual(data['spread_stats']['max'], 42)
                self.assertEqual(data['consecutive_draws']['count'], 1)
                odd_map = {row['odd']: row['count'] for row in data['odd_even_distribution']}
                self.assertEqual((odd_map[0], odd_map[1], odd_map[6]), (1, 1, 1))
                low_map = {row['low']: row['count'] for row in data['low_high_distribution']}
                self.assertEqual((low_map[2], low_map[3], low_map[4]), (1, 1, 1))

                limited = self.client.get('/api/distribution/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

    def test_history_and_export_filters_and_dict_payload(self):
        self.assertEqual(self.client.get('/api/history/power655?date_from=bad-date').status_code, 400)
        self.assertEqual(
            self.client.get('/api/history/power655?date_from=2026-11-29&date_to=2026-11-01').status_code,
            400,
        )
        self.assertEqual(self.client.get('/api/history/mega645?number=99').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            payload = {
                'draws': [
                    {'draw_id': '001', 'date': '2026-11-20', 'numbers': [1, 2, 3, 4, 5, 6]},
                    {'draw_id': '002', 'date': '2026-11-25', 'numbers': [6, 12, 18, 24, 30, 36]},
                    {'draw_id': '003', 'date': '2026-11-28', 'numbers': [10, 20, 25, 35, 40, 45]},
                ]
            }
            Path(tmpdir, 'mega645.json').write_text(json.dumps(payload), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                res = self.client.get('/api/history/mega645?date_from=2026-11-21&number=6')
                self.assertEqual(res.status_code, 200)
                hist = res.get_json()
                self.assertEqual(hist['total'], 1)
                self.assertEqual(hist['data'][0]['draw_id'], '002')

                empty = self.client.get('/api/history/mega645?date_from=2026-12-01')
                self.assertEqual(empty.status_code, 200)
                self.assertEqual((empty.get_json()['total'], empty.get_json()['total_pages']), (0, 0))

                csv_res = self.client.get('/api/history/mega645/export?date_from=2026-11-24&number=25')
                self.assertEqual(csv_res.status_code, 200)
                lines = csv_res.get_data(as_text=True).strip().splitlines()
                self.assertEqual(len(lines), 2)
                self.assertTrue(lines[1].startswith('003,2026-11-28,10 20 25 35 40 45'))

    def test_decades_endpoint_computes_bucket_shares(self):
        self.assertEqual(self.client.get('/api/decades/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/decades/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 5, 10, 15, 22, 41]},
                {'draw_id': '002', 'numbers': [2, 11, 12, 31, 35, 45]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/decades/power655').status_code, 404)

                res = self.client.get('/api/decades/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 2)
                buckets = data['buckets']
                self.assertEqual([b['range'] for b in buckets], ['1-10', '11-20', '21-30', '31-40', '41-45'])
                self.assertEqual((buckets[0]['hits'], buckets[0]['draws_present']), (4, 2))
                self.assertEqual(buckets[0]['hit_share_pct'], 33.33)
                self.assertEqual(buckets[4]['expected_share_pct'], 11.11)

                limited = self.client.get('/api/decades/mega645?limit=1')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 1)

    def test_positions_endpoint_computes_slot_quantiles_and_last_digits(self):
        self.assertEqual(self.client.get('/api/positions/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/positions/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 10, 20, 30, 40, 45]},
                {'draw_id': '002', 'numbers': [2, 10, 25, 31, 41, 44]},
                {'draw_id': '003', 'numbers': [1, 12, 22, 32, 42, 45]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/positions/power655').status_code, 404)

                res = self.client.get('/api/positions/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                positions = data['positions']
                self.assertEqual(len(positions), 6)
                self.assertEqual((positions[0]['min'], positions[0]['max']), (1, 2))
                self.assertEqual(positions[0]['most_common'], {'number': 1, 'count': 2, 'pct': 66.67})
                self.assertEqual(positions[5]['most_common'], {'number': 45, 'count': 2, 'pct': 66.67})
                digits = {row['digit']: row for row in data['last_digits']}
                self.assertEqual((digits[0]['hits'], digits[0]['share_pct']), (5, 27.78))
                self.assertEqual(digits[1]['hits'], 4)
                self.assertEqual(digits[2]['hits'], 5)
                self.assertEqual(digits[5]['hits'], 3)
                self.assertEqual(sum(d['hits'] for d in data['last_digits']), 18)

                limited = self.client.get('/api/positions/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

    def test_gaps_pairs_limit_and_deltas_endpoint(self):
        self.assertEqual(self.client.get('/api/gaps/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/pairs/mega645?limit=-1').status_code, 400)
        self.assertEqual(self.client.get('/api/deltas/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/deltas/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 4, 6, 8, 9, 10]},    # primes: none (0) -> wait 2 isn't present! gaps: [3,2,2,1,1]
                {'draw_id': '002', 'numbers': [2, 3, 5, 7, 11, 13]},   # primes: all 6! gaps: [1,2,2,4,2]
                {'draw_id': '003', 'numbers': [1, 2, 12, 22, 32, 42]}, # primes: [2] -> 1 prime; gaps: [1,10,10,10,10]
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/deltas/power655').status_code, 404)

                gaps_lim = self.client.get('/api/gaps/mega645?limit=2')
                self.assertEqual(gaps_lim.status_code, 200)
                self.assertEqual(gaps_lim.get_json()['limit'], 2)
                self.assertEqual(gaps_lim.get_json()['total_draws'], 2)

                pairs_lim = self.client.get('/api/pairs/mega645?limit=2')
                self.assertEqual(pairs_lim.status_code, 200)
                self.assertEqual(pairs_lim.get_json()['limit'], 2)
                self.assertEqual(pairs_lim.get_json()['total_draws'], 2)

                res = self.client.get('/api/deltas/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['delta_stats']['min'], 1)
                self.assertEqual(data['delta_stats']['max'], 10)
                self.assertEqual(data['delta_stats']['total_gaps'], 15)
                prime_map = {row['primes']: row['draws'] for row in data['prime_count_distribution']}
                self.assertEqual((prime_map[0], prime_map[1], prime_map[6]), (1, 1, 1))

                lim_deltas = self.client.get('/api/deltas/mega645?limit=1')
                self.assertEqual(lim_deltas.status_code, 200)
                self.assertEqual(lim_deltas.get_json()['delta_stats']['max'], 10)
                self.assertEqual(lim_deltas.get_json()['total_draws'], 1)

    def test_modulo_endpoint_computes_residue_distribution(self):
        self.assertEqual(self.client.get('/api/modulo/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/modulo/mega645?divisor=1').status_code, 400)
        self.assertEqual(self.client.get('/api/modulo/mega645?divisor=abc').status_code, 400)
        self.assertEqual(self.client.get('/api/modulo/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 5, 10, 15, 20, 25]},
                {'draw_id': '002', 'numbers': [2, 6, 12, 18, 24, 30]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/modulo/power655').status_code, 404)

                res7 = self.client.get('/api/modulo/mega645')
                self.assertEqual(res7.status_code, 200)
                d7 = res7.get_json()
                self.assertEqual((d7['divisor'], d7['total_draws'], d7['total_numbers']), (7, 2, 12))
                self.assertEqual(len(d7['residues']), 7)
                self.assertEqual(sum(r['count'] for r in d7['residues']), 12)
                self.assertEqual(sum(r['pool_numbers'] for r in d7['residues']), 45)
                self.assertGreaterEqual(d7['chi_square'], 0.0)

                res5 = self.client.get('/api/modulo/mega645?divisor=5&limit=1')
                self.assertEqual(res5.status_code, 200)
                d5 = res5.get_json()
                self.assertEqual((d5['divisor'], d5['total_draws'], d5['total_numbers']), (5, 1, 6))
                r0 = d5['residues'][0]
                self.assertEqual((r0['residue'], r0['count'], r0['pool_numbers']), (0, 1, 9))
                self.assertEqual(r0['expected_share_pct'], 20.0)

    def test_sum_ranges_endpoint_computes_theoretical_bell_and_buckets(self):
        self.assertEqual(self.client.get('/api/sum-ranges/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/sum-ranges/mega645?bucket_size=4').status_code, 400)
        self.assertEqual(self.client.get('/api/sum-ranges/mega645?bucket_size=abc').status_code, 400)
        self.assertEqual(self.client.get('/api/sum-ranges/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},       # sum = 21
                {'draw_id': '002', 'numbers': [10, 20, 21, 25, 30, 32]}, # sum = 138
                {'draw_id': '003', 'numbers': [40, 41, 42, 43, 44, 45]}, # sum = 255
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps(draws), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/sum-ranges/power655').status_code, 404)

                res = self.client.get('/api/sum-ranges/mega645?bucket_size=50')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual((data['total_draws'], data['bucket_size']), (3, 50))
                self.assertEqual(data['theoretical']['min_possible'], 21)
                self.assertEqual(data['theoretical']['max_possible'], 255)
                self.assertEqual(data['theoretical']['expected_mean'], 138.0)
                self.assertEqual((data['observed']['min'], data['observed']['max']), (21, 255))
                self.assertEqual(data['observed']['mean'], 138.0)
                self.assertEqual(data['observed']['mean_z_score'], 0.0)
                self.assertEqual(sum(b['count'] for b in data['buckets']), 3)

                lim = self.client.get('/api/sum-ranges/mega645?bucket_size=50&limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['observed']['min'], 255)

    def test_consecutive_endpoint_computes_runs_adjacent_pairs_and_carryover(self):
        self.assertEqual(self.client.get('/api/consecutive/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/consecutive/mega645?top=0').status_code, 400)
        self.assertEqual(self.client.get('/api/consecutive/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            draws = [
                {'draw_id': '001', 'numbers': [1, 2, 3, 20, 30, 40]},
                {'draw_id': '002', 'numbers': [4, 10, 15, 22, 31, 42]},
                {'draw_id': '003', 'numbers': [1, 2, 12, 24, 34, 44]},
            ]
            Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/consecutive/power655').status_code, 404)

                res = self.client.get('/api/consecutive/mega645?top=2')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['draws_with_consecutive'], 2)
                self.assertEqual(data['no_consecutive_draws'], 1)
                self.assertEqual(data['consecutive_draw_share_pct'], 66.67)
                self.assertEqual(data['theoretical_no_consecutive_pct'], 47.13)
                self.assertEqual(data['top_adjacent_pairs'][0], {'pair': [1, 2], 'count': 2, 'share_pct': 66.67})
                self.assertEqual(data['run_length_distribution'], [
                    {'max_run_length': 1, 'count': 1, 'share_pct': 33.33},
                    {'max_run_length': 2, 'count': 1, 'share_pct': 33.33},
                    {'max_run_length': 3, 'count': 1, 'share_pct': 33.33},
                ])
                self.assertEqual(data['neighbor_carryover']['transitions'], 2)
                self.assertEqual(data['neighbor_carryover']['mean_exact_repeats'], 0.0)
                self.assertEqual(data['neighbor_carryover']['mean_plus_minus_one'], 1.0)

                lim = self.client.get('/api/consecutive/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertIsNone(lim.get_json()['neighbor_carryover'])
                self.assertEqual(lim.get_json()['total_draws'], 1)

    def test_digit_endings_endpoint_computes_distinct_endings_and_digit_presence(self):
        self.assertEqual(self.client.get('/api/digit-endings/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/digit-endings/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/digit-endings/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 12, 23, 34, 45, 16]},  # 6 distinct endings
                    {'draw_id': '002', 'numbers': [2, 12, 22, 34, 44, 39]},  # endings {2,4,9} -> 3 distinct
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/digit-endings/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['all_distinct_ending_draws'], 1)
                self.assertEqual(data['all_distinct_ending_share_pct'], 50.0)
                self.assertEqual(data['same_ending_pair_draws'], 1)
                self.assertEqual(data['same_ending_pair_share_pct'], 50.0)
                self.assertEqual(data['distinct_ending_distribution'], [
                    {'distinct_endings': 3, 'count': 1, 'share_pct': 50.0},
                    {'distinct_endings': 6, 'count': 1, 'share_pct': 50.0},
                ])
                digit2 = next(r for r in data['digit_frequency'] if r['digit'] == 2)
                self.assertEqual(digit2['hits'], 4)
                self.assertEqual(digit2['draws_present'], 2)
                self.assertEqual(digit2['share_pct'], 33.33)

                lim = self.client.get('/api/digit-endings/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['all_distinct_ending_draws'], 0)

    def test_high_low_endpoint_computes_split_distribution_and_hypergeometric_balance(self):
        self.assertEqual(self.client.get('/api/high-low/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/high-low/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/high-low/power655').status_code, 404)

                # mega645 midpoint = 45 // 2 = 22 (low: 1..22, high: 23..45)
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 25, 30, 40]},   # 3 low / 3 high (balanced)
                    {'draw_id': '002', 'numbers': [1, 2, 3, 4, 5, 6]},      # 6 low / 0 high (unbalanced)
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/high-low/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['midpoint'], 22)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['mean_high_count'], 1.5)
                self.assertEqual(data['balanced_draws'], 1)
                self.assertEqual(data['balanced_share_pct'], 50.0)
                self.assertAlmostEqual(
                    sum(row['theoretical_pct'] for row in data['split_distribution']),
                    100.0,
                    places=1,
                )
                row3 = next(r for r in data['split_distribution'] if r['high_count'] == 3)
                self.assertEqual(row3['label'], '3 Thấp / 3 Cao')
                self.assertEqual(row3['count'], 1)
                self.assertEqual(data['theoretical_balanced_pct'], row3['theoretical_pct'])

                lim = self.client.get('/api/high-low/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['total_draws'], 1)
                self.assertEqual(lim.get_json()['balanced_draws'], 0)

    def test_spread_endpoint_computes_observed_and_theoretical_span_stats(self):
        self.assertEqual(self.client.get('/api/spread/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/spread/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/spread/power655').status_code, 404)

                # mega645 max_possible_span=44 -> tight < 22, 22 <= moderate <= 33, wide > 33
                draws = [
                    {'draw_id': '001', 'numbers': [1, 3, 5, 7, 9, 15]},      # span=14 (tight)
                    {'draw_id': '002', 'numbers': [5, 10, 15, 20, 25, 35]},  # span=30 (moderate)
                    {'draw_id': '003', 'numbers': [2, 10, 18, 26, 34, 42]},  # span=40 (wide)
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/spread/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['min_possible_span'], 5)
                self.assertEqual(data['max_possible_span'], 44)
                self.assertEqual(data['theoretical_mean_span'], 32.86)
                self.assertEqual(data['mean_span'], 28.0)
                self.assertEqual(data['median_span'], 30.0)
                self.assertEqual(data['min_span'], 14)
                self.assertEqual(data['max_span'], 40)
                self.assertEqual(data['span_bands'], [
                    {'band': 'tight', 'count': 1, 'share_pct': 33.33},
                    {'band': 'moderate', 'count': 1, 'share_pct': 33.33},
                    {'band': 'wide', 'count': 1, 'share_pct': 33.33},
                ])

                lim = self.client.get('/api/spread/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['min_span'], 40)

    def test_parity_endpoint_computes_hypergeometric_odd_even_and_alternating_stats(self):
        self.assertEqual(self.client.get('/api/parity/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/parity/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/parity/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},      # 3 odd (balanced), alternating=True
                    {'draw_id': '002', 'numbers': [1, 3, 5, 7, 9, 11]},     # 6 odd (not balanced), alternating=False
                    {'draw_id': '003', 'numbers': [2, 4, 6, 7, 9, 11]},     # 3 odd (balanced), alternating=False
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/parity/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['odd_pool'], 23)
                self.assertEqual(data['even_pool'], 22)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['mean_odd_count'], 4.0)
                self.assertEqual(data['theoretical_mean_odd'], 3.07)
                self.assertEqual(data['balanced_parity_draws'], 2)
                self.assertEqual(data['balanced_parity_share_pct'], 66.67)
                self.assertEqual(data['alternating_draws'], 1)
                self.assertEqual(data['alternating_share_pct'], 33.33)
                theo_sum = sum(row['theoretical_pct'] for row in data['odd_count_distribution'])
                self.assertAlmostEqual(theo_sum, 100.0, delta=0.1)

                lim = self.client.get('/api/parity/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['alternating_draws'], 0)

    def test_primes_endpoint_computes_exact_hypergeometric_prime_distribution(self):
        self.assertEqual(self.client.get('/api/primes/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/primes/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/primes/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 4, 6, 8, 9, 10]},    # 0 primes
                    {'draw_id': '002', 'numbers': [2, 3, 5, 7, 10, 12]},   # 4 primes (prime-heavy)
                    {'draw_id': '003', 'numbers': [11, 13, 14, 15, 16, 18]},  # 2 primes
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/primes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['prime_pool'], 14)
                self.assertEqual(data['non_prime_pool'], 31)
                self.assertEqual(data['primes'], [2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43])
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['mean_prime_count'], 2.0)
                self.assertEqual(data['theoretical_mean_prime'], 1.87)
                self.assertEqual(data['zero_prime_draws'], 1)
                self.assertEqual(data['zero_prime_share_pct'], 33.33)
                self.assertEqual(data['theoretical_zero_prime_pct'], 9.04)
                self.assertEqual(data['prime_heavy_draws'], 1)
                self.assertEqual(data['prime_heavy_share_pct'], 33.33)
                theo_sum = sum(row['theoretical_pct'] for row in data['prime_count_distribution'])
                self.assertAlmostEqual(theo_sum, 100.0, delta=0.1)

                lim = self.client.get('/api/primes/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['zero_prime_draws'], 0)
                self.assertEqual(lim.get_json()['prime_heavy_draws'], 0)

    def test_quadrants_endpoint_computes_four_zone_shares_and_exact_full_coverage_odds(self):
        self.assertEqual(self.client.get('/api/quadrants/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/quadrants/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/quadrants/power655').status_code, 404)

                # Mega 6/45 zones: [1..12], [13..23], [24..34], [35..45]
                draws = [
                    {'draw_id': '001', 'numbers': [1, 13, 24, 35, 36, 37]},   # hits all 4 zones, max=3
                    {'draw_id': '002', 'numbers': [2, 3, 4, 14, 25, 26]},     # misses zone 4, max=3
                    {'draw_id': '003', 'numbers': [5, 15, 27, 38, 39, 40]},   # hits all 4 zones, max=3
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/quadrants/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['full_coverage_draws'], 2)
                self.assertEqual(data['full_coverage_share_pct'], 66.67)
                self.assertEqual(data['theoretical_full_coverage_pct'], 43.3)
                self.assertEqual([z['size'] for z in data['zones']], [12, 11, 11, 11])
                self.assertAlmostEqual(sum(z['theoretical_ball_share_pct'] for z in data['zones']), 100.0, delta=0.1)

                lim = self.client.get('/api/quadrants/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                self.assertEqual(lim.get_json()['full_coverage_draws'], 1)

    def test_triplets_endpoint_computes_top_three_combos_and_exact_hypergeometric_odds(self):
        self.assertEqual(self.client.get('/api/triplets/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/triplets/mega645?top=0').status_code, 400)
        self.assertEqual(self.client.get('/api/triplets/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/triplets/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [3, 11, 22, 30, 35, 41]},
                    {'draw_id': '002', 'numbers': [3, 11, 22, 31, 38, 44]},
                    {'draw_id': '003', 'numbers': [1, 3, 11, 22, 40, 45]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/triplets/mega645?top=5')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['total_possible_triplets'], 14190)
                self.assertEqual(data['single_triplet_draw_prob_pct'], 0.1409)
                self.assertEqual(len(data['top_triplets']), 5)
                top1 = data['top_triplets'][0]
                self.assertEqual(top1['numbers'], [3, 11, 22])
                self.assertEqual(top1['count'], 3)
                self.assertEqual(top1['draw_share_pct'], 100.0)
                self.assertGreater(top1['lift_vs_expected'], 100.0)

                lim = self.client.get('/api/triplets/mega645?top=1&limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(len(lim_json['top_triplets']), 1)

    def test_digital_roots_endpoint_computes_root_shares_and_exact_distinct_odds(self):
        self.assertEqual(self.client.get('/api/digital-roots/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/digital-roots/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/digital-roots/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                    {'draw_id': '002', 'numbers': [1, 10, 19, 28, 37, 2]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/digital-roots/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['all_distinct_roots_draws'], 1)
                self.assertEqual(data['all_distinct_roots_share_pct'], 50.0)
                self.assertEqual(data['theoretical_all_distinct_roots_pct'], 16.11)
                self.assertEqual(len(data['roots']), 9)
                by_root = {item['root']: item for item in data['roots']}
                self.assertEqual(by_root[1]['pool_count'], 5)
                self.assertEqual(by_root[1]['ball_count'], 6)
                self.assertEqual(by_root[1]['ball_share_pct'], 50.0)
                self.assertEqual(by_root[3]['draw_sum_count'], 1)
                self.assertEqual(by_root[7]['draw_sum_count'], 1)

                lim = self.client.get('/api/digital-roots/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['all_distinct_roots_draws'], 0)

    def test_squares_endpoint_computes_exact_hypergeometric_square_odds(self):
        self.assertEqual(self.client.get('/api/squares/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/squares/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/squares/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 4, 9, 2, 3, 5]},
                    {'draw_id': '002', 'numbers': [2, 3, 5, 6, 7, 8]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/squares/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['square_pool_count'], 6)
                self.assertEqual(data['squares'], [1, 4, 9, 16, 25, 36])
                self.assertEqual(data['zero_square_draws'], 1)
                self.assertEqual(data['zero_square_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_square_pct'], 40.06)
                self.assertEqual(data['mean_squares_per_draw'], 1.5)
                self.assertEqual(data['expected_squares_per_draw'], 0.8)
                by_k = {row['square_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_sq = {row['number']: row for row in data['square_balls']}
                self.assertEqual(by_sq[9]['root'], 3)
                self.assertEqual(by_sq[9]['count'], 1)
                self.assertEqual(by_sq[36]['count'], 0)

                lim = self.client.get('/api/squares/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_square_draws'], 1)

    def test_fibonacci_endpoint_computes_exact_hypergeometric_fibonacci_odds(self):
        self.assertEqual(self.client.get('/api/fibonacci/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/fibonacci/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/fibonacci/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 4, 6, 7]},
                    {'draw_id': '002', 'numbers': [4, 6, 7, 9, 10, 11]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/fibonacci/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['fibonacci_pool_count'], 8)
                self.assertEqual(data['fibonacci_numbers'], [1, 2, 3, 5, 8, 13, 21, 34])
                self.assertEqual(data['zero_fibonacci_draws'], 1)
                self.assertEqual(data['zero_fibonacci_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_fibonacci_pct'], 28.54)
                self.assertEqual(data['mean_fibonacci_per_draw'], 1.5)
                self.assertEqual(data['expected_fibonacci_per_draw'], 1.0667)
                by_k = {row['fibonacci_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_fib = {row['number']: row for row in data['fibonacci_balls']}
                self.assertEqual(by_fib[1]['rank'], 1)
                self.assertEqual(by_fib[1]['count'], 1)
                self.assertEqual(by_fib[34]['rank'], 8)
                self.assertEqual(by_fib[34]['count'], 0)

                lim = self.client.get('/api/fibonacci/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_fibonacci_draws'], 1)

    def test_triangular_endpoint_computes_exact_hypergeometric_triangular_odds(self):
        self.assertEqual(self.client.get('/api/triangular/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/triangular/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/triangular/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 3, 6, 2, 4, 5]},
                    {'draw_id': '002', 'numbers': [2, 4, 5, 7, 8, 9]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/triangular/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['triangular_pool_count'], 9)
                self.assertEqual(data['triangular_numbers'], [1, 3, 6, 10, 15, 21, 28, 36, 45])
                self.assertEqual(data['zero_triangular_draws'], 1)
                self.assertEqual(data['zero_triangular_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_triangular_pct'], 23.91)
                self.assertEqual(data['mean_triangular_per_draw'], 1.5)
                self.assertEqual(data['expected_triangular_per_draw'], 1.2)
                by_k = {row['triangular_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_tri = {row['number']: row for row in data['triangular_balls']}
                self.assertEqual(by_tri[1]['index'], 1)
                self.assertEqual(by_tri[1]['count'], 1)
                self.assertEqual(by_tri[45]['index'], 9)
                self.assertEqual(by_tri[45]['count'], 0)

                lim = self.client.get('/api/triangular/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_triangular_draws'], 1)

    def test_palindromes_endpoint_computes_exact_hypergeometric_palindrome_odds(self):
        self.assertEqual(self.client.get('/api/palindromes/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/palindromes/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/palindromes/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 11, 22, 12, 13, 14]},
                    {'draw_id': '002', 'numbers': [10, 12, 13, 14, 15, 16]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/palindromes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['palindrome_pool_count'], 13)
                self.assertEqual(
                    data['palindrome_numbers'],
                    [1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 22, 33, 44],
                )
                self.assertEqual(data['zero_palindrome_draws'], 1)
                self.assertEqual(data['zero_palindrome_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_palindrome_pct'], 11.13)
                self.assertEqual(data['mean_palindrome_per_draw'], 1.5)
                self.assertEqual(data['expected_palindrome_per_draw'], 1.7333)
                by_k = {row['palindrome_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_pal = {row['number']: row for row in data['palindrome_balls']}
                self.assertEqual(by_pal[11]['index'], 10)
                self.assertEqual(by_pal[11]['count'], 1)
                self.assertEqual(by_pal[44]['index'], 13)
                self.assertEqual(by_pal[44]['count'], 0)

                lim = self.client.get('/api/palindromes/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_palindrome_draws'], 1)

    def test_twin_primes_endpoint_computes_exact_hypergeometric_twin_prime_odds(self):
        self.assertEqual(self.client.get('/api/twin-primes/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/twin-primes/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/twin-primes/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [3, 5, 7, 1, 2, 4]},
                    {'draw_id': '002', 'numbers': [1, 2, 4, 6, 8, 10]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/twin-primes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['twin_prime_pool_count'], 11)
                self.assertEqual(
                    data['twin_prime_numbers'],
                    [3, 5, 7, 11, 13, 17, 19, 29, 31, 41, 43],
                )
                self.assertEqual(data['zero_twin_prime_draws'], 1)
                self.assertEqual(data['zero_twin_prime_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_twin_prime_pct'], 16.51)
                self.assertEqual(data['mean_twin_prime_per_draw'], 1.5)
                self.assertEqual(data['expected_twin_prime_per_draw'], 1.4667)
                by_k = {row['twin_prime_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_tp = {row['number']: row for row in data['twin_prime_balls']}
                self.assertEqual(by_tp[3]['index'], 1)
                self.assertEqual(by_tp[3]['count'], 1)
                self.assertEqual(by_tp[43]['index'], 11)
                self.assertEqual(by_tp[43]['count'], 0)

                lim = self.client.get('/api/twin-primes/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_twin_prime_draws'], 1)

    def test_harshad_endpoint_computes_exact_hypergeometric_harshad_odds(self):
        self.assertEqual(self.client.get('/api/harshad/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/harshad/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/harshad/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 10, 12, 18, 21, 24]},
                    {'draw_id': '002', 'numbers': [11, 13, 14, 15, 16, 17]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/harshad/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['harshad_pool_count'], 21)
                self.assertEqual(
                    data['harshad_numbers'],
                    [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 18, 20, 21, 24, 27, 30, 36, 40, 42, 45],
                )
                self.assertEqual(data['zero_harshad_draws'], 1)
                self.assertEqual(data['zero_harshad_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_harshad_pct'], 1.65)
                self.assertEqual(data['mean_harshad_per_draw'], 3.0)
                self.assertEqual(data['expected_harshad_per_draw'], 2.8)
                by_k = {row['harshad_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[6]['observed_draws'], 1)
                by_h = {row['number']: row for row in data['harshad_balls']}
                self.assertEqual(by_h[1]['index'], 1)
                self.assertEqual(by_h[1]['count'], 1)
                self.assertEqual(by_h[45]['index'], 21)
                self.assertEqual(by_h[45]['count'], 0)

                lim = self.client.get('/api/harshad/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_harshad_draws'], 1)

    def test_semiprimes_endpoint_computes_exact_hypergeometric_semiprime_odds(self):
        self.assertEqual(self.client.get('/api/semiprimes/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/semiprimes/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/semiprimes/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [4, 6, 9, 10, 14, 15]},
                    {'draw_id': '002', 'numbers': [1, 2, 3, 5, 7, 11]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/semiprimes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['semiprime_pool_count'], 15)
                self.assertEqual(
                    data['semiprime_numbers'],
                    [4, 6, 9, 10, 14, 15, 21, 22, 25, 26, 33, 34, 35, 38, 39],
                )
                self.assertEqual(data['zero_semiprime_draws'], 1)
                self.assertEqual(data['zero_semiprime_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_semiprime_pct'], 7.29)
                self.assertEqual(data['mean_semiprime_per_draw'], 3.0)
                self.assertEqual(data['expected_semiprime_per_draw'], 2.0)
                by_k = {row['semiprime_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[6]['observed_draws'], 1)
                by_sp = {row['number']: row for row in data['semiprime_balls']}
                self.assertEqual(by_sp[4]['index'], 1)
                self.assertEqual(by_sp[4]['count'], 1)
                self.assertEqual(by_sp[39]['index'], 15)
                self.assertEqual(by_sp[39]['count'], 0)

                lim = self.client.get('/api/semiprimes/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_semiprime_draws'], 1)

    def test_abundant_endpoint_computes_exact_hypergeometric_abundant_odds(self):
        self.assertEqual(self.client.get('/api/abundant/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/abundant/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/abundant/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [12, 18, 20, 24, 30, 36]},
                    {'draw_id': '002', 'numbers': [1, 2, 3, 5, 7, 11]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/abundant/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['abundant_pool_count'], 8)
                self.assertEqual(data['abundant_numbers'], [12, 18, 20, 24, 30, 36, 40, 42])
                self.assertEqual(data['zero_abundant_draws'], 1)
                self.assertEqual(data['zero_abundant_share_pct'], 50.0)
                self.assertEqual(data['theoretical_zero_abundant_pct'], 28.54)
                self.assertEqual(data['mean_abundant_per_draw'], 3.0)
                self.assertEqual(data['expected_abundant_per_draw'], 1.0667)
                by_k = {row['abundant_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[6]['observed_draws'], 1)
                by_ab = {row['number']: row for row in data['abundant_balls']}
                self.assertEqual(by_ab[12]['index'], 1)
                self.assertEqual(by_ab[12]['count'], 1)
                self.assertEqual(by_ab[42]['index'], 8)
                self.assertEqual(by_ab[42]['count'], 0)

                lim = self.client.get('/api/abundant/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_abundant_draws'], 1)

    def test_pentagonal_endpoint_computes_exact_hypergeometric_pentagonal_odds(self):
        self.assertEqual(self.client.get('/api/pentagonal/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/pentagonal/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/pentagonal/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 5, 12, 22, 35, 40]},
                    {'draw_id': '002', 'numbers': [2, 3, 4, 6, 7, 8]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/pentagonal/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['pentagonal_pool_count'], 5)
                self.assertEqual(data['pentagonal_numbers'], [1, 5, 12, 22, 35])
                self.assertEqual(data['zero_pentagonal_draws'], 1)
                self.assertEqual(data['zero_pentagonal_share_pct'], 50.0)
                self.assertAlmostEqual(
                    sum(row['theoretical_pct'] for row in data['count_distribution']),
                    100.0,
                    places=1,
                )
                by_k = {row['pentagonal_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[5]['observed_draws'], 1)
                by_p = {row['number']: row for row in data['pentagonal_balls']}
                self.assertEqual(by_p[1]['index'], 1)
                self.assertEqual(by_p[1]['count'], 1)
                self.assertEqual(by_p[35]['index'], 5)
                self.assertEqual(by_p[35]['count'], 1)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 5, 12, 22, 35, 51]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/pentagonal/power655').get_json()
                self.assertEqual(p655['pentagonal_pool_count'], 6)
                self.assertEqual(p655['pentagonal_numbers'], [1, 5, 12, 22, 35, 51])

                lim = self.client.get('/api/pentagonal/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_pentagonal_draws'], 1)

    def test_tetrahedral_endpoint_computes_exact_hypergeometric_tetrahedral_odds(self):
        self.assertEqual(self.client.get('/api/tetrahedral/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/tetrahedral/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/tetrahedral/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 4, 10, 20, 35, 42]},
                    {'draw_id': '002', 'numbers': [2, 3, 5, 6, 7, 8]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/tetrahedral/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['tetrahedral_pool_count'], 5)
                self.assertEqual(data['tetrahedral_numbers'], [1, 4, 10, 20, 35])
                self.assertEqual(data['zero_tetrahedral_draws'], 1)
                self.assertEqual(data['zero_tetrahedral_share_pct'], 50.0)
                self.assertAlmostEqual(
                    sum(row['theoretical_pct'] for row in data['count_distribution']),
                    100.0,
                    places=1,
                )
                by_k = {row['tetrahedral_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[5]['observed_draws'], 1)
                by_t = {row['number']: row for row in data['tetrahedral_balls']}
                self.assertEqual(by_t[1]['index'], 1)
                self.assertEqual(by_t[1]['count'], 1)
                self.assertEqual(by_t[35]['index'], 5)
                self.assertEqual(by_t[35]['count'], 1)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 4, 10, 20, 35, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/tetrahedral/power655').get_json()
                self.assertEqual(p655['tetrahedral_pool_count'], 5)
                self.assertEqual(p655['tetrahedral_numbers'], [1, 4, 10, 20, 35])

                lim = self.client.get('/api/tetrahedral/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_tetrahedral_draws'], 1)

    def test_cubes_endpoint_computes_exact_hypergeometric_cube_odds(self):
        self.assertEqual(self.client.get('/api/cubes/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/cubes/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/cubes/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 8, 27, 30, 31, 32]},
                    {'draw_id': '002', 'numbers': [2, 3, 4, 5, 6, 7]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/cubes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['cube_pool_count'], 3)
                self.assertEqual(data['cube_numbers'], [1, 8, 27])
                self.assertEqual(data['zero_cube_draws'], 1)
                self.assertEqual(data['zero_cube_share_pct'], 50.0)
                self.assertAlmostEqual(
                    sum(row['theoretical_pct'] for row in data['count_distribution']),
                    100.0,
                    places=1,
                )
                by_k = {row['cube_count']: row for row in data['count_distribution']}
                self.assertEqual(by_k[0]['observed_draws'], 1)
                self.assertEqual(by_k[3]['observed_draws'], 1)
                by_c = {row['number']: row for row in data['cube_balls']}
                self.assertEqual(by_c[1]['index'], 1)
                self.assertEqual(by_c[1]['count'], 1)
                self.assertEqual(by_c[27]['index'], 3)
                self.assertEqual(by_c[27]['count'], 1)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 8, 27, 40, 45, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/cubes/power655').get_json()
                self.assertEqual(p655['cube_pool_count'], 3)
                self.assertEqual(p655['cube_numbers'], [1, 8, 27])

                lim = self.client.get('/api/cubes/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_cube_draws'], 1)

    def test_hexagonal_endpoint_computes_exact_hypergeometric_hexagonal_odds(self):
        self.assertEqual(self.client.get('/api/hexagonal/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/hexagonal/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/hexagonal/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 6, 15, 30, 31, 32]},
                    {'draw_id': '002', 'numbers': [2, 3, 4, 5, 7, 8]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/hexagonal/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['hexagonal_pool_count'], 5)
                self.assertEqual(data['hexagonal_numbers'], [1, 6, 15, 28, 45])
                self.assertEqual(data['zero_hexagonal_draws'], 1)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 6, 28, 45, 50, 51]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/hexagonal/power655').get_json()
                self.assertEqual(p655['hexagonal_pool_count'], 5)
                self.assertEqual(p655['hexagonal_numbers'], [1, 6, 15, 28, 45])

                lim = self.client.get('/api/hexagonal/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_hexagonal_draws'], 1)

    def test_heptagonal_endpoint_computes_exact_hypergeometric_heptagonal_odds(self):
        self.assertEqual(self.client.get('/api/heptagonal/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/heptagonal/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/heptagonal/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 7, 18, 30, 31, 32]},
                    {'draw_id': '002', 'numbers': [2, 3, 4, 5, 6, 8]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/heptagonal/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['heptagonal_pool_count'], 4)
                self.assertEqual(data['heptagonal_numbers'], [1, 7, 18, 34])
                self.assertEqual(data['zero_heptagonal_draws'], 1)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 7, 18, 34, 55, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/heptagonal/power655').get_json()
                self.assertEqual(p655['heptagonal_pool_count'], 5)
                self.assertEqual(p655['heptagonal_numbers'], [1, 7, 18, 34, 55])

                lim = self.client.get('/api/heptagonal/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_heptagonal_draws'], 1)

    def test_octagonal_endpoint_computes_exact_hypergeometric_octagonal_odds(self):
        self.assertEqual(self.client.get('/api/octagonal/max3d').status_code, 400)
        self.assertEqual(self.client.get('/api/octagonal/mega645?limit=0').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                self.assertEqual(self.client.get('/api/octagonal/power655').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 8, 21, 30, 31, 32]},
                    {'draw_id': '002', 'numbers': [2, 3, 4, 5, 6, 7]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/octagonal/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['pool'], 45)
                self.assertEqual(data['drawn'], 6)
                self.assertEqual(data['total_draws'], 2)
                self.assertEqual(data['octagonal_pool_count'], 4)
                self.assertEqual(data['octagonal_numbers'], [1, 8, 21, 40])
                self.assertEqual(data['zero_octagonal_draws'], 1)

                Path(tmpdir, 'power535.json').write_text(
                    json.dumps({'draws': [{'draw_id': 'p1', 'numbers': [1, 8, 21, 30, 35], 'special': 2}]}),
                    encoding='utf-8',
                )
                p535 = self.client.get('/api/octagonal/power535').get_json()
                self.assertEqual(p535['octagonal_pool_count'], 3)
                self.assertEqual(p535['octagonal_numbers'], [1, 8, 21])

                lim = self.client.get('/api/octagonal/mega645?limit=1')
                self.assertEqual(lim.status_code, 200)
                lim_json = lim.get_json()
                self.assertEqual(lim_json['total_draws'], 1)
                self.assertEqual(lim_json['zero_octagonal_draws'], 1)

    def test_ticket_profile_endpoint_computes_hypergeometric_metrics_and_crowding_warnings(self):
        self.assertEqual(self.client.get('/api/ticket-profile/max3d?numbers=1,2,3').status_code, 400)
        self.assertEqual(self.client.get('/api/ticket-profile/mega645?numbers=1,2,3').status_code, 400)
        self.assertEqual(
            self.client.get('/api/ticket-profile/mega645?numbers=1,2,3,4,5,6&limit=0').status_code, 400
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                arith = self.client.get('/api/ticket-profile/mega645?numbers=5,10,15,20,25,30')
                self.assertEqual(arith.status_code, 200)
                a_data = arith.get_json()
                self.assertEqual(a_data['historical_draws'], 0)
                self.assertIsNone(a_data['sum_historical_percentile'])
                self.assertTrue(a_data['is_arithmetic_progression'])
                self.assertEqual(a_data['birthday_balls_count'], 6)
                self.assertEqual(a_data['crowding_risk'], 'high')
                self.assertEqual(a_data['sum'], 105)
                self.assertEqual(a_data['expected_sum'], 138.0)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                    {'draw_id': '002', 'numbers': [40, 41, 42, 43, 44, 45]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                balanced = self.client.post(
                    '/api/ticket-profile/mega645',
                    json={'numbers': [7, 14, 21, 28, 35, 42]},
                )
                self.assertEqual(balanced.status_code, 200)
                b_data = balanced.get_json()
                self.assertEqual(b_data['historical_draws'], 2)
                self.assertEqual(b_data['sum'], 147)
                self.assertEqual(b_data['sum_historical_percentile'], 50.0)
                self.assertEqual(b_data['odd_count'], 3)
                self.assertEqual(b_data['even_count'], 3)
                self.assertEqual(b_data['crowding_risk'], 'high')

                well_spread = self.client.post(
                    '/api/ticket-profile/mega645',
                    json={'numbers': [3, 14, 22, 29, 36, 44]},
                )
                self.assertEqual(well_spread.status_code, 200)
                w_data = well_spread.get_json()
                self.assertEqual(w_data['crowding_risk'], 'low')
                self.assertEqual(w_data['distinct_decades'], 5)
                self.assertEqual(w_data['distinct_last_digits'], 5)

    def test_wheel_coverage_endpoint_builds_abbreviated_wheel_and_validates_inputs(self):
        self.assertEqual(self.client.get('/api/wheel-coverage/max3d?numbers=1,2,3').status_code, 400)
        self.assertEqual(self.client.get('/api/wheel-coverage/mega645?numbers=1,2,3,4,5,6').status_code, 400)
        self.assertEqual(
            self.client.get('/api/wheel-coverage/mega645?numbers=1,2,3,4,5,6,6').status_code, 400
        )
        self.assertEqual(
            self.client.get('/api/wheel-coverage/mega645?numbers=1,2,3,4,5,6,7&guarantee=5').status_code, 400
        )
        self.assertEqual(
            self.client.get('/api/wheel-coverage/mega645?numbers=1,2,3,4,5,6,7&max_tickets=21').status_code, 400
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 20, 30, 40]},
                    {'draw_id': '002', 'numbers': [7, 8, 9, 10, 31, 41]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                full_cover = self.client.get(
                    '/api/wheel-coverage/mega645?numbers=1,2,3,4,5,6,7&guarantee=2&max_tickets=10'
                )
                self.assertEqual(full_cover.status_code, 200)
                fc = full_cover.get_json()
                self.assertEqual(fc['candidate_count'], 7)
                self.assertEqual(fc['total_subsets'], 21)
                self.assertEqual(fc['covered_subsets'], 21)
                self.assertEqual(fc['coverage_pct'], 100.0)
                self.assertGreaterEqual(fc['ticket_count'], 2)
                self.assertLessEqual(fc['ticket_count'], 10)
                self.assertEqual(fc['total_cost_vnd'], fc['ticket_count'] * 10000)
                self.assertEqual(fc['draws_checked'], 2)
                self.assertGreaterEqual(fc['best_ticket_match'], 3)
                self.assertEqual(fc['draws_with_3plus_hit'], 1)

                bounded = self.client.post(
                    '/api/wheel-coverage/power655',
                    json={'numbers': [5, 11, 17, 23, 29, 35, 41, 47, 53], 'guarantee': 3, 'max_tickets': 4},
                )
                self.assertEqual(bounded.status_code, 200)
                bd = bounded.get_json()
                self.assertEqual(bd['ticket_count'], 4)
                self.assertEqual(bd['total_subsets'], 84)
                self.assertGreater(bd['covered_subsets'], 40)
                self.assertEqual(bd['total_cost_vnd'], 40000)

    def test_carryover_endpoint_computes_repeat_odds_and_limits(self):
        self.assertEqual(self.client.get('/api/carryover/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/carryover/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/carryover/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/carryover/mega645').status_code, 404)

                # Single draw: zero transitions yet, theoretical hypergeometric table still returned
                Path(tmpdir, 'mega645.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]}]}),
                    encoding='utf-8',
                )
                one = self.client.get('/api/carryover/mega645')
                self.assertEqual(one.status_code, 200)
                one_data = one.get_json()
                self.assertEqual(one_data['transitions_analyzed'], 0)
                self.assertEqual(one_data['mean_repeat_per_draw'], 0.0)
                self.assertEqual(one_data['latest_draw'], [1, 2, 3, 4, 5, 6])
                self.assertAlmostEqual(one_data['expected_repeat_per_draw'], round(36 / 45, 4), places=4)
                self.assertEqual(one_data['top_repeat_balls'], [])

                # Three draws: 2 transitions -> 2 repeats (1,2), then 1 repeat (2) -> total repeats = 3
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 4, 5, 6]},
                    {'draw_id': '002', 'numbers': [1, 2, 10, 11, 12, 13]},
                    {'draw_id': '003', 'numbers': [2, 20, 21, 22, 23, 24]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/carryover/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['transitions_analyzed'], 2)
                self.assertEqual(data['mean_repeat_per_draw'], 1.5)
                self.assertEqual(data['at_least_one_repeat_draws'], 2)
                self.assertEqual(data['at_least_one_repeat_pct'], 100.0)
                self.assertEqual(data['latest_draw'], [2, 20, 21, 22, 23, 24])
                self.assertEqual(data['top_repeat_balls'][0]['number'], 2)
                self.assertEqual(data['top_repeat_balls'][0]['repeat_hits'], 2)
                self.assertEqual(data['top_repeat_balls'][0]['opportunities'], 2)
                self.assertEqual(data['top_repeat_balls'][0]['repeat_rate_pct'], 100.0)
                self.assertTrue(data['top_repeat_balls'][0]['in_latest_draw'])
                self.assertEqual(sum(row['draws'] for row in data['count_distribution']), 2)

                limited = self.client.get('/api/carryover/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['transitions_analyzed'], 1)
                self.assertEqual(lim_data['mean_repeat_per_draw'], 1.0)

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnCarryoverMixBacktest"', index_html)
        self.assertIn('btnCarryoverMixBacktest', insights_js)
        self.assertIn('/api/carryover/', insights_js)

    def test_first_last_endpoint_computes_order_statistics_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/first-last/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/first-last/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/first-last/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/first-last/mega645').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [2, 10, 15, 22, 30, 44]},
                    {'draw_id': '002', 'numbers': [2, 11, 18, 25, 35, 44]},
                    {'draw_id': '003', 'numbers': [8, 12, 19, 27, 33, 39]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/first-last/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertAlmostEqual(data['expected_min_ball'], round(46 / 7, 4), places=4)
                self.assertAlmostEqual(data['expected_max_ball'], round(6 * 46 / 7, 4), places=4)
                self.assertAlmostEqual(data['mean_min_ball'], round((2 + 2 + 8) / 3, 4), places=4)
                self.assertAlmostEqual(data['mean_max_ball'], round((44 + 44 + 39) / 3, 4), places=4)
                self.assertEqual(data['modal_min_ball'], 2)
                self.assertEqual(data['modal_max_ball'], 44)
                self.assertEqual(data['low_start_le_5_draws'], 2)
                self.assertEqual(data['high_end_ge_pool_minus_4_draws'], 2)
                min_theo_sum = sum(r['theoretical_pct'] for r in data['min_distribution'])
                max_theo_sum = sum(r['theoretical_pct'] for r in data['max_distribution'])
                self.assertTrue(99.5 <= min_theo_sum <= 100.5, f'min_theo_sum={min_theo_sum}')
                self.assertTrue(99.5 <= max_theo_sum <= 100.5, f'max_theo_sum={max_theo_sum}')

                limited = self.client.get('/api/first-last/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['modal_min_ball'], 2)

        power_res = self.client.get('/api/first-last/power655?limit=20')
        self.assertIn(power_res.status_code, (200, 404))
        if power_res.status_code == 200:
            power_data = power_res.get_json()
            self.assertAlmostEqual(power_data['expected_min_ball'], round(56 / 7, 4), places=4)

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnBoundaryOptimalBacktest"', index_html)
        self.assertIn('btnBoundaryOptimalBacktest', insights_js)
        self.assertIn('/api/first-last/', insights_js)

    def test_max_gap_endpoint_computes_exact_gap_odds_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/max-gap/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/max-gap/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/max-gap/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/max-gap/mega645').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 3, 5, 7, 9, 19]},
                    {'draw_id': '002', 'numbers': [2, 12, 14, 16, 18, 20]},
                    {'draw_id': '003', 'numbers': [5, 11, 17, 23, 29, 35]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/max-gap/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['max_possible_gap'], 40)
                self.assertAlmostEqual(data['mean_max_gap'], round((10 + 10 + 6) / 3, 4), places=4)
                self.assertEqual(data['median_max_gap'], 10.0)
                self.assertEqual(data['mode_max_gap'], 10)
                self.assertEqual(data['latest_max_gap'], 6)
                self.assertEqual(data['latest_draw'], [5, 11, 17, 23, 29, 35])
                self.assertAlmostEqual(data['recent_10_avg_max_gap'], round((10 + 10 + 6) / 3, 4), places=4)
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                gap10_row = next(r for r in data['distribution'] if r['gap'] == 10)
                self.assertEqual(gap10_row['draws'], 2)

                limited = self.client.get('/api/max-gap/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_max_gap'], 8.0)

        power_res = self.client.get('/api/max-gap/power655?limit=20')
        self.assertIn(power_res.status_code, (200, 404))
        if power_res.status_code == 200:
            power_data = power_res.get_json()
            self.assertEqual(power_data['max_possible_gap'], 50)
            p_sum = sum(r['theoretical_pct'] for r in power_data['distribution'])
            self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxGapBalancedBacktest"', index_html)
        self.assertIn('btnMaxGapBalancedBacktest', insights_js)
        self.assertIn('/api/max-gap/', insights_js)

    def test_min_gap_endpoint_computes_exact_odds_and_ui_wiring(self):
        import math

        self.assertEqual(self.client.get('/api/min-gap/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/min-gap/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/min-gap/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/min-gap/mega645').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 10, 20, 30, 40]},
                    {'draw_id': '002', 'numbers': [2, 5, 11, 20, 29, 38]},
                    {'draw_id': '003', 'numbers': [3, 6, 9, 15, 22, 30]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/min-gap/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_gap'], 1)
                self.assertEqual(data['max_possible_gap'], 8)
                self.assertAlmostEqual(data['mean_min_gap'], round((1 + 3 + 3) / 3, 4), places=4)
                self.assertEqual(data['median_min_gap'], 3.0)
                self.assertEqual(data['mode_min_gap'], 3)
                self.assertEqual(data['no_consecutive_draws'], 2)
                self.assertAlmostEqual(data['no_consecutive_pct'], round((2 / 3) * 100.0, 2), places=2)
                self.assertAlmostEqual(
                    data['theoretical_no_consecutive_pct'],
                    round((math.comb(40, 6) / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )
                self.assertEqual(data['well_spaced_ge_3_draws'], 2)
                self.assertAlmostEqual(
                    data['theoretical_well_spaced_ge_3_pct'],
                    round((math.comb(35, 6) / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )
                self.assertEqual(data['latest_min_gap'], 3)
                self.assertEqual(data['latest_draw'], [3, 6, 9, 15, 22, 30])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                gap3_row = next(r for r in data['distribution'] if r['gap'] == 3)
                self.assertEqual(gap3_row['draws'], 2)

                limited = self.client.get('/api/min-gap/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_min_gap'], 3.0)
                self.assertEqual(lim_data['no_consecutive_draws'], 2)

        for game, pool, drawn, expected_max in [('power655', 55, 6, 10), ('keno', 80, 20, 4)]:
            live_res = self.client.get(f'/api/min-gap/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['max_possible_gap'], expected_max)
                self.assertAlmostEqual(
                    live_data['theoretical_no_consecutive_pct'],
                    round((math.comb(pool - (drawn - 1), drawn) / math.comb(pool, drawn)) * 100.0, 2),
                    places=2,
                )
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMinGapSpacedBacktest"', index_html)
        self.assertIn('btnMinGapSpacedBacktest', insights_js)
        self.assertIn('/api/min-gap/', insights_js)

    def test_span_endpoint_computes_exact_range_odds_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/span/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/span/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/span/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/span/mega645').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [10, 15, 20, 25, 30, 34]},
                    {'draw_id': '002', 'numbers': [2, 10, 18, 26, 34, 38]},
                    {'draw_id': '003', 'numbers': [4, 12, 20, 28, 34, 40]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/span/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_span'], 5)
                self.assertEqual(data['max_possible_span'], 44)
                self.assertAlmostEqual(data['expected_span'], round(5 * 46 / 7, 4), places=4)
                self.assertAlmostEqual(data['mean_span'], round((24 + 36 + 36) / 3, 4), places=4)
                self.assertEqual(data['median_span'], 36.0)
                self.assertEqual(data['mode_span'], 36)
                self.assertEqual(data['latest_span'], 36)
                self.assertEqual(data['latest_draw'], [4, 12, 20, 28, 34, 40])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                span36_row = next(r for r in data['distribution'] if r['span'] == 36)
                self.assertEqual(span36_row['draws'], 2)

                limited = self.client.get('/api/span/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_span'], 36.0)

        for game, expected_mean in [('power655', 40.0), ('keno', round(19 * 81 / 21, 4))]:
            live_res = self.client.get(f'/api/span/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertAlmostEqual(live_data['expected_span'], expected_mean, places=4)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnSpanBalancedBacktest"', index_html)
        self.assertIn('btnSpanBalancedBacktest', insights_js)
        self.assertIn('/api/span/', insights_js)

    def test_median_ball_endpoint_computes_exact_order_statistic_odds_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/median-ball/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/median-ball/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/median-ball/mega645?limit=5001').status_code, 400)
        self.assertEqual(self.client.get('/api/median-ball/mega645?slot=0').status_code, 400)
        self.assertEqual(self.client.get('/api/median-ball/mega645?slot=7').status_code, 400)
        self.assertEqual(self.client.get('/api/median-ball/mega645?slot=abc').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/median-ball/mega645').status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/median-ball/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['slot'], 3)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_ball'], 3)
                self.assertEqual(data['max_possible_ball'], 42)
                self.assertAlmostEqual(data['expected_ball'], round(3 * 46 / 7, 4), places=4)
                self.assertAlmostEqual(data['mean_ball'], round((18 + 22 + 22) / 3, 4), places=4)
                self.assertEqual(data['median_ball'], 22.0)
                self.assertEqual(data['mode_ball'], 22)
                self.assertEqual(data['latest_ball'], 22)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row22 = next(r for r in data['distribution'] if r['ball'] == 22)
                self.assertEqual(row22['draws'], 2)

                slot4 = self.client.get('/api/median-ball/mega645?slot=4')
                self.assertEqual(slot4.status_code, 200)
                s4 = slot4.get_json()
                self.assertEqual(s4['slot'], 4)
                self.assertEqual(s4['min_possible_ball'], 4)
                self.assertEqual(s4['max_possible_ball'], 43)
                self.assertAlmostEqual(s4['expected_ball'], round(4 * 46 / 7, 4), places=4)
                self.assertEqual(s4['median_ball'], 27.0)
                self.assertEqual(s4['latest_ball'], 30)

                limited = self.client.get('/api/median-ball/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_ball'], 22.0)

        for game, expected_slot, expected_mean in [('power655', 3, 24.0), ('keno', 10, round(10 * 81 / 21, 4))]:
            live_res = self.client.get(f'/api/median-ball/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['slot'], expected_slot)
                self.assertAlmostEqual(live_data['expected_ball'], expected_mean, places=4)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMedianAnchorBacktest"', index_html)
        self.assertIn('btnMedianAnchorBacktest', insights_js)
        self.assertIn('/api/median-ball/', insights_js)

    def test_interquartile_endpoint_computes_exact_combinatorial_iqr_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/interquartile/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/interquartile/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/interquartile/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/interquartile/mega645').status_code, 404)

                # Q1 is slot 2 (index 1), Q3 is slot 5 (index 4): IQRs = 22, 27, 26
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/interquartile/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['q1_slot'], 2)
                self.assertEqual(data['q3_slot'], 5)
                self.assertEqual(data['step'], 3)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_iqr'], 3)
                self.assertEqual(data['max_possible_iqr'], 42)
                self.assertAlmostEqual(data['expected_iqr'], round(3 * 46 / 7, 4), places=4)
                self.assertAlmostEqual(data['mean_iqr'], round((22 + 27 + 26) / 3, 4), places=4)
                self.assertEqual(data['median_iqr'], 26.0)
                self.assertEqual(data['latest_iqr'], 26)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row27 = next(r for r in data['distribution'] if r['iqr'] == 27)
                self.assertEqual(row27['draws'], 1)

                limited = self.client.get('/api/interquartile/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_iqr'], (27 + 26) / 2, places=4)

        for game, exp_q1, exp_q3, exp_mean in [
            ('power655', 2, 5, round(3 * 56 / 7, 4)),
            ('keno', 5, 15, round(10 * 81 / 21, 4)),
        ]:
            live_res = self.client.get(f'/api/interquartile/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['q1_slot'], exp_q1)
                self.assertEqual(live_data['q3_slot'], exp_q3)
                self.assertAlmostEqual(live_data['expected_iqr'], exp_mean, places=4)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnIqrBalancedBacktest"', index_html)
        self.assertIn('btnIqrBalancedBacktest', insights_js)
        self.assertIn('/api/interquartile/', insights_js)

    def test_extremes_sum_endpoint_computes_exact_combinatorial_symmetry_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/extremes-sum/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/extremes-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/extremes-sum/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/extremes-sum/mega645').status_code, 404)

                # extremes_sum = min + max -> 45, 44, 48
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/extremes-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 7)
                self.assertEqual(data['max_possible_sum'], 85)
                self.assertEqual(data['expected_extremes_sum'], 46.0)
                self.assertAlmostEqual(data['mean_extremes_sum'], round((45 + 44 + 48) / 3, 4), places=4)
                self.assertEqual(data['median_extremes_sum'], 45.0)
                self.assertEqual(data['latest_extremes_sum'], 48)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row44 = next(r for r in data['distribution'] if r['extremes_sum'] == 44)
                self.assertEqual(row44['draws'], 1)

                limited = self.client.get('/api/extremes-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_extremes_sum'], 46.0)

        for game, exp_mean in [('power655', 56.0), ('keno', 81.0)]:
            live_res = self.client.get(f'/api/extremes-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['expected_extremes_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnExtremesSumBacktest"', index_html)
        self.assertIn('btnExtremesSumBacktest', insights_js)
        self.assertIn('/api/extremes-sum/', insights_js)

    def test_quartile_sum_endpoint_computes_exact_joint_order_statistics_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/quartile-sum/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/quartile-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/quartile-sum/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/quartile-sum/mega645').status_code, 404)

                # For drawn=6: q1_slot=2 (idx 1), q3_slot=5 (idx 4) -> sums = 42, 43, 50
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/quartile-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['q1_slot'], 2)
                self.assertEqual(data['q3_slot'], 5)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 7)
                self.assertEqual(data['max_possible_sum'], 85)
                self.assertEqual(data['expected_quartile_sum'], 46.0)
                self.assertAlmostEqual(data['mean_quartile_sum'], round((42 + 43 + 50) / 3, 4), places=4)
                self.assertEqual(data['median_quartile_sum'], 43.0)
                self.assertEqual(data['latest_quartile_sum'], 50)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row43 = next(r for r in data['distribution'] if r['quartile_sum'] == 43)
                self.assertEqual(row43['draws'], 1)

                limited = self.client.get('/api/quartile-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_quartile_sum'], 46.5)

        for game, exp_mean in [('power655', 56.0), ('keno', 81.0)]:
            live_res = self.client.get(f'/api/quartile-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['expected_quartile_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnQuartileSumBacktest"', index_html)
        self.assertIn('btnQuartileSumBacktest', insights_js)
        self.assertIn('/api/quartile-sum/', insights_js)

    def test_trimmed_sum_endpoint_computes_exact_weighted_dp_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/trimmed-sum/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/trimmed-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/trimmed-sum/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/trimmed-sum/mega645').status_code, 404)

                # Interior 4 balls -> trimmed sums: 85, 92, 102
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/trimmed-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['interior_count'], 4)
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 14)
                self.assertEqual(data['max_possible_sum'], 170)
                self.assertEqual(data['expected_trimmed_sum'], 92.0)
                self.assertAlmostEqual(data['mean_trimmed_sum'], round((85 + 92 + 102) / 3, 4), places=4)
                self.assertEqual(data['median_trimmed_sum'], 92.0)
                self.assertEqual(data['latest_trimmed_sum'], 102)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row92 = next(r for r in data['distribution'] if r['trimmed_sum'] == 92)
                self.assertEqual(row92['draws'], 1)

                limited = self.client.get('/api/trimmed-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_trimmed_sum'], 97.0)

        for game, exp_count, exp_mean in [('power655', 4, 112.0), ('keno', 18, 729.0)]:
            live_res = self.client.get(f'/api/trimmed-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['interior_count'], exp_count)
                self.assertEqual(live_data['expected_trimmed_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnTrimmedSumBacktest"', index_html)
        self.assertIn('btnTrimmedSumBacktest', insights_js)
        self.assertIn('/api/trimmed-sum/', insights_js)

    def test_interior_span_endpoint_computes_exact_combinatorial_odds_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/interior-span/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/interior-span/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/interior-span/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/interior-span/mega645').status_code, 404)

                # Interior spans d[-2] - d[1]: 32-10=22, 35-8=27, 38-12=26
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/interior-span/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_span'], 3)
                self.assertEqual(data['max_possible_span'], 42)
                self.assertEqual(data['expected_interior_span'], round(3 * 46 / 7, 4))
                self.assertAlmostEqual(data['mean_interior_span'], round((22 + 27 + 26) / 3, 4), places=4)
                self.assertEqual(data['median_interior_span'], 26.0)
                self.assertEqual(data['latest_interior_span'], 26)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row22 = next(r for r in data['distribution'] if r['interior_span'] == 22)
                self.assertEqual(row22['draws'], 1)

                limited = self.client.get('/api/interior-span/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_interior_span'], 26.5)

        for game, exp_min, exp_max in [('power655', 3, 52), ('keno', 17, 77)]:
            live_res = self.client.get(f'/api/interior-span/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_span'], exp_min)
                self.assertEqual(live_data['max_possible_span'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnInteriorSpanBacktest"', index_html)
        self.assertIn('btnInteriorSpanBacktest', insights_js)
        self.assertIn('/api/interior-span/', insights_js)

    def test_second_extremes_endpoint_computes_exact_combinatorial_symmetry_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/second-extremes/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/second-extremes/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/second-extremes/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/second-extremes/mega645').status_code, 404)

                # Second-extremes sums d[1] + d[-2]: 10+32=42, 8+35=43, 12+38=50
                draws = [
                    {'draw_id': '001', 'numbers': [5, 10, 18, 25, 32, 40]},
                    {'draw_id': '002', 'numbers': [2, 8, 22, 27, 35, 42]},
                    {'draw_id': '003', 'numbers': [4, 12, 22, 30, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/second-extremes/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 7)
                self.assertEqual(data['max_possible_sum'], 85)
                self.assertEqual(data['symmetry_midpoint'], 46)
                self.assertEqual(data['expected_second_extremes_sum'], 46.0)
                self.assertAlmostEqual(data['mean_second_extremes_sum'], 45.0, places=4)
                self.assertEqual(data['median_second_extremes_sum'], 43.0)
                self.assertEqual(data['below_midpoint_draws'], 2)
                self.assertEqual(data['at_midpoint_draws'], 0)
                self.assertEqual(data['above_midpoint_draws'], 1)
                self.assertEqual(data['latest_second_extremes_sum'], 50)
                self.assertEqual(data['latest_draw'], [4, 12, 22, 30, 38, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row42 = next(r for r in data['distribution'] if r['second_extremes_sum'] == 42)
                row50 = next(r for r in data['distribution'] if r['second_extremes_sum'] == 50)
                self.assertEqual(row42['draws'], 1)
                self.assertEqual(row42['theoretical_pct'], row50['theoretical_pct'])

                limited = self.client.get('/api/second-extremes/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_second_extremes_sum'], 46.5)

        for game, exp_min, exp_max, exp_mean in [('power655', 7, 105, 56.0), ('keno', 21, 141, 81.0)]:
            live_res = self.client.get(f'/api/second-extremes/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], exp_min)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                self.assertEqual(live_data['expected_second_extremes_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnSecondExtremesBacktest"', index_html)
        self.assertIn('btnSecondExtremesBacktest', insights_js)
        self.assertIn('/api/second-extremes/', insights_js)

    def test_outer_gaps_endpoint_computes_exact_combinatorial_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/outer-gaps/invalid999')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/outer-gaps/mega645?limit=0')
        self.assertEqual(bad_limit.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/outer-gaps/mega645')
                self.assertEqual(missing.status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 18, 25, 44, 45]},
                    {'draw_id': '002', 'numbers': [3, 10, 19, 27, 36, 42]},
                    {'draw_id': '003', 'numbers': [2, 11, 20, 28, 35, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/outer-gaps/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 2)
                self.assertEqual(data['max_possible_sum'], 41)
                self.assertEqual(data['expected_outer_gaps_sum'], 13.1429)
                self.assertAlmostEqual(data['mean_outer_gaps_sum'], 11.0, places=4)
                self.assertEqual(data['median_outer_gaps_sum'], 13.0)
                self.assertEqual(data['tight_wings_draws'], 1)
                self.assertEqual(data['tight_wings_pct'], 33.33)
                self.assertEqual(data['theoretical_tight_wings_pct'], 1.52)
                self.assertEqual(data['latest_outer_gaps_sum'], 18)
                self.assertEqual(data['latest_draw'], [2, 11, 20, 28, 35, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/outer-gaps/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_outer_gaps_sum'], 15.5)

        for game, exp_min, exp_max, exp_mean in [('power655', 2, 51, 16.0), ('keno', 2, 62, 7.7143)]:
            live_res = self.client.get(f'/api/outer-gaps/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], exp_min)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                self.assertEqual(live_data['expected_outer_gaps_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnOuterGapsBacktest"', index_html)
        self.assertIn('btnOuterGapsBacktest', insights_js)
        self.assertIn('/api/outer-gaps/', insights_js)

    def test_edge_clearance_endpoint_computes_exact_telescoping_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/edge-clearance/invalid999')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/edge-clearance/mega645?limit=0')
        self.assertEqual(bad_limit.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/edge-clearance/mega645')
                self.assertEqual(missing.status_code, 404)

                draws = [
                    {'draw_id': '001', 'numbers': [1, 9, 18, 25, 34, 42]},
                    {'draw_id': '002', 'numbers': [4, 11, 20, 28, 36, 42]},
                    {'draw_id': '003', 'numbers': [7, 14, 22, 30, 35, 39]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/edge-clearance/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_clearance'], 0)
                self.assertEqual(data['max_possible_clearance'], 19)
                self.assertEqual(data['expected_edge_clearance'], 2.5534)
                self.assertAlmostEqual(data['mean_edge_clearance'], 3.0, places=4)
                self.assertEqual(data['median_edge_clearance'], 3.0)
                self.assertEqual(data['wall_touch_draws'], 1)
                self.assertEqual(data['wall_touch_pct'], 33.33)
                self.assertEqual(data['theoretical_wall_touch_pct'], 25.15)
                self.assertEqual(data['latest_edge_clearance'], 6)
                self.assertEqual(data['latest_draw'], [7, 14, 22, 30, 35, 39])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/edge-clearance/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_edge_clearance'], 4.5)

        for game, exp_min, exp_max, exp_mean in [('power655', 0, 24, 3.2643), ('keno', 0, 30, 1.2141)]:
            live_res = self.client.get(f'/api/edge-clearance/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_clearance'], exp_min)
                self.assertEqual(live_data['max_possible_clearance'], exp_max)
                self.assertEqual(live_data['expected_edge_clearance'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnEdgeClearanceBacktest"', index_html)
        self.assertIn('btnEdgeClearanceBacktest', insights_js)
        self.assertIn('/api/edge-clearance/', insights_js)

    def test_center_asymmetry_endpoint_computes_exact_order_statistic_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/center-asymmetry/invalid999')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/center-asymmetry/mega645?limit=0')
        self.assertEqual(bad_limit.status_code, 400)

        too_big = self.client.get('/api/center-asymmetry/mega645?limit=5001')
        self.assertEqual(too_big.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/center-asymmetry/mega645')
                self.assertEqual(missing.status_code, 404)

                # For N=45, midpoint=46:
                # [1..45] -> |46-46|=0; [4..44] -> |48-46|=2; [7..43] -> |50-46|=4
                draws = [
                    {'draw_id': '001', 'numbers': [1, 9, 18, 25, 34, 45]},
                    {'draw_id': '002', 'numbers': [4, 11, 20, 28, 36, 44]},
                    {'draw_id': '003', 'numbers': [7, 14, 22, 30, 35, 43]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/center-asymmetry/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_asymmetry'], 0)
                self.assertEqual(data['max_possible_asymmetry'], 39)
                self.assertEqual(data['symmetry_midpoint'], 46)
                self.assertAlmostEqual(data['mean_center_asymmetry'], 2.0, places=4)
                self.assertEqual(data['median_center_asymmetry'], 2.0)
                self.assertEqual(data['perfect_symmetry_draws'], 1)
                self.assertEqual(data['perfect_symmetry_pct'], 33.33)
                self.assertEqual(data['latest_center_asymmetry'], 4)
                self.assertEqual(data['latest_draw'], [7, 14, 22, 30, 35, 43])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/center-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_center_asymmetry'], 3.0, places=4)

        for game, exp_max, exp_mid in [('power655', 49, 56), ('keno', 60, 81)]:
            live_res = self.client.get(f'/api/center-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_asymmetry'], 0)
                self.assertEqual(live_data['max_possible_asymmetry'], exp_max)
                self.assertEqual(live_data['symmetry_midpoint'], exp_mid)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnCenterAsymmetryBacktest"', index_html)
        self.assertIn('btnCenterAsymmetryBacktest', insights_js)
        self.assertIn('/api/center-asymmetry/', insights_js)

    def test_wing_asymmetry_endpoint_computes_exact_combinatorial_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/wing-asymmetry/invalid999')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/wing-asymmetry/mega645?limit=0')
        self.assertEqual(bad_limit.status_code, 400)

        too_big = self.client.get('/api/wing-asymmetry/mega645?limit=5001')
        self.assertEqual(too_big.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/wing-asymmetry/mega645')
                self.assertEqual(missing.status_code, 404)

                # [1,4,...,42,45] -> |(4-1)-(45-42)| = 0
                # [2,3,...,30,36] -> |(3-2)-(36-30)| = 5
                # [5,12,...,39,40] -> |(12-5)-(40-39)| = 6
                draws = [
                    {'draw_id': '001', 'numbers': [1, 4, 15, 25, 42, 45]},
                    {'draw_id': '002', 'numbers': [2, 3, 14, 21, 30, 36]},
                    {'draw_id': '003', 'numbers': [5, 12, 19, 28, 39, 40]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/wing-asymmetry/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_wing_asymmetry'], 0)
                self.assertEqual(data['max_possible_wing_asymmetry'], 39)
                self.assertAlmostEqual(data['mean_wing_asymmetry'], 11.0 / 3.0, places=4)
                self.assertEqual(data['median_wing_asymmetry'], 5.0)
                self.assertEqual(data['equal_wings_draws'], 1)
                self.assertEqual(data['equal_wings_pct'], 33.33)
                self.assertEqual(data['latest_wing_asymmetry'], 6)
                self.assertEqual(data['latest_draw'], [5, 12, 19, 28, 39, 40])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/wing-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_wing_asymmetry'], 5.5, places=4)

        for game, exp_max in [('power655', 49), ('keno', 60)]:
            live_res = self.client.get(f'/api/wing-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_wing_asymmetry'], 0)
                self.assertEqual(live_data['max_possible_wing_asymmetry'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnWingAsymmetryBacktest"', index_html)
        self.assertIn('btnWingAsymmetryBacktest', insights_js)
        self.assertIn('/api/wing-asymmetry/', insights_js)

    def test_max_edge_margin_endpoint_computes_exact_inclusion_exclusion_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/max-edge-margin/invalid999')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/max-edge-margin/mega645?limit=0')
        self.assertEqual(bad_limit.status_code, 400)

        too_big = self.client.get('/api/max-edge-margin/mega645?limit=5001')
        self.assertEqual(too_big.status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/max-edge-margin/mega645')
                self.assertEqual(missing.status_code, 404)

                # [1,4,...,42,45] -> max(0, 0) = 0 (pinned both edges)
                # [2,3,...,30,36] -> max(1, 9) = 9
                # [5,12,...,39,40] -> max(4, 5) = 5
                draws = [
                    {'draw_id': '001', 'numbers': [1, 4, 15, 25, 42, 45]},
                    {'draw_id': '002', 'numbers': [2, 3, 14, 21, 30, 36]},
                    {'draw_id': '003', 'numbers': [5, 12, 19, 28, 39, 40]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/max-edge-margin/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_margin'], 0)
                self.assertEqual(data['max_possible_margin'], 39)
                self.assertAlmostEqual(data['mean_margin'], 14.0 / 3.0, places=4)
                self.assertEqual(data['median_margin'], 5.0)
                self.assertEqual(data['both_edges_pinned_draws'], 1)
                self.assertEqual(data['both_edges_pinned_pct'], 33.33)
                # M = 0 probability = C(43, 4) / C(45, 6) = 30 / 1980 = 1 / 66
                self.assertAlmostEqual(
                    data['theoretical_both_edges_pinned_pct'],
                    round((math.comb(43, 4) / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )
                self.assertEqual(data['latest_margin'], 5)
                self.assertEqual(data['latest_draw'], [5, 12, 19, 28, 39, 40])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/max-edge-margin/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_margin'], 7.0, places=4)

        for game, exp_max in [('power655', 49), ('keno', 60)]:
            live_res = self.client.get(f'/api/max-edge-margin/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_margin'], 0)
                self.assertEqual(live_data['max_possible_margin'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxEdgeMarginBacktest"', index_html)
        self.assertIn('btnMaxEdgeMarginBacktest', insights_js)
        self.assertIn('/api/max-edge-margin/', insights_js)

    def test_min_outer_gap_endpoint_computes_exact_bijection_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/min-outer-gap/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/min-outer-gap/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [2, 3, 15, 24, 38, 44]},     # min(1, 6) = 1
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [4, 9, 17, 26, 35, 41]},     # min(5, 6) = 5
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [1, 8, 19, 27, 36, 45]},     # min(7, 9) = 7
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [5, 11, 20, 29, 34, 40]},    # min(6, 6) = 6
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/min-outer-gap/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/min-outer-gap/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['min_possible_gap'], 1)
                self.assertEqual(data['max_possible_gap'], 20)
                self.assertAlmostEqual(data['mean_min_outer_gap'], 4.75, places=4)
                self.assertAlmostEqual(data['median_min_outer_gap'], 5.5, places=2)
                self.assertEqual(data['wing_adjacent_draws'], 1)
                self.assertAlmostEqual(data['wing_adjacent_pct'], 25.0, places=2)
                self.assertAlmostEqual(
                    data['theoretical_wing_adjacent_pct'],
                    round((1.0 - math.comb(43, 6) / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )
                self.assertEqual(data['latest_min_outer_gap'], 6)
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/min-outer-gap/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_min_outer_gap'], 6.5, places=4)

        for game, exp_max in [('power655', 25), ('keno', 31)]:
            live_res = self.client.get(f'/api/min-outer-gap/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_gap'], 1)
                self.assertEqual(live_data['max_possible_gap'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMinOuterGapBacktest"', index_html)
        self.assertIn('btnMinOuterGapBacktest', insights_js)
        self.assertIn('/api/min-outer-gap/', insights_js)

    def test_max_outer_gap_endpoint_computes_exact_inclusion_exclusion_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/max-outer-gap/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/max-outer-gap/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [2, 3, 15, 24, 38, 39]},     # max(1, 1) = 1
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [4, 9, 17, 26, 35, 41]},     # max(5, 6) = 6
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [1, 8, 19, 27, 36, 45]},     # max(7, 9) = 9
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [5, 11, 20, 29, 34, 40]},    # max(6, 6) = 6
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/max-outer-gap/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/max-outer-gap/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['min_possible_gap'], 1)
                self.assertEqual(data['max_possible_gap'], 40)
                self.assertAlmostEqual(data['mean_max_outer_gap'], 5.5, places=4)
                self.assertAlmostEqual(data['median_max_outer_gap'], 6.0, places=2)
                self.assertEqual(data['both_wings_paired_draws'], 1)
                self.assertAlmostEqual(data['both_wings_paired_pct'], 25.0, places=2)
                self.assertAlmostEqual(
                    data['theoretical_both_wings_paired_pct'],
                    round((math.comb(43, 4) / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )
                self.assertEqual(data['latest_max_outer_gap'], 6)
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/max-outer-gap/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_max_outer_gap'], 7.5, places=4)

        for game, exp_max in [('power655', 50), ('keno', 61)]:
            live_res = self.client.get(f'/api/max-outer-gap/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_gap'], 1)
                self.assertEqual(live_data['max_possible_gap'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxOuterGapBacktest"', index_html)
        self.assertIn('btnMaxOuterGapBacktest', insights_js)
        self.assertIn('/api/max-outer-gap/', insights_js)

    def test_second_center_asymmetry_endpoint_computes_exact_joint_order_statistic_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/second-center-asymmetry/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/second-center-asymmetry/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6), midpoint = 46:
        # [2, 10, 18, 25, 36, 44] -> |10 + 36 - 46| = 0 (perfect symmetry)
        # [3, 12, 19, 27, 38, 42] -> |12 + 38 - 46| = 4
        # [1, 8, 17, 24, 34, 41]  -> |8 + 34 - 46|  = 4
        # [4, 7, 15, 22, 31, 45]  -> |7 + 31 - 46|  = 8
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [2, 10, 18, 25, 36, 44]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [3, 12, 19, 27, 38, 42]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [1, 8, 17, 24, 34, 41]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [4, 7, 15, 22, 31, 45]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/second-center-asymmetry/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/second-center-asymmetry/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_asymmetry'], 0)
                self.assertEqual(data['max_possible_asymmetry'], 39)
                self.assertEqual(data['symmetry_midpoint'], 46)
                self.assertAlmostEqual(data['mean_second_center_asymmetry'], 4.0, places=4)
                self.assertEqual(data['median_second_center_asymmetry'], 4.0)
                self.assertEqual(data['perfect_symmetry_draws'], 1)
                self.assertAlmostEqual(data['perfect_symmetry_pct'], 25.0, places=2)
                self.assertEqual(data['latest_second_center_asymmetry'], 8)
                self.assertEqual(data['latest_draw'], [4, 7, 15, 22, 31, 45])

                exact_sym_ways = sum(
                    (low - 1) * math.comb(46 - 2 * low - 1, 2) * (45 - (46 - low))
                    for low in range(2, 22)
                    if 46 - 2 * low - 1 >= 2
                )
                self.assertAlmostEqual(
                    data['theoretical_perfect_symmetry_pct'],
                    round((exact_sym_ways / math.comb(45, 6)) * 100.0, 2),
                    places=2,
                )

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')

                limited = self.client.get('/api/second-center-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_second_center_asymmetry'], 6.0, places=4)

        for game, exp_max, exp_mid in [('power655', 49, 56), ('keno', 60, 81)]:
            live_res = self.client.get(f'/api/second-center-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_asymmetry'], 0)
                self.assertEqual(live_data['max_possible_asymmetry'], exp_max)
                self.assertEqual(live_data['symmetry_midpoint'], exp_mid)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnSecondCenterAsymmetryBacktest"', index_html)
        self.assertIn('btnSecondCenterAsymmetryBacktest', insights_js)
        self.assertIn('/api/second-center-asymmetry/', insights_js)

    def test_second_edge_clearance_endpoint_computes_exact_telescoping_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/second-edge-clearance/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/second-edge-clearance/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6):
        # [1, 2, 18, 25, 36, 44]  -> min(2 - 1, 45 - 36) = min(1, 9) = 1 (subedge lock)
        # [1, 6, 18, 25, 42, 45]  -> min(6 - 1, 45 - 42) = min(5, 3) = 3
        # [2, 8, 17, 24, 38, 43]  -> min(8 - 1, 45 - 38) = min(7, 7) = 7
        # [3, 11, 19, 27, 36, 44] -> min(11 - 1, 45 - 36) = min(10, 9) = 9
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 2, 18, 25, 36, 44]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [1, 6, 18, 25, 42, 45]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [2, 8, 17, 24, 38, 43]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [3, 11, 19, 27, 36, 44]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/second-edge-clearance/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/second-edge-clearance/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_clearance'], 1)
                self.assertEqual(data['max_possible_clearance'], 20)
                self.assertAlmostEqual(data['mean_second_edge_clearance'], 5.0, places=4)
                self.assertAlmostEqual(data['expected_second_edge_clearance'], 7.6070, places=3)
                self.assertEqual(data['median_second_edge_clearance'], 5.0)
                self.assertEqual(data['subedge_lock_draws'], 1)
                self.assertAlmostEqual(data['subedge_lock_pct'], 25.0, places=2)
                self.assertEqual(data['latest_second_edge_clearance'], 9)
                self.assertEqual(data['latest_draw'], [3, 11, 19, 27, 36, 44])
                self.assertEqual(data['chi_square_df'], 3)
                self.assertEqual(len(data['bins']), 4)
                self.assertEqual([b['label'] for b in data['bins']], ['1..2', '3..4', '5..6', '7+'])

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                bin_sum = sum(b['theoretical_pct'] for b in data['bins'])
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                limited = self.client.get('/api/second-edge-clearance/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_second_edge_clearance'], 8.0, places=4)

        for game, exp_max, exp_mean in [('power655', 25, 9.3893), ('keno', 31, 4.2322)]:
            live_res = self.client.get(f'/api/second-edge-clearance/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_clearance'], 1)
                self.assertEqual(live_data['max_possible_clearance'], exp_max)
                self.assertAlmostEqual(live_data['expected_second_edge_clearance'], exp_mean, places=3)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnSecondEdgeClearanceBacktest"', index_html)
        self.assertIn('btnSecondEdgeClearanceBacktest', insights_js)
        self.assertIn('/api/second-edge-clearance/', insights_js)

    def test_second_edge_margin_endpoint_computes_exact_joint_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/second-edge-margin/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/second-edge-margin/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6):
        # [1, 2, 18, 25, 44, 45]  -> max(2 - 1, 45 - 44) = max(1, 1) = 1 (both subedges pinned)
        # [1, 6, 18, 25, 42, 45]  -> max(6 - 1, 45 - 42) = max(5, 3) = 5
        # [2, 8, 17, 24, 38, 43]  -> max(8 - 1, 45 - 38) = max(7, 7) = 7
        # [3, 11, 19, 27, 36, 44] -> max(11 - 1, 45 - 36) = max(10, 9) = 10
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 2, 18, 25, 44, 45]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [1, 6, 18, 25, 42, 45]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [2, 8, 17, 24, 38, 43]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [3, 11, 19, 27, 36, 44]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/second-edge-margin/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/second-edge-margin/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_margin'], 1)
                self.assertEqual(data['max_possible_margin'], 40)
                self.assertAlmostEqual(data['mean_second_edge_margin'], 5.75, places=4)
                self.assertAlmostEqual(data['expected_second_edge_margin'], 16.6787, places=3)
                self.assertEqual(data['median_second_edge_margin'], 6.0)
                self.assertEqual(data['both_subedges_pinned_draws'], 1)
                self.assertAlmostEqual(data['both_subedges_pinned_pct'], 25.0, places=2)
                self.assertEqual(data['latest_second_edge_margin'], 10)
                self.assertEqual(data['latest_draw'], [3, 11, 19, 27, 36, 44])
                self.assertEqual(data['chi_square_df'], 3)
                self.assertEqual(len(data['bins']), 4)

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                bin_sum = sum(b['theoretical_pct'] for b in data['bins'])
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                limited = self.client.get('/api/second-edge-margin/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_second_edge_margin'], 8.5, places=4)

        for game, exp_max, exp_mean in [('power655', 50, 20.6107), ('keno', 61, 9.1963)]:
            live_res = self.client.get(f'/api/second-edge-margin/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_margin'], 1)
                self.assertEqual(live_data['max_possible_margin'], exp_max)
                self.assertAlmostEqual(live_data['expected_second_edge_margin'], exp_mean, places=3)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnSecondEdgeMarginBacktest"', index_html)
        self.assertIn('btnSecondEdgeMarginBacktest', insights_js)
        self.assertIn('/api/second-edge-margin/', insights_js)

    def test_inner_gaps_endpoint_computes_exact_exchangeable_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/inner-gaps/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/inner-gaps/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6):
        # [1, 4, 5, 22, 23, 45]   -> (5 - 4) + (23 - 22) = 1 + 1 = 2 (both inner shoulders adjacent)
        # [2, 5, 9, 25, 29, 44]   -> (9 - 5) + (29 - 25) = 4 + 4 = 8
        # [3, 8, 15, 24, 30, 42]  -> (15 - 8) + (30 - 24) = 7 + 6 = 13
        # [1, 10, 21, 30, 39, 45] -> (21 - 10) + (39 - 30) = 11 + 9 = 20
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 5, 22, 23, 45]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [2, 5, 9, 25, 29, 44]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [3, 8, 15, 24, 30, 42]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [1, 10, 21, 30, 39, 45]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/inner-gaps/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/inner-gaps/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_gap'], 2)
                self.assertEqual(data['max_possible_gap'], 41)
                self.assertAlmostEqual(data['mean_inner_gaps'], 10.75, places=4)
                self.assertAlmostEqual(data['expected_inner_gaps'], 13.1429, places=3)
                self.assertEqual(data['median_inner_gaps'], 10.5)
                self.assertEqual(data['both_inner_shoulders_adjacent_draws'], 1)
                self.assertAlmostEqual(data['both_inner_shoulders_adjacent_pct'], 25.0, places=2)
                self.assertEqual(data['latest_inner_gaps'], 20)
                self.assertEqual(data['latest_draw'], [1, 10, 21, 30, 39, 45])
                self.assertEqual(data['chi_square_df'], 3)
                self.assertEqual(len(data['bins']), 4)

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                bin_sum = sum(b['theoretical_pct'] for b in data['bins'])
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                limited = self.client.get('/api/inner-gaps/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_inner_gaps'], 16.5, places=4)

        for game, exp_max, exp_mean in [('power655', 51, 16.0), ('keno', 62, 7.7143)]:
            live_res = self.client.get(f'/api/inner-gaps/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_gap'], 2)
                self.assertEqual(live_data['max_possible_gap'], exp_max)
                self.assertAlmostEqual(live_data['expected_inner_gaps'], exp_mean, places=3)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnInnerGapsBacktest"', index_html)
        self.assertIn('btnInnerGapsBacktest', insights_js)
        self.assertIn('/api/inner-gaps/', insights_js)

    def test_shoulder_asymmetry_endpoint_computes_exact_exchangeable_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/shoulder-asymmetry/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/shoulder-asymmetry/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6):
        # [1, 4, 8, 22, 26, 45]   -> |(8 - 4) - (26 - 22)|   = |4 - 4|  = 0 (symmetric inner shoulders)
        # [2, 5, 11, 24, 27, 44]  -> |(11 - 5) - (27 - 24)|  = |6 - 3|  = 3
        # [3, 7, 15, 25, 28, 42]  -> |(15 - 7) - (28 - 25)|  = |8 - 3|  = 5
        # [1, 6, 20, 30, 32, 45]  -> |(20 - 6) - (32 - 30)|  = |14 - 2| = 12
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 8, 22, 26, 45]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [2, 5, 11, 24, 27, 44]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [3, 7, 15, 25, 28, 42]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [1, 6, 20, 30, 32, 45]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/shoulder-asymmetry/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/shoulder-asymmetry/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_asymmetry'], 0)
                self.assertEqual(data['max_possible_asymmetry'], 39)
                self.assertAlmostEqual(data['mean_shoulder_asymmetry'], 5.0, places=4)
                self.assertAlmostEqual(data['expected_shoulder_asymmetry'], 6.0361, places=3)
                self.assertEqual(data['median_shoulder_asymmetry'], 4.0)
                self.assertEqual(data['symmetric_inner_shoulders_draws'], 1)
                self.assertAlmostEqual(data['symmetric_inner_shoulders_pct'], 25.0, places=2)
                self.assertEqual(data['latest_shoulder_asymmetry'], 12)
                self.assertEqual(data['latest_draw'], [1, 6, 20, 30, 32, 45])
                self.assertEqual(data['chi_square_df'], 3)
                self.assertEqual(len(data['bins']), 4)

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                bin_sum = sum(b['theoretical_pct'] for b in data['bins'])
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                limited = self.client.get('/api/shoulder-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_shoulder_asymmetry'], 8.5, places=4)

        for game, exp_max, exp_mean in [('power655', 49, 7.4714), ('keno', 60, 3.2862)]:
            live_res = self.client.get(f'/api/shoulder-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_asymmetry'], 0)
                self.assertEqual(live_data['max_possible_asymmetry'], exp_max)
                self.assertAlmostEqual(live_data['expected_shoulder_asymmetry'], exp_mean, places=3)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnShoulderAsymmetryBacktest"', index_html)
        self.assertIn('btnShoulderAsymmetryBacktest', insights_js)
        self.assertIn('/api/shoulder-asymmetry/', insights_js)

    def test_min_inner_gap_endpoint_computes_exact_exchangeable_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/min-inner-gap/unknown')
        self.assertEqual(bad_game.status_code, 400)

        for bad_q in ('limit=0', 'limit=9999', 'limit=abc'):
            res_bad = self.client.get(f'/api/min-inner-gap/mega645?{bad_q}')
            self.assertEqual(res_bad.status_code, 400)

        # For mega645 (N=45, k=6):
        # [1, 4, 5, 22, 26, 45]   -> min(5 - 4, 26 - 22)  = min(1, 4)  = 1 (inner shoulder adjacent)
        # [2, 5, 8, 22, 27, 44]   -> min(8 - 5, 27 - 22)  = min(3, 5)  = 3
        # [3, 7, 13, 21, 25, 42]  -> min(13 - 7, 25 - 21) = min(6, 4)  = 4
        # [1, 6, 12, 20, 28, 45]  -> min(12 - 6, 28 - 20) = min(6, 8)  = 6
        sample_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 5, 22, 26, 45]},
                {'draw_id': '002', 'date': '2026-01-03', 'numbers': [2, 5, 8, 22, 27, 44]},
                {'draw_id': '003', 'date': '2026-01-05', 'numbers': [3, 7, 13, 21, 25, 42]},
                {'draw_id': '004', 'date': '2026-01-07', 'numbers': [1, 6, 12, 20, 28, 45]},
            ]
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                missing = self.client.get('/api/min-inner-gap/mega645')
                self.assertEqual(missing.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(sample_draws), encoding='utf-8')
                res = self.client.get('/api/min-inner-gap/mega645?limit=500')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 4)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_gap'], 1)
                self.assertEqual(data['max_possible_gap'], 20)
                self.assertAlmostEqual(data['mean_min_inner_gap'], 3.5, places=4)
                self.assertAlmostEqual(data['expected_min_inner_gap'], 3.5534, places=3)
                self.assertEqual(data['median_min_inner_gap'], 3.5)
                self.assertEqual(data['inner_shoulder_adjacent_draws'], 1)
                self.assertAlmostEqual(data['inner_shoulder_adjacent_pct'], 25.0, places=2)
                self.assertAlmostEqual(data['theoretical_inner_shoulder_adjacent_pct'], 25.15, places=2)
                self.assertEqual(data['latest_min_inner_gap'], 6)
                self.assertEqual(data['latest_draw'], [1, 6, 12, 20, 28, 45])
                self.assertEqual(data['chi_square_df'], 3)
                self.assertEqual(len(data['bins']), 4)

                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                bin_sum = sum(b['theoretical_pct'] for b in data['bins'])
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                limited = self.client.get('/api/min-inner-gap/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertAlmostEqual(lim_data['mean_min_inner_gap'], 5.0, places=4)

        for game, exp_max, exp_mean in [('power655', 25, 4.2643), ('keno', 31, 2.2141)]:
            live_res = self.client.get(f'/api/min-inner-gap/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_gap'], 1)
                self.assertEqual(live_data['max_possible_gap'], exp_max)
                self.assertAlmostEqual(live_data['expected_min_inner_gap'], exp_mean, places=3)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMinInnerGapBacktest"', index_html)
        self.assertIn('btnMinInnerGapBacktest', insights_js)
        self.assertIn('/api/min-inner-gap/', insights_js)

    def test_max_inner_gap_endpoint_computes_exact_exchangeable_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/max-inner-gap/invalid645')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/max-inner-gap/power655?limit=notanint')
        self.assertEqual(bad_limit.status_code, 400)

        synth_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 2, 3, 4, 5, 6]},      # max(1, 1) = 1
                {'draw_id': '002', 'date': '2026-01-02', 'numbers': [1, 2, 10, 15, 20, 21]},  # max(8, 5) = 8
                {'draw_id': '003', 'date': '2026-01-03', 'numbers': [2, 5, 8, 12, 22, 30]},   # max(3, 10) = 10
                {'draw_id': '004', 'date': '2026-01-04', 'numbers': [3, 4, 9, 10, 11, 12]},   # max(5, 1) = 5
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                empty_resp = self.client.get('/api/max-inner-gap/mega645')
                self.assertEqual(empty_resp.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(synth_draws), encoding='utf-8')
                resp = self.client.get('/api/max-inner-gap/mega645')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['game_type'], 'mega645')
                self.assertEqual(payload['total_draws'], 4)
                self.assertEqual(payload['min_possible_gap'], 1)
                self.assertEqual(payload['max_possible_gap'], 40)
                self.assertAlmostEqual(payload['expected_max_inner_gap'], 9.5895, places=4)
                self.assertAlmostEqual(payload['mean_max_inner_gap'], 6.0, places=4)
                self.assertEqual(payload['both_inner_shoulders_adjacent_draws'], 1)
                self.assertAlmostEqual(payload['both_inner_shoulders_adjacent_pct'], 25.0, places=2)
                self.assertAlmostEqual(payload['theoretical_both_inner_shoulders_adjacent_pct'], 1.52, places=2)
                self.assertEqual(payload['latest_max_inner_gap'], 5)
                self.assertEqual(payload['chi_square_df'], 3)
                self.assertEqual(len(payload['bins']), 4)
                theo_sum = sum(b['theoretical_pct'] for b in payload['bins'])
                bin_sum = sum(b['share_pct'] for b in payload['bins'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                lim_resp = self.client.get('/api/max-inner-gap/mega645?limit=2')
                self.assertEqual(lim_resp.status_code, 200)
                self.assertEqual(lim_resp.get_json()['total_draws'], 2)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 3, 12, 24, 38, 50]}]}),
                    encoding='utf-8',
                )
                p655_resp = self.client.get('/api/max-inner-gap/power655')
                self.assertEqual(p655_resp.status_code, 200)
                p655 = p655_resp.get_json()
                self.assertEqual(p655['max_possible_gap'], 50)
                self.assertAlmostEqual(p655['expected_max_inner_gap'], 11.7357, places=4)
                self.assertAlmostEqual(p655['theoretical_both_inner_shoulders_adjacent_pct'], 1.01, places=2)

                Path(tmpdir, 'keno.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': list(range(1, 40, 2))}]}),
                    encoding='utf-8',
                )
                keno_resp = self.client.get('/api/max-inner-gap/keno')
                self.assertEqual(keno_resp.status_code, 200)
                keno = keno_resp.get_json()
                self.assertEqual(keno['max_possible_gap'], 61)
                self.assertAlmostEqual(keno['expected_max_inner_gap'], 5.5002, places=4)
                self.assertAlmostEqual(keno['theoretical_both_inner_shoulders_adjacent_pct'], 6.01, places=2)

        repo_root = Path(__file__).resolve().parents[1]
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxInnerGapBacktest"', index_html)
        self.assertIn('btnMaxInnerGapBacktest', insights_js)
        self.assertIn('/api/max-inner-gap/', insights_js)

    def test_third_edge_clearance_endpoint_computes_exact_order_statistic_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/third-edge-clearance/invalid645')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/third-edge-clearance/power655?limit=notanint')
        self.assertEqual(bad_limit.status_code, 400)

        synth_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 2, 3, 4, 5, 6]},       # min(2, 39) = 2
                {'draw_id': '002', 'date': '2026-01-02', 'numbers': [1, 5, 11, 20, 44, 45]},   # min(10, 25) = 10
                {'draw_id': '003', 'date': '2026-01-03', 'numbers': [2, 6, 15, 31, 40, 44]},   # min(14, 14) = 14
                {'draw_id': '004', 'date': '2026-01-04', 'numbers': [3, 8, 17, 25, 35, 42]},   # min(16, 20) = 16
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                empty_resp = self.client.get('/api/third-edge-clearance/mega645')
                self.assertEqual(empty_resp.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(synth_draws), encoding='utf-8')
                resp = self.client.get('/api/third-edge-clearance/mega645')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['game_type'], 'mega645')
                self.assertEqual(payload['total_draws'], 4)
                self.assertEqual(payload['min_possible_gap'], 2)
                self.assertEqual(payload['max_possible_gap'], 21)
                self.assertAlmostEqual(payload['expected_third_edge_clearance'], 13.0418, places=4)
                self.assertAlmostEqual(payload['mean_third_edge_clearance'], 10.5, places=4)
                self.assertEqual(payload['third_edge_packed_draws'], 1)
                self.assertAlmostEqual(payload['third_edge_packed_pct'], 25.0, places=2)
                self.assertAlmostEqual(payload['theoretical_third_edge_packed_pct'], 0.28, places=2)
                self.assertEqual(payload['latest_third_edge_clearance'], 16)
                self.assertEqual(payload['chi_square_df'], 3)
                self.assertEqual(len(payload['bins']), 4)
                theo_sum = sum(b['theoretical_pct'] for b in payload['bins'])
                bin_sum = sum(b['share_pct'] for b in payload['bins'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                lim_resp = self.client.get('/api/third-edge-clearance/mega645?limit=2')
                self.assertEqual(lim_resp.status_code, 200)
                self.assertEqual(lim_resp.get_json()['total_draws'], 2)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 3, 12, 24, 38, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/third-edge-clearance/power655').get_json()
                self.assertEqual(p655['max_possible_gap'], 26)
                self.assertAlmostEqual(p655['expected_third_edge_clearance'], 15.9846, places=4)
                self.assertAlmostEqual(p655['theoretical_third_edge_packed_pct'], 0.15, places=2)

                Path(tmpdir, 'power535.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 15, 22, 35]}]}),
                    encoding='utf-8',
                )
                p535 = self.client.get('/api/third-edge-clearance/power535').get_json()
                self.assertEqual(p535['max_possible_gap'], 17)
                self.assertAlmostEqual(p535['expected_third_edge_clearance'], 11.8722, places=4)
                self.assertAlmostEqual(p535['theoretical_third_edge_packed_pct'], 0.31, places=2)

                Path(tmpdir, 'keno.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': list(range(1, 40, 2))}]}),
                    encoding='utf-8',
                )
                keno = self.client.get('/api/third-edge-clearance/keno').get_json()
                self.assertEqual(keno['max_possible_gap'], 32)
                self.assertAlmostEqual(keno['expected_third_edge_clearance'], 7.4643, places=4)
                self.assertAlmostEqual(keno['theoretical_third_edge_packed_pct'], 2.76, places=2)

        repo_root = Path(__file__).resolve().parents[1]
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnThirdEdgeClearanceBacktest"', index_html)
        self.assertIn('btnThirdEdgeClearanceBacktest', insights_js)
        self.assertIn('/api/third-edge-clearance/', insights_js)

    def test_third_edge_margin_endpoint_computes_exact_order_statistic_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/third-edge-margin/invalid645')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/third-edge-margin/power655?limit=notanint')
        self.assertEqual(bad_limit.status_code, 400)

        synth_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 2, 3, 4, 5, 6]},       # max(2, 41) = 41
                {'draw_id': '002', 'date': '2026-01-02', 'numbers': [1, 5, 11, 20, 44, 45]},   # max(10, 25) = 25
                {'draw_id': '003', 'date': '2026-01-03', 'numbers': [2, 6, 15, 31, 40, 44]},   # max(14, 14) = 14
                {'draw_id': '004', 'date': '2026-01-04', 'numbers': [3, 8, 17, 25, 35, 42]},   # max(16, 20) = 20
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                empty_resp = self.client.get('/api/third-edge-margin/mega645')
                self.assertEqual(empty_resp.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(synth_draws), encoding='utf-8')
                resp = self.client.get('/api/third-edge-margin/mega645')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['game_type'], 'mega645')
                self.assertEqual(payload['total_draws'], 4)
                self.assertEqual(payload['min_possible_margin'], 2)
                self.assertEqual(payload['max_possible_margin'], 41)
                self.assertAlmostEqual(payload['expected_third_edge_margin'], 24.3868, places=4)
                self.assertAlmostEqual(payload['mean_third_edge_margin'], 25.0, places=4)
                self.assertEqual(payload['third_edge_margin_min_draws'], 0)
                self.assertAlmostEqual(payload['third_edge_margin_min_pct'], 0.0, places=2)
                self.assertAlmostEqual(payload['theoretical_third_edge_margin_min_pct'], 0.0, places=2)
                self.assertEqual(payload['latest_third_edge_margin'], 20)
                self.assertEqual(payload['chi_square_df'], 3)
                self.assertEqual(len(payload['bins']), 4)
                theo_sum = sum(b['theoretical_pct'] for b in payload['bins'])
                bin_sum = sum(b['share_pct'] for b in payload['bins'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                lim_resp = self.client.get('/api/third-edge-margin/mega645?limit=2')
                self.assertEqual(lim_resp.status_code, 200)
                self.assertEqual(lim_resp.get_json()['total_draws'], 2)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 3, 12, 24, 38, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/third-edge-margin/power655').get_json()
                self.assertEqual(p655['min_possible_margin'], 2)
                self.assertEqual(p655['max_possible_margin'], 51)
                self.assertAlmostEqual(p655['expected_third_edge_margin'], 30.0154, places=4)
                self.assertAlmostEqual(p655['theoretical_third_edge_margin_min_pct'], 0.0, places=2)

                Path(tmpdir, 'power535.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 15, 22, 35]}]}),
                    encoding='utf-8',
                )
                p535 = self.client.get('/api/third-edge-margin/power535').get_json()
                self.assertEqual(p535['min_possible_margin'], 17)
                self.assertEqual(p535['max_possible_margin'], 32)
                self.assertAlmostEqual(p535['expected_third_edge_margin'], 22.1278, places=4)
                self.assertAlmostEqual(p535['theoretical_third_edge_margin_min_pct'], 5.70, places=2)

                Path(tmpdir, 'keno.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': list(range(1, 40, 2))}]}),
                    encoding='utf-8',
                )
                keno = self.client.get('/api/third-edge-margin/keno').get_json()
                self.assertEqual(keno['min_possible_margin'], 2)
                self.assertEqual(keno['max_possible_margin'], 62)
                self.assertAlmostEqual(keno['expected_third_edge_margin'], 13.6786, places=4)
                self.assertAlmostEqual(keno['theoretical_third_edge_margin_min_pct'], 0.01, places=2)

        repo_root = Path(__file__).resolve().parents[1]
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnThirdEdgeMarginBacktest"', index_html)
        self.assertIn('btnThirdEdgeMarginBacktest', insights_js)
        self.assertIn('/api/third-edge-margin/', insights_js)

    def test_third_center_asymmetry_endpoint_computes_exact_order_statistic_odds_and_ui_wiring(self):
        bad_game = self.client.get('/api/third-center-asymmetry/invalid645')
        self.assertEqual(bad_game.status_code, 400)

        bad_limit = self.client.get('/api/third-center-asymmetry/power655?limit=notanint')
        self.assertEqual(bad_limit.status_code, 400)

        synth_draws = {
            'draws': [
                {'draw_id': '001', 'date': '2026-01-01', 'numbers': [2, 8, 16, 30, 38, 44]},    # |16 + 30 - 46| = 0
                {'draw_id': '002', 'date': '2026-01-02', 'numbers': [1, 5, 11, 31, 41, 45]},    # |11 + 31 - 46| = 4
                {'draw_id': '003', 'date': '2026-01-03', 'numbers': [1, 4, 10, 28, 39, 43]},    # |10 + 28 - 46| = 8
                {'draw_id': '004', 'date': '2026-01-04', 'numbers': [3, 6, 12, 22, 35, 42]},    # |12 + 22 - 46| = 12
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                empty_resp = self.client.get('/api/third-center-asymmetry/mega645')
                self.assertEqual(empty_resp.status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps(synth_draws), encoding='utf-8')
                resp = self.client.get('/api/third-center-asymmetry/mega645')
                self.assertEqual(resp.status_code, 200)
                payload = resp.get_json()
                self.assertEqual(payload['game_type'], 'mega645')
                self.assertEqual(payload['total_draws'], 4)
                self.assertEqual(payload['min_possible_asymmetry'], 0)
                self.assertEqual(payload['max_possible_asymmetry'], 39)
                self.assertEqual(payload['symmetry_midpoint'], 46)
                self.assertAlmostEqual(payload['expected_third_center_asymmetry'], 11.3449, places=4)
                self.assertAlmostEqual(payload['mean_third_center_asymmetry'], 6.0, places=4)
                self.assertEqual(payload['perfect_third_symmetry_draws'], 1)
                self.assertAlmostEqual(payload['perfect_third_symmetry_pct'], 25.0, places=2)
                self.assertAlmostEqual(payload['theoretical_perfect_third_symmetry_pct'], 2.50, places=2)
                self.assertEqual(payload['latest_third_center_asymmetry'], 12)
                self.assertEqual(payload['chi_square_df'], 3)
                self.assertEqual(len(payload['bins']), 4)
                theo_sum = sum(b['theoretical_pct'] for b in payload['bins'])
                bin_sum = sum(b['share_pct'] for b in payload['bins'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                self.assertTrue(99.5 <= bin_sum <= 100.5, f'bin_sum={bin_sum}')

                lim_resp = self.client.get('/api/third-center-asymmetry/mega645?limit=2')
                self.assertEqual(lim_resp.status_code, 200)
                self.assertEqual(lim_resp.get_json()['total_draws'], 2)

                Path(tmpdir, 'power655.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 3, 12, 24, 38, 50]}]}),
                    encoding='utf-8',
                )
                p655 = self.client.get('/api/third-center-asymmetry/power655').get_json()
                self.assertEqual(p655['min_possible_asymmetry'], 0)
                self.assertEqual(p655['max_possible_asymmetry'], 49)
                self.assertAlmostEqual(p655['expected_third_center_asymmetry'], 14.0308, places=4)
                self.assertAlmostEqual(p655['theoretical_perfect_third_symmetry_pct'], 2.04, places=2)

                Path(tmpdir, 'power535.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': [1, 4, 15, 22, 35]}]}),
                    encoding='utf-8',
                )
                p535 = self.client.get('/api/third-center-asymmetry/power535').get_json()
                self.assertEqual(p535['min_possible_asymmetry'], 0)
                self.assertEqual(p535['max_possible_asymmetry'], 30)
                self.assertAlmostEqual(p535['expected_third_center_asymmetry'], 10.2556, places=4)
                self.assertAlmostEqual(p535['theoretical_perfect_third_symmetry_pct'], 5.70, places=2)

                Path(tmpdir, 'keno.json').write_text(
                    json.dumps({'draws': [{'draw_id': '001', 'date': '2026-01-01', 'numbers': list(range(1, 40, 2))}]}),
                    encoding='utf-8',
                )
                keno = self.client.get('/api/third-center-asymmetry/keno').get_json()
                self.assertEqual(keno['min_possible_asymmetry'], 0)
                self.assertEqual(keno['max_possible_asymmetry'], 60)
                self.assertAlmostEqual(keno['expected_third_center_asymmetry'], 6.2143, places=4)
                self.assertAlmostEqual(keno['theoretical_perfect_third_symmetry_pct'], 5.39, places=2)

        repo_root = Path(__file__).resolve().parents[1]
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnThirdCenterAsymmetryBacktest"', index_html)
        self.assertIn('btnThirdCenterAsymmetryBacktest', insights_js)
        self.assertIn('/api/third-center-asymmetry/', insights_js)

    def test_third_extremes_sum_endpoint_computes_exact_combinatorial_symmetry_and_ui_wiring(self):
        self.assertEqual(self.client.get('/api/third-extremes-sum/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/third-extremes-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/third-extremes-sum/mega645?limit=5001').status_code, 400)

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/third-extremes-sum/mega645').status_code, 404)

                # third_extremes_sum = d[2] + d[-3]: 16+30=46, 11+31=42, 10+38=48
                draws = [
                    {'draw_id': '001', 'numbers': [2, 8, 16, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 6, 10, 38, 42, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/third-extremes-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 7)
                self.assertEqual(data['max_possible_sum'], 85)
                self.assertEqual(data['symmetry_midpoint'], 46)
                self.assertEqual(data['expected_third_extremes_sum'], 46.0)
                self.assertAlmostEqual(data['mean_third_extremes_sum'], round((46 + 42 + 48) / 3, 4), places=4)
                self.assertEqual(data['median_third_extremes_sum'], 46.0)
                self.assertEqual(data['below_midpoint_draws'], 1)
                self.assertEqual(data['at_midpoint_draws'], 1)
                self.assertEqual(data['above_midpoint_draws'], 1)
                self.assertEqual(data['latest_third_extremes_sum'], 48)
                self.assertEqual(data['latest_draw'], [2, 6, 10, 38, 42, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row42 = next(r for r in data['distribution'] if r['third_extremes_sum'] == 42)
                row50 = next(r for r in data['distribution'] if r['third_extremes_sum'] == 50)
                self.assertEqual(row42['draws'], 1)
                self.assertEqual(row42['theoretical_pct'], row50['theoretical_pct'])

                limited = self.client.get('/api/third-extremes-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_third_extremes_sum'], 45.0)

        for game, exp_min, exp_max, exp_mean in [('power655', 7, 105, 56.0), ('power535', 6, 66, 36.0), ('keno', 21, 141, 81.0)]:
            live_res = self.client.get(f'/api/third-extremes-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], exp_min)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                self.assertEqual(live_data['expected_third_extremes_sum'], exp_mean)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnThirdExtremesSumBacktest"', index_html)
        self.assertIn('btnThirdExtremesSumBacktest', insights_js)
        self.assertIn('/api/third-extremes-sum/', insights_js)

    def test_flank_asymmetry_endpoint_computes_exact_combinatorial_odds_and_ui_wiring(self):
        import itertools
        from backend.app import _compute_flank_asymmetry_stats

        self.assertEqual(self.client.get('/api/flank-asymmetry/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/flank-asymmetry/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/flank-asymmetry/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_flank_asymmetry_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_flank_asymmetry'], bf_stats['expected_flank_asymmetry'])

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/flank-asymmetry/mega645').status_code, 404)

                # flanks: (16-2=14, 44-30=14 -> 0), (11-1=10, 45-31=14 -> 4), (18-2=16, 44-38=6 -> 10)
                draws = [
                    {'draw_id': '001', 'numbers': [2, 8, 16, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/flank-asymmetry/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_asymmetry'], 0)
                self.assertEqual(data['max_possible_asymmetry'], 39)
                self.assertAlmostEqual(data['mean_flank_asymmetry'], round((0 + 4 + 10) / 3, 4), places=4)
                self.assertEqual(data['median_flank_asymmetry'], 4.0)
                self.assertEqual(data['perfect_symmetry_draws'], 1)
                self.assertEqual(data['left_heavy_draws'], 1)
                self.assertEqual(data['right_heavy_draws'], 1)
                self.assertEqual(data['latest_left_flank'], 16)
                self.assertEqual(data['latest_right_flank'], 6)
                self.assertEqual(data['latest_flank_asymmetry'], 10)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row0 = next(r for r in data['distribution'] if r['flank_asymmetry'] == 0)
                self.assertEqual(row0['draws'], 1)

                limited = self.client.get('/api/flank-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_flank_asymmetry'], 7.0)

        for game, exp_max in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/flank-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_asymmetry'], 0)
                self.assertEqual(live_data['max_possible_asymmetry'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnFlankAsymmetryBacktest"', index_html)
        self.assertIn('btnFlankAsymmetryBacktest', insights_js)
        self.assertIn('/api/flank-asymmetry/', insights_js)

    def test_min_flank_endpoint_computes_exact_combinatorial_odds_and_ui_wiring(self):
        import itertools
        from backend.app import _compute_min_flank_stats

        self.assertEqual(self.client.get('/api/min-flank/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/min-flank/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/min-flank/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_min_flank_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_min_flank'], bf_stats['expected_min_flank'])

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/min-flank/mega645').status_code, 404)

                # min_flank = min(d[2]-d[0], d[-1]-d[-3]): min(2, 14)=2, min(10, 14)=10, min(16, 6)=6
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/min-flank/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_flank'], 2)
                self.assertEqual(data['max_possible_flank'], 21)
                self.assertAlmostEqual(data['mean_min_flank'], round((2 + 10 + 6) / 3, 4), places=4)
                self.assertEqual(data['median_min_flank'], 6.0)
                self.assertEqual(data['tight_cluster_draws'], 1)
                self.assertEqual(data['latest_left_flank'], 16)
                self.assertEqual(data['latest_right_flank'], 6)
                self.assertEqual(data['latest_min_flank'], 6)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row2 = next(r for r in data['distribution'] if r['min_flank'] == 2)
                self.assertEqual(row2['draws'], 1)

                limited = self.client.get('/api/min-flank/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_min_flank'], 8.0)

        for game, exp_max in [('power655', 26), ('power535', 17), ('keno', 32)]:
            live_res = self.client.get(f'/api/min-flank/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_flank'], 2)
                self.assertEqual(live_data['max_possible_flank'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMinFlankBacktest"', index_html)
        self.assertIn('btnMinFlankBacktest', insights_js)
        self.assertIn('/api/min-flank/', insights_js)

    def test_max_flank_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_max_flank_stats

        self.assertEqual(self.client.get('/api/max-flank/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/max-flank/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/max-flank/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_max_flank_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_max_flank'], bf_stats['expected_max_flank'])

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/max-flank/mega645').status_code, 404)

                # max_flank = max(d[2]-d[0], d[-1]-d[-3]): max(2, 14)=14, max(10, 14)=14, max(16, 6)=16
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/max-flank/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_flank'], 2)
                self.assertEqual(data['max_possible_flank'], 41)
                self.assertAlmostEqual(data['mean_max_flank'], round((14 + 14 + 16) / 3, 4), places=4)
                self.assertEqual(data['median_max_flank'], 14.0)
                self.assertEqual(data['latest_left_flank'], 16)
                self.assertEqual(data['latest_right_flank'], 6)
                self.assertEqual(data['latest_max_flank'], 16)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row14 = next(r for r in data['distribution'] if r['max_flank'] == 14)
                self.assertEqual(row14['draws'], 2)

                limited = self.client.get('/api/max-flank/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_max_flank'], 15.0)

        for game, exp_max in [('power655', 51), ('power535', 32), ('keno', 76)]:
            live_res = self.client.get(f'/api/max-flank/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_flank'], 2)
                self.assertEqual(live_data['max_possible_flank'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxFlankBacktest"', index_html)
        self.assertIn('btnMaxFlankBacktest', insights_js)
        self.assertIn('/api/max-flank/', insights_js)

    def test_flank_sum_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_flank_sum_stats

        self.assertEqual(self.client.get('/api/flank-sum/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/flank-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/flank-sum/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_flank_sum_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_flank_sum'], bf_stats['expected_flank_sum'])

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/flank-sum/mega645').status_code, 404)

                # flank_sum = (d[2]-d[0]) + (d[-1]-d[-3]): 2+14=16, 10+14=24, 16+6=22
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/flank-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 4)
                self.assertEqual(data['max_possible_sum'], 43)
                self.assertAlmostEqual(data['mean_flank_sum'], round((16 + 24 + 22) / 3, 4), places=4)
                self.assertEqual(data['median_flank_sum'], 22.0)
                self.assertEqual(data['latest_left_flank'], 16)
                self.assertEqual(data['latest_right_flank'], 6)
                self.assertEqual(data['latest_flank_sum'], 22)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                theo_sum = sum(r['theoretical_pct'] for r in data['distribution'])
                self.assertTrue(99.5 <= theo_sum <= 100.5, f'theo_sum={theo_sum}')
                row24 = next(r for r in data['distribution'] if r['flank_sum'] == 24)
                self.assertEqual(row24['draws'], 1)

                limited = self.client.get('/api/flank-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_flank_sum'], 23.0)

        for game, exp_max in [('power655', 53), ('power535', 34), ('keno', 78)]:
            live_res = self.client.get(f'/api/flank-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], 4)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnFlankSumBacktest"', index_html)
        self.assertIn('btnFlankSumBacktest', insights_js)
        self.assertIn('/api/flank-sum/', insights_js)

    def test_gap_contrast_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_gap_contrast_stats

        self.assertEqual(self.client.get('/api/gap-contrast/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/gap-contrast/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/gap-contrast/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_gap_contrast_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_gap_contrast'], 0.0)
            self.assertEqual(bf_stats['expected_gap_contrast'], 0.0)
            self.assertAlmostEqual(
                sum(r['theoretical_pct'] for r in bf_stats['distribution']),
                100.0,
                delta=0.5,
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/gap-contrast/mega645').status_code, 404)

                # outer = (d[1]-d[0]) + (d[-1]-d[-2]), inner = (d[2]-d[1]) + (d[-2]-d[-3])
                # draw 001: outer=(1+6)=7, inner=(1+8)=9 -> contrast = -2
                # draw 002: outer=(4+4)=8, inner=(6+10)=16 -> contrast = -8
                # draw 003: outer=(7+3)=10, inner=(9+3)=12 -> contrast = -2
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/gap-contrast/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_contrast'], -39)
                self.assertEqual(data['max_possible_contrast'], 39)
                self.assertEqual(data['expected_gap_contrast'], 0.0)
                self.assertAlmostEqual(data['mean_gap_contrast'], round((-2 - 8 - 2) / 3, 4), places=4)
                self.assertEqual(data['median_gap_contrast'], -2.0)
                self.assertEqual(data['latest_outer_gap'], 10)
                self.assertEqual(data['latest_inner_gap'], 12)
                self.assertEqual(data['latest_gap_contrast'], -2)
                self.assertEqual(data['inner_heavy_draws'], 3)
                self.assertEqual(data['outer_heavy_draws'], 0)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                row_neg2 = next(r for r in data['distribution'] if r['gap_contrast'] == -2)
                self.assertEqual(row_neg2['draws'], 2)

                limited = self.client.get('/api/gap-contrast/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_gap_contrast'], -5.0)

        for game, exp_bound in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/gap-contrast/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_contrast'], -exp_bound)
                self.assertEqual(live_data['max_possible_contrast'], exp_bound)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnGapContrastBacktest"', index_html)
        self.assertIn('btnGapContrastBacktest', insights_js)
        self.assertIn('/api/gap-contrast/', insights_js)

    def test_edge_gap_contrast_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_edge_gap_contrast_stats

        self.assertEqual(self.client.get('/api/edge-gap-contrast/invalid_game').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-gap-contrast/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-gap-contrast/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_edge_gap_contrast_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_edge_gap_contrast'], -2.0)
            self.assertEqual(bf_stats['expected_edge_gap_contrast'], -2.0)
            self.assertAlmostEqual(
                sum(r['theoretical_pct'] for r in bf_stats['distribution']),
                100.0,
                delta=0.5,
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/edge-gap-contrast/mega645').status_code, 404)

                # edge = (d[0]-1)+(45-d[-1]), outer = (d[1]-d[0])+(d[-1]-d[-2])
                # draw 001: edge=1, outer=7 -> -6
                # draw 002: edge=0, outer=8 -> -8
                # draw 003: edge=2, outer=10 -> -8
                draws = [
                    {'draw_id': '001', 'numbers': [1, 2, 3, 30, 38, 44]},
                    {'draw_id': '002', 'numbers': [1, 5, 11, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 18, 38, 41, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/edge-gap-contrast/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_contrast'], -41)
                self.assertEqual(data['max_possible_contrast'], 37)
                self.assertEqual(data['expected_edge_gap_contrast'], -2.0)
                self.assertAlmostEqual(data['mean_edge_gap_contrast'], round((-6 - 8 - 8) / 3, 4), places=4)
                self.assertEqual(data['median_edge_gap_contrast'], -8.0)
                self.assertEqual(data['latest_edge_margin'], 2)
                self.assertEqual(data['latest_outer_gap'], 10)
                self.assertEqual(data['latest_edge_gap_contrast'], -8)
                self.assertEqual(data['gap_heavy_draws'], 3)
                self.assertEqual(data['margin_heavy_draws'], 0)
                self.assertEqual(data['latest_draw'], [2, 9, 18, 38, 41, 44])
                row_neg8 = next(r for r in data['distribution'] if r['edge_gap_contrast'] == -8)
                self.assertEqual(row_neg8['draws'], 2)

                limited = self.client.get('/api/edge-gap-contrast/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_edge_gap_contrast'], -8.0)

        for game, exp_min, exp_max in [('power655', -51, 47), ('power535', -32, 28), ('keno', -62, 58)]:
            live_res = self.client.get(f'/api/edge-gap-contrast/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_contrast'], exp_min)
                self.assertEqual(live_data['max_possible_contrast'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnEdgeGapContrastBacktest"', index_html)
        self.assertIn('btnEdgeGapContrastBacktest', insights_js)
        self.assertIn('/api/edge-gap-contrast/', insights_js)

    def test_margin_shoulder_contrast_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_margin_shoulder_contrast_stats

        self.assertEqual(self.client.get('/api/margin-shoulder-contrast/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/margin-shoulder-contrast/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/margin-shoulder-contrast/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_margin_shoulder_contrast_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['mean_margin_shoulder_contrast'], -2.0)
            self.assertEqual(bf_stats['expected_margin_shoulder_contrast'], -2.0)
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/margin-shoulder-contrast/mega645').status_code, 404)

                # edge = (d[0]-1)+(45-d[-1]), shoulder = (d[2]-d[1])+(d[-2]-d[-3])
                # draw 001: edge=1+0=1, shoulder=(7-3)+(43-35)=12 -> -11
                # draw 002: edge=0+0=0, shoulder=(9-5)+(41-31)=14 -> -14
                # draw 003: edge=1+1=2, shoulder=(13-9)+(38-24)=18 -> -16
                draws = [
                    {'draw_id': '001', 'numbers': [2, 3, 7, 35, 43, 45]},
                    {'draw_id': '002', 'numbers': [1, 5, 9, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 13, 24, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/margin-shoulder-contrast/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_contrast'], -41)
                self.assertEqual(data['max_possible_contrast'], 37)
                self.assertEqual(data['expected_margin_shoulder_contrast'], -2.0)
                self.assertEqual(data['latest_edge_margin'], 2)
                self.assertEqual(data['latest_shoulder_gap'], 18)
                self.assertEqual(data['latest_margin_shoulder_contrast'], -16)
                self.assertAlmostEqual(data['mean_margin_shoulder_contrast'], round(-41 / 3, 4), places=4)
                self.assertEqual(data['median_margin_shoulder_contrast'], -14.0)
                self.assertEqual(data['shoulder_heavy_draws'], 3)
                self.assertEqual(data['margin_heavy_draws'], 0)
                self.assertEqual(data['latest_draw'], [2, 9, 13, 24, 38, 44])
                row_neg14 = next(r for r in data['distribution'] if r['margin_shoulder_contrast'] == -14)
                self.assertEqual(row_neg14['draws'], 1)

                limited = self.client.get('/api/margin-shoulder-contrast/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_margin_shoulder_contrast'], -15.0)

        for game, exp_min, exp_max in [('power655', -51, 47), ('power535', -32, 28), ('keno', -62, 58)]:
            live_res = self.client.get(f'/api/margin-shoulder-contrast/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_contrast'], exp_min)
                self.assertEqual(live_data['max_possible_contrast'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMarginShoulderContrastBacktest"', index_html)
        self.assertIn('btnMarginShoulderContrastBacktest', insights_js)
        self.assertIn('/api/margin-shoulder-contrast/', insights_js)

    def test_margin_shoulder_sum_endpoint_and_exact_combinatorics(self):
        import itertools
        from backend.app import _compute_margin_shoulder_sum_stats

        self.assertEqual(self.client.get('/api/margin-shoulder-sum/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/margin-shoulder-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/margin-shoulder-sum/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_margin_shoulder_sum_stats(n_pool, k_draw, all_draws)
            exp_mean = round(2.0 + 4.0 * (n_pool - k_draw) / (k_draw + 1), 4)
            self.assertEqual(bf_stats['min_possible_sum'], 2)
            self.assertEqual(bf_stats['max_possible_sum'], n_pool - k_draw + 2)
            self.assertAlmostEqual(bf_stats['mean_margin_shoulder_sum'], exp_mean, places=4)
            self.assertAlmostEqual(bf_stats['expected_margin_shoulder_sum'], exp_mean, places=4)
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/margin-shoulder-sum/mega645').status_code, 404)

                # edge = (d[0]-1)+(45-d[-1]), shoulder = (d[2]-d[1])+(d[-2]-d[-3])
                # draw 001: edge=1+0=1, shoulder=(7-3)+(43-35)=12 -> sum=13
                # draw 002: edge=0+0=0, shoulder=(9-5)+(41-31)=14 -> sum=14
                # draw 003: edge=1+1=2, shoulder=(13-9)+(38-24)=18 -> sum=20
                draws = [
                    {'draw_id': '001', 'numbers': [2, 3, 7, 35, 43, 45]},
                    {'draw_id': '002', 'numbers': [1, 5, 9, 31, 41, 45]},
                    {'draw_id': '003', 'numbers': [2, 9, 13, 24, 38, 44]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/margin-shoulder-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 2)
                self.assertEqual(data['max_possible_sum'], 41)
                self.assertEqual(data['latest_edge_margin'], 2)
                self.assertEqual(data['latest_shoulder_gap'], 18)
                self.assertEqual(data['latest_margin_shoulder_sum'], 20)
                self.assertAlmostEqual(data['mean_margin_shoulder_sum'], round(47 / 3, 4), places=4)
                self.assertEqual(data['median_margin_shoulder_sum'], 14.0)
                self.assertEqual(data['latest_draw'], [2, 9, 13, 24, 38, 44])
                row_14 = next(r for r in data['distribution'] if r['margin_shoulder_sum'] == 14)
                self.assertEqual(row_14['draws'], 1)

                limited = self.client.get('/api/margin-shoulder-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                lim_data = limited.get_json()
                self.assertEqual(lim_data['total_draws'], 2)
                self.assertEqual(lim_data['mean_margin_shoulder_sum'], 17.0)

        for game, exp_max in [('power655', 51), ('power535', 32), ('keno', 62)]:
            live_res = self.client.get(f'/api/margin-shoulder-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], 2)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMarginShoulderSumBacktest"', index_html)
        self.assertIn('btnMarginShoulderSumBacktest', insights_js)
        self.assertIn('/api/margin-shoulder-sum/', insights_js)

    def test_edge_shoulder_asymmetry_endpoint_and_exact_combinatorics(self):
        """Edge+shoulder asymmetry endpoint should match exact symmetric PMF and expose zero-mean statistics."""
        import itertools
        from backend.app import _compute_edge_shoulder_asymmetry_stats

        self.assertEqual(self.client.get('/api/edge-shoulder-asymmetry/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-asymmetry/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-asymmetry/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_edge_shoulder_asymmetry_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['min_possible_asymmetry'], -(n_pool - k_draw))
            self.assertEqual(bf_stats['max_possible_asymmetry'], n_pool - k_draw)
            self.assertAlmostEqual(bf_stats['mean_asymmetry'], 0.0, places=4)
            self.assertAlmostEqual(bf_stats['expected_asymmetry'], 0.0, places=4)
            self.assertEqual(bf_stats['left_heavy_draws'], bf_stats['right_heavy_draws'])
            self.assertAlmostEqual(bf_stats['expected_left_heavy_pct'], bf_stats['expected_right_heavy_pct'], places=4)
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            p_sum = sum(row['theoretical_pct'] for row in bf_stats['distribution'])
            self.assertAlmostEqual(p_sum, 100.0, places=2)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/edge-shoulder-asymmetry/mega645').status_code, 404)

                # D = (a_2 - 2) - (N - a_{k-1} - 1) on N=45:
                # draw 001: a2=5->3, a5=40->4 => D=-1
                # draw 002: a2=12->10, a5=42->2 => D=+8
                # draw 003: a2=9->7, a5=37->7 => D=0
                draws = [
                    {'draw_id': '001', 'numbers': [1, 5, 12, 25, 40, 44]},
                    {'draw_id': '002', 'numbers': [2, 12, 19, 31, 42, 45]},
                    {'draw_id': '003', 'numbers': [4, 9, 18, 29, 37, 43]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/edge-shoulder-asymmetry/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_asymmetry'], -39)
                self.assertEqual(data['max_possible_asymmetry'], 39)
                self.assertEqual(data['latest_left_edge_shoulder'], 7)
                self.assertEqual(data['latest_right_edge_shoulder'], 7)
                self.assertEqual(data['latest_asymmetry'], 0)
                self.assertEqual(data['left_heavy_draws'], 1)
                self.assertEqual(data['right_heavy_draws'], 1)
                self.assertEqual(data['tie_draws'], 1)
                self.assertAlmostEqual(data['mean_asymmetry'], round(7 / 3, 4), places=4)
                self.assertEqual(data['median_asymmetry'], 0.0)
                row_8 = next(r for r in data['distribution'] if r['asymmetry'] == 8)
                self.assertEqual(row_8['draws'], 1)

                limited = self.client.get('/api/edge-shoulder-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

        for game, exp_bound in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/edge-shoulder-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_asymmetry'], -exp_bound)
                self.assertEqual(live_data['max_possible_asymmetry'], exp_bound)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnEdgeShoulderAsymmetryBacktest"', index_html)
        self.assertIn('btnEdgeShoulderAsymmetryBacktest', insights_js)
        self.assertIn('/api/edge-shoulder-asymmetry/', insights_js)

    def test_edge_shoulder_sum_endpoint_and_exact_combinatorics(self):
        """Edge+shoulder sum endpoint should match exact Vandermonde PMF C(N-4-s,k-4)*C(s+3,3)/C(N,k)."""
        import itertools
        from backend.app import _compute_edge_shoulder_sum_stats

        self.assertEqual(self.client.get('/api/edge-shoulder-sum/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-sum/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-sum/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_edge_shoulder_sum_stats(n_pool, k_draw, all_draws)
            exp_mean = round(4.0 * (n_pool - k_draw) / (k_draw + 1), 4)
            self.assertEqual(bf_stats['min_possible_sum'], 0)
            self.assertEqual(bf_stats['max_possible_sum'], n_pool - k_draw)
            self.assertAlmostEqual(bf_stats['mean_edge_shoulder_sum'], exp_mean, places=4)
            self.assertAlmostEqual(bf_stats['expected_edge_shoulder_sum'], exp_mean, places=4)
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            p_sum = sum(row['theoretical_pct'] for row in bf_stats['distribution'])
            self.assertAlmostEqual(p_sum, 100.0, places=2)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/edge-shoulder-sum/mega645').status_code, 404)

                # S = (a_2 - 2) + (N - a_{k-1} - 1) on N=45:
                # draw 001: a2=5->3, a5=40->4 => S=7
                # draw 002: a2=12->10, a5=42->2 => S=12
                # draw 003: a2=9->7, a5=37->7 => S=14
                draws = [
                    {'draw_id': '001', 'numbers': [1, 5, 12, 25, 40, 44]},
                    {'draw_id': '002', 'numbers': [2, 12, 19, 31, 42, 45]},
                    {'draw_id': '003', 'numbers': [4, 9, 18, 29, 37, 43]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/edge-shoulder-sum/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_sum'], 0)
                self.assertEqual(data['max_possible_sum'], 39)
                self.assertEqual(data['latest_left_edge_shoulder'], 7)
                self.assertEqual(data['latest_right_edge_shoulder'], 7)
                self.assertEqual(data['latest_edge_shoulder_sum'], 14)
                self.assertAlmostEqual(data['mean_edge_shoulder_sum'], round(33 / 3, 4), places=4)
                self.assertEqual(data['median_edge_shoulder_sum'], 12.0)
                row_12 = next(r for r in data['distribution'] if r['edge_shoulder_sum'] == 12)
                self.assertEqual(row_12['draws'], 1)

                limited = self.client.get('/api/edge-shoulder-sum/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

        for game, exp_max in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/edge-shoulder-sum/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_sum'], 0)
                self.assertEqual(live_data['max_possible_sum'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnEdgeShoulderSumBacktest"', index_html)
        self.assertIn('btnEdgeShoulderSumBacktest', insights_js)
        self.assertIn('/api/edge-shoulder-sum/', insights_js)

    def test_min_edge_shoulder_endpoint_and_exact_combinatorics(self):
        """Min edge+shoulder endpoint should match exact order-statistic combinatorics across min(a_2-2, N-a_{k-1}-1)."""
        import itertools
        from backend.app import _compute_min_edge_shoulder_stats

        self.assertEqual(self.client.get('/api/min-edge-shoulder/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/min-edge-shoulder/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/min-edge-shoulder/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_min_edge_shoulder_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['min_possible_value'], 0)
            self.assertEqual(bf_stats['max_possible_value'], (n_pool - k_draw) // 2)
            self.assertAlmostEqual(
                bf_stats['mean_min_edge_shoulder'],
                bf_stats['expected_min_edge_shoulder'],
                places=4,
            )
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            p_sum = sum(row['theoretical_pct'] for row in bf_stats['distribution'])
            self.assertAlmostEqual(p_sum, 100.0, places=2)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/min-edge-shoulder/mega645').status_code, 404)

                # M = min(a_2 - 2, N - a_{k-1} - 1) on N=45:
                # draw 001: a2=5->3, a5=40->4 => M=3
                # draw 002: a2=12->10, a5=42->2 => M=2
                # draw 003: a2=9->7, a5=37->7 => M=7
                draws = [
                    {'draw_id': '001', 'numbers': [1, 5, 12, 25, 40, 44]},
                    {'draw_id': '002', 'numbers': [2, 12, 19, 31, 42, 45]},
                    {'draw_id': '003', 'numbers': [4, 9, 18, 29, 37, 43]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/min-edge-shoulder/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_value'], 0)
                self.assertEqual(data['max_possible_value'], 19)
                self.assertEqual(data['latest_left_edge_shoulder'], 7)
                self.assertEqual(data['latest_right_edge_shoulder'], 7)
                self.assertEqual(data['latest_min_edge_shoulder'], 7)
                self.assertAlmostEqual(data['mean_min_edge_shoulder'], 4.0, places=4)
                self.assertEqual(data['median_min_edge_shoulder'], 3.0)
                row_2 = next(r for r in data['distribution'] if r['min_edge_shoulder'] == 2)
                self.assertEqual(row_2['draws'], 1)

                limited = self.client.get('/api/min-edge-shoulder/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

        for game, exp_max in [('power655', 24), ('power535', 15), ('keno', 30)]:
            live_res = self.client.get(f'/api/min-edge-shoulder/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_value'], 0)
                self.assertEqual(live_data['max_possible_value'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMinEdgeShoulderBacktest"', index_html)
        self.assertIn('btnMinEdgeShoulderBacktest', insights_js)
        self.assertIn('/api/min-edge-shoulder/', insights_js)

    def test_max_edge_shoulder_endpoint_and_exact_combinatorics(self):
        """Max edge+shoulder endpoint should match exact order-statistic combinatorics across max(a_2-2, N-a_{k-1}-1)."""
        import itertools
        from backend.app import _compute_max_edge_shoulder_stats

        self.assertEqual(self.client.get('/api/max-edge-shoulder/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/max-edge-shoulder/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/max-edge-shoulder/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in itertools.combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_max_edge_shoulder_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['min_possible_value'], 0)
            self.assertEqual(bf_stats['max_possible_value'], n_pool - k_draw)
            self.assertAlmostEqual(
                bf_stats['mean_max_edge_shoulder'],
                bf_stats['expected_max_edge_shoulder'],
                places=4,
            )
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=4)
            p_sum = sum(row['theoretical_pct'] for row in bf_stats['distribution'])
            self.assertAlmostEqual(p_sum, 100.0, places=2)
            self.assertTrue(
                all(abs(row['delta_pct']) <= 0.02 for row in bf_stats['distribution']),
                f'Combinatorial mismatch on N={n_pool}, k={k_draw}: {bf_stats["distribution"]}',
            )

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/max-edge-shoulder/mega645').status_code, 404)

                # M = max(a_2 - 2, N - a_{k-1} - 1) on N=45:
                # draw 001: a2=5->3, a5=40->4 => M=4
                # draw 002: a2=12->10, a5=42->2 => M=10
                # draw 003: a2=9->7, a5=37->7 => M=7
                draws = [
                    {'draw_id': '001', 'numbers': [1, 5, 12, 25, 40, 44]},
                    {'draw_id': '002', 'numbers': [2, 12, 19, 31, 42, 45]},
                    {'draw_id': '003', 'numbers': [4, 9, 18, 29, 37, 43]},
                ]
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': draws}), encoding='utf-8')

                res = self.client.get('/api/max-edge-shoulder/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_value'], 0)
                self.assertEqual(data['max_possible_value'], 39)
                self.assertEqual(data['latest_left_edge_shoulder'], 7)
                self.assertEqual(data['latest_right_edge_shoulder'], 7)
                self.assertEqual(data['latest_max_edge_shoulder'], 7)
                self.assertAlmostEqual(data['mean_max_edge_shoulder'], 7.0, places=4)
                self.assertEqual(data['median_max_edge_shoulder'], 7.0)
                row_10 = next(r for r in data['distribution'] if r['max_edge_shoulder'] == 10)
                self.assertEqual(row_10['draws'], 1)

                limited = self.client.get('/api/max-edge-shoulder/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

        for game, exp_max in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/max-edge-shoulder/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_value'], 0)
                self.assertEqual(live_data['max_possible_value'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnMaxEdgeShoulderBacktest"', index_html)
        self.assertIn('btnMaxEdgeShoulderBacktest', insights_js)
        self.assertIn('/api/max-edge-shoulder/', insights_js)

    def test_edge_shoulder_abs_asymmetry_endpoint_and_exact_combinatorics(self):
        from itertools import combinations
        from pathlib import Path
        from backend.app import _compute_edge_shoulder_abs_asymmetry_stats

        self.assertEqual(self.client.get('/api/edge-shoulder-abs-asymmetry/unknown').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-abs-asymmetry/mega645?limit=0').status_code, 400)
        self.assertEqual(self.client.get('/api/edge-shoulder-abs-asymmetry/mega645?limit=5001').status_code, 400)

        for n_pool, k_draw in [(10, 5), (10, 6), (12, 7)]:
            all_draws = [list(c) for c in combinations(range(1, n_pool + 1), k_draw)]
            bf_stats = _compute_edge_shoulder_abs_asymmetry_stats(n_pool, k_draw, all_draws)
            self.assertEqual(bf_stats['min_possible_value'], 0)
            self.assertEqual(bf_stats['max_possible_value'], n_pool - k_draw)
            self.assertAlmostEqual(
                bf_stats['mean_edge_shoulder_abs_asymmetry'],
                bf_stats['expected_edge_shoulder_abs_asymmetry'],
                places=4,
            )
            self.assertAlmostEqual(bf_stats['chi_square'], 0.0, places=6)
            self.assertAlmostEqual(
                sum(r['theoretical_pct'] for r in bf_stats['distribution']),
                100.0,
                places=2,
            )
            for row in bf_stats['distribution']:
                self.assertAlmostEqual(row['delta_pct'], 0.0, places=4)

        mock_draws = [
            {'draw_id': '001', 'numbers': [1, 2, 10, 20, 29, 44]},   # L=0, R=15 => D=15
            {'draw_id': '002', 'numbers': [3, 6, 15, 25, 34, 41]},   # L=4, R=10 => D=6
            {'draw_id': '003', 'numbers': [4, 9, 18, 26, 37, 45]},   # L=7, R=7  => D=0
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('backend.app.DATA_DIR', tmpdir), patch('scraper.DATA_DIR', tmpdir):
                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': []}), encoding='utf-8')
                self.assertEqual(self.client.get('/api/edge-shoulder-abs-asymmetry/mega645').status_code, 404)

                Path(tmpdir, 'mega645.json').write_text(json.dumps({'draws': mock_draws}), encoding='utf-8')
                res = self.client.get('/api/edge-shoulder-abs-asymmetry/mega645')
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                self.assertEqual(data['total_draws'], 3)
                self.assertEqual(data['pool_size'], 45)
                self.assertEqual(data['numbers_drawn'], 6)
                self.assertEqual(data['min_possible_value'], 0)
                self.assertEqual(data['max_possible_value'], 39)
                self.assertEqual(data['latest_left_edge_shoulder'], 7)
                self.assertEqual(data['latest_right_edge_shoulder'], 7)
                self.assertEqual(data['latest_edge_shoulder_abs_asymmetry'], 0)
                self.assertAlmostEqual(data['mean_edge_shoulder_abs_asymmetry'], 7.0, places=4)
                self.assertEqual(data['median_edge_shoulder_abs_asymmetry'], 6.0)
                row_15 = next(r for r in data['distribution'] if r['edge_shoulder_abs_asymmetry'] == 15)
                self.assertEqual(row_15['draws'], 1)

                limited = self.client.get('/api/edge-shoulder-abs-asymmetry/mega645?limit=2')
                self.assertEqual(limited.status_code, 200)
                self.assertEqual(limited.get_json()['total_draws'], 2)

        for game, exp_max in [('power655', 49), ('power535', 30), ('keno', 60)]:
            live_res = self.client.get(f'/api/edge-shoulder-abs-asymmetry/{game}?limit=20')
            self.assertIn(live_res.status_code, (200, 404))
            if live_res.status_code == 200:
                live_data = live_res.get_json()
                self.assertEqual(live_data['min_possible_value'], 0)
                self.assertEqual(live_data['max_possible_value'], exp_max)
                p_sum = sum(r['theoretical_pct'] for r in live_data['distribution'])
                self.assertTrue(99.5 <= p_sum <= 100.5, f'p_sum={p_sum}')

        repo_root = Path(__file__).resolve().parent.parent
        index_html = (repo_root / 'frontend' / 'index.html').read_text(encoding='utf-8')
        insights_js = (repo_root / 'frontend' / 'insights-tab.js').read_text(encoding='utf-8')
        self.assertIn('id="btnEdgeShoulderAbsAsymmetryBacktest"', index_html)
        self.assertIn('btnEdgeShoulderAbsAsymmetryBacktest', insights_js)
        self.assertIn('/api/edge-shoulder-abs-asymmetry/', insights_js)


if __name__ == '__main__':
    unittest.main()
