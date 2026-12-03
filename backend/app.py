"""
Vietlott Predictor - Flask API Server
"""
from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS
import csv
import io
import json
import math
import os
import random
import statistics
import sys
from collections import Counter
from datetime import datetime
from itertools import combinations

# Add parent to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper import collect_all_data, load_data, DATA_DIR, GAME_CONFIG
from bankroll_risk import kelly_fraction, simulate_bankroll_ruin
from fixed_odds_economics import (
    STAKE,
    bingo18_bets,
    bingo18_realized,
    keno_level10_value,
    max3d_realized,
    max3d_value,
)
from backtest_scoring import PRIZE_TABLE, count_matches, lookup_prize, summarize
from model_evaluation import GAME_SPECS, evaluate_game, repeat_test, skill_test
from ticket_economics import GAMES, TICKET_PRICE, break_even_jackpot, ticket_value

VALID_GAME_TYPES = {'power655', 'mega645', 'max3d'}
RISK_GAME_TYPES = {'power655', 'mega645'}

app = Flask(__name__, static_folder='../frontend', static_url_path='')
CORS(app)


def _validate_game_type(game_type: str, allowed: set[str] | None = None):
    valid = allowed if allowed is not None else VALID_GAME_TYPES
    if game_type not in valid:
        return jsonify({'error': f'Unsupported game_type: {game_type}'}), 400
    return None


@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/<path:path>')
def serve_static(path):
    return send_from_directory(app.static_folder, path)


@app.route('/api/status')
def status():
    """Check system status"""
    has_data = {
        'power655': os.path.exists(os.path.join(DATA_DIR, 'power655.json')),
        'mega645': os.path.exists(os.path.join(DATA_DIR, 'mega645.json')),
        'max3d': os.path.exists(os.path.join(DATA_DIR, 'max3d.json')),
    }
    has_predictions = os.path.exists(os.path.join(DATA_DIR, 'predictions.json'))

    return jsonify({
        'status': 'running',
        'data_available': has_data,
        'predictions_available': has_predictions,
        'timestamp': datetime.now().isoformat()
    })


@app.route('/api/collect-data', methods=['POST'])
def api_collect_data():
    """Trigger data collection"""
    try:
        data = collect_all_data()
        return jsonify({
            'success': True,
            'counts': {k: len(v) for k, v in data.items()},
            'message': 'Data collected successfully'
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/train', methods=['POST'])
def api_train():
    """Train all AI models and generate predictions"""
    try:
        from ai_engine import train_and_predict_all
        results = train_and_predict_all()
        return jsonify({
            'success': True,
            'games_trained': list(results.keys()),
            'message': 'Models trained and predictions generated'
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/predictions/<game_type>')
def get_predictions(game_type):
    """Get predictions for a specific game type"""
    if err := _validate_game_type(game_type):
        return err
    # Try loading from cache or file
    pred_path = os.path.join(DATA_DIR, 'predictions.json')
    if os.path.exists(pred_path):
        with open(pred_path, 'r', encoding='utf-8') as f:
            all_predictions = json.load(f)

        if game_type in all_predictions:
            return jsonify(all_predictions[game_type])

    return jsonify({'error': f'No predictions for {game_type}'}), 404


@app.route('/api/predictions')
def get_all_predictions():
    """Get all predictions"""
    pred_path = os.path.join(DATA_DIR, 'predictions.json')
    if os.path.exists(pred_path):
        with open(pred_path, 'r', encoding='utf-8') as f:
            return jsonify(json.load(f))
    return jsonify({}), 404


def _parse_iso_date_param(raw_val: str | None, param_name: str) -> tuple[str | None, tuple | None]:
    if raw_val is None or raw_val.strip() == '':
        return None, None
    cleaned = raw_val.strip()
    try:
        datetime.strptime(cleaned, '%Y-%m-%d')
    except ValueError:
        return None, (jsonify({'error': f'Invalid {param_name} (expected YYYY-MM-DD)'}), 400)
    return cleaned, None


def _filter_history_records(game_type: str, raw_data) -> tuple[list[dict] | None, tuple | None]:
    date_from, err_from = _parse_iso_date_param(request.args.get('date_from'), 'date_from')
    if err_from is not None:
        return None, err_from
    date_to, err_to = _parse_iso_date_param(request.args.get('date_to'), 'date_to')
    if err_to is not None:
        return None, err_to
    if date_from and date_to and date_from > date_to:
        return None, (jsonify({'error': 'date_from must be <= date_to'}), 400)

    target_num: int | None = None
    raw_num = request.args.get('number')
    if raw_num is not None and raw_num.strip() != '':
        cfg = GAME_CONFIG.get(game_type, {})
        max_num = int(cfg.get('max_number', 55))
        min_num = 0 if cfg.get('digit_game') else 1
        try:
            target_num = int(raw_num.strip())
        except ValueError:
            return None, (jsonify({'error': f'Invalid number filter (expected {min_num}..{max_num})'}), 400)
        if target_num < min_num or target_num > max_num:
            return None, (jsonify({'error': f'number filter out of range ({min_num}..{max_num})'}), 400)

    records = raw_data.get('draws', []) if isinstance(raw_data, dict) else (raw_data or [])
    if not records:
        return None, (jsonify({'error': 'No data available'}), 404)

    filtered: list[dict] = []
    for draw in reversed(records):
        if not isinstance(draw, dict):
            continue
        draw_date = str(draw.get('date') or '')[:10]
        if date_from and (not draw_date or draw_date < date_from):
            continue
        if date_to and (not draw_date or draw_date > date_to):
            continue
        if target_num is not None:
            nums = draw.get('numbers') or []
            matched_num = False
            for item in nums:
                try:
                    if int(item) == target_num:
                        matched_num = True
                        break
                except (TypeError, ValueError):
                    continue
            if not matched_num:
                continue
        filtered.append(draw)

    return filtered, None


@app.route('/api/history/<game_type>')
def get_history(game_type):
    """Get historical draw data with optional date_from, date_to, and number filters."""
    if err := _validate_game_type(game_type):
        return err
    try:
        page = max(1, int(request.args.get('page', 1)))
        per_page = min(100, max(1, int(request.args.get('per_page', 20))))
    except ValueError:
        return jsonify({'error': 'Invalid pagination parameters'}), 400

    draws, err_resp = _filter_history_records(game_type, load_data(f'{game_type}.json'))
    if err_resp is not None:
        return err_resp

    assert draws is not None
    start = (page - 1) * per_page
    end = start + per_page
    total = len(draws)
    return jsonify({
        'data': draws[start:end],
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': (total + per_page - 1) // per_page if total else 0,
    })


def _parse_limit_param(raw_limit: str | None, *, maximum: int = 5000) -> tuple[int | None, tuple | None]:
    if raw_limit is None or raw_limit == '':
        return None, None
    try:
        limit = int(raw_limit)
    except ValueError:
        return None, (jsonify({'error': f'Invalid limit parameter (1-{maximum})'}), 400)
    if limit < 1 or limit > maximum:
        return None, (jsonify({'error': f'Invalid limit parameter (1-{maximum})'}), 400)
    return limit, None


@app.route('/api/history/<game_type>/export')
def export_history_csv(game_type):
    """Download historical draw data as RFC-4180 CSV (newest draw first)."""
    if err := _validate_game_type(game_type):
        return err

    limit, err_resp = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if err_resp is not None:
        return err_resp

    draws, filter_err = _filter_history_records(game_type, load_data(f'{game_type}.json'))
    if filter_err is not None:
        return filter_err

    assert draws is not None
    if limit is not None:
        draws = draws[:limit]

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\n')
    writer.writerow(['draw_id', 'date', 'numbers', 'power', 'large_small', 'total'])
    for draw in draws:
        nums = draw.get('numbers') or []
        num_str = ' '.join(str(n) for n in nums)
        total = draw.get('total')
        if total is None and nums:
            try:
                total = sum(int(n) for n in nums)
            except (TypeError, ValueError):
                total = ''
        writer.writerow([
            draw.get('draw_id') or draw.get('id') or '',
            draw.get('date') or '',
            num_str,
            draw.get('power') if draw.get('power') is not None else '',
            draw.get('large_small') or '',
            total if total is not None else '',
        ])

    return Response(
        buf.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename="{game_type}_history.csv"'},
    )


def _compute_stdlib_analysis(game_type: str, raw_records) -> dict:
    """Compute statistical draw analysis using stdlib only (no numpy/torch)."""
    cfg = GAME_CONFIG.get(game_type, {})
    max_num = int(cfg.get('max_number', 55))
    is_digit = bool(cfg.get('digit_game', False))
    draws = [d for d in _extract_draw_numbers(raw_records) if d]

    if is_digit:
        digits = max(1, len(str(max_num)))
        all_nums = [n for d in draws for n in d]
        if not all_nums:
            return {
                'digit_frequency': {},
                'top_numbers': [],
                'last_digit_freq': {},
                'digit_sum': {'mean': 0.0, 'std': 0.0},
                'total_draws': 0,
            }
        digit_freq = {str(pos): Counter() for pos in range(digits)}
        for num in all_nums:
            s = str(num).zfill(digits)[-digits:]
            for pos, ch in enumerate(s):
                digit_freq[str(pos)][ch] += 1
        full_freq = Counter(all_nums)
        last_digits = Counter(str(n)[-1] for n in all_nums)
        digit_sums = [
            sum(int(c) for c in str(n).zfill(digits)[-digits:] if c.isdigit())
            for n in all_nums
        ]
        return {
            'digit_frequency': {k: dict(v.most_common()) for k, v in digit_freq.items()},
            'top_numbers': [{'number': n, 'count': c} for n, c in full_freq.most_common(20)],
            'last_digit_freq': dict(last_digits.most_common()),
            'digit_sum': {
                'mean': round(float(statistics.fmean(digit_sums)), 1) if digit_sums else 0.0,
                'std': round(float(statistics.pstdev(digit_sums)), 1) if len(digit_sums) > 1 else 0.0,
            },
            'total_draws': len(draws),
        }

    total = len(draws)
    if total == 0:
        return {
            'total_draws': 0,
            'frequency': {},
            'hot_numbers': [],
            'cold_numbers': [],
            'overdue_numbers': [],
            'pairs': [],
            'sum_range': {},
            'odd_even': {},
            'decade_distribution': {},
        }

    freq = Counter(n for d in draws for n in d if isinstance(n, int) and 1 <= n <= max_num)
    frequency = {
        n: {
            'count': freq.get(n, 0),
            'percentage': round(freq.get(n, 0) / total * 100.0, 2),
        }
        for n in range(1, max_num + 1)
    }
    sorted_by_freq = sorted(range(1, max_num + 1), key=lambda n: (-freq.get(n, 0), n))
    top_n = max(int(max_num * 0.2), 6)
    recent_set = {n for d in draws[-20:] for n in d}
    overdue = [n for n in range(1, max_num + 1) if n not in recent_set]

    pair_c: Counter[tuple[int, int]] = Counter()
    for d in draws:
        valid = sorted({n for n in d if isinstance(n, int) and 1 <= n <= max_num})
        pair_c.update(combinations(valid, 2))

    sums = [sum(n for n in d if isinstance(n, int)) for d in draws]
    odd_c = Counter(sum(1 for n in d if isinstance(n, int) and n % 2 == 1) for d in draws)
    decades: dict[str, int] = {}
    for n in range(1, max_num + 1):
        dec = f"{((n - 1) // 10) * 10 + 1}-{min(((n - 1) // 10) * 10 + 10, max_num)}"
        decades[dec] = decades.get(dec, 0) + freq.get(n, 0)

    return {
        'total_draws': total,
        'frequency': frequency,
        'hot_numbers': sorted_by_freq[:top_n],
        'cold_numbers': sorted_by_freq[-top_n:],
        'overdue_numbers': overdue,
        'pairs': [{'pair': [a, b], 'count': c} for (a, b), c in pair_c.most_common(20)],
        'sum_range': {
            'mean': round(float(statistics.fmean(sums)), 1),
            'std': round(float(statistics.pstdev(sums)), 1) if len(sums) > 1 else 0.0,
            'min': int(min(sums)),
            'max': int(max(sums)),
            'median': round(float(statistics.median(sums)), 1),
        },
        'odd_even': {str(k): round(v / total * 100.0, 1) for k, v in sorted(odd_c.items())},
        'decade_distribution': decades,
    }


def _stdlib_quick_predict(game_type: str, raw_records, n_predictions: int = 5) -> list[dict]:
    """Generate statistical quick predictions without importing numpy or torch."""
    cfg = GAME_CONFIG.get(game_type, {})
    max_num = int(cfg.get('max_number', 55))
    pick_count = int(cfg.get('pick_count', 6))
    is_digit = bool(cfg.get('digit_game', False))
    analysis = _compute_stdlib_analysis(game_type, raw_records)
    rng = random.SystemRandom()

    if is_digit:
        digits = max(1, len(str(max_num)))
        digit_freq = analysis.get('digit_frequency', {})
        predictions = []
        for i in range(n_predictions):
            nums = []
            for _ in range(pick_count):
                chars = []
                for pos in range(digits):
                    bucket = digit_freq.get(str(pos), {})
                    if bucket:
                        vals = list(bucket.keys())
                        weights = [bucket[v] + 0.5 * (i + 1) for v in vals]
                        chars.append(rng.choices(vals, weights=weights, k=1)[0])
                    else:
                        chars.append(str(rng.randrange(0, 10)))
                nums.append(''.join(chars))
            predictions.append({
                'numbers': nums,
                'confidence': round(rng.uniform(12.0, 35.0), 1),
                'method': 'Statistical Analysis',
            })
        return predictions

    pool = list(range(1, max_num + 1))
    hot = analysis.get('hot_numbers') or pool
    overdue = analysis.get('overdue_numbers') or pool
    pairs = analysis.get('pairs') or []
    odds = [n for n in pool if n % 2 == 1]
    evens = [n for n in pool if n % 2 == 0]

    def fill_ticket(seed_nums: list[int]) -> list[int]:
        chosen = {n for n in seed_nums if 1 <= n <= max_num}
        while len(chosen) > pick_count:
            chosen.pop()
        if len(chosen) < pick_count:
            remaining = [n for n in pool if n not in chosen]
            chosen.update(rng.sample(remaining, pick_count - len(chosen)))
        return sorted(chosen)

    predictions = []
    for i in range(n_predictions):
        mode = i % 5
        if mode == 0:
            seeds = rng.sample(hot[: max(pick_count * 2, len(hot))], min(pick_count, len(hot)))
        elif mode == 1:
            h_part = rng.sample(hot[:15], min(pick_count // 2 + 1, len(hot[:15])))
            o_part = rng.sample(overdue[:15], min(pick_count - len(h_part), len(overdue[:15])))
            seeds = h_part + o_part
        elif mode == 2:
            half = pick_count // 2
            seeds = rng.sample(odds, min(half, len(odds))) + rng.sample(evens, min(pick_count - half, len(evens)))
        elif mode == 3 and pairs:
            seeds = list(rng.choice(pairs[: min(5, len(pairs))])['pair'])
        else:
            seeds = rng.sample(pool, min(pick_count, len(pool)))
        predictions.append({
            'numbers': fill_ticket(seeds),
            'confidence': round(rng.uniform(15.0, 45.0), 1),
            'method': 'Statistical Analysis',
        })
    return predictions


@app.route('/api/analysis/<game_type>')
def get_analysis(game_type):
    """Get statistical analysis for a game type"""
    if err := _validate_game_type(game_type):
        return err
    analysis_path = os.path.join(DATA_DIR, f'{game_type}_analysis.json')
    if os.path.exists(analysis_path):
        with open(analysis_path, 'r', encoding='utf-8') as f:
            return jsonify(json.load(f))

    # Generate analysis on-the-fly
    data = load_data(f'{game_type}.json')
    if data:
        try:
            from ai_engine import DigitPredictor, StatisticalPredictor
            cfg = GAME_CONFIG.get(game_type, {})
            max_num = cfg.get('max_number', 55)
            draws = _extract_draw_numbers(data)
            if cfg.get('digit_game'):
                predictor = DigitPredictor(max_num, cfg.get('pick_count', 3))
            else:
                predictor = StatisticalPredictor(max_num)
            analysis = predictor.analyze(draws)
            return jsonify(analysis)
        except ImportError:
            return jsonify(_compute_stdlib_analysis(game_type, data))

    return jsonify({'error': 'No data available'}), 404


@app.route('/api/quick-predict/<game_type>', methods=['POST'])
def quick_predict(game_type):
    """Generate a quick new prediction without full retraining"""
    if err := _validate_game_type(game_type):
        return err
    try:
        try:
            from ai_engine import EnsemblePredictor
            ensemble = EnsemblePredictor(game_type)
            draws = ensemble.load_data()

            if not draws:
                return jsonify({'error': 'No data available'}), 404

            predictions = ensemble.stat_predictor.predict(draws, ensemble.pick_count, 5)
        except ImportError:
            data = load_data(f'{game_type}.json')
            if not data:
                return jsonify({'error': 'No data available'}), 404
            predictions = _stdlib_quick_predict(game_type, data, 5)

        return jsonify({
            'predictions': predictions,
            'game_type': game_type,
            'generated_at': datetime.now().isoformat()
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/economics')
def get_economics():
    """Return exact after-tax EV and optimal Kelly stake fraction per jackpot game."""
    try:
        jackpot_override = request.args.get('jackpot')
        tickets_sold_raw = request.args.get('tickets_sold') or request.args.get('expected_winners')
        jackpot_val = float(jackpot_override) if jackpot_override is not None else None
        tickets_sold = float(tickets_sold_raw) if tickets_sold_raw is not None else None
        if jackpot_val is not None and jackpot_val < 0:
            return jsonify({'error': 'jackpot must be non-negative'}), 400
        if tickets_sold is not None and tickets_sold < 0:
            return jsonify({'error': 'tickets_sold must be non-negative'}), 400
    except ValueError:
        return jsonify({'error': 'Invalid numeric query parameters'}), 400

    games_out = {}
    for game_type in sorted(RISK_GAME_TYPES):
        jp = jackpot_val if jackpot_val is not None else float(GAMES[game_type]['min_jackpot'])
        ev = ticket_value(game_type, jackpot=jp, tickets_sold=tickets_sold)
        kelly = kelly_fraction(game_type, jackpot=jp, tickets_sold=tickets_sold)
        games_out[game_type] = {
            **ev,
            'jackpot_vnd': jp,
            'kelly_fraction': kelly,
        }

    return jsonify({
        'ticket_price': TICKET_PRICE,
        'games': games_out,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/bankroll-risk/<game_type>')
def get_bankroll_risk(game_type):
    """Run deterministic Monte Carlo bankroll ruin simulation for a jackpot game."""
    if err := _validate_game_type(game_type, RISK_GAME_TYPES):
        return err
    try:
        bankroll = int(request.args.get('bankroll', 1_000_000))
        if bankroll <= 0:
            return jsonify({'error': 'bankroll must be positive'}), 400
        tickets_per_draw = min(50, max(1, int(request.args.get('tickets_per_draw', 1))))
        max_draws = min(520, max(1, int(request.args.get('max_draws', 104))))
        simulations = min(2000, max(50, int(request.args.get('simulations', 500))))
        seed = int(request.args.get('seed', 42))
        jackpot_raw = request.args.get('jackpot')
        jackpot = int(float(jackpot_raw)) if jackpot_raw is not None else None
        if jackpot is not None and jackpot < 0:
            return jsonify({'error': 'jackpot must be non-negative'}), 400
    except ValueError:
        return jsonify({'error': 'Invalid numeric query parameters'}), 400

    report = simulate_bankroll_ruin(
        game_type=game_type,
        budget_vnd=bankroll,
        draws=max_draws,
        tickets_per_draw=tickets_per_draw,
        jackpot=jackpot,
        trials=simulations,
        seed=seed,
    )
    return jsonify({
        'game_type': game_type,
        **report,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/fixed-odds')
def get_fixed_odds():
    """Return exact expected return (and optional historical realized return) for fixed-prize games."""
    bingo_raw = load_data('bingo18.json')
    bingo_records = bingo_raw.get('draws', []) if isinstance(bingo_raw, dict) else (bingo_raw or [])
    bingo_draws = [r['numbers'] for r in bingo_records if isinstance(r, dict) and len(r.get('numbers', [])) >= 3]
    bingo_theory = bingo18_bets()
    if bingo_draws:
        realized_map = {item['bet']: item['realized_return'] for item in bingo18_realized(bingo_draws)}
        bingo_bets = [{**b, 'realized_return': realized_map.get(b['bet'])} for b in bingo_theory]
    else:
        bingo_bets = bingo_theory

    max3d_raw = load_data('max3d.json')
    max3d_records = max3d_raw.get('draws', []) if isinstance(max3d_raw, dict) else (max3d_raw or [])
    max3d_prizes = []
    for r in max3d_records:
        if not isinstance(r, dict):
            continue
        prizes = r.get('all_prizes') if isinstance(r.get('all_prizes'), dict) else r.get('prizes')
        if isinstance(prizes, dict):
            max3d_prizes.append(prizes)
    max3d_out = max3d_value()
    if max3d_prizes:
        max3d_out['realized'] = max3d_realized(max3d_prizes)

    return jsonify({
        'stake_vnd': STAKE,
        'bingo18': {
            'draws': len(bingo_draws),
            'bets': bingo_bets,
        },
        'max3d': max3d_out,
        'keno_level10': keno_level10_value(),
        'generated_at': datetime.now().isoformat(),
    })


def _extract_draw_numbers(raw_data) -> list[list[int]]:
    records = raw_data.get('draws', []) if isinstance(raw_data, dict) else (raw_data or [])
    return [
        r['numbers']
        for r in records
        if isinstance(r, dict) and isinstance(r.get('numbers'), list)
    ]


@app.route('/api/evaluation/<game_type>')
def get_evaluation(game_type):
    """Return walk-forward evaluation metrics & randomness diagnostics for a game."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    refresh = request.args.get('refresh', '').lower() in ('1', 'true', 'yes')
    eval_path = os.path.join(DATA_DIR, f'{game_type}_evaluation.json')
    if not refresh and os.path.exists(eval_path):
        with open(eval_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
        if isinstance(payload, dict):
            payload.setdefault('source', 'cached')
        return jsonify(payload)

    try:
        test_size = min(2000, max(20, int(request.args.get('test_size', 200))))
        retrain_every = min(500, max(10, int(request.args.get('retrain_every', 50))))
    except ValueError:
        return jsonify({'error': 'Invalid numeric query parameters'}), 400

    draws = _extract_draw_numbers(load_data(f'{game_type}.json'))
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404
    if len(draws) < 105:
        return jsonify({'error': f'Need at least 105 draws for walk-forward evaluation (have {len(draws)})'}), 400

    report = evaluate_game(
        game_type,
        draws,
        test_size=test_size,
        retrain_every=retrain_every,
        include_ml=False,
    )
    report['source'] = 'computed'
    report['ml_included'] = False
    report['generated_at'] = datetime.now().isoformat()
    return jsonify(report)


def _parse_ticket_numbers(
    game_type: str, min_count: int | None = None, max_count: int | None = None
) -> tuple[list[int] | None, tuple | None]:
    spec = GAME_SPECS[game_type]
    raw_nums = None
    body = None
    if request.method == 'POST':
        body = request.get_json(silent=True)
        if isinstance(body, dict):
            raw_nums = body.get('numbers')
    if raw_nums is None:
        raw_param = request.args.get('numbers')
        if raw_param:
            raw_nums = [part.strip() for part in raw_param.split(',') if part.strip()]

    if not isinstance(raw_nums, list):
        return None, (jsonify({'error': 'Provide ticket numbers as JSON {"numbers": [...]} or ?numbers=...'}), 400)

    try:
        parsed = [int(x) for x in raw_nums]
    except (TypeError, ValueError):
        return None, (jsonify({'error': 'All ticket numbers must be integers'}), 400)

    pick, pool = spec['pick'], spec['pool']
    lo = pick if min_count is None else min_count
    hi = pick if max_count is None else max_count
    if len(parsed) != len(set(parsed)):
        return None, (jsonify({'error': f'{game_type} numbers must be distinct'}), 400)
    if lo == hi and len(parsed) != lo:
        return None, (jsonify({'error': f'{game_type} requires {lo} distinct numbers'}), 400)
    if len(parsed) < lo or len(parsed) > hi:
        return None, (jsonify({'error': f'{game_type} requires {lo}..{hi} distinct numbers'}), 400)
    if any(n < 1 or n > pool for n in parsed):
        return None, (jsonify({'error': f'{game_type} numbers must be within 1..{pool}'}), 400)
    return sorted(parsed), None


def _score_ticket_against_records(game_type: str, ticket: list[int], records: list[dict]) -> dict | None:
    spec = GAME_SPECS[game_type]
    drawn, pool, pick = spec['drawn'], spec['pool'], spec['pick']
    valid_records = [
        r for r in records
        if isinstance(r, dict) and isinstance(r.get('numbers'), list) and len(r['numbers']) >= drawn
    ]
    if not valid_records:
        return None

    ticket_set = set(ticket)
    matches: list[int] = []
    prizes: list[int] = []
    distribution: dict[str, int] = {}
    tier_counts: dict[str, int] = {}
    winning_draws_chrono: list[dict] = []

    for r in valid_records:
        draw_nums = r['numbers'][:drawn]
        m = count_matches(ticket, draw_nums, is_digit=False)
        prize = lookup_prize(game_type, m)
        matches.append(m)
        prizes.append(prize)
        key = str(m)
        distribution[key] = distribution.get(key, 0) + 1
        if prize > 0:
            tier_counts[key] = tier_counts.get(key, 0) + 1
            winning_draws_chrono.append({
                'draw_id': r.get('draw_id') or r.get('id'),
                'date': r.get('date'),
                'numbers': draw_nums,
                'matched': sorted(n for n in draw_nums if n in ticket_set),
                'match_count': m,
                'prize_vnd': prize,
            })

    return {
        'draws_tested': len(valid_records),
        'summary': summarize(prizes, matches),
        'skill_test': skill_test(matches, pool, drawn, pick),
        'match_distribution': distribution,
        'tier_counts': tier_counts,
        'winning_draws': list(reversed(winning_draws_chrono)),
    }


@app.route('/api/backtest-ticket/<game_type>', methods=['GET', 'POST'])
def backtest_ticket(game_type):
    """Score a candidate ticket against historical draws with prize P/L and z-test stats."""
    if err := _validate_game_type(game_type, set(PRIZE_TABLE)):
        return err

    ticket, err_resp = _parse_ticket_numbers(game_type)
    if err_resp is not None:
        return err_resp

    raw = load_data(f'{game_type}.json')
    records = raw.get('draws', []) if isinstance(raw, dict) else (raw or [])
    scored = _score_ticket_against_records(game_type, ticket, records)
    if scored is None:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    return jsonify({
        'game_type': game_type,
        'ticket': ticket,
        'draws_tested': scored['draws_tested'],
        'summary': scored['summary'],
        'skill_test': scored['skill_test'],
        'match_distribution': scored['match_distribution'],
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/check-ticket/<game_type>')
def check_ticket(game_type):
    """Check a ticket against the latest historical draws (stdlib-only) with prize breakdown."""
    if err := _validate_game_type(game_type, set(PRIZE_TABLE)):
        return err

    ticket, err_resp = _parse_ticket_numbers(game_type)
    if err_resp is not None:
        return err_resp

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    raw = load_data(f'{game_type}.json')
    records = raw.get('draws', []) if isinstance(raw, dict) else (raw or [])
    if limit is not None and isinstance(records, list):
        records = records[-limit:]

    scored = _score_ticket_against_records(game_type, ticket, records)
    if scored is None:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    summary = scored['summary']
    winning_draws = scored['winning_draws']
    return jsonify({
        'game_type': game_type,
        'ticket': ticket,
        'limit': limit,
        'draws_checked': scored['draws_tested'],
        'winning_draws_count': len(winning_draws),
        'total_cost_vnd': summary['total_spent'],
        'total_prize_vnd': summary['total_won'],
        'net_profit_vnd': summary['profit'],
        'roi_pct': summary['roi'],
        'best_match': summary['best_match'],
        'match_distribution': scored['match_distribution'],
        'tier_counts': scored['tier_counts'],
        'summary': summary,
        'skill_test': scored['skill_test'],
        'winning_draws': winning_draws[:20],
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/gaps/<game_type>')
def get_number_gaps(game_type):
    """Return per-ball frequency and draw-gap (overdue) statistics using stdlib only."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = [d[:drawn] for d in _extract_draw_numbers(load_data(f'{game_type}.json')) if len(d) >= drawn]
    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    counts = {n: 0 for n in range(1, pool + 1)}
    last_seen_from_latest: dict[int, int] = {}
    total_draws = len(draws)
    for gap, draw in enumerate(reversed(draws)):
        for num in draw:
            if 1 <= num <= pool:
                counts[num] += 1
                if num not in last_seen_from_latest:
                    last_seen_from_latest[num] = gap

    stats = [
        {
            'number': n,
            'count': counts[n],
            'frequency_pct': round((counts[n] / total_draws) * 100.0, 2),
            'gap_draws': last_seen_from_latest.get(n, total_draws),
        }
        for n in range(1, pool + 1)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'most_overdue': sorted(stats, key=lambda r: (-r['gap_draws'], r['number']))[:10],
        'most_frequent': sorted(stats, key=lambda r: (-r['count'], r['number']))[:10],
        'least_frequent': sorted(stats, key=lambda r: (r['count'], r['number']))[:10],
        'numbers': stats,
        'generated_at': datetime.now().isoformat(),
    })


def _parse_top_param(*, default: int = 15, maximum: int = 50) -> tuple[int | None, tuple | None]:
    top_raw = request.args.get('top', str(default))
    try:
        top = int(top_raw)
    except ValueError:
        return None, (jsonify({'error': f'Invalid top parameter: {top_raw}'}), 400)
    if top < 1:
        return None, (jsonify({'error': 'top must be at least 1'}), 400)
    return min(maximum, top), None


@app.route('/api/pairs/<game_type>')
def get_pairs(game_type):
    """Return top co-occurring number pairs and triplets for a lottery game."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    top, err_resp = _parse_top_param(default=15, maximum=50)
    if err_resp is not None:
        return err_resp

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total_draws = len(draws)
    pair_counts: Counter[tuple[int, int]] = Counter()
    triplet_counts: Counter[tuple[int, int, int]] = Counter()
    for draw in draws:
        pair_counts.update(combinations(draw, 2))
        if drawn <= 10:
            triplet_counts.update(combinations(draw, 3))

    expected_pair_pct = round((drawn / pool) * ((drawn - 1) / (pool - 1)) * 100.0, 4)
    top_pairs = []
    for pair, cnt in sorted(pair_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]:
        freq_pct = round((cnt / total_draws) * 100.0, 2)
        top_pairs.append({
            'pair': [pair[0], pair[1]],
            'count': cnt,
            'frequency_pct': freq_pct,
            'lift_ratio': round(freq_pct / expected_pair_pct, 3) if expected_pair_pct > 0 else 0.0,
        })

    top_triplets = []
    if drawn <= 10:
        for trip, cnt in sorted(triplet_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]:
            top_triplets.append({
                'triplet': [trip[0], trip[1], trip[2]],
                'count': cnt,
                'frequency_pct': round((cnt / total_draws) * 100.0, 2),
            })

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'expected_pair_pct': expected_pair_pct,
        'top_pairs': top_pairs,
        'top_triplets': top_triplets,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/streaks/<game_type>')
def get_streaks(game_type):
    """Return per-ball consecutive hit streaks, droughts, and consecutive-draw repeat stats."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    top, err_resp = _parse_top_param(default=10, maximum=50)
    if err_resp is not None:
        return err_resp

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    counts = {n: 0 for n in range(1, pool + 1)}
    cur_hit = {n: 0 for n in range(1, pool + 1)}
    max_hit = {n: 0 for n in range(1, pool + 1)}
    cur_gap = {n: 0 for n in range(1, pool + 1)}
    max_gap = {n: 0 for n in range(1, pool + 1)}

    for draw in draws:
        draw_set = set(draw)
        for n in range(1, pool + 1):
            if n in draw_set:
                counts[n] += 1
                cur_hit[n] += 1
                if cur_hit[n] > max_hit[n]:
                    max_hit[n] = cur_hit[n]
                cur_gap[n] = 0
            else:
                cur_hit[n] = 0
                cur_gap[n] += 1
                if cur_gap[n] > max_gap[n]:
                    max_gap[n] = cur_gap[n]

    rows = [
        {
            'number': n,
            'count': counts[n],
            'current_hit_streak': cur_hit[n],
            'max_hit_streak': max_hit[n],
            'current_gap_draws': cur_gap[n],
            'max_gap_draws': max_gap[n],
        }
        for n in range(1, pool + 1)
    ]

    repeats = repeat_test(draws, pool) if len(draws) >= 2 else None
    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'total_draws': len(draws),
        'longest_active_streaks': sorted(rows, key=lambda r: (-r['current_hit_streak'], -r['max_hit_streak'], r['number']))[:top],
        'longest_historical_streaks': sorted(rows, key=lambda r: (-r['max_hit_streak'], -r['count'], r['number']))[:top],
        'longest_historical_droughts': sorted(rows, key=lambda r: (-r['max_gap_draws'], -r['current_gap_draws'], r['number']))[:top],
        'consecutive_repeats': repeats,
        'generated_at': datetime.now().isoformat(),
    })


def _sorted_quantile(sorted_vals: list[int | float], q: float) -> float:
    if len(sorted_vals) == 1:
        return round(float(sorted_vals[0]), 2)
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac), 2)


@app.route('/api/distribution/<game_type>')
def get_distribution(game_type):
    """Return structural sum, spread, odd/even, low/high, and consecutive-pair statistics."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    mid = pool // 2
    sums = sorted(sum(d) for d in draws)
    spreads = [d[-1] - d[0] for d in draws]
    odd_counts = Counter(sum(1 for n in d if n % 2 == 1) for d in draws)
    low_counts = Counter(sum(1 for n in d if n <= mid) for d in draws)
    consec_count = sum(1 for d in draws if any(b - a == 1 for a, b in zip(d, d[1:])))

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'sum_stats': {
            'min': sums[0],
            'max': sums[-1],
            'mean': round(statistics.fmean(sums), 2),
            'median': round(float(statistics.median(sums)), 2),
            'stdev': round(statistics.pstdev(sums), 2),
            'q25': _sorted_quantile(sums, 0.25),
            'q75': _sorted_quantile(sums, 0.75),
            'expected_mean': round(drawn * (pool + 1) / 2, 2),
        },
        'spread_stats': {
            'min': min(spreads),
            'max': max(spreads),
            'mean': round(statistics.fmean(spreads), 2),
        },
        'odd_even_distribution': [
            {
                'odd': k,
                'even': drawn - k,
                'count': odd_counts[k],
                'pct': round(odd_counts[k] * 100.0 / total, 2),
            }
            for k in range(drawn + 1)
        ],
        'low_high_distribution': [
            {
                'low': k,
                'high': drawn - k,
                'count': low_counts[k],
                'pct': round(low_counts[k] * 100.0 / total, 2),
            }
            for k in range(drawn + 1)
        ],
        'consecutive_draws': {
            'count': consec_count,
            'pct': round(consec_count * 100.0 / total, 2),
        },
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/decades/<game_type>')
def get_decades(game_type):
    """Return hit counts and share percentages grouped by 10-number decade buckets."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    total_balls = total * drawn
    buckets = []
    for start in range(1, pool + 1, 10):
        end = min(start + 9, pool)
        hits = sum(sum(1 for n in d if start <= n <= end) for d in draws)
        draws_present = sum(1 for d in draws if any(start <= n <= end for n in d))
        buckets.append({
            'range': f'{start}-{end}',
            'start': start,
            'end': end,
            'hits': hits,
            'draws_present': draws_present,
            'hit_share_pct': round(hits * 100.0 / total_balls, 2),
            'expected_share_pct': round((end - start + 1) * 100.0 / pool, 2),
        })

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'buckets': buckets,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/positions/<game_type>')
def get_positions(game_type):
    """Return sorted-position quantiles, modal ball per slot, and last-digit (0..9) distribution."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    positions = []
    for idx in range(drawn):
        col = sorted(d[idx] for d in draws)
        freq = Counter(col)
        top_num, top_cnt = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        positions.append({
            'position': idx + 1,
            'min': col[0],
            'max': col[-1],
            'mean': round(sum(col) / total, 2),
            'median': round(_sorted_quantile(col, 0.5), 2),
            'p10': round(_sorted_quantile(col, 0.1), 2),
            'p90': round(_sorted_quantile(col, 0.9), 2),
            'most_common': {
                'number': top_num,
                'count': top_cnt,
                'pct': round(top_cnt * 100.0 / total, 2),
            },
        })

    total_balls = total * drawn
    digit_counts = Counter(n % 10 for d in draws for n in d)
    last_digits = [
        {
            'digit': digit,
            'hits': digit_counts[digit],
            'share_pct': round(digit_counts[digit] * 100.0 / total_balls, 2),
        }
        for digit in range(10)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'positions': positions,
        'last_digits': last_digits,
        'generated_at': datetime.now().isoformat(),
    })


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    k = 5
    while k * k <= n:
        if n % k == 0 or n % (k + 2) == 0:
            return False
        k += 6
    return True


@app.route('/api/deltas/<game_type>')
def get_deltas(game_type):
    """Return adjacent-number delta statistics and prime-count distribution using stdlib only."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    all_deltas = []
    delta_counts: Counter[int] = Counter()
    prime_counts: Counter[int] = Counter()
    for d in draws:
        gaps = [d[i + 1] - d[i] for i in range(len(d) - 1)]
        all_deltas.extend(gaps)
        delta_counts.update(gaps)
        prime_counts[sum(1 for n in d if _is_prime(n))] += 1

    sorted_deltas = sorted(all_deltas)
    total_gaps = len(sorted_deltas)
    top_deltas = [
        {
            'delta': delta,
            'count': cnt,
            'share_pct': round((cnt / total_gaps) * 100.0, 2) if total_gaps else 0.0,
        }
        for delta, cnt in sorted(delta_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    ]
    prime_dist = [
        {
            'primes': p_cnt,
            'draws': cnt,
            'share_pct': round((cnt / total) * 100.0, 2),
        }
        for p_cnt, cnt in sorted(prime_counts.items())
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'delta_stats': {
            'min': sorted_deltas[0],
            'max': sorted_deltas[-1],
            'mean': round(sum(sorted_deltas) / total_gaps, 2),
            'median': round(_sorted_quantile(sorted_deltas, 0.5), 2),
            'total_gaps': total_gaps,
        },
        'top_deltas': top_deltas,
        'prime_count_distribution': prime_dist,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/modulo/<game_type>')
def get_modulo(game_type):
    """Return modulo residue counts and chi-square goodness-of-fit against pool uniformity."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    raw_div = request.args.get('divisor')
    if raw_div is None or raw_div.strip() == '':
        divisor = 7
    else:
        try:
            divisor = int(raw_div.strip())
        except ValueError:
            return jsonify({'error': 'divisor must be an integer between 2 and 20'}), 400
        if divisor < 2 or divisor > 20:
            return jsonify({'error': 'divisor must be an integer between 2 and 20'}), 400

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    total_numbers = total * drawn
    obs_counts: Counter[int] = Counter()
    for d in draws:
        for n in d:
            obs_counts[n % divisor] += 1

    pool_counts = Counter(n % divisor for n in range(1, pool + 1))
    chi_square = 0.0
    residues = []
    for r in range(divisor):
        obs = obs_counts.get(r, 0)
        p_cnt = pool_counts.get(r, 0)
        expected_share = p_cnt / pool if pool else 0.0
        expected_cnt = total_numbers * expected_share
        obs_share = (obs / total_numbers) if total_numbers else 0.0
        if expected_cnt > 0:
            chi_square += ((obs - expected_cnt) ** 2) / expected_cnt
        residues.append({
            'residue': r,
            'count': obs,
            'expected_count': round(expected_cnt, 2),
            'share_pct': round(obs_share * 100.0, 2),
            'expected_share_pct': round(expected_share * 100.0, 2),
            'delta_pct': round((obs_share - expected_share) * 100.0, 2),
            'pool_numbers': p_cnt,
        })

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'divisor': divisor,
        'limit': limit,
        'total_draws': total,
        'total_numbers': total_numbers,
        'chi_square': round(chi_square, 4),
        'residues': residues,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/sum-ranges/<game_type>')
def get_sum_ranges(game_type):
    """Return draw sum histogram buckets and theoretical uniform bell-curve moments (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    raw_bucket = request.args.get('bucket_size')
    if raw_bucket is None or raw_bucket.strip() == '':
        bucket_size = 20
    else:
        try:
            bucket_size = int(raw_bucket.strip())
        except ValueError:
            return jsonify({'error': 'bucket_size must be an integer between 5 and 100'}), 400
        if bucket_size < 5 or bucket_size > 100:
            return jsonify({'error': 'bucket_size must be an integer between 5 and 100'}), 400

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)

    if limit is not None:
        draws = draws[-limit:]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    sums = [sum(d) for d in draws]
    sorted_sums = sorted(sums)
    obs_mean = sum(sums) / total

    min_possible = drawn * (drawn + 1) // 2
    max_possible = drawn * (2 * pool - drawn + 1) // 2
    expected_mean = drawn * (pool + 1) / 2.0
    expected_std = math.sqrt((drawn * (pool + 1) * (pool - drawn)) / 12.0)
    se = (expected_std / math.sqrt(total)) if total > 0 else 0.0
    mean_z = ((obs_mean - expected_mean) / se) if se > 0 else 0.0

    buckets = []
    for lo in range(min_possible, max_possible + 1, bucket_size):
        hi = min(max_possible, lo + bucket_size - 1)
        cnt = sum(1 for s in sums if lo <= s <= hi)
        buckets.append({
            'label': f'{lo}-{hi}',
            'min_sum': lo,
            'max_sum': hi,
            'count': cnt,
            'share_pct': round((cnt / total) * 100.0, 2),
        })

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'bucket_size': bucket_size,
        'limit': limit,
        'total_draws': total,
        'theoretical': {
            'min_possible': min_possible,
            'max_possible': max_possible,
            'expected_mean': round(expected_mean, 2),
            'expected_std': round(expected_std, 2),
        },
        'observed': {
            'min': sorted_sums[0],
            'max': sorted_sums[-1],
            'mean': round(obs_mean, 2),
            'median': round(_sorted_quantile(sorted_sums, 0.5), 2),
            'mean_z_score': round(mean_z, 3),
        },
        'buckets': buckets,
        'generated_at': datetime.now().isoformat(),
    })


def _load_valid_sorted_draws(game_type: str, limit: int | None) -> tuple[int, int, list[list[int]]]:
    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = []
    for raw_draw in _extract_draw_numbers(load_data(f'{game_type}.json')):
        if len(raw_draw) >= drawn:
            valid = sorted({n for n in raw_draw[:drawn] if isinstance(n, int) and 1 <= n <= pool})
            if len(valid) == drawn:
                draws.append(valid)
    if limit is not None:
        draws = draws[-limit:]
    return pool, drawn, draws


@app.route('/api/consecutive/<game_type>')
def get_consecutive(game_type):
    """Return within-draw consecutive runs, adjacent pairs, and ±1 neighbor carryovers (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    top, top_err = _parse_top_param(default=10, maximum=50)
    if top_err is not None:
        return top_err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    adjacent_pair_counts: Counter[tuple[int, int]] = Counter()
    max_run_counts: Counter[int] = Counter()
    draws_with_consecutive = 0

    for draw in draws:
        cur_run = 1
        max_run = 1
        for idx in range(1, len(draw)):
            if draw[idx] - draw[idx - 1] == 1:
                adjacent_pair_counts[(draw[idx - 1], draw[idx])] += 1
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
            else:
                cur_run = 1
        max_run_counts[max_run] += 1
        if max_run >= 2:
            draws_with_consecutive += 1

    no_consecutive_draws = total - draws_with_consecutive
    if pool - drawn + 1 >= drawn:
        theo_no_adj_pct = (math.comb(pool - drawn + 1, drawn) / math.comb(pool, drawn)) * 100.0
    else:
        theo_no_adj_pct = 0.0

    run_dist = [
        {
            'max_run_length': run_len,
            'count': count,
            'share_pct': round((count / total) * 100.0, 2),
        }
        for run_len, count in sorted(max_run_counts.items())
    ]

    top_pairs = [
        {
            'pair': [pair[0], pair[1]],
            'count': count,
            'share_pct': round((count / total) * 100.0, 2),
        }
        for pair, count in sorted(adjacent_pair_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    ]

    neighbor_carryover = None
    if total >= 2:
        exact_repeats = 0
        plus_minus_one = 0
        for prev_draw, cur_draw in zip(draws, draws[1:]):
            prev_set = set(prev_draw)
            exact_repeats += sum(1 for n in cur_draw if n in prev_set)
            plus_minus_one += sum(1 for n in cur_draw if (n - 1) in prev_set or (n + 1) in prev_set)
        transitions = total - 1
        neighbor_carryover = {
            'transitions': transitions,
            'mean_exact_repeats': round(exact_repeats / transitions, 3),
            'mean_plus_minus_one': round(plus_minus_one / transitions, 3),
        }

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'top': top,
        'limit': limit,
        'total_draws': total,
        'draws_with_consecutive': draws_with_consecutive,
        'consecutive_draw_share_pct': round((draws_with_consecutive / total) * 100.0, 2),
        'no_consecutive_draws': no_consecutive_draws,
        'theoretical_no_consecutive_pct': round(theo_no_adj_pct, 2),
        'run_length_distribution': run_dist,
        'top_adjacent_pairs': top_pairs,
        'neighbor_carryover': neighbor_carryover,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/digit-endings/<game_type>')
def get_digit_endings(game_type):
    """Return unit-digit (0..9) ending frequencies and same-ending collision stats (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    total_balls = total * drawn
    digit_hits: Counter[int] = Counter()
    digit_draws_present: Counter[int] = Counter()
    distinct_counts: Counter[int] = Counter()
    all_distinct_draws = 0

    for draw in draws:
        endings = [n % 10 for n in draw]
        unique_endings = set(endings)
        distinct_cnt = len(unique_endings)
        distinct_counts[distinct_cnt] += 1
        if distinct_cnt == drawn:
            all_distinct_draws += 1
        for d in endings:
            digit_hits[d] += 1
        for d in unique_endings:
            digit_draws_present[d] += 1

    same_ending_pair_draws = total - all_distinct_draws
    distinct_dist = [
        {
            'distinct_endings': k,
            'count': cnt,
            'share_pct': round((cnt / total) * 100.0, 2),
        }
        for k, cnt in sorted(distinct_counts.items())
    ]
    digit_freq = [
        {
            'digit': d,
            'hits': digit_hits[d],
            'draws_present': digit_draws_present[d],
            'share_pct': round((digit_hits[d] / total_balls) * 100.0, 2),
        }
        for d in range(10)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'all_distinct_ending_draws': all_distinct_draws,
        'all_distinct_ending_share_pct': round((all_distinct_draws / total) * 100.0, 2),
        'same_ending_pair_draws': same_ending_pair_draws,
        'same_ending_pair_share_pct': round((same_ending_pair_draws / total) * 100.0, 2),
        'distinct_ending_distribution': distinct_dist,
        'digit_frequency': digit_freq,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/high-low/<game_type>')
def get_high_low_balance(game_type):
    """Return low/high split distribution (<= pool//2 vs > pool//2) vs exact hypergeometric odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    midpoint = pool // 2
    low_pool = midpoint
    high_pool = pool - midpoint
    balanced_targets = {drawn // 2} if drawn % 2 == 0 else {drawn // 2, (drawn + 1) // 2}

    high_counts: Counter[int] = Counter()
    sum_high = 0
    balanced_draws = 0
    for draw in draws:
        high_cnt = sum(1 for n in draw if n > midpoint)
        high_counts[high_cnt] += 1
        sum_high += high_cnt
        if high_cnt in balanced_targets:
            balanced_draws += 1

    total_combos = math.comb(pool, drawn)

    def _split_prob_pct(high_k: int) -> float:
        return (math.comb(high_pool, high_k) * math.comb(low_pool, drawn - high_k) / total_combos) * 100.0

    split_dist = [
        {
            'low_count': drawn - k,
            'high_count': k,
            'label': f'{drawn - k} Thấp / {k} Cao',
            'count': high_counts[k],
            'share_pct': round((high_counts[k] / total) * 100.0, 2),
            'theoretical_pct': round(_split_prob_pct(k), 2),
        }
        for k in range(drawn + 1)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'midpoint': midpoint,
        'limit': limit,
        'total_draws': total,
        'mean_high_count': round(sum_high / total, 2),
        'balanced_draws': balanced_draws,
        'balanced_share_pct': round((balanced_draws / total) * 100.0, 2),
        'theoretical_balanced_pct': round(sum(_split_prob_pct(k) for k in balanced_targets), 2),
        'split_distribution': split_dist,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/spread/<game_type>')
def get_range_spread_analytics(game_type):
    """Return draw min-to-max range span statistics vs theoretical order-statistic expectation."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    spans = [d[-1] - d[0] if len(d) >= 2 else 0 for d in draws]
    min_possible_span = max(0, drawn - 1)
    max_possible_span = max(1, pool - 1)
    theo_mean_span = round(((drawn - 1) * (pool + 1)) / (drawn + 1), 2) if drawn >= 2 else 0.0

    tight_upper = max_possible_span * 0.5
    moderate_upper = max_possible_span * 0.75
    band_counts = {'tight': 0, 'moderate': 0, 'wide': 0}
    for span in spans:
        if span < tight_upper:
            band_counts['tight'] += 1
        elif span <= moderate_upper:
            band_counts['moderate'] += 1
        else:
            band_counts['wide'] += 1

    span_bands = [
        {
            'band': band,
            'count': band_counts[band],
            'share_pct': round((band_counts[band] / total) * 100.0, 2),
        }
        for band in ('tight', 'moderate', 'wide')
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'min_possible_span': min_possible_span,
        'max_possible_span': max_possible_span,
        'theoretical_mean_span': theo_mean_span,
        'mean_span': round(statistics.mean(spans), 2),
        'median_span': round(float(statistics.median(spans)), 2),
        'min_span': min(spans),
        'max_span': max(spans),
        'span_bands': span_bands,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/parity/<game_type>')
def get_parity_balance_analytics(game_type):
    """Return odd/even count distribution and alternating-parity frequency vs hypergeometric odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    odd_pool = (pool + 1) // 2
    even_pool = pool // 2
    balanced_targets = {drawn // 2} if drawn % 2 == 0 else {drawn // 2, drawn // 2 + 1}

    odd_counts: Counter[int] = Counter()
    sum_odd = 0
    balanced_draws = 0
    alternating_draws = 0
    for draw in draws:
        odd_cnt = sum(1 for n in draw if n % 2 == 1)
        odd_counts[odd_cnt] += 1
        sum_odd += odd_cnt
        if odd_cnt in balanced_targets:
            balanced_draws += 1
        if len(draw) >= 2 and all((draw[i] % 2) != (draw[i + 1] % 2) for i in range(len(draw) - 1)):
            alternating_draws += 1

    total_combos = math.comb(pool, drawn)

    def _odd_prob_pct(odd_k: int) -> float:
        return (math.comb(odd_pool, odd_k) * math.comb(even_pool, drawn - odd_k) / total_combos) * 100.0

    odd_count_distribution = [
        {
            'odd_count': k,
            'even_count': drawn - k,
            'count': odd_counts[k],
            'observed_pct': round((odd_counts[k] / total) * 100.0, 2),
            'theoretical_pct': round(_odd_prob_pct(k), 2),
        }
        for k in range(drawn + 1)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'odd_pool': odd_pool,
        'even_pool': even_pool,
        'limit': limit,
        'total_draws': total,
        'mean_odd_count': round(sum_odd / total, 2),
        'theoretical_mean_odd': round((drawn * odd_pool) / pool, 2),
        'balanced_parity_draws': balanced_draws,
        'balanced_parity_share_pct': round((balanced_draws / total) * 100.0, 2),
        'theoretical_balanced_pct': round(sum(_odd_prob_pct(k) for k in balanced_targets), 2),
        'alternating_draws': alternating_draws,
        'alternating_share_pct': round((alternating_draws / total) * 100.0, 2),
        'odd_count_distribution': odd_count_distribution,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/primes/<game_type>')
def get_prime_balance_analytics(game_type):
    """Return prime-number count distribution and zero/prime-heavy shares vs hypergeometric odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    primes_in_pool = [n for n in range(1, pool + 1) if _is_prime(n)]
    prime_pool = len(primes_in_pool)
    non_prime_pool = pool - prime_pool
    prime_set = set(primes_in_pool)

    prime_counts: Counter[int] = Counter()
    sum_primes = 0
    zero_prime_draws = 0
    prime_heavy_draws = 0
    for draw in draws:
        prime_cnt = sum(1 for n in draw if n in prime_set)
        prime_counts[prime_cnt] += 1
        sum_primes += prime_cnt
        if prime_cnt == 0:
            zero_prime_draws += 1
        if prime_cnt * 2 > drawn:
            prime_heavy_draws += 1

    total_combos = math.comb(pool, drawn)

    def _prime_prob_pct(prime_k: int) -> float:
        non_prime_k = drawn - prime_k
        if prime_k > prime_pool or non_prime_k < 0 or non_prime_k > non_prime_pool:
            return 0.0
        return (math.comb(prime_pool, prime_k) * math.comb(non_prime_pool, non_prime_k) / total_combos) * 100.0

    prime_count_distribution = [
        {
            'prime_count': k,
            'non_prime_count': drawn - k,
            'count': prime_counts[k],
            'observed_pct': round((prime_counts[k] / total) * 100.0, 2),
            'theoretical_pct': round(_prime_prob_pct(k), 2),
        }
        for k in range(drawn + 1)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'prime_pool': prime_pool,
        'non_prime_pool': non_prime_pool,
        'primes': primes_in_pool,
        'limit': limit,
        'total_draws': total,
        'mean_prime_count': round(sum_primes / total, 2),
        'theoretical_mean_prime': round((drawn * prime_pool) / pool, 2),
        'zero_prime_draws': zero_prime_draws,
        'zero_prime_share_pct': round((zero_prime_draws / total) * 100.0, 2),
        'theoretical_zero_prime_pct': round(_prime_prob_pct(0), 2),
        'prime_heavy_draws': prime_heavy_draws,
        'prime_heavy_share_pct': round((prime_heavy_draws / total) * 100.0, 2),
        'prime_count_distribution': prime_count_distribution,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/quadrants/<game_type>')
def get_quadrant_balance_analytics(game_type):
    """Return 4-zone pool distribution and full-zone coverage odds via inclusion-exclusion."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    total = len(draws)
    base, rem = divmod(pool, 4)
    zones_meta = []
    ball_to_zone = {}
    cur = 1
    for z in range(4):
        size = base + (1 if z < rem else 0)
        start, end = cur, cur + size - 1
        zones_meta.append({'zone': z + 1, 'label': f'{start}-{end}', 'start': start, 'end': end, 'size': size})
        for n in range(start, end + 1):
            ball_to_zone[n] = z
        cur = end + 1

    zone_ball_counts = [0, 0, 0, 0]
    full_coverage_draws = 0
    max_zone_counts: Counter[int] = Counter()
    for draw in draws:
        per_draw = [0, 0, 0, 0]
        for n in draw:
            z_idx = ball_to_zone[n]
            per_draw[z_idx] += 1
            zone_ball_counts[z_idx] += 1
        if all(c > 0 for c in per_draw):
            full_coverage_draws += 1
        max_zone_counts[max(per_draw)] += 1

    total_combos = math.comb(pool, drawn)
    zone_sizes = [z['size'] for z in zones_meta]
    full_coverage_ways = 0
    for mask in range(16):
        sign = -1 if mask.bit_count() % 2 == 1 else 1
        avail = pool - sum(zone_sizes[i] for i in range(4) if mask & (1 << i))
        if avail >= drawn:
            full_coverage_ways += sign * math.comb(avail, drawn)

    total_balls_drawn = total * drawn
    zones_out = [
        {
            **zm,
            'balls_drawn': zone_ball_counts[idx],
            'observed_ball_share_pct': round((zone_ball_counts[idx] / total_balls_drawn) * 100.0, 2),
            'theoretical_ball_share_pct': round((zm['size'] / pool) * 100.0, 2),
        }
        for idx, zm in enumerate(zones_meta)
    ]

    min_possible_max = math.ceil(drawn / 4)
    max_zone_concentration = [
        {
            'max_zone_count': k,
            'count': max_zone_counts[k],
            'observed_pct': round((max_zone_counts[k] / total) * 100.0, 2),
        }
        for k in range(min_possible_max, drawn + 1)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total,
        'full_coverage_draws': full_coverage_draws,
        'full_coverage_share_pct': round((full_coverage_draws / total) * 100.0, 2),
        'theoretical_full_coverage_pct': round((full_coverage_ways / total_combos) * 100.0, 2),
        'zones': zones_out,
        'max_zone_concentration': max_zone_concentration,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/triplets/<game_type>')
def get_triplets(game_type):
    """Return top co-occurring 3-number combinations and hypergeometric odds for a lottery game."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    top, err_resp = _parse_top_param(default=15, maximum=50)
    if err_resp is not None:
        return err_resp

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404
    if drawn < 3:
        return jsonify({'error': f'{game_type} draws fewer than 3 numbers'}), 400

    total_draws = len(draws)
    total_possible_triplets = math.comb(pool, 3)
    single_triplet_prob = math.comb(pool - 3, drawn - 3) / math.comb(pool, drawn)
    single_triplet_draw_prob_pct = round(single_triplet_prob * 100.0, 4)
    expected_appearances = round(total_draws * single_triplet_prob, 4)

    counts: Counter[tuple[int, int, int]] = Counter()
    for draw in draws:
        counts.update(combinations(draw, 3))

    top_triplets = [
        {
            'numbers': [a, b, c],
            'count': cnt,
            'draw_share_pct': round((cnt / total_draws) * 100.0, 2),
            'lift_vs_expected': round(cnt / (total_draws * single_triplet_prob), 3)
            if single_triplet_prob > 0
            else 0.0,
        }
        for (a, b, c), cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'unique_triplets_observed': len(counts),
        'total_possible_triplets': total_possible_triplets,
        'single_triplet_draw_prob_pct': single_triplet_draw_prob_pct,
        'expected_appearances': expected_appearances,
        'top_triplets': top_triplets,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/digital-roots/<game_type>')
def get_digital_roots(game_type):
    """Return mod-9 digital-root ball/draw-sum shares and exact distinct-root odds (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    bucket_sizes = {r: 0 for r in range(1, 10)}
    for n in range(1, pool + 1):
        bucket_sizes[1 + ((n - 1) % 9)] += 1

    total_combos = math.comb(pool, drawn)
    distinct_ways = (
        sum(math.prod(bucket_sizes[r] for r in subset) for subset in combinations(range(1, 10), drawn))
        if drawn <= 9
        else 0
    )
    theoretical_all_distinct_roots_pct = round((distinct_ways / total_combos) * 100.0, 2) if total_combos > 0 else 0.0

    ball_root_counts: Counter[int] = Counter()
    sum_root_counts: Counter[int] = Counter()
    all_distinct_roots_draws = 0
    for draw in draws:
        roots = [1 + ((n - 1) % 9) for n in draw]
        ball_root_counts.update(roots)
        sum_root_counts[1 + ((sum(draw) - 1) % 9)] += 1
        if len(set(roots)) == len(roots):
            all_distinct_roots_draws += 1

    total_draws = len(draws)
    total_balls = total_draws * drawn
    roots_out = [
        {
            'root': r,
            'pool_count': bucket_sizes[r],
            'expected_ball_share_pct': round((bucket_sizes[r] / pool) * 100.0, 2),
            'ball_count': ball_root_counts[r],
            'ball_share_pct': round((ball_root_counts[r] / total_balls) * 100.0, 2) if total_balls > 0 else 0.0,
            'draw_sum_count': sum_root_counts[r],
            'draw_sum_share_pct': round((sum_root_counts[r] / total_draws) * 100.0, 2),
        }
        for r in range(1, 10)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'all_distinct_roots_draws': all_distinct_roots_draws,
        'all_distinct_roots_share_pct': round((all_distinct_roots_draws / total_draws) * 100.0, 2),
        'theoretical_all_distinct_roots_pct': theoretical_all_distinct_roots_pct,
        'roots': roots_out,
        'generated_at': datetime.now().isoformat(),
    })


def _evaluate_pool_subset_odds(pool, drawn, draws, subset_numbers, count_key):
    """Compute observed vs exact hypergeometric draw-count stats for a subset of 1..pool."""
    subset_set = set(subset_numbers)
    subset_pool_count = len(subset_numbers)
    total_combos = math.comb(pool, drawn)
    non_subset = pool - subset_pool_count

    theoretical_zero_pct = (
        round((math.comb(non_subset, drawn) / total_combos) * 100.0, 2)
        if total_combos > 0 and non_subset >= drawn
        else 0.0
    )
    expected_per_draw = round((drawn * subset_pool_count) / pool, 4)

    draw_hist: Counter[int] = Counter()
    ball_counts: Counter[int] = Counter()
    total_seen = 0
    for draw in draws:
        matched = [n for n in draw if n in subset_set]
        draw_hist[len(matched)] += 1
        ball_counts.update(matched)
        total_seen += len(matched)

    total_draws = len(draws)
    max_k = min(subset_pool_count, drawn)
    count_distribution = []
    for k in range(max_k + 1):
        obs = draw_hist[k]
        theo_ways = (
            math.comb(subset_pool_count, k) * math.comb(non_subset, drawn - k)
            if drawn - k <= non_subset
            else 0
        )
        theo_pct = round((theo_ways / total_combos) * 100.0, 2) if total_combos > 0 else 0.0
        count_distribution.append({
            count_key: k,
            'observed_draws': obs,
            'observed_pct': round((obs / total_draws) * 100.0, 2),
            'theoretical_pct': theo_pct,
        })

    return {
        'pool_count': subset_pool_count,
        'total_draws': total_draws,
        'zero_draws': draw_hist[0],
        'zero_share_pct': round((draw_hist[0] / total_draws) * 100.0, 2),
        'theoretical_zero_pct': theoretical_zero_pct,
        'mean_per_draw': round(total_seen / total_draws, 4),
        'expected_per_draw': expected_per_draw,
        'count_distribution': count_distribution,
        'ball_counts': ball_counts,
    }


@app.route('/api/squares/<game_type>')
def get_squares(game_type):
    """Return perfect-square number counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    squares = [n for n in range(1, pool + 1) if math.isqrt(n) ** 2 == n]
    stats = _evaluate_pool_subset_odds(pool, drawn, draws, squares, 'square_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    square_balls = [
        {
            'number': sq,
            'root': math.isqrt(sq),
            'count': ball_counts[sq],
            'draw_share_pct': round((ball_counts[sq] / total_draws) * 100.0, 2),
        }
        for sq in squares
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'square_pool_count': stats['pool_count'],
        'squares': squares,
        'zero_square_draws': stats['zero_draws'],
        'zero_square_share_pct': stats['zero_share_pct'],
        'theoretical_zero_square_pct': stats['theoretical_zero_pct'],
        'mean_squares_per_draw': stats['mean_per_draw'],
        'expected_squares_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'square_balls': square_balls,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/fibonacci/<game_type>')
def get_fibonacci(game_type):
    """Return Fibonacci number counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    fibonacci_numbers = []
    a, b = 1, 2
    while a <= pool:
        fibonacci_numbers.append(a)
        a, b = b, a + b

    stats = _evaluate_pool_subset_odds(pool, drawn, draws, fibonacci_numbers, 'fibonacci_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    fibonacci_balls = [
        {
            'number': fib,
            'rank': idx + 1,
            'count': ball_counts[fib],
            'draw_share_pct': round((ball_counts[fib] / total_draws) * 100.0, 2),
        }
        for idx, fib in enumerate(fibonacci_numbers)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'fibonacci_pool_count': stats['pool_count'],
        'fibonacci_numbers': fibonacci_numbers,
        'zero_fibonacci_draws': stats['zero_draws'],
        'zero_fibonacci_share_pct': stats['zero_share_pct'],
        'theoretical_zero_fibonacci_pct': stats['theoretical_zero_pct'],
        'mean_fibonacci_per_draw': stats['mean_per_draw'],
        'expected_fibonacci_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'fibonacci_balls': fibonacci_balls,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/triangular/<game_type>')
def get_triangular(game_type):
    """Return triangular number counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    triangular_numbers = []
    k = 1
    while (tri := (k * (k + 1)) // 2) <= pool:
        triangular_numbers.append(tri)
        k += 1

    stats = _evaluate_pool_subset_odds(pool, drawn, draws, triangular_numbers, 'triangular_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    triangular_balls = [
        {
            'number': tri_val,
            'index': idx + 1,
            'count': ball_counts[tri_val],
            'draw_share_pct': round((ball_counts[tri_val] / total_draws) * 100.0, 2),
        }
        for idx, tri_val in enumerate(triangular_numbers)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'triangular_pool_count': stats['pool_count'],
        'triangular_numbers': triangular_numbers,
        'zero_triangular_draws': stats['zero_draws'],
        'zero_triangular_share_pct': stats['zero_share_pct'],
        'theoretical_zero_triangular_pct': stats['theoretical_zero_pct'],
        'mean_triangular_per_draw': stats['mean_per_draw'],
        'expected_triangular_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'triangular_balls': triangular_balls,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/palindromes/<game_type>')
def get_palindromes(game_type):
    """Return palindromic number counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    palindromes = [n for n in range(1, pool + 1) if str(n) == str(n)[::-1]]

    stats = _evaluate_pool_subset_odds(pool, drawn, draws, palindromes, 'palindrome_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    palindrome_balls = [
        {
            'number': pal_val,
            'index': idx + 1,
            'count': ball_counts[pal_val],
            'draw_share_pct': round((ball_counts[pal_val] / total_draws) * 100.0, 2),
        }
        for idx, pal_val in enumerate(palindromes)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'palindrome_pool_count': stats['pool_count'],
        'palindrome_numbers': palindromes,
        'zero_palindrome_draws': stats['zero_draws'],
        'zero_palindrome_share_pct': stats['zero_share_pct'],
        'theoretical_zero_palindrome_pct': stats['theoretical_zero_pct'],
        'mean_palindrome_per_draw': stats['mean_per_draw'],
        'expected_palindrome_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'palindrome_balls': palindrome_balls,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/twin-primes/<game_type>')
def get_twin_primes(game_type):
    """Return twin-prime counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    twin_primes = [
        n
        for n in range(3, pool + 1)
        if _is_prime(n) and ((n - 2 >= 2 and _is_prime(n - 2)) or (n + 2 <= pool and _is_prime(n + 2)))
    ]

    stats = _evaluate_pool_subset_odds(pool, drawn, draws, twin_primes, 'twin_prime_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    twin_prime_balls = [
        {
            'number': tp_val,
            'index': idx + 1,
            'count': ball_counts[tp_val],
            'draw_share_pct': round((ball_counts[tp_val] / total_draws) * 100.0, 2),
        }
        for idx, tp_val in enumerate(twin_primes)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'twin_prime_pool_count': stats['pool_count'],
        'twin_prime_numbers': twin_primes,
        'zero_twin_prime_draws': stats['zero_draws'],
        'zero_twin_prime_share_pct': stats['zero_share_pct'],
        'theoretical_zero_twin_prime_pct': stats['theoretical_zero_pct'],
        'mean_twin_prime_per_draw': stats['mean_per_draw'],
        'expected_twin_prime_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'twin_prime_balls': twin_prime_balls,
        'generated_at': datetime.now().isoformat(),
    })


def _is_harshad(n: int) -> bool:
    if n <= 0:
        return False
    digit_sum = sum(int(ch) for ch in str(n))
    return n % digit_sum == 0


@app.route('/api/harshad/<game_type>')
def get_harshad(game_type):
    """Return Harshad-number counts and exact hypergeometric odds per draw (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    harshad_numbers = [n for n in range(1, pool + 1) if _is_harshad(n)]

    stats = _evaluate_pool_subset_odds(pool, drawn, draws, harshad_numbers, 'harshad_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    harshad_balls = [
        {
            'number': h_val,
            'index': idx + 1,
            'count': ball_counts[h_val],
            'draw_share_pct': round((ball_counts[h_val] / total_draws) * 100.0, 2),
        }
        for idx, h_val in enumerate(harshad_numbers)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        'harshad_pool_count': stats['pool_count'],
        'harshad_numbers': harshad_numbers,
        'zero_harshad_draws': stats['zero_draws'],
        'zero_harshad_share_pct': stats['zero_share_pct'],
        'theoretical_zero_harshad_pct': stats['theoretical_zero_pct'],
        'mean_harshad_per_draw': stats['mean_per_draw'],
        'expected_harshad_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        'harshad_balls': harshad_balls,
        'generated_at': datetime.now().isoformat(),
    })


def _is_semiprime(n: int) -> bool:
    if n < 4:
        return False
    d = 2
    while d * d <= n:
        if n % d == 0:
            return _is_prime(d) and _is_prime(n // d)
        d += 1
    return False


def _is_abundant(n: int) -> bool:
    if n < 12:
        return False
    divisor_sum = 1
    for d in range(2, math.isqrt(n) + 1):
        if n % d == 0:
            divisor_sum += d
            other = n // d
            if other != d:
                divisor_sum += other
    return divisor_sum > n


def _is_pentagonal(n: int) -> bool:
    if n < 1:
        return False
    disc = 24 * n + 1
    root = math.isqrt(disc)
    return root * root == disc and (root + 1) % 6 == 0


def _is_tetrahedral(n: int) -> bool:
    if n < 1:
        return False
    k = 1
    while (t := (k * (k + 1) * (k + 2)) // 6) <= n:
        if t == n:
            return True
        k += 1
    return False


def _is_perfect_cube(n: int) -> bool:
    if n < 1:
        return False
    k = max(1, round(n ** (1.0 / 3.0)))
    while (k + 1) ** 3 <= n:
        k += 1
    while k ** 3 > n:
        k -= 1
    return k ** 3 == n


def _polygonal_up_to(pool: int, sides: int) -> list[int]:
    """Return s-gonal numbers <= pool (sides >= 3) using integer arithmetic only."""
    out = []
    k = 1
    while (val := k * ((sides - 2) * k - (sides - 4)) // 2) <= pool:
        out.append(val)
        k += 1
    return out


def _serve_pool_subset_odds(game_type: str, key: str, build_subset):
    """Validate query params and emit exact hypergeometric odds JSON for a number subset."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    subset_numbers = build_subset(pool)
    stats = _evaluate_pool_subset_odds(pool, drawn, draws, subset_numbers, f'{key}_count')
    ball_counts = stats['ball_counts']
    total_draws = stats['total_draws']

    subset_balls = [
        {
            'number': val,
            'index': idx + 1,
            'count': ball_counts[val],
            'draw_share_pct': round((ball_counts[val] / total_draws) * 100.0, 2),
        }
        for idx, val in enumerate(subset_numbers)
    ]

    return jsonify({
        'game_type': game_type,
        'pool': pool,
        'drawn': drawn,
        'limit': limit,
        'total_draws': total_draws,
        f'{key}_pool_count': stats['pool_count'],
        f'{key}_numbers': subset_numbers,
        f'zero_{key}_draws': stats['zero_draws'],
        f'zero_{key}_share_pct': stats['zero_share_pct'],
        f'theoretical_zero_{key}_pct': stats['theoretical_zero_pct'],
        f'mean_{key}_per_draw': stats['mean_per_draw'],
        f'expected_{key}_per_draw': stats['expected_per_draw'],
        'count_distribution': stats['count_distribution'],
        f'{key}_balls': subset_balls,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/semiprimes/<game_type>')
def get_semiprimes(game_type):
    """Return semiprime counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type,
        'semiprime',
        lambda pool: [n for n in range(4, pool + 1) if _is_semiprime(n)],
    )


@app.route('/api/abundant/<game_type>')
def get_abundant(game_type):
    """Return abundant-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type,
        'abundant',
        lambda pool: [n for n in range(12, pool + 1) if _is_abundant(n)],
    )


@app.route('/api/pentagonal/<game_type>')
def get_pentagonal(game_type):
    """Return pentagonal-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type,
        'pentagonal',
        lambda pool: [n for n in range(1, pool + 1) if _is_pentagonal(n)],
    )


@app.route('/api/tetrahedral/<game_type>')
def get_tetrahedral(game_type):
    """Return tetrahedral-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type,
        'tetrahedral',
        lambda pool: [n for n in range(1, pool + 1) if _is_tetrahedral(n)],
    )


@app.route('/api/cubes/<game_type>')
def get_cubes(game_type):
    """Return perfect-cube counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type,
        'cube',
        lambda pool: [n for n in range(1, pool + 1) if _is_perfect_cube(n)],
    )


@app.route('/api/hexagonal/<game_type>')
def get_hexagonal(game_type):
    """Return hexagonal-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type, 'hexagonal', lambda pool: _polygonal_up_to(pool, 6)
    )


@app.route('/api/heptagonal/<game_type>')
def get_heptagonal(game_type):
    """Return heptagonal-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type, 'heptagonal', lambda pool: _polygonal_up_to(pool, 7)
    )


@app.route('/api/octagonal/<game_type>')
def get_octagonal(game_type):
    """Return octagonal-number counts and exact hypergeometric odds per draw (stdlib only)."""
    return _serve_pool_subset_odds(
        game_type, 'octagonal', lambda pool: _polygonal_up_to(pool, 8)
    )


def _hypergeo_subset_prob_pct(pool: int, subset_count: int, pick: int, matches: int) -> float:
    """Return exact hypergeometric probability (%) of drawing `matches` items from a subset."""
    if matches < 0 or matches > subset_count or (pick - matches) < 0 or (pick - matches) > (pool - subset_count):
        return 0.0
    total = math.comb(pool, pick)
    if total == 0:
        return 0.0
    return round((math.comb(subset_count, matches) * math.comb(pool - subset_count, pick - matches) / total) * 100.0, 2)


def _compute_ticket_structural_profile(
    pool: int, pick: int, ticket: list[int], draws: list[list[int]] | None = None
) -> dict:
    """Compute hypergeometric structural metrics and crowding-risk warnings for a ticket (stdlib only)."""
    ticket_sum = sum(ticket)
    expected_sum = round(pick * (pool + 1) / 2.0, 2)
    sum_std_dev = round(math.sqrt(pick * (pool - pick) * (pool + 1) / 12.0), 2)
    sum_z_score = round((ticket_sum - expected_sum) / sum_std_dev, 3) if sum_std_dev > 0 else 0.0

    odd_in_pool = (pool + 1) // 2
    odd_count = sum(1 for n in ticket if n % 2 == 1)
    even_count = pick - odd_count
    odd_exact_prob_pct = _hypergeo_subset_prob_pct(pool, odd_in_pool, pick, odd_count)

    midpoint = pool // 2
    high_in_pool = pool - midpoint
    high_count = sum(1 for n in ticket if n > midpoint)
    low_count = pick - high_count
    high_exact_prob_pct = _hypergeo_subset_prob_pct(pool, high_in_pool, pick, high_count)

    primes_in_pool = sum(1 for n in range(2, pool + 1) if _is_prime(n))
    primes_in_ticket = [n for n in ticket if _is_prime(n)]
    prime_count = len(primes_in_ticket)
    prime_exact_prob_pct = _hypergeo_subset_prob_pct(pool, primes_in_pool, pick, prime_count)

    diffs = [b - a for a, b in zip(ticket, ticket[1:])]
    consecutive_pairs = sum(1 for d in diffs if d == 1)
    is_arithmetic_progression = pick >= 3 and len(set(diffs)) == 1
    distinct_decades = len({(n - 1) // 10 for n in ticket})
    distinct_last_digits = len({n % 10 for n in ticket})
    birthday_balls_count = sum(1 for n in ticket if n <= 31)

    crowding_warnings: list[str] = []
    if is_arithmetic_progression:
        crowding_warnings.append(f'Day cap so cong cach deu (step={diffs[0]}), de trung nhieu nguoi choi.')
    if birthday_balls_count == pick and pool >= 45:
        crowding_warnings.append('Toan bo so <= 31 (nhom ngay sinh), tang nguy co chia giai neu trung.')
    if consecutive_pairs >= 2:
        crowding_warnings.append(f'Co {consecutive_pairs} cap so lien tiep trong cung ve.')
    if odd_count in (0, pick):
        crowding_warnings.append('Toan bo la so le hoac toan so chan (xac suat thap hon nhom can bang).')
    if high_count in (0, pick):
        crowding_warnings.append(f'Toan bo nam trong nua {"tren" if high_count == pick else "duoi"} (nguong {midpoint}).')
    if distinct_decades == 1:
        crowding_warnings.append('Tat ca cac so don vao cung mot nhom chuc.')

    if is_arithmetic_progression or (birthday_balls_count == pick and pool >= 45) or consecutive_pairs >= 3:
        crowding_risk = 'high'
    elif odd_count in (0, pick) or high_count in (0, pick) or distinct_decades == 1 or consecutive_pairs == 2:
        crowding_risk = 'medium'
    else:
        crowding_risk = 'low'

    valid_draws = draws or []
    sum_percentile = (
        round((sum(1 for d in valid_draws if sum(d) <= ticket_sum) / len(valid_draws)) * 100.0, 2)
        if valid_draws
        else None
    )

    return {
        'pool': pool,
        'pick': pick,
        'ticket': ticket,
        'historical_draws': len(valid_draws),
        'sum': ticket_sum,
        'expected_sum': expected_sum,
        'sum_std_dev': sum_std_dev,
        'sum_z_score': sum_z_score,
        'sum_historical_percentile': sum_percentile,
        'spread': ticket[-1] - ticket[0],
        'min_ball': ticket[0],
        'max_ball': ticket[-1],
        'odd_count': odd_count,
        'even_count': even_count,
        'odd_exact_prob_pct': odd_exact_prob_pct,
        'high_midpoint': midpoint,
        'high_count': high_count,
        'low_count': low_count,
        'high_exact_prob_pct': high_exact_prob_pct,
        'prime_count': prime_count,
        'primes_in_ticket': primes_in_ticket,
        'prime_exact_prob_pct': prime_exact_prob_pct,
        'consecutive_pairs': consecutive_pairs,
        'is_arithmetic_progression': is_arithmetic_progression,
        'distinct_decades': distinct_decades,
        'distinct_last_digits': distinct_last_digits,
        'birthday_balls_count': birthday_balls_count,
        'crowding_risk': crowding_risk,
        'crowding_warnings': crowding_warnings,
    }


@app.route('/api/ticket-profile/<game_type>', methods=['GET', 'POST'])
def get_ticket_profile(game_type):
    """Return hypergeometric structural profile and prize-sharing crowding assessment for a ticket (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    ticket, ticket_err = _parse_ticket_numbers(game_type)
    if ticket_err is not None:
        return ticket_err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    spec = GAME_SPECS[game_type]
    _, _, draws = _load_valid_sorted_draws(game_type, limit)
    profile = _compute_ticket_structural_profile(spec['pool'], spec['pick'], ticket, draws)
    profile['game_type'] = game_type
    return jsonify(profile)


def _build_abbreviated_wheel(
    pool: int,
    pick: int,
    candidates: list[int],
    guarantee: int = 3,
    max_tickets: int = 10,
    draws: list[list[int]] | None = None,
) -> dict:
    """Build a deterministic greedy abbreviated wheel maximizing t-subset coverage (stdlib only)."""
    all_t_subsets = list(combinations(candidates, guarantee))
    total_subsets = len(all_t_subsets)
    subset_index = {sub: idx for idx, sub in enumerate(all_t_subsets)}

    candidate_tickets = [list(combo) for combo in combinations(candidates, pick)]
    ticket_cover_sets = [
        {subset_index[sub] for sub in combinations(ticket, guarantee)}
        for ticket in candidate_tickets
    ]

    uncovered = set(range(total_subsets))
    selected_tickets: list[list[int]] = []
    used_indices: set[int] = set()

    for _ in range(max_tickets):
        if not uncovered:
            break
        best_idx = -1
        best_gain = -1
        for idx, cover in enumerate(ticket_cover_sets):
            if idx in used_indices:
                continue
            gain = len(cover & uncovered)
            if gain > best_gain:
                best_gain = gain
                best_idx = idx
        if best_idx < 0 or best_gain <= 0:
            break
        used_indices.add(best_idx)
        selected_tickets.append(candidate_tickets[best_idx])
        uncovered -= ticket_cover_sets[best_idx]

    covered_subsets = total_subsets - len(uncovered)
    coverage_pct = round((covered_subsets / total_subsets) * 100.0, 2) if total_subsets > 0 else 100.0
    full_wheel_tickets = math.comb(len(candidates), pick)

    valid_draws = draws or []
    ticket_sets = [set(t) for t in selected_tickets]
    best_ticket_match = 0
    draws_meeting_guarantee = 0
    draws_with_3plus_hit = 0
    for d in valid_draws:
        d_set = set(d)
        best_for_draw = max((len(t_set & d_set) for t_set in ticket_sets), default=0)
        if best_for_draw > best_ticket_match:
            best_ticket_match = best_for_draw
        if best_for_draw >= guarantee:
            draws_meeting_guarantee += 1
        if best_for_draw >= 3:
            draws_with_3plus_hit += 1

    return {
        'pool': pool,
        'pick': pick,
        'candidates': candidates,
        'candidate_count': len(candidates),
        'guarantee': guarantee,
        'max_tickets': max_tickets,
        'full_wheel_tickets': full_wheel_tickets,
        'ticket_count': len(selected_tickets),
        'tickets': selected_tickets,
        'total_cost_vnd': len(selected_tickets) * 10000,
        'total_subsets': total_subsets,
        'covered_subsets': covered_subsets,
        'coverage_pct': coverage_pct,
        'draws_checked': len(valid_draws),
        'best_ticket_match': best_ticket_match,
        'draws_meeting_guarantee': draws_meeting_guarantee,
        'draws_with_3plus_hit': draws_with_3plus_hit,
    }


@app.route('/api/wheel-coverage/<game_type>', methods=['GET', 'POST'])
def get_wheel_coverage(game_type):
    """Build a greedy abbreviated lottery wheel and evaluate subset coverage (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    spec = GAME_SPECS[game_type]
    pick = spec['pick']
    candidates, cand_err = _parse_ticket_numbers(
        game_type, min_count=pick + 1, max_count=14
    )
    if cand_err is not None:
        return cand_err

    body = request.get_json(silent=True) if request.method == 'POST' else None
    raw_guarantee = (
        body.get('guarantee') if isinstance(body, dict) and 'guarantee' in body
        else request.args.get('guarantee', 3)
    )
    raw_max_tickets = (
        body.get('max_tickets') if isinstance(body, dict) and 'max_tickets' in body
        else request.args.get('max_tickets', 10)
    )
    try:
        guarantee = int(raw_guarantee)
        max_tickets = int(raw_max_tickets)
    except (TypeError, ValueError):
        return jsonify({'error': 'guarantee and max_tickets must be integers'}), 400

    max_guarantee = min(4, pick)
    if guarantee < 2 or guarantee > max_guarantee:
        return jsonify({'error': f'guarantee must be between 2 and {max_guarantee}'}), 400
    if max_tickets < 1 or max_tickets > 20:
        return jsonify({'error': 'max_tickets must be between 1 and 20'}), 400

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    _, _, draws = _load_valid_sorted_draws(game_type, limit)
    result = _build_abbreviated_wheel(
        spec['pool'],
        pick,
        candidates,
        guarantee=guarantee,
        max_tickets=max_tickets,
        draws=draws,
    )
    result['game_type'] = game_type
    result['generated_at'] = datetime.now().isoformat()
    return jsonify(result)


def _compute_carryover_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute consecutive-draw repeat frequencies and exact hypergeometric odds."""
    transitions = max(0, len(draws) - 1)
    repeat_dist: Counter[int] = Counter()
    total_repeats = 0
    at_least_one = 0
    opportunities: Counter[int] = Counter()
    repeat_hits: Counter[int] = Counter()

    for prev_draw, cur_draw in zip(draws, draws[1:]):
        prev_set = set(prev_draw)
        cur_set = set(cur_draw)
        overlap = prev_set & cur_set
        k = len(overlap)
        repeat_dist[k] += 1
        total_repeats += k
        if k >= 1:
            at_least_one += 1
        for num in prev_set:
            opportunities[num] += 1
        for num in overlap:
            repeat_hits[num] += 1

    total_combos = math.comb(pool, drawn)
    count_distribution = []
    for k in range(drawn + 1):
        theo_prob = (
            math.comb(drawn, k) * math.comb(pool - drawn, drawn - k) / total_combos
            if k <= drawn and (pool - drawn) >= (drawn - k)
            else 0.0
        )
        observed = repeat_dist[k]
        count_distribution.append({
            'repeats': k,
            'draws': observed,
            'share_pct': round((observed / transitions) * 100.0, 2) if transitions > 0 else 0.0,
            'theoretical_pct': round(theo_prob * 100.0, 2),
        })

    theo_zero_pct = count_distribution[0]['theoretical_pct'] if count_distribution else 100.0
    latest_draw = list(draws[-1])
    latest_set = set(latest_draw)
    top_repeat_balls = [
        {
            'number': num,
            'repeat_hits': repeat_hits[num],
            'opportunities': opp,
            'repeat_rate_pct': round((repeat_hits[num] / opp) * 100.0, 2),
            'in_latest_draw': num in latest_set,
        }
        for num, opp in sorted(
            opportunities.items(),
            key=lambda kv: (-repeat_hits[kv[0]], -(repeat_hits[kv[0]] / kv[1]), kv[0]),
        )[:15]
    ]

    return {
        'pool': pool,
        'drawn': drawn,
        'total_draws': len(draws),
        'transitions_analyzed': transitions,
        'mean_repeat_per_draw': round(total_repeats / transitions, 4) if transitions > 0 else 0.0,
        'expected_repeat_per_draw': round((drawn * drawn) / pool, 4),
        'at_least_one_repeat_draws': at_least_one,
        'at_least_one_repeat_pct': round((at_least_one / transitions) * 100.0, 2) if transitions > 0 else 0.0,
        'theoretical_at_least_one_pct': round(100.0 - theo_zero_pct, 2),
        'latest_draw': latest_draw,
        'count_distribution': count_distribution,
        'top_repeat_balls': top_repeat_balls,
    }


@app.route('/api/carryover/<game_type>')
def get_carryover(game_type):
    """Return consecutive-draw repeat stats vs exact hypergeometric odds (stdlib only)."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_carryover_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_first_last_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute first/last order-statistic distributions vs exact hypergeometric odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn)
    min_counts: dict[int, int] = {}
    max_counts: dict[int, int] = {}
    low_threshold = min(5, pool - drawn + 1)
    high_threshold = max(drawn, pool - 4)
    low_start_draws = 0
    high_end_draws = 0
    sum_min = 0
    sum_max = 0

    for draw in draws:
        b_min = draw[0]
        b_max = draw[-1]
        min_counts[b_min] = min_counts.get(b_min, 0) + 1
        max_counts[b_max] = max_counts.get(b_max, 0) + 1
        sum_min += b_min
        sum_max += b_max
        if b_min <= low_threshold:
            low_start_draws += 1
        if b_max >= high_threshold:
            high_end_draws += 1

    min_upper = pool - drawn + 1
    modal_min_ball = max(range(1, min_upper + 1), key=lambda x: (min_counts.get(x, 0), -x))
    modal_max_ball = max(range(drawn, pool + 1), key=lambda y: (max_counts.get(y, 0), y))

    min_distribution = []
    for x in range(1, min_upper + 1):
        emp_count = min_counts.get(x, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round((math.comb(pool - x, drawn - 1) / total_combos) * 100.0, 2)
        min_distribution.append({
            'number': x,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    max_distribution = []
    for y in range(drawn, pool + 1):
        emp_count = max_counts.get(y, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round((math.comb(y - 1, drawn - 1) / total_combos) * 100.0, 2)
        max_distribution.append({
            'number': y,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    theo_none_low = math.comb(pool - low_threshold, drawn) / total_combos if (pool - low_threshold) >= drawn else 0.0
    theo_none_high = math.comb(high_threshold - 1, drawn) / total_combos if (high_threshold - 1) >= drawn else 0.0

    return {
        'pool': pool,
        'drawn': drawn,
        'total_draws': total_draws,
        'mean_min_ball': round(sum_min / total_draws, 4),
        'expected_min_ball': round((pool + 1) / (drawn + 1), 4),
        'mean_max_ball': round(sum_max / total_draws, 4),
        'expected_max_ball': round((drawn * (pool + 1)) / (drawn + 1), 4),
        'modal_min_ball': modal_min_ball,
        'modal_max_ball': modal_max_ball,
        'low_start_threshold': low_threshold,
        'low_start_le_5_draws': low_start_draws,
        'low_start_le_5_pct': round((low_start_draws / total_draws) * 100.0, 2),
        'theoretical_low_start_le_5_pct': round((1.0 - theo_none_low) * 100.0, 2),
        'high_end_threshold': high_threshold,
        'high_end_ge_pool_minus_4_draws': high_end_draws,
        'high_end_ge_pool_minus_4_pct': round((high_end_draws / total_draws) * 100.0, 2),
        'theoretical_high_end_ge_pool_minus_4_pct': round((1.0 - theo_none_high) * 100.0, 2),
        'min_distribution': min_distribution,
        'max_distribution': max_distribution,
    }


@app.route('/api/first-last/<game_type>')
def get_first_last(game_type):
    """Return min/max ball boundary distributions vs exact order-statistic odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_first_last_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_max_gap_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute per-draw maximum adjacent gap statistics vs exact inclusion-exclusion odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn)
    interior_gaps = max(0, drawn - 1)
    max_possible = max(1, pool - drawn + 1)

    max_gaps: list[int] = []
    gap_counts: dict[int, int] = {}
    for draw in draws:
        if len(draw) < 2:
            gap = 0
        else:
            gap = max(b - a for a, b in zip(draw, draw[1:]))
        max_gaps.append(gap)
        gap_counts[gap] = gap_counts.get(gap, 0) + 1

    def count_max_gap_le(g: int) -> int:
        if g < 1:
            return 0
        if g >= max_possible:
            return total_combos
        total = 0
        for j in range(interior_gaps + 1):
            rem = pool - j * g
            if rem < drawn:
                break
            term = math.comb(interior_gaps, j) * math.comb(rem, drawn)
            total += term if j % 2 == 0 else -term
        return total

    sorted_gaps = sorted(max_gaps)
    mid = total_draws // 2
    median_gap = (
        float(sorted_gaps[mid])
        if total_draws % 2 == 1
        else round((sorted_gaps[mid - 1] + sorted_gaps[mid]) / 2.0, 2)
    )
    mode_gap = max(range(1, max_possible + 1), key=lambda g: (gap_counts.get(g, 0), -g))

    expected_max_gap = 0.0
    prev_cum = 0
    theo_probs: dict[int, float] = {}
    for g in range(1, max_possible + 1):
        cum = count_max_gap_le(g)
        prob = (cum - prev_cum) / total_combos if total_combos > 0 else 0.0
        prev_cum = cum
        theo_probs[g] = prob
        expected_max_gap += g * prob

    band_low = max(2, round(expected_max_gap * 0.6))
    band_high = min(max_possible, max(band_low + 1, round(expected_max_gap * 1.3)))
    balanced_draws = sum(1 for g in max_gaps if band_low <= g <= band_high)
    theo_balanced = sum(theo_probs.get(g, 0.0) for g in range(band_low, band_high + 1))
    recent = max_gaps[-10:]

    distribution = []
    for g in range(1, max_possible + 1):
        emp_count = gap_counts.get(g, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[g] * 100.0, 2)
        distribution.append({
            'gap': g,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'pool': pool,
        'drawn': drawn,
        'total_draws': total_draws,
        'max_possible_gap': max_possible,
        'mean_max_gap': round(sum(max_gaps) / total_draws, 4),
        'expected_max_gap': round(expected_max_gap, 4),
        'median_max_gap': median_gap,
        'mode_max_gap': mode_gap,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_max_gap': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_max_gap': max_gaps[-1],
        'distribution': distribution,
    }


@app.route('/api/max-gap/<game_type>')
def get_max_gap(game_type):
    """Return maximum adjacent gap distribution vs exact inclusion-exclusion odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_max_gap_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_min_gap_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute per-draw minimum adjacent gap statistics vs exact combinatorial tail odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    if drawn < 2:
        return {
            'total_draws': total_draws,
            'pool_size': pool,
            'numbers_drawn': drawn,
            'min_possible_gap': 1,
            'max_possible_gap': 1,
            'mean_min_gap': 0.0,
            'expected_min_gap': 0.0,
            'median_min_gap': 0.0,
            'mode_min_gap': 0,
            'no_consecutive_draws': 0,
            'no_consecutive_pct': 0.0,
            'theoretical_no_consecutive_pct': 0.0,
            'well_spaced_ge_3_draws': 0,
            'well_spaced_ge_3_pct': 0.0,
            'theoretical_well_spaced_ge_3_pct': 0.0,
            'recent_10_avg_min_gap': 0.0,
            'latest_draw': list(draws[-1]) if draws else [],
            'latest_min_gap': 0,
            'distribution': [],
        }

    max_possible = max(1, (pool - 1) // (drawn - 1))
    min_gaps: list[int] = []
    gap_counts: dict[int, int] = {}
    for draw in draws:
        gap = min(b - a for a, b in zip(draw, draw[1:])) if len(draw) >= 2 else 0
        min_gaps.append(gap)
        gap_counts[gap] = gap_counts.get(gap, 0) + 1

    def tail_ge(g: int) -> int:
        if g <= 1:
            return total_combos
        eff_pool = pool - (drawn - 1) * (g - 1)
        return math.comb(eff_pool, drawn) if eff_pool >= drawn else 0

    sorted_gaps = sorted(min_gaps)
    mid = total_draws // 2
    median_gap = (
        float(sorted_gaps[mid])
        if total_draws % 2 == 1
        else round((sorted_gaps[mid - 1] + sorted_gaps[mid]) / 2.0, 2)
    )
    mode_gap = max(range(1, max_possible + 1), key=lambda g: (gap_counts.get(g, 0), -g))

    expected_min_gap = 0.0
    theo_probs: dict[int, float] = {}
    for g in range(1, max_possible + 1):
        exact_count = tail_ge(g) - tail_ge(g + 1)
        prob = exact_count / total_combos if total_combos > 0 else 0.0
        theo_probs[g] = prob
        expected_min_gap += g * prob

    no_consecutive_draws = sum(1 for g in min_gaps if g >= 2)
    well_spaced_ge_3_draws = sum(1 for g in min_gaps if g >= 3)
    theo_no_consec = tail_ge(2) / total_combos if total_combos > 0 else 0.0
    theo_ge_3 = tail_ge(3) / total_combos if total_combos > 0 else 0.0
    recent = min_gaps[-10:]

    distribution = []
    for g in range(1, max_possible + 1):
        emp_count = gap_counts.get(g, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[g] * 100.0, 2)
        distribution.append({
            'gap': g,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_gap': 1,
        'max_possible_gap': max_possible,
        'mean_min_gap': round(sum(min_gaps) / total_draws, 4),
        'expected_min_gap': round(expected_min_gap, 4),
        'median_min_gap': median_gap,
        'mode_min_gap': mode_gap,
        'no_consecutive_draws': no_consecutive_draws,
        'no_consecutive_pct': round((no_consecutive_draws / total_draws) * 100.0, 2),
        'theoretical_no_consecutive_pct': round(theo_no_consec * 100.0, 2),
        'well_spaced_ge_3_draws': well_spaced_ge_3_draws,
        'well_spaced_ge_3_pct': round((well_spaced_ge_3_draws / total_draws) * 100.0, 2),
        'theoretical_well_spaced_ge_3_pct': round(theo_ge_3 * 100.0, 2),
        'recent_10_avg_min_gap': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_min_gap': min_gaps[-1],
        'distribution': distribution,
    }


@app.route('/api/min-gap/<game_type>')
def get_min_gap(game_type):
    """Return minimum adjacent gap distribution & non-consecutive spacing vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_min_gap_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_span_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute per-draw ticket span (max - min) distribution vs exact order-statistic odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    if drawn < 2 or pool < drawn:
        return {
            'total_draws': total_draws,
            'pool_size': pool,
            'numbers_drawn': drawn,
            'min_possible_span': 0,
            'max_possible_span': 0,
            'mean_span': 0.0,
            'expected_span': 0.0,
            'median_span': 0.0,
            'mode_span': 0,
            'balanced_band': [0, 0],
            'balanced_draws': 0,
            'balanced_pct': 0.0,
            'theoretical_balanced_pct': 0.0,
            'recent_10_avg_span': 0.0,
            'latest_draw': list(draws[-1]) if draws else [],
            'latest_span': 0,
            'distribution': [],
        }

    min_possible = drawn - 1
    max_possible = pool - 1
    spans: list[int] = []
    span_counts: dict[int, int] = {}
    for draw in draws:
        span = draw[-1] - draw[0]
        spans.append(span)
        span_counts[span] = span_counts.get(span, 0) + 1

    sorted_spans = sorted(spans)
    mid = total_draws // 2
    median_span = (
        float(sorted_spans[mid])
        if total_draws % 2 == 1
        else round((sorted_spans[mid - 1] + sorted_spans[mid]) / 2.0, 2)
    )
    mode_span = max(
        range(min_possible, max_possible + 1),
        key=lambda s: (span_counts.get(s, 0), -s),
    )

    theo_probs: dict[int, float] = {}
    for s in range(min_possible, max_possible + 1):
        exact_count = (pool - s) * math.comb(s - 1, drawn - 2)
        theo_probs[s] = exact_count / total_combos if total_combos > 0 else 0.0

    expected_span = round(((drawn - 1) * (pool + 1)) / (drawn + 1), 4)
    band_low = max(min_possible, round(expected_span * 0.75))
    band_high = min(max_possible, max(band_low + 1, round(expected_span * 1.15)))
    balanced_draws = sum(1 for s in spans if band_low <= s <= band_high)
    theo_balanced = sum(theo_probs.get(s, 0.0) for s in range(band_low, band_high + 1))
    recent = spans[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = span_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'span': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_span': min_possible,
        'max_possible_span': max_possible,
        'mean_span': round(sum(spans) / total_draws, 4),
        'expected_span': expected_span,
        'median_span': median_span,
        'mode_span': mode_span,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_span': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_span': spans[-1],
        'distribution': distribution,
    }


@app.route('/api/span/<game_type>')
def get_span(game_type):
    """Return draw span (max - min) distribution & balanced band vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_span_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_median_ball_stats(
    pool: int,
    drawn: int,
    draws: list[list[int]],
    slot: int | None = None,
) -> dict:
    """Compute order-statistic middle/slot ball distribution & exact combinatorial odds."""
    j = slot if slot is not None else (drawn + 1) // 2
    min_possible = j
    max_possible = pool - drawn + j
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn)
    expected_ball = round((j * (pool + 1)) / (drawn + 1), 4) if drawn >= 1 else 0.0

    if total_draws == 0:
        return {
            'slot': j,
            'total_draws': 0,
            'pool_size': pool,
            'numbers_drawn': drawn,
            'min_possible_ball': min_possible,
            'max_possible_ball': max_possible,
            'mean_ball': 0.0,
            'expected_ball': expected_ball,
            'median_ball': 0.0,
            'mode_ball': 0,
            'balanced_band': [min_possible, max_possible],
            'balanced_draws': 0,
            'balanced_pct': 0.0,
            'theoretical_balanced_pct': 0.0,
            'recent_10_avg_ball': 0.0,
            'latest_draw': [],
            'latest_ball': 0,
            'distribution': [],
        }

    vals: list[int] = []
    ball_counts: dict[int, int] = {}
    for draw in draws:
        val = draw[j - 1]
        vals.append(val)
        ball_counts[val] = ball_counts.get(val, 0) + 1

    sorted_vals = sorted(vals)
    mid = total_draws // 2
    median_ball = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_ball = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (ball_counts.get(v, 0), -v),
    )

    theo_probs: dict[int, float] = {}
    for v in range(min_possible, max_possible + 1):
        exact_count = math.comb(v - 1, j - 1) * math.comb(pool - v, drawn - j)
        theo_probs[v] = exact_count / total_combos if total_combos > 0 else 0.0

    half_width = max(2, round(pool * 0.12))
    band_low = max(min_possible, round(expected_ball) - half_width)
    band_high = min(max_possible, max(band_low + 1, round(expected_ball) + half_width))
    balanced_draws = sum(1 for v in vals if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = vals[-10:]

    distribution = []
    for v in range(min_possible, max_possible + 1):
        emp_count = ball_counts.get(v, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[v] * 100.0, 2)
        distribution.append({
            'ball': v,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'slot': j,
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_ball': min_possible,
        'max_possible_ball': max_possible,
        'mean_ball': round(sum(vals) / total_draws, 4),
        'expected_ball': expected_ball,
        'median_ball': median_ball,
        'mode_ball': mode_ball,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_ball': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_ball': vals[-1],
        'distribution': distribution,
    }


@app.route('/api/median-ball/<game_type>')
def get_median_ball(game_type):
    """Return order-statistic middle/slot ball distribution vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    spec = GAME_SPECS[game_type]
    raw_slot = request.args.get('slot')
    slot: int | None = None
    if raw_slot is not None and raw_slot != '':
        try:
            slot = int(raw_slot)
        except ValueError:
            return jsonify({'error': 'slot must be an integer'}), 400
        if slot < 1 or slot > spec['drawn']:
            return jsonify({'error': f"slot must be between 1 and {spec['drawn']}"}), 400

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_median_ball_stats(pool, drawn, draws, slot=slot)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_interquartile_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute empirical & exact combinatorial order-statistic interquartile spread (Q3 - Q1)."""
    q1_slot = max(1, (drawn + 3) // 4)
    q3_slot = min(drawn, max(q1_slot + 1, (3 * drawn + 2) // 4))
    step = q3_slot - q1_slot
    min_possible = step
    max_possible = pool - drawn + step
    total_draws = len(draws)

    iqrs = [d[q3_slot - 1] - d[q1_slot - 1] for d in draws]
    sorted_iqrs = sorted(iqrs)
    iqr_counts = Counter(iqrs)

    mid = total_draws // 2
    median_iqr = (
        sorted_iqrs[mid]
        if total_draws % 2 == 1
        else round((sorted_iqrs[mid - 1] + sorted_iqrs[mid]) / 2.0, 2)
    )
    mode_iqr = max(sorted(iqr_counts), key=lambda v: iqr_counts[v])
    expected_iqr = round((step * (pool + 1)) / (drawn + 1), 4)
    margin = max(2, pool // 15)
    band_low = max(min_possible, round(expected_iqr) - margin)
    band_high = min(max_possible, round(expected_iqr) + margin)

    total_combos = math.comb(pool, drawn)
    theo_probs = {}
    for v in range(min_possible, max_possible + 1):
        ways = math.comb(v - 1, step - 1) * math.comb(pool - v, drawn - step)
        theo_probs[v] = ways / total_combos

    balanced_draws = sum(1 for v in iqrs if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = iqrs[-10:]

    distribution = []
    for v in range(min_possible, max_possible + 1):
        emp_count = iqr_counts.get(v, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[v] * 100.0, 2)
        distribution.append({
            'iqr': v,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'q1_slot': q1_slot,
        'q3_slot': q3_slot,
        'step': step,
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_iqr': min_possible,
        'max_possible_iqr': max_possible,
        'mean_iqr': round(sum(iqrs) / total_draws, 4),
        'expected_iqr': expected_iqr,
        'median_iqr': median_iqr,
        'mode_iqr': mode_iqr,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_iqr': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_iqr': iqrs[-1],
        'distribution': distribution,
    }


@app.route('/api/interquartile/<game_type>')
def get_interquartile(game_type):
    """Return order-statistic interquartile spread (Q3 - Q1) distribution vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_interquartile_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_extremes_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute empirical & exact combinatorial extremes-sum (X_(1) + X_(k)) symmetry stats."""
    min_possible = 1 + drawn
    max_possible = 2 * pool - drawn + 1
    total_draws = len(draws)

    sums = [d[0] + d[-1] for d in draws]
    sorted_sums = sorted(sums)
    sum_counts = Counter(sums)

    mid = total_draws // 2
    median_sum = (
        sorted_sums[mid]
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    mode_sum = max(sorted(sum_counts), key=lambda v: sum_counts[v])
    expected_sum = round(float(pool + 1), 4)
    margin = max(3, pool // 10)
    band_low = max(min_possible, (pool + 1) - margin)
    band_high = min(max_possible, (pool + 1) + margin)

    total_combos = math.comb(pool, drawn)
    theo_probs = {}
    for s in range(min_possible, max_possible + 1):
        a_min = max(1, s - pool)
        a_max = (s - drawn + 1) // 2
        ways = sum(math.comb(s - 2 * a - 1, drawn - 2) for a in range(a_min, a_max + 1))
        theo_probs[s] = ways / total_combos

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'extremes_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_extremes_sum': round(sum(sums) / total_draws, 4),
        'expected_extremes_sum': expected_sum,
        'median_extremes_sum': median_sum,
        'mode_extremes_sum': mode_sum,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_extremes_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/extremes-sum/<game_type>')
def get_extremes_sum(game_type):
    """Return order-statistic extremes sum (min + max) distribution vs exact symmetry odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_extremes_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_quartile_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute empirical & exact combinatorial quartile-sum (X_(q1) + X_(q3)) statistics."""
    q1_slot = max(1, (drawn + 3) // 4)
    q3_slot = min(drawn, max(q1_slot + 1, (3 * drawn + 2) // 4))
    min_possible = q1_slot + q3_slot
    max_possible = 2 * (pool - drawn) + q1_slot + q3_slot
    total_draws = len(draws)

    sums = [d[q1_slot - 1] + d[q3_slot - 1] for d in draws]
    sorted_sums = sorted(sums)
    sum_counts = Counter(sums)

    mid = total_draws // 2
    median_sum = (
        float(sorted_sums[mid])
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    mode_sum = max(sorted(sum_counts), key=lambda v: sum_counts[v])
    expected_sum = round(((q1_slot + q3_slot) * (pool + 1)) / (drawn + 1), 4)
    margin = max(3, pool // 10)
    band_low = max(min_possible, round(expected_sum) - margin)
    band_high = min(max_possible, round(expected_sum) + margin)

    total_combos = math.comb(pool, drawn)
    mid_gap_need = q3_slot - q1_slot - 1
    tail_need = drawn - q3_slot
    theo_probs = {}
    for s in range(min_possible, max_possible + 1):
        a_min = max(q1_slot, s - (pool - drawn + q3_slot))
        a_max = (s - (q3_slot - q1_slot)) // 2
        ways = sum(
            math.comb(a - 1, q1_slot - 1)
            * math.comb(s - 2 * a - 1, mid_gap_need)
            * math.comb(pool - (s - a), tail_need)
            for a in range(a_min, a_max + 1)
        )
        theo_probs[s] = ways / total_combos

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'quartile_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'q1_slot': q1_slot,
        'q3_slot': q3_slot,
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_quartile_sum': round(sum(sums) / total_draws, 4),
        'expected_quartile_sum': expected_sum,
        'median_quartile_sum': median_sum,
        'mode_quartile_sum': mode_sum,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_quartile_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/quartile-sum/<game_type>')
def get_quartile_sum(game_type):
    """Return order-statistic quartile sum (Q1 + Q3) distribution vs exact joint odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_quartile_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_trimmed_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute interior trimmed-sum (excluding min & max) distribution vs exact combinatorial DP odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    interior_count = max(1, drawn - 2) if drawn >= 3 else max(1, drawn)

    if drawn < 3:
        sums = [sum(d) for d in draws]
        min_possible = drawn * (drawn + 1) // 2
        max_possible = drawn * (2 * pool - drawn + 1) // 2
    else:
        sums = [sum(d[1:-1]) for d in draws]
        min_possible = interior_count * (interior_count + 3) // 2
        max_possible = interior_count * (2 * pool - interior_count - 1) // 2

    sum_counts: dict[int, int] = {}
    for val in sums:
        sum_counts[val] = sum_counts.get(val, 0) + 1

    sorted_sums = sorted(sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_sums[mid])
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    expected_sum = round((interior_count * (pool + 1)) / 2.0, 4)
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (sum_counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    center = round(expected_sum)
    margin = max(6, round(interior_count * pool * 0.08))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    ways_by_sum: dict[int, int] = {}
    if total_combos > 0:
        if drawn < 3:
            ways_by_sum[sum(range(1, drawn + 1))] = total_combos
        elif interior_count == 1:
            for u in range(2, pool):
                ways_by_sum[u] = (u - 1) * (pool - u)
        else:
            dp: list[dict[int, int]] = [{} for _ in range(interior_count)]
            for x in range(2, pool):
                prev_layer = dp[interior_count - 1]
                tail_choices = pool - x
                if prev_layer and tail_choices > 0:
                    for s, ways in prev_layer.items():
                        new_s = s + x
                        ways_by_sum[new_s] = ways_by_sum.get(new_s, 0) + ways * tail_choices

                for cnt in range(interior_count - 2, 0, -1):
                    src = dp[cnt]
                    dst = dp[cnt + 1]
                    for s, ways in src.items():
                        new_s = s + x
                        dst[new_s] = dst.get(new_s, 0) + ways

                if x <= pool - interior_count:
                    dp[1][x] = dp[1].get(x, 0) + (x - 1)

    theo_probs = {
        s: (ways_by_sum.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'trimmed_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'interior_count': interior_count,
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_trimmed_sum': round(sum(sums) / total_draws, 4),
        'expected_trimmed_sum': expected_sum,
        'median_trimmed_sum': median_sum,
        'mode_trimmed_sum': mode_sum,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_trimmed_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/trimmed-sum/<game_type>')
def get_trimmed_sum(game_type):
    """Return interior trimmed-sum distribution (excluding min & max) vs exact combinatorial DP odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_trimmed_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_interior_span_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute interior order-statistic span (X_(k-1) - X_(2)) distribution vs exact combinatorial odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0

    if drawn < 4:
        spans = [d[-1] - d[0] for d in draws]
        min_possible = max(0, drawn - 1)
        max_possible = max(0, pool - 1)
        expected_span = round(((drawn - 1) * (pool + 1)) / (drawn + 1), 4)
        ways_by_span = {
            s: (math.comb(s - 1, drawn - 2) * (pool - s) if drawn >= 2 and s >= drawn - 1 else (pool if s == 0 else 0))
            for s in range(min_possible, max_possible + 1)
        }
    else:
        spans = [d[-2] - d[1] for d in draws]
        min_possible = drawn - 3
        max_possible = pool - 3
        expected_span = round(((drawn - 3) * (pool + 1)) / (drawn + 1), 4)
        ways_by_span = {
            s: math.comb(s - 1, drawn - 4) * math.comb(pool - s, 3)
            for s in range(min_possible, max_possible + 1)
        }

    span_counts: dict[int, int] = {}
    for val in spans:
        span_counts[val] = span_counts.get(val, 0) + 1

    sorted_spans = sorted(spans)
    mid = total_draws // 2
    median_span = (
        float(sorted_spans[mid])
        if total_draws % 2 == 1
        else round((sorted_spans[mid - 1] + sorted_spans[mid]) / 2.0, 2)
    )
    mode_span = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (span_counts.get(v, 0), -abs(v - expected_span), -v),
    )

    center = round(expected_span)
    margin = max(3, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    theo_probs = {
        s: (ways_by_span.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }

    balanced_draws = sum(1 for v in spans if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = spans[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = span_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'interior_span': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_span': min_possible,
        'max_possible_span': max_possible,
        'mean_interior_span': round(sum(spans) / total_draws, 4),
        'expected_interior_span': expected_span,
        'median_interior_span': median_span,
        'mode_interior_span': mode_span,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_span': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_interior_span': spans[-1],
        'distribution': distribution,
    }


@app.route('/api/interior-span/<game_type>')
def get_interior_span(game_type):
    """Return interior order-statistic span (X_(k-1) - X_(2)) distribution vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_interior_span_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_second_extremes_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute second-extremes sum X_(2) + X_(k-1) distribution vs exact combinatorial symmetry."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0

    if drawn < 4:
        sums = [d[0] + d[-1] for d in draws]
        min_possible = (drawn + 1) if drawn >= 2 else 2
        max_possible = (2 * pool - drawn + 1) if drawn >= 2 else 2 * pool
        expected_sum = round(float(pool + 1), 4)
        ways_by_sum = {}
        for s in range(min_possible, max_possible + 1):
            if drawn < 2:
                ways_by_sum[s] = 1 if s % 2 == 0 and 1 <= s // 2 <= pool else 0
            else:
                lo_a = max(1, s - pool)
                hi_a = (s - drawn + 1) // 2
                ways_by_sum[s] = sum(math.comb(s - 2 * a - 1, drawn - 2) for a in range(lo_a, hi_a + 1))
    else:
        sums = [d[1] + d[-2] for d in draws]
        min_possible = drawn + 1
        max_possible = 2 * pool - drawn + 1
        expected_sum = round(float(pool + 1), 4)
        ways_by_sum = {}
        for s in range(min_possible, max_possible + 1):
            lo_a = max(2, s - pool + 1)
            hi_a = (s - drawn + 3) // 2
            ways_by_sum[s] = sum(
                (a - 1) * (pool - s + a) * math.comb(s - 2 * a - 1, drawn - 4)
                for a in range(lo_a, hi_a + 1)
            )

    sum_counts: dict[int, int] = {}
    for val in sums:
        sum_counts[val] = sum_counts.get(val, 0) + 1

    sorted_sums = sorted(sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_sums[mid])
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (sum_counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    midpoint = pool + 1
    below_midpoint = sum(1 for v in sums if v < midpoint)
    at_midpoint = sum(1 for v in sums if v == midpoint)
    above_midpoint = sum(1 for v in sums if v > midpoint)

    center = round(expected_sum)
    margin = max(3, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    theo_probs = {
        s: (ways_by_sum.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'second_extremes_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'symmetry_midpoint': midpoint,
        'mean_second_extremes_sum': round(sum(sums) / total_draws, 4),
        'expected_second_extremes_sum': expected_sum,
        'median_second_extremes_sum': median_sum,
        'mode_second_extremes_sum': mode_sum,
        'below_midpoint_draws': below_midpoint,
        'at_midpoint_draws': at_midpoint,
        'above_midpoint_draws': above_midpoint,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_second_extremes_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/second-extremes/<game_type>')
def get_second_extremes(game_type):
    """Return second-extremes sum X_(2) + X_(k-1) distribution vs exact combinatorial symmetry."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_second_extremes_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_outer_gaps_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute outer boundary gaps sum (X_(2) - X_(1)) + (X_(k) - X_(k-1)) vs exact combinatorial odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0

    if drawn < 3:
        if drawn == 2:
            sums = [d[-1] - d[0] for d in draws]
            min_possible = 1
            max_possible = max(1, pool - 1)
            expected_sum = round((pool + 1) / 3.0, 4)
            ways_by_sum = {w: max(0, pool - w) for w in range(min_possible, max_possible + 1)}
        else:
            sums = [0 for _ in draws]
            min_possible = 0
            max_possible = 0
            expected_sum = 0.0
            ways_by_sum = {0: total_combos}
    else:
        sums = [(d[1] - d[0]) + (d[-1] - d[-2]) for d in draws]
        min_possible = 2
        max_possible = pool - drawn + 2
        expected_sum = round((2.0 * (pool + 1)) / (drawn + 1), 4)
        ways_by_sum = {
            w: (w - 1) * math.comb(pool - w, drawn - 2)
            for w in range(min_possible, max_possible + 1)
        }

    sum_counts: dict[int, int] = {}
    for val in sums:
        sum_counts[val] = sum_counts.get(val, 0) + 1

    sorted_sums = sorted(sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_sums[mid])
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (sum_counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    theo_probs = {
        w: (ways_by_sum.get(w, 0) / total_combos if total_combos > 0 else 0.0)
        for w in range(min_possible, max_possible + 1)
    }

    tight_wings_draws = sum(1 for v in sums if v == min_possible)
    tight_wings_pct = round((tight_wings_draws / total_draws) * 100.0, 2)
    theoretical_tight_wings_pct = round(theo_probs.get(min_possible, 0.0) * 100.0, 2)

    center = round(expected_sum)
    margin = max(2, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for w in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(w, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[w] * 100.0, 2)
        distribution.append({
            'outer_gaps_sum': w,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_outer_gaps_sum': round(sum(sums) / total_draws, 4),
        'expected_outer_gaps_sum': expected_sum,
        'median_outer_gaps_sum': median_sum,
        'mode_outer_gaps_sum': mode_sum,
        'tight_wings_draws': tight_wings_draws,
        'tight_wings_pct': tight_wings_pct,
        'theoretical_tight_wings_pct': theoretical_tight_wings_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_outer_gaps_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/outer-gaps/<game_type>')
def get_outer_gaps(game_type):
    """Return outer boundary gaps sum (X_(2) - X_(1)) + (X_(k) - X_(k-1)) vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_outer_gaps_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_edge_clearance_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute edge clearance C = min(X_(1) - 1, N - X_(k)) vs exact telescoping combinatorial odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    clearances = [min(d[0] - 1, pool - d[-1]) for d in draws]
    min_possible = 0
    max_possible = max(0, (pool - drawn) // 2)

    ways_by_clearance = {}
    for c in range(min_possible, max_possible + 1):
        ge_cur = math.comb(pool - 2 * c, drawn) if pool - 2 * c >= drawn else 0
        ge_next = math.comb(pool - 2 * (c + 1), drawn) if pool - 2 * (c + 1) >= drawn else 0
        ways_by_clearance[c] = ge_cur - ge_next

    theo_probs = {
        c: (ways_by_clearance.get(c, 0) / total_combos if total_combos > 0 else 0.0)
        for c in range(min_possible, max_possible + 1)
    }
    expected_clearance = round(
        sum(c * theo_probs[c] for c in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in clearances:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(clearances)
    mid = total_draws // 2
    median_clearance = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_clearance = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_clearance), -v),
    )

    wall_touch_draws = sum(1 for v in clearances if v == 0)
    wall_touch_pct = round((wall_touch_draws / total_draws) * 100.0, 2)
    theoretical_wall_touch_pct = round(theo_probs.get(0, 0.0) * 100.0, 2)

    center = round(expected_clearance)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in clearances if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = clearances[-10:]

    distribution = []
    for c in range(min_possible, max_possible + 1):
        emp_count = counts.get(c, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[c] * 100.0, 2)
        distribution.append({
            'edge_clearance': c,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_clearance': min_possible,
        'max_possible_clearance': max_possible,
        'mean_edge_clearance': round(sum(clearances) / total_draws, 4),
        'expected_edge_clearance': expected_clearance,
        'median_edge_clearance': median_clearance,
        'mode_edge_clearance': mode_clearance,
        'wall_touch_draws': wall_touch_draws,
        'wall_touch_pct': wall_touch_pct,
        'theoretical_wall_touch_pct': theoretical_wall_touch_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_clearance': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_edge_clearance': clearances[-1],
        'distribution': distribution,
    }


@app.route('/api/edge-clearance/<game_type>')
def get_edge_clearance(game_type):
    """Return edge clearance min(X_(1)-1, N-X_(k)) distribution vs exact telescoping odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_edge_clearance_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_center_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute center asymmetry |X_(1) + X_(k) - (N + 1)| vs exact order-statistic combinatorial odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    midpoint = pool + 1
    asymmetries = [abs(d[0] + d[-1] - midpoint) for d in draws]
    min_possible = 0
    max_possible = max(0, pool - drawn)

    ways_by_asym: dict[int, int] = {d: 0 for d in range(min_possible, max_possible + 1)}
    if drawn >= 2 and pool >= drawn:
        for low in range(1, pool - drawn + 2):
            for high in range(low + drawn - 1, pool + 1):
                asym = abs(low + high - midpoint)
                ways_by_asym[asym] = ways_by_asym.get(asym, 0) + math.comb(
                    high - low - 1, drawn - 2
                )
    elif drawn == 1 and pool >= 1:
        for val in range(1, pool + 1):
            asym = abs(2 * val - midpoint)
            ways_by_asym[asym] = ways_by_asym.get(asym, 0) + 1

    theo_probs = {
        d: (ways_by_asym.get(d, 0) / total_combos if total_combos > 0 else 0.0)
        for d in range(min_possible, max_possible + 1)
    }
    expected_asym = round(
        sum(d * theo_probs[d] for d in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in asymmetries:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(asymmetries)
    mid = total_draws // 2
    median_asym = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_asym = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_asym), -v),
    )

    perfect_symmetry_draws = sum(1 for v in asymmetries if v == 0)
    perfect_symmetry_pct = round((perfect_symmetry_draws / total_draws) * 100.0, 2)
    theoretical_perfect_symmetry_pct = round(theo_probs.get(0, 0.0) * 100.0, 2)

    center = round(expected_asym)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in asymmetries if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = asymmetries[-10:]

    distribution = []
    for d in range(min_possible, max_possible + 1):
        emp_count = counts.get(d, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[d] * 100.0, 2)
        distribution.append({
            'center_asymmetry': d,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_asymmetry': min_possible,
        'max_possible_asymmetry': max_possible,
        'symmetry_midpoint': midpoint,
        'mean_center_asymmetry': round(sum(asymmetries) / total_draws, 4),
        'expected_center_asymmetry': expected_asym,
        'median_center_asymmetry': median_asym,
        'mode_center_asymmetry': mode_asym,
        'perfect_symmetry_draws': perfect_symmetry_draws,
        'perfect_symmetry_pct': perfect_symmetry_pct,
        'theoretical_perfect_symmetry_pct': theoretical_perfect_symmetry_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_asymmetry': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_center_asymmetry': asymmetries[-1],
        'distribution': distribution,
    }


@app.route('/api/center-asymmetry/<game_type>')
def get_center_asymmetry(game_type):
    """Return center asymmetry |X_(1) + X_(k) - (N + 1)| distribution vs exact order-statistic odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_center_asymmetry_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_wing_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute wing gap asymmetry |(X_(2)-X_(1)) - (X_(k)-X_(k-1))| vs exact bijection odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    asymmetries = [
        0 if len(d) < 4 else abs((d[1] - d[0]) - (d[-1] - d[-2]))
        for d in draws
    ]
    min_possible = 0
    max_possible = max(0, pool - drawn) if drawn >= 4 and pool >= drawn else 0

    ways_by_asym: dict[int, int] = {w: 0 for w in range(min_possible, max_possible + 1)}
    if drawn >= 4 and pool >= drawn:
        for w in range(min_possible, max_possible + 1):
            cnt = 0
            mult = 1 if w == 0 else 2
            g = 1
            while 2 * g + w <= pool - drawn + 2:
                cnt += mult * math.comb(pool - 2 * g - w, drawn - 2)
                g += 1
            ways_by_asym[w] = cnt
    elif total_combos > 0:
        ways_by_asym[0] = total_combos

    theo_probs = {
        w: (ways_by_asym.get(w, 0) / total_combos if total_combos > 0 else 0.0)
        for w in range(min_possible, max_possible + 1)
    }
    expected_asym = round(
        sum(w * theo_probs[w] for w in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in asymmetries:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(asymmetries)
    mid = total_draws // 2
    median_asym = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_asym = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_asym), -v),
    )

    equal_wings_draws = sum(1 for v in asymmetries if v == 0)
    equal_wings_pct = round((equal_wings_draws / total_draws) * 100.0, 2)
    theoretical_equal_wings_pct = round(theo_probs.get(0, 0.0) * 100.0, 2)

    center = round(expected_asym)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in asymmetries if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = asymmetries[-10:]

    distribution = []
    for w in range(min_possible, max_possible + 1):
        emp_count = counts.get(w, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[w] * 100.0, 2)
        distribution.append({
            'wing_asymmetry': w,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_wing_asymmetry': min_possible,
        'max_possible_wing_asymmetry': max_possible,
        'mean_wing_asymmetry': round(sum(asymmetries) / total_draws, 4),
        'expected_wing_asymmetry': expected_asym,
        'median_wing_asymmetry': median_asym,
        'mode_wing_asymmetry': mode_asym,
        'equal_wings_draws': equal_wings_draws,
        'equal_wings_pct': equal_wings_pct,
        'theoretical_equal_wings_pct': theoretical_equal_wings_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_wing_asymmetry': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_wing_asymmetry': asymmetries[-1],
        'distribution': distribution,
    }


@app.route('/api/wing-asymmetry/<game_type>')
def get_wing_asymmetry(game_type):
    """Return wing gap asymmetry |(X_(2)-X_(1)) - (X_(k)-X_(k-1))| vs exact bijection odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_wing_asymmetry_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _comb_safe(n: int, k: int) -> int:
    return math.comb(n, k) if (k >= 0 and n >= k) else 0


def _compute_max_edge_margin_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Exact inclusion-exclusion distribution for M = max(X_(1) - 1, N - X_(k))."""
    total_draws = len(draws)
    min_possible = 0
    max_possible = max(0, pool - drawn)
    total_combos = _comb_safe(pool, drawn)

    theo_probs = {}
    prev_cdf = 0.0
    for m in range(min_possible, max_possible + 1):
        at_least_one_exceeds = (
            2 * _comb_safe(pool - m - 1, drawn) - _comb_safe(pool - 2 * m - 2, drawn)
        )
        cdf = 1.0 - (at_least_one_exceeds / total_combos) if total_combos > 0 else 1.0
        cdf = min(1.0, max(prev_cdf, cdf))
        theo_probs[m] = cdf - prev_cdf
        prev_cdf = cdf

    expected_margin = round(sum(m * p for m, p in theo_probs.items()), 4)

    cum = 0.0
    band_low = min_possible
    band_high = max_possible
    found_low = False
    for m in range(min_possible, max_possible + 1):
        cum += theo_probs[m]
        if not found_low and cum >= 0.25:
            band_low = m
            found_low = True
        if cum >= 0.75:
            band_high = m
            break

    margins = [max(d[0] - 1, pool - d[-1]) for d in draws]
    counts: dict[int, int] = {}
    for val in margins:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(margins)
    mid = total_draws // 2
    median_margin = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_margin = max(sorted(counts), key=lambda k: counts[k])

    pinned_draws = counts.get(0, 0)
    moderate_draws = sum(1 for v in margins if band_low <= v <= band_high)
    theo_moderate = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = margins[-10:]

    distribution = []
    for m in range(min_possible, max_possible + 1):
        emp_count = counts.get(m, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[m] * 100.0, 2)
        distribution.append({
            'margin': m,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_margin': min_possible,
        'max_possible_margin': max_possible,
        'mean_margin': round(sum(margins) / total_draws, 4),
        'expected_margin': expected_margin,
        'median_margin': median_margin,
        'mode_margin': mode_margin,
        'both_edges_pinned_draws': pinned_draws,
        'both_edges_pinned_pct': round((pinned_draws / total_draws) * 100.0, 2),
        'theoretical_both_edges_pinned_pct': round(theo_probs.get(0, 0.0) * 100.0, 2),
        'moderate_band': [band_low, band_high],
        'moderate_draws': moderate_draws,
        'moderate_pct': round((moderate_draws / total_draws) * 100.0, 2),
        'theoretical_moderate_pct': round(theo_moderate * 100.0, 2),
        'recent_10_avg_margin': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_margin': margins[-1],
        'distribution': distribution,
    }


@app.route('/api/max-edge-margin/<game_type>')
def get_max_edge_margin(game_type):
    """Return max outer edge margin max(X_(1)-1, N-X_(k)) vs exact inclusion-exclusion odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_max_edge_margin_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _summarize_outer_gap_stats(
    pool: int,
    drawn: int,
    draws: list[list[int]],
    gaps: list[int],
    min_possible: int,
    max_possible: int,
    ways_by_gap: dict[int, int],
    metric_key: str,
    special_key: str,
    special_value: int = 1,
) -> dict:
    """Summarize observed outer-wing gap counts vs exact combinatorial probabilities."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    theo_probs = {
        g: (ways_by_gap.get(g, 0) / total_combos if total_combos > 0 else 0.0)
        for g in range(min_possible, max_possible + 1)
    }
    expected_gap = round(
        sum(g * theo_probs[g] for g in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in gaps:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(gaps)
    mid = total_draws // 2
    median_gap = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_gap = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_gap), -v),
    )

    special_draws = sum(1 for v in gaps if v == special_value) if drawn >= 2 else 0
    special_pct = round((special_draws / total_draws) * 100.0, 2)
    theoretical_special_pct = (
        round(theo_probs.get(special_value, 0.0) * 100.0, 2) if drawn >= 2 else 0.0
    )

    center = round(expected_gap)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in gaps if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = gaps[-10:]

    distribution = []
    for g in range(min_possible, max_possible + 1):
        emp_count = counts.get(g, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[g] * 100.0, 2)
        distribution.append({
            metric_key: g,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_gap': min_possible,
        'max_possible_gap': max_possible,
        f'mean_{metric_key}': round(sum(gaps) / total_draws, 4),
        f'expected_{metric_key}': expected_gap,
        f'median_{metric_key}': median_gap,
        f'mode_{metric_key}': mode_gap,
        f'{special_key}_draws': special_draws,
        f'{special_key}_pct': special_pct,
        f'theoretical_{special_key}_pct': theoretical_special_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        f'recent_10_avg_{metric_key}': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        f'latest_{metric_key}': gaps[-1],
        'distribution': distribution,
    }


def _serve_outer_gap_stats(game_type: str, stats_fn):
    """Validate game type/limit, load sorted draws, and serialize an outer-gap report."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = stats_fn(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_min_outer_gap_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute min outer wing gap M_in = min(X_(2)-X_(1), X_(k)-X_(k-1)) vs exact bijection odds."""
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    gaps = [min(d[1] - d[0], d[-1] - d[-2]) for d in draws] if drawn >= 2 else [0 for _ in draws]

    ways_by_gap: dict[int, int] = {}
    if drawn >= 3:
        min_possible = 1
        max_possible = max(1, 1 + (pool - drawn) // 2)
        for g in range(min_possible, max_possible + 1):
            m1 = pool - 2 * (g - 1)
            m2 = pool - 2 * g
            ge_cur = math.comb(m1, drawn) if m1 >= drawn else 0
            ge_next = math.comb(m2, drawn) if m2 >= drawn else 0
            ways_by_gap[g] = ge_cur - ge_next
    elif drawn == 2:
        min_possible = 1
        max_possible = max(1, pool - 1)
        for g in range(min_possible, max_possible + 1):
            m1 = pool - (g - 1)
            m2 = pool - g
            ge_cur = math.comb(m1, 2) if m1 >= 2 else 0
            ge_next = math.comb(m2, 2) if m2 >= 2 else 0
            ways_by_gap[g] = ge_cur - ge_next
    else:
        min_possible = 0
        max_possible = 0
        ways_by_gap[0] = total_combos

    return _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        metric_key='min_outer_gap',
        special_key='wing_adjacent',
    )


def _compute_max_outer_gap_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute max outer wing gap M_out = max(X_(2)-X_(1), X_(k)-X_(k-1)) vs exact inclusion-exclusion odds."""
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    gaps = [max(d[1] - d[0], d[-1] - d[-2]) for d in draws] if drawn >= 2 else [0 for _ in draws]

    ways_by_gap: dict[int, int] = {}
    if drawn >= 3:
        min_possible = 1
        max_possible = max(1, pool - drawn + 1)

        def _ways_ge(g: int) -> int:
            if g <= 1:
                return total_combos
            s1 = pool - (g - 1)
            s2 = pool - 2 * (g - 1)
            single = math.comb(s1, drawn) if s1 >= drawn else 0
            both = math.comb(s2, drawn) if s2 >= drawn else 0
            return 2 * single - both

        for g in range(min_possible, max_possible + 1):
            ways_by_gap[g] = _ways_ge(g) - _ways_ge(g + 1)
    elif drawn == 2:
        min_possible = 1
        max_possible = max(1, pool - 1)
        for g in range(min_possible, max_possible + 1):
            m1 = pool - (g - 1)
            m2 = pool - g
            ge_cur = math.comb(m1, 2) if m1 >= 2 else 0
            ge_next = math.comb(m2, 2) if m2 >= 2 else 0
            ways_by_gap[g] = ge_cur - ge_next
    else:
        min_possible = 0
        max_possible = 0
        ways_by_gap[0] = total_combos

    return _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        metric_key='max_outer_gap',
        special_key='both_wings_paired',
    )


@app.route('/api/min-outer-gap/<game_type>')
def get_min_outer_gap(game_type):
    """Return min outer wing gap min(X_(2)-X_(1), X_(k)-X_(k-1)) vs exact bijection odds."""
    return _serve_outer_gap_stats(game_type, _compute_min_outer_gap_stats)


@app.route('/api/max-outer-gap/<game_type>')
def get_max_outer_gap(game_type):
    """Return max outer wing gap max(X_(2)-X_(1), X_(k)-X_(k-1)) vs exact inclusion-exclusion odds."""
    return _serve_outer_gap_stats(game_type, _compute_max_outer_gap_stats)


def _compute_second_center_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute second-order center asymmetry |X_(2) + X_(k-1) - (N + 1)| vs exact combinatorial odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    midpoint = pool + 1
    asymmetries = [
        abs(d[1] + d[-2] - midpoint) if len(d) >= 2 else abs(2 * d[0] - midpoint)
        for d in draws
    ]
    min_possible = 0
    max_possible = max(0, pool - drawn)

    ways_by_asym: dict[int, int] = {d: 0 for d in range(min_possible, max_possible + 1)}
    if drawn >= 4 and pool >= drawn:
        for low in range(2, pool - drawn + 3):
            for high in range(low + drawn - 3, pool):
                asym = abs(low + high - midpoint)
                ways_by_asym[asym] = ways_by_asym.get(asym, 0) + (
                    (low - 1) * math.comb(high - low - 1, drawn - 4) * (pool - high)
                )
    elif drawn == 3 and pool >= 3:
        for mid_val in range(2, pool):
            asym = abs(2 * mid_val - midpoint)
            ways_by_asym[asym] = ways_by_asym.get(asym, 0) + (mid_val - 1) * (pool - mid_val)
    elif drawn == 2 and pool >= 2:
        for low in range(1, pool):
            for high in range(low + 1, pool + 1):
                asym = abs(low + high - midpoint)
                ways_by_asym[asym] = ways_by_asym.get(asym, 0) + 1
    elif drawn == 1 and pool >= 1:
        for val in range(1, pool + 1):
            asym = abs(2 * val - midpoint)
            ways_by_asym[asym] = ways_by_asym.get(asym, 0) + 1

    theo_probs = {
        d: (ways_by_asym.get(d, 0) / total_combos if total_combos > 0 else 0.0)
        for d in range(min_possible, max_possible + 1)
    }
    expected_asym = round(
        sum(d * theo_probs[d] for d in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in asymmetries:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(asymmetries)
    mid = total_draws // 2
    median_asym = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_asym = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_asym), -v),
    )

    perfect_symmetry_draws = sum(1 for v in asymmetries if v == 0)
    perfect_symmetry_pct = round((perfect_symmetry_draws / total_draws) * 100.0, 2)
    theoretical_perfect_symmetry_pct = round(theo_probs.get(0, 0.0) * 100.0, 2)

    center = round(expected_asym)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in asymmetries if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = asymmetries[-10:]

    distribution = []
    for d in range(min_possible, max_possible + 1):
        emp_count = counts.get(d, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[d] * 100.0, 2)
        distribution.append({
            'second_center_asymmetry': d,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_asymmetry': min_possible,
        'max_possible_asymmetry': max_possible,
        'symmetry_midpoint': midpoint,
        'mean_second_center_asymmetry': round(sum(asymmetries) / total_draws, 4),
        'expected_second_center_asymmetry': expected_asym,
        'median_second_center_asymmetry': median_asym,
        'mode_second_center_asymmetry': mode_asym,
        'perfect_symmetry_draws': perfect_symmetry_draws,
        'perfect_symmetry_pct': perfect_symmetry_pct,
        'theoretical_perfect_symmetry_pct': theoretical_perfect_symmetry_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_asymmetry': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_second_center_asymmetry': asymmetries[-1],
        'distribution': distribution,
    }


@app.route('/api/second-center-asymmetry/<game_type>')
def get_second_center_asymmetry(game_type):
    """Return second-order center asymmetry |X_(2) + X_(k-1) - (N + 1)| vs exact combinatorial odds."""
    return _serve_outer_gap_stats(game_type, _compute_second_center_asymmetry_stats)


def _compute_second_edge_clearance_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute second-edge clearance c = min(X_(2) - 1, N - X_(k-1)) vs exact telescoping odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    if drawn >= 4:
        clearances = [min(d[1] - 1, pool - d[-2]) for d in draws]
        min_possible = 1
        max_possible = max(1, (pool - drawn + 2) // 2)
    else:
        clearances = [1 for _ in draws]
        min_possible = 1
        max_possible = 1

    def survival_ways(k: int) -> int:
        if drawn < 4:
            return total_combos if k == 1 else 0
        m = pool - 2 * k
        c0 = math.comb(m, drawn) if m >= drawn else 0
        c1 = 2 * k * (math.comb(m, drawn - 1) if m >= drawn - 1 else 0)
        c2 = (k * k) * (math.comb(m, drawn - 2) if m >= drawn - 2 else 0)
        return c0 + c1 + c2

    ways_by_clearance = {
        c: survival_ways(c) - survival_ways(c + 1)
        for c in range(min_possible, max_possible + 1)
    }
    theo_probs = {
        c: (ways_by_clearance.get(c, 0) / total_combos if total_combos > 0 else 0.0)
        for c in range(min_possible, max_possible + 1)
    }

    expected_clearance_exact = sum(c * theo_probs[c] for c in range(min_possible, max_possible + 1))
    expected_clearance = round(expected_clearance_exact, 4)
    theo_var = max(
        0.0,
        sum(((c - expected_clearance_exact) ** 2) * theo_probs[c] for c in range(min_possible, max_possible + 1)),
    )
    theoretical_std = round(math.sqrt(theo_var), 4)

    mean_exact = sum(clearances) / total_draws
    mean_clearance = round(mean_exact, 4)
    emp_var = sum((v - mean_exact) ** 2 for v in clearances) / total_draws
    std_clearance = round(math.sqrt(emp_var), 4)
    se = math.sqrt(theo_var / total_draws) if theo_var > 0 and total_draws > 0 else 0.0
    z_score = round((mean_exact - expected_clearance_exact) / se, 4) if se > 0 else 0.0

    counts: dict[int, int] = {}
    for val in clearances:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(clearances)
    mid = total_draws // 2
    median_clearance = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_clearance = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_clearance), -v),
    )

    subedge_lock_draws = sum(1 for v in clearances if v == 1)
    subedge_lock_pct = round((subedge_lock_draws / total_draws) * 100.0, 2)
    theoretical_subedge_lock_pct = round(theo_probs.get(1, 0.0) * 100.0, 2)

    center = round(expected_clearance)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in clearances if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = clearances[-10:]

    bin_specs = [
        ('1..2', 1, 2),
        ('3..4', 3, 4),
        ('5..6', 5, 6),
        ('7+', 7, max_possible),
    ]
    bins = []
    chi_square = 0.0
    for label, lo, hi in bin_specs:
        theo_bin_prob = sum(theo_probs.get(c, 0.0) for c in range(lo, hi + 1))
        obs_cnt = sum(counts.get(c, 0) for c in range(lo, hi + 1))
        exp_cnt = theo_bin_prob * total_draws
        if exp_cnt > 0:
            chi_square += ((obs_cnt - exp_cnt) ** 2) / exp_cnt
        bins.append({
            'label': label,
            'min': lo,
            'max': hi,
            'draws': obs_cnt,
            'expected_draws': round(exp_cnt, 2),
            'share_pct': round((obs_cnt / total_draws) * 100.0, 2),
            'theoretical_pct': round(theo_bin_prob * 100.0, 2),
        })

    distribution = []
    for c in range(min_possible, max_possible + 1):
        emp_count = counts.get(c, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[c] * 100.0, 2)
        distribution.append({
            'second_edge_clearance': c,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    max_surplus = max(distribution, key=lambda r: (r['delta_pct'], -r['second_edge_clearance']))
    max_deficit = min(distribution, key=lambda r: (r['delta_pct'], r['second_edge_clearance']))

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_clearance': min_possible,
        'max_possible_clearance': max_possible,
        'mean_second_edge_clearance': mean_clearance,
        'expected_second_edge_clearance': expected_clearance,
        'std_second_edge_clearance': std_clearance,
        'theoretical_std_clearance': theoretical_std,
        'z_score': z_score,
        'median_second_edge_clearance': median_clearance,
        'mode_second_edge_clearance': mode_clearance,
        'subedge_lock_draws': subedge_lock_draws,
        'subedge_lock_pct': subedge_lock_pct,
        'theoretical_subedge_lock_pct': theoretical_subedge_lock_pct,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'chi_square': round(chi_square, 4),
        'chi_square_df': 3,
        'bins': bins,
        'max_surplus_clearance': max_surplus['second_edge_clearance'],
        'max_surplus_delta_pct': max_surplus['delta_pct'],
        'max_deficit_clearance': max_deficit['second_edge_clearance'],
        'max_deficit_delta_pct': max_deficit['delta_pct'],
        'recent_10_avg_clearance': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_second_edge_clearance': clearances[-1],
        'distribution': distribution,
    }


@app.route('/api/second-edge-clearance/<game_type>')
def get_second_edge_clearance(game_type):
    """Return second-edge clearance min(X_(2) - 1, N - X_(k-1)) vs exact telescoping odds."""
    return _serve_outer_gap_stats(game_type, _compute_second_edge_clearance_stats)


def _compute_second_edge_margin_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute second-edge max margin M_2 = max(X_(2) - 1, N - X_(k-1)) vs exact joint combinatorial odds."""
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    if drawn >= 4 and pool >= drawn:
        margins = [max(d[1] - 1, pool - d[-2]) for d in draws]
        min_possible = 1
        max_possible = max(1, pool - drawn + 1)
        ways_by_margin: dict[int, int] = {m: 0 for m in range(min_possible, max_possible + 1)}
        for x2 in range(2, pool - drawn + 3):
            for xp in range(x2 + drawn - 3, pool):
                m = max(x2 - 1, pool - xp)
                ways_by_margin[m] = ways_by_margin.get(m, 0) + (
                    (x2 - 1) * (pool - xp) * math.comb(xp - x2 - 1, drawn - 4)
                )
    elif drawn == 3 and pool >= 3:
        margins = [max(d[1] - 1, pool - d[1]) for d in draws]
        min_possible = pool // 2
        max_possible = max(min_possible, pool - 2)
        ways_by_margin = {m: 0 for m in range(min_possible, max_possible + 1)}
        for x2 in range(2, pool):
            m = max(x2 - 1, pool - x2)
            ways_by_margin[m] = ways_by_margin.get(m, 0) + (x2 - 1) * (pool - x2)
    elif drawn == 2 and pool >= 2:
        margins = [max(d[1] - 1, pool - d[0]) for d in draws]
        min_possible = pool // 2
        max_possible = max(min_possible, pool - 1)
        ways_by_margin = {m: 0 for m in range(min_possible, max_possible + 1)}
        for x1 in range(1, pool):
            for x2 in range(x1 + 1, pool + 1):
                m = max(x2 - 1, pool - x1)
                ways_by_margin[m] = ways_by_margin.get(m, 0) + 1
    else:
        margins = [max(d[0] - 1, pool - d[0]) if d else 0 for d in draws]
        min_possible = pool // 2 if pool >= 1 else 0
        max_possible = max(0, pool - 1)
        ways_by_margin = {m: 0 for m in range(min_possible, max_possible + 1)}
        for val in range(1, pool + 1):
            m = max(val - 1, pool - val)
            ways_by_margin[m] = ways_by_margin.get(m, 0) + 1

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        margins,
        min_possible,
        max_possible,
        ways_by_margin,
        metric_key='second_edge_margin',
        special_key='both_subedges_pinned',
    )
    summary['min_possible_margin'] = min_possible
    summary['max_possible_margin'] = max_possible
    _append_quantile_bins_and_chi_square(
        summary,
        margins,
        min_possible,
        max_possible,
        ways_by_margin,
        len(draws),
        total_combos,
    )
    return summary


def _append_quantile_bins_and_chi_square(
    summary: dict,
    values: list[int],
    min_possible: int,
    max_possible: int,
    ways_by_val: dict[int, int],
    total_draws: int,
    total_combos: int,
) -> None:
    """Attach quartile bins and chi-square goodness-of-fit fields to an order-stat summary."""
    cutoffs: list[int] = []
    cum = 0.0
    target_idx = 0
    targets = (0.25, 0.50, 0.75)
    for val in range(min_possible, max_possible):
        cum += ways_by_val.get(val, 0) / total_combos if total_combos > 0 else 0.0
        while target_idx < len(targets) and cum >= targets[target_idx]:
            if not cutoffs or val > cutoffs[-1]:
                cutoffs.append(val)
            target_idx += 1

    bin_ranges: list[tuple[int, int]] = []
    prev_lo = min_possible
    for hi in cutoffs:
        if prev_lo <= hi < max_possible:
            bin_ranges.append((prev_lo, hi))
            prev_lo = hi + 1
    bin_ranges.append((prev_lo, max_possible))

    bins_out = []
    chi_square = 0.0
    for lo, hi in bin_ranges:
        label = str(lo) if lo == hi else (f'{lo}+' if hi == max_possible else f'{lo}..{hi}')
        obs_cnt = sum(1 for v in values if lo <= v <= hi)
        theo_p = (
            sum(ways_by_val.get(val, 0) for val in range(lo, hi + 1)) / total_combos
            if total_combos > 0
            else 0.0
        )
        exp_cnt = theo_p * total_draws
        if exp_cnt > 0:
            chi_square += ((obs_cnt - exp_cnt) ** 2) / exp_cnt
        emp_pct = round((obs_cnt / total_draws) * 100.0, 2) if total_draws > 0 else 0.0
        theo_pct = round(theo_p * 100.0, 2)
        bins_out.append({
            'label': label,
            'min': lo,
            'max': hi,
            'draws': obs_cnt,
            'expected_draws': round(exp_cnt, 2),
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    summary['chi_square'] = round(chi_square, 4)
    summary['chi_square_df'] = max(0, len(bins_out) - 1)
    summary['bins'] = bins_out


@app.route('/api/second-edge-margin/<game_type>')
def get_second_edge_margin(game_type):
    """Return second-edge max margin max(X_(2) - 1, N - X_(k-1)) vs exact joint combinatorial odds."""
    return _serve_outer_gap_stats(game_type, _compute_second_edge_margin_stats)


def _compute_inner_gaps_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute inner-shoulder gap sum G_in = (X_(3)-X_(2)) + (X_(k-1)-X_(k-2)) vs exact odds."""
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    if drawn >= 5 and pool >= drawn:
        gaps = [(d[2] - d[1]) + (d[-2] - d[-3]) for d in draws]
        min_possible = 2
        max_possible = max(2, pool - drawn + 2)
        ways_by_gap = {
            g: (g - 1) * math.comb(pool - g, drawn - 2)
            for g in range(min_possible, max_possible + 1)
        }
    elif drawn == 4 and pool >= 4:
        gaps = [2 * (d[2] - d[1]) for d in draws]
        min_possible = 2
        max_possible = max(2, 2 * (pool - 3))
        ways_by_gap = {g: 0 for g in range(min_possible, max_possible + 1)}
        for s in range(1, pool - 2):
            ways_by_gap[2 * s] = math.comb(pool - s, 3)
    elif drawn == 3 and pool >= 3:
        gaps = [d[2] - d[0] for d in draws]
        min_possible = 2
        max_possible = max(2, pool - 1)
        ways_by_gap = {
            g: (g - 1) * (pool - g) for g in range(min_possible, max_possible + 1)
        }
    else:
        gaps = [0 for _ in draws]
        min_possible = 0
        max_possible = 0
        ways_by_gap = {0: total_combos}

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        metric_key='inner_gaps',
        special_key='both_inner_shoulders_adjacent',
        special_value=min_possible,
    )
    _append_quantile_bins_and_chi_square(
        summary,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        len(draws),
        total_combos,
    )
    return summary


@app.route('/api/inner-gaps/<game_type>')
def get_inner_gaps(game_type):
    """Return inner-shoulder gap sum (X_(3)-X_(2)) + (X_(k-1)-X_(k-2)) vs exact exchangeable odds."""
    return _serve_outer_gap_stats(game_type, _compute_inner_gaps_stats)


def _compute_shoulder_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute inner-shoulder gap asymmetry |(X_(3)-X_(2)) - (X_(k-1)-X_(k-2))| vs exact odds."""
    total_combos = math.comb(pool, drawn) if 0 <= drawn <= pool else 0
    if drawn >= 5 and pool >= drawn:
        asymmetries = [abs((d[2] - d[1]) - (d[-2] - d[-3])) for d in draws]
        min_possible = 0
        max_possible = max(0, pool - drawn)
        ways_by_asym = {
            0: sum(
                math.comb(pool - 2 * s, drawn - 2)
                for s in range(1, (pool - drawn + 2) // 2 + 1)
            )
        }
        for a in range(1, max_possible + 1):
            ways_by_asym[a] = 2 * sum(
                math.comb(pool - a - 2 * s, drawn - 2)
                for s in range(1, (pool - drawn + 2 - a) // 2 + 1)
            )
    elif drawn == 3 and pool >= 3:
        asymmetries = [abs((d[1] - d[0]) - (d[2] - d[1])) for d in draws]
        min_possible = 0
        max_possible = max(0, pool - 3)
        ways_by_asym = {
            0: sum(math.comb(pool - 2 * s, 1) for s in range(1, (pool - 1) // 2 + 1))
        }
        for a in range(1, max_possible + 1):
            ways_by_asym[a] = 2 * sum(
                math.comb(pool - a - 2 * s, 1) for s in range(1, (pool - 1 - a) // 2 + 1)
            )
    else:
        asymmetries = [0 for _ in draws]
        min_possible = 0
        max_possible = 0
        ways_by_asym = {0: total_combos}

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        asymmetries,
        min_possible,
        max_possible,
        ways_by_asym,
        metric_key='shoulder_asymmetry',
        special_key='symmetric_inner_shoulders',
        special_value=0,
    )
    summary['min_possible_asymmetry'] = min_possible
    summary['max_possible_asymmetry'] = max_possible
    _append_quantile_bins_and_chi_square(
        summary,
        asymmetries,
        min_possible,
        max_possible,
        ways_by_asym,
        len(draws),
        total_combos,
    )
    return summary


@app.route('/api/shoulder-asymmetry/<game_type>')
def get_shoulder_asymmetry(game_type):
    """Return inner-shoulder gap asymmetry |(X_(3)-X_(2)) - (X_(k-1)-X_(k-2))| vs exact odds."""
    return _serve_outer_gap_stats(game_type, _compute_shoulder_asymmetry_stats)


def _compute_min_inner_gap_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute min inner-shoulder gap M_in2 = min(X_(3)-X_(2), X_(k-1)-X_(k-2)) vs exact odds."""
    total_combos = _comb_safe(pool, drawn)
    if drawn >= 5 and pool >= drawn:
        gaps = [min(d[2] - d[1], d[-2] - d[-3]) for d in draws]
        min_possible = 1
        max_possible = max(1, 1 + (pool - drawn) // 2)
        ways_by_gap = {
            g: (
                _comb_safe(pool - 2 * (g - 1), drawn) - _comb_safe(pool - 2 * g, drawn)
            )
            for g in range(min_possible, max_possible + 1)
        }
    elif drawn == 3 and pool >= 3:
        gaps = [min(d[1] - d[0], d[2] - d[1]) for d in draws]
        min_possible = 1
        max_possible = max(1, 1 + (pool - 3) // 2)
        ways_by_gap = {
            g: _comb_safe(pool - 2 * (g - 1), 3) - _comb_safe(pool - 2 * g, 3)
            for g in range(min_possible, max_possible + 1)
        }
    else:
        gaps = [0 for _ in draws]
        min_possible = 0
        max_possible = 0
        ways_by_gap = {0: total_combos}

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        metric_key='min_inner_gap',
        special_key='inner_shoulder_adjacent',
        special_value=1,
    )
    _append_quantile_bins_and_chi_square(
        summary,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        len(draws),
        total_combos,
    )
    return summary


@app.route('/api/min-inner-gap/<game_type>')
def get_min_inner_gap(game_type):
    """Return min inner-shoulder gap min(X_(3)-X_(2), X_(k-1)-X_(k-2)) vs exact exchangeable odds."""
    return _serve_outer_gap_stats(game_type, _compute_min_inner_gap_stats)


def _compute_max_inner_gap_stats(pool, drawn, draws):
    """Exact exchangeable law of M_inner = max(X_(3)-X_(2), X_(k-1)-X_(k-2)) vs observed."""
    total_combos = _comb_safe(pool, drawn)
    if drawn < 5:
        min_possible = 1 if drawn >= 3 else 0
        max_possible = max(min_possible, pool - drawn + 1) if drawn >= 3 else 0
        ways_by_gap = (
            {
                g: _comb_safe(pool - g + 1, drawn) - _comb_safe(pool - g, drawn)
                for g in range(1, max_possible + 1)
            }
            if drawn == 4
            else {0: total_combos}
        )
    else:
        min_possible = 1
        max_possible = pool - drawn + 1

        def _ways_ge(g):
            if g <= 1:
                return total_combos
            t = g - 1
            return 2 * _comb_safe(pool - t, drawn) - _comb_safe(pool - 2 * t, drawn)

        ways_by_gap = {g: _ways_ge(g) - _ways_ge(g + 1) for g in range(min_possible, max_possible + 1)}

    gaps = []
    for draw in draws:
        raw_nums = draw.get('numbers', []) if isinstance(draw, dict) else draw
        nums = sorted(int(x) for x in (raw_nums or [])[:drawn])
        if len(nums) != drawn:
            continue
        if drawn < 3:
            gaps.append(0)
        elif drawn == 4:
            gaps.append(nums[2] - nums[1])
        else:
            gaps.append(max(nums[2] - nums[1], nums[-2] - nums[-3]))

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        'max_inner_gap',
        'both_inner_shoulders_adjacent',
        special_value=1,
    )
    _append_quantile_bins_and_chi_square(
        summary,
        gaps,
        min_possible,
        max_possible,
        ways_by_gap,
        len(gaps),
        total_combos,
    )
    return summary


@app.route('/api/max-inner-gap/<game_type>')
def get_max_inner_gap(game_type):
    """Return max inner-shoulder gap max(X_(3)-X_(2), X_(k-1)-X_(k-2)) vs exact exchangeable odds."""
    return _serve_outer_gap_stats(game_type, _compute_max_inner_gap_stats)


def _compute_third_edge_clearance_stats(pool, drawn, draws):
    """Exact exchangeable law of T_3 = min(X_(3)-1, N-X_(k-2)) vs observed draws."""
    total_combos = _comb_safe(pool, drawn)
    if drawn >= 6:
        min_possible = 2
        max_possible = max(min_possible, (pool - drawn + 4) // 2)
    elif drawn == 5:
        min_possible = 2
        max_possible = max(min_possible, (pool - 1) // 2)
    elif drawn >= 3:
        min_possible = 1
        max_possible = max(min_possible, (pool - 1) // 2)
    else:
        min_possible = 0
        max_possible = max(0, (pool - 1) // 2)

    ways_by_clearance = {t: 0 for t in range(min_possible, max_possible + 1)}
    if drawn >= 6 and pool >= drawn:
        for x3 in range(3, pool - drawn + 4):
            left_ways = _comb_safe(x3 - 1, 2)
            for xkm2 in range(x3 + drawn - 5, pool - 1):
                clearance = min(x3 - 1, pool - xkm2)
                ways_by_clearance[clearance] = ways_by_clearance.get(clearance, 0) + (
                    left_ways * _comb_safe(xkm2 - x3 - 1, drawn - 6) * _comb_safe(pool - xkm2, 2)
                )
    elif drawn == 5 and pool >= 5:
        for x3 in range(3, pool - 1):
            clearance = min(x3 - 1, pool - x3)
            ways_by_clearance[clearance] = ways_by_clearance.get(clearance, 0) + (
                _comb_safe(x3 - 1, 2) * _comb_safe(pool - x3, 2)
            )
    elif drawn == 4 and pool >= 4:
        for x2 in range(2, pool - 1):
            for x3 in range(x2 + 1, pool):
                clearance = min(x2 - 1, pool - x3)
                ways_by_clearance[clearance] = ways_by_clearance.get(clearance, 0) + (
                    (x2 - 1) * (pool - x3)
                )
    elif drawn == 3 and pool >= 3:
        for x2 in range(2, pool):
            clearance = min(x2 - 1, pool - x2)
            ways_by_clearance[clearance] = ways_by_clearance.get(clearance, 0) + (x2 - 1) * (pool - x2)

    clearances = []
    for draw in draws:
        raw_nums = draw.get('numbers', []) if isinstance(draw, dict) else draw
        nums = sorted(int(x) for x in (raw_nums or [])[:drawn])
        if len(nums) != drawn:
            continue
        if drawn >= 5:
            clearances.append(min(nums[2] - 1, pool - nums[-3]))
        elif drawn >= 3:
            clearances.append(min(nums[1] - 1, pool - nums[-2]))
        else:
            clearances.append(min(nums[0] - 1, pool - nums[-1]))

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        clearances,
        min_possible,
        max_possible,
        ways_by_clearance,
        'third_edge_clearance',
        'third_edge_packed',
        special_value=min_possible,
    )
    _append_quantile_bins_and_chi_square(
        summary,
        clearances,
        min_possible,
        max_possible,
        ways_by_clearance,
        len(clearances),
        total_combos,
    )
    return summary


@app.route('/api/third-edge-clearance/<game_type>')
def get_third_edge_clearance(game_type):
    """Return third-edge clearance min(X_(3)-1, N-X_(k-2)) vs exact combinatorial odds."""
    return _serve_outer_gap_stats(game_type, _compute_third_edge_clearance_stats)


def _compute_third_edge_margin_stats(pool, drawn, draws):
    """Exact exchangeable law of M_3 = max(X_(3)-1, N-X_(k-2)) vs observed draws."""
    total_combos = _comb_safe(pool, drawn)
    if drawn >= 6:
        min_possible = 2
        max_possible = max(min_possible, pool - drawn + 2)
    elif drawn == 5:
        min_possible = pool // 2
        max_possible = max(min_possible, pool - 3)
    elif drawn >= 3:
        min_possible = pool // 2
        max_possible = max(min_possible, pool - 2)
    else:
        min_possible = pool // 2 if pool >= 1 else 0
        max_possible = max(0, pool - 1)

    ways_by_margin = {m: 0 for m in range(min_possible, max_possible + 1)}
    if drawn >= 6 and pool >= drawn:
        for x3 in range(3, pool - drawn + 4):
            left_ways = _comb_safe(x3 - 1, 2)
            for xkm2 in range(x3 + drawn - 5, pool - 1):
                margin = max(x3 - 1, pool - xkm2)
                ways_by_margin[margin] = ways_by_margin.get(margin, 0) + (
                    left_ways * _comb_safe(xkm2 - x3 - 1, drawn - 6) * _comb_safe(pool - xkm2, 2)
                )
    elif drawn == 5 and pool >= 5:
        for x3 in range(3, pool - 1):
            margin = max(x3 - 1, pool - x3)
            ways_by_margin[margin] = ways_by_margin.get(margin, 0) + (
                _comb_safe(x3 - 1, 2) * _comb_safe(pool - x3, 2)
            )
    elif drawn == 4 and pool >= 4:
        for x2 in range(2, pool - 1):
            for x3 in range(x2 + 1, pool):
                margin = max(x3 - 1, pool - x2)
                ways_by_margin[margin] = ways_by_margin.get(margin, 0) + (
                    (x2 - 1) * (pool - x3)
                )
    elif drawn == 3 and pool >= 3:
        for x2 in range(2, pool):
            margin = max(x2 - 1, pool - x2)
            ways_by_margin[margin] = ways_by_margin.get(margin, 0) + (x2 - 1) * (pool - x2)

    margins = []
    for draw in draws:
        raw_nums = draw.get('numbers', []) if isinstance(draw, dict) else draw
        nums = sorted(int(x) for x in (raw_nums or [])[:drawn])
        if len(nums) != drawn:
            continue
        if drawn >= 5:
            margins.append(max(nums[2] - 1, pool - nums[-3]))
        elif drawn == 4:
            margins.append(max(nums[2] - 1, pool - nums[1]))
        elif drawn == 3:
            margins.append(max(nums[1] - 1, pool - nums[1]))
        else:
            margins.append(max(nums[0] - 1, pool - nums[-1]))

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        margins,
        min_possible,
        max_possible,
        ways_by_margin,
        'third_edge_margin',
        'third_edge_margin_min',
        special_value=min_possible,
    )
    summary['min_possible_margin'] = min_possible
    summary['max_possible_margin'] = max_possible
    _append_quantile_bins_and_chi_square(
        summary,
        margins,
        min_possible,
        max_possible,
        ways_by_margin,
        len(margins),
        total_combos,
    )
    return summary


@app.route('/api/third-edge-margin/<game_type>')
def get_third_edge_margin(game_type):
    """Return third-edge max margin max(X_(3)-1, N-X_(k-2)) vs exact combinatorial odds."""
    return _serve_outer_gap_stats(game_type, _compute_third_edge_margin_stats)


def _compute_third_center_asymmetry_stats(pool, drawn, draws):
    """Exact exchangeable law of D_3 = |X_(3) + X_(k-2) - (N+1)| vs observed draws."""
    total_combos = _comb_safe(pool, drawn)
    midpoint = pool + 1
    min_possible = 0
    max_possible = max(0, pool - drawn)
    ways_by_asym = {d: 0 for d in range(min_possible, max_possible + 1)}

    if drawn >= 6 and pool >= drawn:
        for x3 in range(3, pool - drawn + 4):
            left_ways = _comb_safe(x3 - 1, 2)
            for xkm2 in range(x3 + drawn - 5, pool - 1):
                asym = abs(x3 + xkm2 - midpoint)
                ways_by_asym[asym] = ways_by_asym.get(asym, 0) + (
                    left_ways * _comb_safe(xkm2 - x3 - 1, drawn - 6) * _comb_safe(pool - xkm2, 2)
                )
    elif drawn == 5 and pool >= 5:
        for x3 in range(3, pool - 1):
            asym = abs(2 * x3 - midpoint)
            ways_by_asym[asym] = ways_by_asym.get(asym, 0) + (
                _comb_safe(x3 - 1, 2) * _comb_safe(pool - x3, 2)
            )
    elif drawn == 4 and pool >= 4:
        for x2 in range(2, pool - 1):
            for x3 in range(x2 + 1, pool):
                asym = abs(x2 + x3 - midpoint)
                ways_by_asym[asym] = ways_by_asym.get(asym, 0) + ((x2 - 1) * (pool - x3))
    elif drawn == 3 and pool >= 3:
        for x2 in range(2, pool):
            asym = abs(2 * x2 - midpoint)
            ways_by_asym[asym] = ways_by_asym.get(asym, 0) + ((x2 - 1) * (pool - x2))

    asyms = []
    for draw in draws:
        raw_nums = draw.get('numbers', []) if isinstance(draw, dict) else draw
        nums = sorted(int(x) for x in (raw_nums or [])[:drawn])
        if len(nums) != drawn:
            continue
        if drawn >= 5:
            asyms.append(abs(nums[2] + nums[-3] - midpoint))
        elif drawn == 4:
            asyms.append(abs(nums[2] + nums[1] - midpoint))
        elif drawn == 3:
            asyms.append(abs(2 * nums[1] - midpoint))
        else:
            asyms.append(abs(nums[0] + nums[-1] - midpoint))

    summary = _summarize_outer_gap_stats(
        pool,
        drawn,
        draws,
        asyms,
        min_possible,
        max_possible,
        ways_by_asym,
        'third_center_asymmetry',
        'perfect_third_symmetry',
        special_value=0,
    )
    summary['min_possible_asymmetry'] = min_possible
    summary['max_possible_asymmetry'] = max_possible
    summary['symmetry_midpoint'] = midpoint
    _append_quantile_bins_and_chi_square(
        summary,
        asyms,
        min_possible,
        max_possible,
        ways_by_asym,
        len(asyms),
        total_combos,
    )
    return summary


@app.route('/api/third-center-asymmetry/<game_type>')
def get_third_center_asymmetry(game_type):
    """Return third-order center asymmetry |X_(3)+X_(k-2)-(N+1)| vs exact combinatorial odds."""
    return _serve_outer_gap_stats(game_type, _compute_third_center_asymmetry_stats)


def _compute_third_extremes_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute empirical & exact combinatorial third-extremes sum (X_(3) + X_(k-2)) symmetry stats."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0

    if drawn < 5:
        return _compute_second_extremes_stats(pool, drawn, draws)

    sums = [d[2] + d[-3] for d in draws]
    min_possible = drawn + 1
    max_possible = 2 * pool - drawn + 1
    expected_sum = round(float(pool + 1), 4)
    ways_by_sum: dict[int, int] = {}

    if drawn == 5:
        for a in range(3, pool - 1):
            s = 2 * a
            ways_by_sum[s] = ways_by_sum.get(s, 0) + (
                math.comb(a - 1, 2) * math.comb(pool - a, 2)
            )
    else:
        for a in range(3, pool - drawn + 4):
            left_ways = math.comb(a - 1, 2)
            for b in range(a + drawn - 5, pool - 1):
                s = a + b
                ways_by_sum[s] = ways_by_sum.get(s, 0) + (
                    left_ways * math.comb(b - a - 1, drawn - 6) * math.comb(pool - b, 2)
                )

    sum_counts: dict[int, int] = {}
    for val in sums:
        sum_counts[val] = sum_counts.get(val, 0) + 1

    sorted_sums = sorted(sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_sums[mid])
        if total_draws % 2 == 1
        else round((sorted_sums[mid - 1] + sorted_sums[mid]) / 2.0, 2)
    )
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (sum_counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    midpoint = pool + 1
    below_midpoint = sum(1 for v in sums if v < midpoint)
    at_midpoint = sum(1 for v in sums if v == midpoint)
    above_midpoint = sum(1 for v in sums if v > midpoint)

    center = round(expected_sum)
    margin = max(3, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    theo_probs = {
        s: (ways_by_sum.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = sum_counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'third_extremes_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'symmetry_midpoint': midpoint,
        'mean_third_extremes_sum': round(sum(sums) / total_draws, 4),
        'expected_third_extremes_sum': expected_sum,
        'median_third_extremes_sum': median_sum,
        'mode_third_extremes_sum': mode_sum,
        'below_midpoint_draws': below_midpoint,
        'at_midpoint_draws': at_midpoint,
        'above_midpoint_draws': above_midpoint,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_third_extremes_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/third-extremes-sum/<game_type>')
def get_third_extremes_sum(game_type):
    """Return third-extremes sum X_(3) + X_(k-2) distribution vs exact combinatorial symmetry."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_third_extremes_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_flank_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute 2-step outer-flank asymmetry |(X_(3)-X_(1)) - (X_(k)-X_(k-2))| vs exact odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    left_flanks = [0 if len(d) < 5 else d[2] - d[0] for d in draws]
    right_flanks = [0 if len(d) < 5 else d[-1] - d[-3] for d in draws]
    asymmetries = [abs(lf - rf) for lf, rf in zip(left_flanks, right_flanks)]

    min_possible = 0
    max_possible = max(0, pool - drawn) if drawn >= 5 and pool >= drawn else 0

    ways_by_asym: dict[int, int] = {a: 0 for a in range(min_possible, max_possible + 1)}
    if drawn >= 5 and pool >= drawn:
        max_flank = pool - drawn + 2
        for left_span in range(2, max_flank + 1):
            max_right = pool - drawn + 4 - left_span
            left_ways = left_span - 1
            for right_span in range(2, max_right + 1):
                ways = left_ways * (right_span - 1) * math.comb(pool - left_span - right_span, drawn - 4)
                diff = abs(left_span - right_span)
                ways_by_asym[diff] = ways_by_asym.get(diff, 0) + ways
    elif total_combos > 0:
        ways_by_asym[0] = total_combos

    theo_probs = {
        a: (ways_by_asym.get(a, 0) / total_combos if total_combos > 0 else 0.0)
        for a in range(min_possible, max_possible + 1)
    }
    expected_asym = round(
        sum(a * theo_probs[a] for a in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in asymmetries:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(asymmetries)
    mid = total_draws // 2
    median_asym = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_asym = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_asym), -v),
    )

    perfect_symmetry_draws = sum(1 for v in asymmetries if v == 0)
    perfect_symmetry_pct = round((perfect_symmetry_draws / total_draws) * 100.0, 2)
    theoretical_perfect_symmetry_pct = round(theo_probs.get(0, 0.0) * 100.0, 2)
    left_heavy_draws = sum(1 for lf, rf in zip(left_flanks, right_flanks) if lf > rf)
    right_heavy_draws = sum(1 for lf, rf in zip(left_flanks, right_flanks) if rf > lf)

    center = round(expected_asym)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in asymmetries if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = asymmetries[-10:]

    distribution = []
    for a in range(min_possible, max_possible + 1):
        emp_count = counts.get(a, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[a] * 100.0, 2)
        distribution.append({
            'flank_asymmetry': a,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_asymmetry': min_possible,
        'max_possible_asymmetry': max_possible,
        'mean_flank_asymmetry': round(sum(asymmetries) / total_draws, 4),
        'expected_flank_asymmetry': expected_asym,
        'median_flank_asymmetry': median_asym,
        'mode_flank_asymmetry': mode_asym,
        'perfect_symmetry_draws': perfect_symmetry_draws,
        'perfect_symmetry_pct': perfect_symmetry_pct,
        'theoretical_perfect_symmetry_pct': theoretical_perfect_symmetry_pct,
        'left_heavy_draws': left_heavy_draws,
        'right_heavy_draws': right_heavy_draws,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_asymmetry': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_left_flank': left_flanks[-1],
        'latest_right_flank': right_flanks[-1],
        'latest_flank_asymmetry': asymmetries[-1],
        'distribution': distribution,
    }


@app.route('/api/flank-asymmetry/<game_type>')
def get_flank_asymmetry(game_type):
    """Return 2-step outer-flank asymmetry |(X_(3)-X_(1)) - (X_(k)-X_(k-2))| distribution vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_flank_asymmetry_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_flank_extremum_stats(
    pool: int,
    drawn: int,
    draws: list[list[int]],
    mode: str,
) -> dict:
    """Compute exact min/max 2-step outer-flank order-statistic backtest statistics."""
    is_max = mode == 'max'
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    left_flanks = [0 if len(d) < 5 else d[2] - d[0] for d in draws]
    right_flanks = [0 if len(d) < 5 else d[-1] - d[-3] for d in draws]
    extrema = [
        (max(lf, rf) if is_max else min(lf, rf))
        for lf, rf in zip(left_flanks, right_flanks)
    ]

    valid_k = drawn >= 5 and pool >= drawn
    min_possible = 2 if valid_k else 0
    if not valid_k:
        max_possible = 0
    elif is_max:
        max_possible = pool - drawn + 2
    else:
        max_possible = (pool - drawn + 4) // 2

    ways_by_val: dict[int, int] = {m: 0 for m in range(min_possible, max_possible + 1)}
    if valid_k:
        max_flank = pool - drawn + 2
        for left_span in range(2, max_flank + 1):
            max_right = pool - drawn + 4 - left_span
            left_ways = left_span - 1
            for right_span in range(2, max_right + 1):
                ways = (
                    left_ways
                    * (right_span - 1)
                    * math.comb(pool - left_span - right_span, drawn - 4)
                )
                val = max(left_span, right_span) if is_max else min(left_span, right_span)
                ways_by_val[val] = ways_by_val.get(val, 0) + ways
    elif total_combos > 0:
        ways_by_val[0] = total_combos

    theo_probs = {
        m: (ways_by_val.get(m, 0) / total_combos if total_combos > 0 else 0.0)
        for m in range(min_possible, max_possible + 1)
    }
    expected_val = round(
        sum(m * theo_probs[m] for m in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in extrema:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(extrema)
    mid = total_draws // 2
    median_val = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_val = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_val), -v),
    )

    center = round(expected_val)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in extrema if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = extrema[-10:]

    key_name = 'max_flank' if is_max else 'min_flank'
    distribution = []
    for m in range(min_possible, max_possible + 1):
        emp_count = counts.get(m, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[m] * 100.0, 2)
        distribution.append({
            key_name: m,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    payload = {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_flank': min_possible,
        'max_possible_flank': max_possible,
        f'mean_{key_name}': round(sum(extrema) / total_draws, 4),
        f'expected_{key_name}': expected_val,
        f'median_{key_name}': median_val,
        f'mode_{key_name}': mode_val,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        f'recent_10_avg_{key_name}': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_left_flank': left_flanks[-1],
        'latest_right_flank': right_flanks[-1],
        f'latest_{key_name}': extrema[-1],
        'distribution': distribution,
    }

    if is_max:
        wide_threshold = max(min_possible, round(expected_val + margin))
        wide_draws = sum(1 for v in extrema if v >= wide_threshold)
        theo_wide = sum(theo_probs.get(v, 0.0) for v in range(wide_threshold, max_possible + 1))
        payload['wide_flank_threshold'] = wide_threshold
        payload['wide_flank_draws'] = wide_draws
        payload['wide_flank_pct'] = round((wide_draws / total_draws) * 100.0, 2)
        payload['theoretical_wide_flank_pct'] = round(theo_wide * 100.0, 2)
    else:
        tight_cluster_draws = sum(1 for v in extrema if v == 2)
        payload['tight_cluster_draws'] = tight_cluster_draws
        payload['tight_cluster_pct'] = round((tight_cluster_draws / total_draws) * 100.0, 2)
        payload['theoretical_tight_cluster_pct'] = round(theo_probs.get(2, 0.0) * 100.0, 2)

    return payload


def _compute_min_flank_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute minimum 2-step outer-flank span min(X_(3)-X_(1), X_(k)-X_(k-2)) vs exact odds."""
    return _compute_flank_extremum_stats(pool, drawn, draws, mode='min')


def _compute_max_flank_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute maximum 2-step outer-flank span max(X_(3)-X_(1), X_(k)-X_(k-2)) vs exact odds."""
    return _compute_flank_extremum_stats(pool, drawn, draws, mode='max')


def _compute_flank_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute 2-step outer-flank sum (X_(3)-X_(1)) + (X_(k)-X_(k-2)) vs exact closed-form odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    left_flanks = [0 if len(d) < 5 else d[2] - d[0] for d in draws]
    right_flanks = [0 if len(d) < 5 else d[-1] - d[-3] for d in draws]
    flank_sums = [lf + rf for lf, rf in zip(left_flanks, right_flanks)]

    valid_k = drawn >= 5 and pool >= drawn
    min_possible = 4 if valid_k else 0
    max_possible = pool - drawn + 4 if valid_k else 0

    ways_by_sum: dict[int, int] = {}
    if valid_k:
        for s in range(min_possible, max_possible + 1):
            ways_by_sum[s] = math.comb(s - 1, 3) * math.comb(pool - s, drawn - 4)
    elif total_combos > 0:
        ways_by_sum[0] = total_combos

    theo_probs = {
        s: (ways_by_sum.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }
    expected_sum = round(
        sum(s * theo_probs[s] for s in range(min_possible, max_possible + 1)), 4
    )

    counts: dict[int, int] = {}
    for val in flank_sums:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(flank_sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    center = round(expected_sum)
    margin = max(1, round((max_possible - min_possible) * 0.15))
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in flank_sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    recent = flank_sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'flank_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_flank_sum': round(sum(flank_sums) / total_draws, 4),
        'expected_flank_sum': expected_sum,
        'median_flank_sum': median_sum,
        'mode_flank_sum': mode_sum,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'recent_10_avg_flank_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_left_flank': left_flanks[-1],
        'latest_right_flank': right_flanks[-1],
        'latest_flank_sum': flank_sums[-1],
        'distribution': distribution,
    }


def _compute_gap_contrast_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute outer-vs-inner gap contrast ((X_(2)-X_(1))+(X_(k)-X_(k-1))) - ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    valid_k = drawn >= 5 and pool >= drawn

    outer_gaps = [0 if len(d) < 5 else (d[1] - d[0]) + (d[-1] - d[-2]) for d in draws]
    inner_gaps = [0 if len(d) < 5 else (d[2] - d[1]) + (d[-2] - d[-3]) for d in draws]
    contrasts = [o - i for o, i in zip(outer_gaps, inner_gaps)]

    max_span = pool - drawn if valid_k else 0
    min_possible = -max_span
    max_possible = max_span

    ways_by_contrast: dict[int, int] = {}
    if valid_k:
        for a_val in range(2, max_span + 3):
            max_b = max_span + 4 - a_val
            for b_val in range(2, max_b + 1):
                c_val = a_val - b_val
                ways_by_contrast[c_val] = ways_by_contrast.get(c_val, 0) + (
                    (a_val - 1) * (b_val - 1) * math.comb(pool - a_val - b_val, drawn - 4)
                )
    elif total_combos > 0:
        ways_by_contrast[0] = total_combos

    theo_probs = {
        c: (ways_by_contrast.get(c, 0) / total_combos if total_combos > 0 else 0.0)
        for c in range(min_possible, max_possible + 1)
    }
    expected_contrast = round(
        sum(c * theo_probs[c] for c in range(min_possible, max_possible + 1)), 4
    )
    theo_var = sum(((c - expected_contrast) ** 2) * theo_probs[c] for c in range(min_possible, max_possible + 1))
    theo_std = round(math.sqrt(max(0.0, theo_var)), 4)

    counts: dict[int, int] = {}
    for val in contrasts:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(contrasts)
    mid = total_draws // 2
    median_contrast = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_contrast = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v), -v),
    )

    margin = max(1, round((max_possible - min_possible) * 0.15)) if max_possible > 0 else 0
    band_low = max(min_possible, -margin)
    band_high = min(max_possible, margin)

    balanced_draws = sum(1 for v in contrasts if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    outer_heavy_draws = sum(1 for v in contrasts if v > 0)
    inner_heavy_draws = sum(1 for v in contrasts if v < 0)
    exact_zero_draws = sum(1 for v in contrasts if v == 0)

    chi_square = 0.0
    for c in range(min_possible, max_possible + 1):
        exp_cnt = theo_probs[c] * total_draws
        if exp_cnt > 0:
            chi_square += ((counts.get(c, 0) - exp_cnt) ** 2) / exp_cnt

    mean_contrast = sum(contrasts) / total_draws
    se_mean = (math.sqrt(max(0.0, theo_var)) / math.sqrt(total_draws)) if total_draws > 0 else 0.0
    z_score = round((mean_contrast - expected_contrast) / se_mean, 4) if se_mean > 0 else 0.0
    recent = contrasts[-10:]

    distribution = []
    for c in range(min_possible, max_possible + 1):
        emp_count = counts.get(c, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[c] * 100.0, 2)
        distribution.append({
            'gap_contrast': c,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_contrast': min_possible,
        'max_possible_contrast': max_possible,
        'mean_gap_contrast': round(mean_contrast, 4),
        'expected_gap_contrast': expected_contrast,
        'theoretical_std': theo_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'median_gap_contrast': median_contrast,
        'mode_gap_contrast': mode_contrast,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'outer_heavy_draws': outer_heavy_draws,
        'inner_heavy_draws': inner_heavy_draws,
        'exact_zero_draws': exact_zero_draws,
        'recent_10_avg_gap_contrast': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_outer_gap': outer_gaps[-1],
        'latest_inner_gap': inner_gaps[-1],
        'latest_gap_contrast': contrasts[-1],
        'distribution': distribution,
    }


def _compute_edge_gap_contrast_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute edge-vs-outer-gap contrast ((X_(1)-1)+(N-X_(k))) - ((X_(2)-X_(1))+(X_(k)-X_(k-1))) vs exact odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    valid_k = drawn >= 4 and pool >= drawn

    edge_margins = [0 if len(d) < 4 else (d[0] - 1) + (pool - d[-1]) for d in draws]
    outer_gaps = [0 if len(d) < 4 else (d[1] - d[0]) + (d[-1] - d[-2]) for d in draws]
    contrasts = [m - a for m, a in zip(edge_margins, outer_gaps)]

    max_budget = (pool - drawn + 2) if valid_k else 0
    min_possible = -max_budget if valid_k else 0
    max_possible = (pool - drawn - 2) if valid_k else 0

    ways_by_contrast: dict[int, int] = {}
    if valid_k:
        for m_val in range(0, pool - drawn + 1):
            max_a = max_budget - m_val
            for a_val in range(2, max_a + 1):
                e_val = m_val - a_val
                ways_by_contrast[e_val] = ways_by_contrast.get(e_val, 0) + (
                    (m_val + 1) * (a_val - 1) * math.comb(pool - 2 - m_val - a_val, drawn - 4)
                )
    elif total_combos > 0:
        ways_by_contrast[0] = total_combos

    theo_probs = {
        e: (ways_by_contrast.get(e, 0) / total_combos if total_combos > 0 else 0.0)
        for e in range(min_possible, max_possible + 1)
    }
    expected_contrast = round(
        sum(e * theo_probs[e] for e in range(min_possible, max_possible + 1)), 4
    )
    theo_var = sum(
        ((e - expected_contrast) ** 2) * theo_probs[e]
        for e in range(min_possible, max_possible + 1)
    )
    theo_std = round(math.sqrt(max(0.0, theo_var)), 4)

    counts: dict[int, int] = {}
    for val in contrasts:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(contrasts)
    mid = total_draws // 2
    median_contrast = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_contrast = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_contrast), -v),
    )

    center = round(expected_contrast)
    margin = max(1, round((max_possible - min_possible) * 0.15)) if max_possible > min_possible else 0
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in contrasts if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    margin_heavy_draws = sum(1 for v in contrasts if v > center)
    gap_heavy_draws = sum(1 for v in contrasts if v < center)
    exact_equilibrium_draws = sum(1 for v in contrasts if v == center)

    chi_square = 0.0
    for e in range(min_possible, max_possible + 1):
        exp_cnt = theo_probs[e] * total_draws
        if exp_cnt > 0:
            chi_square += ((counts.get(e, 0) - exp_cnt) ** 2) / exp_cnt

    mean_contrast = sum(contrasts) / total_draws
    se_mean = (math.sqrt(max(0.0, theo_var)) / math.sqrt(total_draws)) if total_draws > 0 else 0.0
    z_score = round((mean_contrast - expected_contrast) / se_mean, 4) if se_mean > 0 else 0.0
    recent = contrasts[-10:]

    distribution = []
    for e in range(min_possible, max_possible + 1):
        emp_count = counts.get(e, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[e] * 100.0, 2)
        distribution.append({
            'edge_gap_contrast': e,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_contrast': min_possible,
        'max_possible_contrast': max_possible,
        'mean_edge_gap_contrast': round(mean_contrast, 4),
        'expected_edge_gap_contrast': expected_contrast,
        'theoretical_std': theo_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'median_edge_gap_contrast': median_contrast,
        'mode_edge_gap_contrast': mode_contrast,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'margin_heavy_draws': margin_heavy_draws,
        'gap_heavy_draws': gap_heavy_draws,
        'exact_equilibrium_draws': exact_equilibrium_draws,
        'recent_10_avg_edge_gap_contrast': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_edge_margin': edge_margins[-1],
        'latest_outer_gap': outer_gaps[-1],
        'latest_edge_gap_contrast': contrasts[-1],
        'distribution': distribution,
    }


def _compute_margin_shoulder_contrast_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute margin-vs-shoulder-gap contrast ((X_(1)-1)+(N-X_(k))) - ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    valid_k = drawn >= 5 and pool >= drawn

    edge_margins = [0 if len(d) < 5 else (d[0] - 1) + (pool - d[-1]) for d in draws]
    shoulder_gaps = [0 if len(d) < 5 else (d[2] - d[1]) + (d[-2] - d[-3]) for d in draws]
    contrasts = [m - b for m, b in zip(edge_margins, shoulder_gaps)]

    max_budget = (pool - drawn + 2) if valid_k else 0
    min_possible = -max_budget if valid_k else 0
    max_possible = (pool - drawn - 2) if valid_k else 0

    ways_by_contrast: dict[int, int] = {}
    if valid_k:
        for m_val in range(0, pool - drawn + 1):
            max_b = max_budget - m_val
            for b_val in range(2, max_b + 1):
                d_val = m_val - b_val
                ways_by_contrast[d_val] = ways_by_contrast.get(d_val, 0) + (
                    (m_val + 1) * (b_val - 1) * math.comb(pool - 2 - m_val - b_val, drawn - 4)
                )
    elif total_combos > 0:
        ways_by_contrast[0] = total_combos

    theo_probs = {
        d: (ways_by_contrast.get(d, 0) / total_combos if total_combos > 0 else 0.0)
        for d in range(min_possible, max_possible + 1)
    }
    expected_contrast = round(
        sum(d * theo_probs[d] for d in range(min_possible, max_possible + 1)), 4
    )
    theo_var = sum(
        ((d - expected_contrast) ** 2) * theo_probs[d]
        for d in range(min_possible, max_possible + 1)
    )
    theo_std = round(math.sqrt(max(0.0, theo_var)), 4)

    counts: dict[int, int] = {}
    for val in contrasts:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(contrasts)
    mid = total_draws // 2
    median_contrast = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_contrast = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_contrast), -v),
    )

    center = round(expected_contrast)
    margin = max(1, round((max_possible - min_possible) * 0.15)) if max_possible > min_possible else 0
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in contrasts if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    margin_heavy_draws = sum(1 for v in contrasts if v > center)
    shoulder_heavy_draws = sum(1 for v in contrasts if v < center)
    exact_equilibrium_draws = sum(1 for v in contrasts if v == center)

    chi_square = 0.0
    for d in range(min_possible, max_possible + 1):
        exp_cnt = theo_probs[d] * total_draws
        if exp_cnt > 0:
            chi_square += ((counts.get(d, 0) - exp_cnt) ** 2) / exp_cnt

    mean_contrast = sum(contrasts) / total_draws
    se_mean = (math.sqrt(max(0.0, theo_var)) / math.sqrt(total_draws)) if total_draws > 0 else 0.0
    z_score = round((mean_contrast - expected_contrast) / se_mean, 4) if se_mean > 0 else 0.0
    recent = contrasts[-10:]

    distribution = []
    for d in range(min_possible, max_possible + 1):
        emp_count = counts.get(d, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[d] * 100.0, 2)
        distribution.append({
            'margin_shoulder_contrast': d,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_contrast': min_possible,
        'max_possible_contrast': max_possible,
        'mean_margin_shoulder_contrast': round(mean_contrast, 4),
        'expected_margin_shoulder_contrast': expected_contrast,
        'theoretical_std': theo_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'median_margin_shoulder_contrast': median_contrast,
        'mode_margin_shoulder_contrast': mode_contrast,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'margin_heavy_draws': margin_heavy_draws,
        'shoulder_heavy_draws': shoulder_heavy_draws,
        'exact_equilibrium_draws': exact_equilibrium_draws,
        'recent_10_avg_margin_shoulder_contrast': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_edge_margin': edge_margins[-1],
        'latest_shoulder_gap': shoulder_gaps[-1],
        'latest_margin_shoulder_contrast': contrasts[-1],
        'distribution': distribution,
    }


def _compute_margin_shoulder_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute combined margin + shoulder-gap sum ((X_(1)-1)+(N-X_(k))) + ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact Vandermonde odds."""
    total_draws = len(draws)
    total_combos = math.comb(pool, drawn) if pool >= drawn else 0
    valid_k = drawn >= 5 and pool >= drawn

    edge_margins = [0 if len(d) < 5 else (d[0] - 1) + (pool - d[-1]) for d in draws]
    shoulder_gaps = [0 if len(d) < 5 else (d[2] - d[1]) + (d[-2] - d[-3]) for d in draws]
    sums = [m + b for m, b in zip(edge_margins, shoulder_gaps)]

    min_possible = 2 if valid_k else 0
    max_possible = (pool - drawn + 2) if valid_k else 0

    ways_by_sum: dict[int, int] = {}
    if valid_k:
        for s_val in range(min_possible, max_possible + 1):
            ways_by_sum[s_val] = math.comb(s_val + 1, 3) * math.comb(pool - 2 - s_val, drawn - 4)
    elif total_combos > 0:
        ways_by_sum[0] = total_combos

    theo_probs = {
        s: (ways_by_sum.get(s, 0) / total_combos if total_combos > 0 else 0.0)
        for s in range(min_possible, max_possible + 1)
    }
    expected_sum = round(
        sum(s * theo_probs[s] for s in range(min_possible, max_possible + 1)), 4
    )
    theo_var = sum(
        ((s - expected_sum) ** 2) * theo_probs[s]
        for s in range(min_possible, max_possible + 1)
    )
    theo_std = round(math.sqrt(max(0.0, theo_var)), 4)

    counts: dict[int, int] = {}
    for val in sums:
        counts[val] = counts.get(val, 0) + 1

    sorted_vals = sorted(sums)
    mid = total_draws // 2
    median_sum = (
        float(sorted_vals[mid])
        if total_draws % 2 == 1
        else round((sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0, 2)
    )
    mode_sum = max(
        range(min_possible, max_possible + 1),
        key=lambda v: (counts.get(v, 0), -abs(v - expected_sum), -v),
    )

    center = round(expected_sum)
    margin = max(1, round((max_possible - min_possible) * 0.15)) if max_possible > min_possible else 0
    band_low = max(min_possible, center - margin)
    band_high = min(max_possible, center + margin)

    balanced_draws = sum(1 for v in sums if band_low <= v <= band_high)
    theo_balanced = sum(theo_probs.get(v, 0.0) for v in range(band_low, band_high + 1))
    wide_draws = sum(1 for v in sums if v > band_high)
    compact_draws = sum(1 for v in sums if v < band_low)

    chi_square = 0.0
    for s in range(min_possible, max_possible + 1):
        exp_cnt = theo_probs[s] * total_draws
        if exp_cnt > 0:
            chi_square += ((counts.get(s, 0) - exp_cnt) ** 2) / exp_cnt

    mean_sum = sum(sums) / total_draws
    se_mean = (math.sqrt(max(0.0, theo_var)) / math.sqrt(total_draws)) if total_draws > 0 else 0.0
    z_score = round((mean_sum - expected_sum) / se_mean, 4) if se_mean > 0 else 0.0
    recent = sums[-10:]

    distribution = []
    for s in range(min_possible, max_possible + 1):
        emp_count = counts.get(s, 0)
        emp_pct = round((emp_count / total_draws) * 100.0, 2)
        theo_pct = round(theo_probs[s] * 100.0, 2)
        distribution.append({
            'margin_shoulder_sum': s,
            'draws': emp_count,
            'share_pct': emp_pct,
            'theoretical_pct': theo_pct,
            'delta_pct': round(emp_pct - theo_pct, 2),
        })

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': min_possible,
        'max_possible_sum': max_possible,
        'mean_margin_shoulder_sum': round(mean_sum, 4),
        'expected_margin_shoulder_sum': expected_sum,
        'theoretical_std': theo_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'median_margin_shoulder_sum': median_sum,
        'mode_margin_shoulder_sum': mode_sum,
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_pct': round((balanced_draws / total_draws) * 100.0, 2),
        'theoretical_balanced_pct': round(theo_balanced * 100.0, 2),
        'wide_draws': wide_draws,
        'compact_draws': compact_draws,
        'recent_10_avg_margin_shoulder_sum': round(sum(recent) / len(recent), 4),
        'latest_draw': list(draws[-1]),
        'latest_edge_margin': edge_margins[-1],
        'latest_shoulder_gap': shoulder_gaps[-1],
        'latest_margin_shoulder_sum': sums[-1],
        'distribution': distribution,
    }


@app.route('/api/min-flank/<game_type>')
def get_min_flank(game_type):
    """Return minimum 2-step outer-flank span min(X_(3)-X_(1), X_(k)-X_(k-2)) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_min_flank_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


def _compute_edge_shoulder_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute exact combinatorial distribution and asymmetry statistics for (a_2 - 2) - (N - a_{k-1} - 1)."""
    d_min = -(pool - drawn)
    d_max = pool - drawn
    total_draws = len(draws)
    values = [int(d[1] + d[-2] - pool - 1) for d in draws]
    left_shoulders = [int(d[1] - 2) for d in draws]
    right_shoulders = [int(pool - d[-2] - 1) for d in draws]

    obs_counts: dict[int, int] = {}
    for val in values:
        obs_counts[val] = obs_counts.get(val, 0) + 1

    total_combos = math.comb(pool, drawn)
    pmf: dict[int, float] = {}
    if total_combos > 0 and drawn >= 4:
        for a2 in range(2, pool - drawn + 3):
            left_ways = a2 - 1
            for am2 in range(a2 + drawn - 3, pool):
                inner_ways = math.comb(am2 - a2 - 1, drawn - 4)
                right_ways = pool - am2
                ways = left_ways * inner_ways * right_ways
                diff_val = a2 + am2 - pool - 1
                pmf[diff_val] = pmf.get(diff_val, 0.0) + (ways / total_combos)

    expected_mean = round(sum(v * p for v, p in pmf.items()), 6)
    expected_var = sum(((v - expected_mean) ** 2) * p for v, p in pmf.items())
    expected_std = round(math.sqrt(max(expected_var, 0.0)), 4)

    expected_left_pct = round(sum(p for v, p in pmf.items() if v > 0) * 100.0, 4)
    expected_right_pct = round(sum(p for v, p in pmf.items() if v < 0) * 100.0, 4)
    expected_tie_pct = round(pmf.get(0, 0.0) * 100.0, 4)
    expected_balanced_pct = round(sum(p for v, p in pmf.items() if abs(v) <= 3) * 100.0, 4)

    left_heavy_draws = sum(1 for v in values if v > 0)
    right_heavy_draws = sum(1 for v in values if v < 0)
    tie_draws = sum(1 for v in values if v == 0)
    balanced_draws = sum(1 for v in values if abs(v) <= 3)

    chi_square = 0.0
    distribution = []
    for v in range(d_min, d_max + 1):
        obs = obs_counts.get(v, 0)
        theo_prob = pmf.get(v, 0.0)
        exp_count = total_draws * theo_prob
        if exp_count > 0:
            chi_square += ((obs - exp_count) ** 2) / exp_count
        obs_pct = (obs / total_draws * 100.0) if total_draws > 0 else 0.0
        theo_pct = theo_prob * 100.0
        distribution.append({
            'asymmetry': v,
            'draws': obs,
            'observed_pct': round(obs_pct, 4),
            'theoretical_pct': round(theo_pct, 4),
            'delta_pct': round(obs_pct - theo_pct, 4),
            'expected_draws': round(exp_count, 2),
        })

    sorted_vals = sorted(values)
    mid = total_draws // 2
    if total_draws == 0:
        median_val = 0.0
    elif total_draws % 2 == 1:
        median_val = float(sorted_vals[mid])
    else:
        median_val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

    obs_mean = (sum(values) / total_draws) if total_draws > 0 else 0.0
    z_score = 0.0
    if total_draws > 0 and expected_std > 0:
        z_score = round((obs_mean - expected_mean) / (expected_std / math.sqrt(total_draws)), 4)

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_asymmetry': d_min,
        'max_possible_asymmetry': d_max,
        'mean_asymmetry': round(obs_mean, 4),
        'median_asymmetry': round(median_val, 4),
        'expected_asymmetry': round(expected_mean, 4),
        'expected_std': expected_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'left_heavy_draws': left_heavy_draws,
        'right_heavy_draws': right_heavy_draws,
        'tie_draws': tie_draws,
        'balanced_draws': balanced_draws,
        'left_heavy_pct': round((left_heavy_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'right_heavy_pct': round((right_heavy_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'tie_pct': round((tie_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'balanced_rate_pct': round((balanced_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'expected_left_heavy_pct': expected_left_pct,
        'expected_right_heavy_pct': expected_right_pct,
        'expected_tie_pct': expected_tie_pct,
        'expected_balanced_rate_pct': expected_balanced_pct,
        'latest_draw': draws[-1],
        'latest_left_edge_shoulder': left_shoulders[-1],
        'latest_right_edge_shoulder': right_shoulders[-1],
        'latest_asymmetry': values[-1],
        'recent_asymmetries': values[-12:],
        'distribution': distribution,
    }


def _compute_edge_shoulder_sum_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute exact Vandermonde combinatorial distribution and statistics for (a_2 - 2) + (N - a_{k-1} - 1)."""
    s_min = 0
    s_max = max(0, pool - drawn)
    total_draws = len(draws)
    values = [int((d[1] - 2) + (pool - d[-2] - 1)) for d in draws]
    left_shoulders = [int(d[1] - 2) for d in draws]
    right_shoulders = [int(pool - d[-2] - 1) for d in draws]

    obs_counts: dict[int, int] = {}
    for val in values:
        obs_counts[val] = obs_counts.get(val, 0) + 1

    total_combos = math.comb(pool, drawn)
    pmf: dict[int, float] = {}
    if total_combos > 0 and drawn >= 4:
        for s in range(s_min, s_max + 1):
            rem = pool - 4 - s
            ways = math.comb(rem, drawn - 4) * math.comb(s + 3, 3) if rem >= drawn - 4 else 0
            pmf[s] = ways / total_combos

    expected_mean = round(4.0 * (pool - drawn) / (drawn + 1), 4)
    expected_var = sum(((s - expected_mean) ** 2) * p for s, p in pmf.items())
    expected_std = round(math.sqrt(max(expected_var, 0.0)), 4)

    band_low = math.floor(expected_mean - 3.0)
    band_high = math.ceil(expected_mean + 3.0)
    expected_balanced_pct = round(
        sum(p for s, p in pmf.items() if band_low <= s <= band_high) * 100.0,
        4,
    )
    balanced_draws = sum(1 for v in values if band_low <= v <= band_high)

    chi_square = 0.0
    distribution = []
    for s in range(s_min, s_max + 1):
        obs = obs_counts.get(s, 0)
        theo_prob = pmf.get(s, 0.0)
        exp_count = total_draws * theo_prob
        if exp_count > 0:
            chi_square += ((obs - exp_count) ** 2) / exp_count
        obs_pct = (obs / total_draws * 100.0) if total_draws > 0 else 0.0
        theo_pct = theo_prob * 100.0
        distribution.append({
            'edge_shoulder_sum': s,
            'draws': obs,
            'observed_pct': round(obs_pct, 4),
            'theoretical_pct': round(theo_pct, 4),
            'delta_pct': round(obs_pct - theo_pct, 4),
            'expected_draws': round(exp_count, 2),
        })

    sorted_vals = sorted(values)
    mid = total_draws // 2
    if total_draws == 0:
        median_val = 0.0
    elif total_draws % 2 == 1:
        median_val = float(sorted_vals[mid])
    else:
        median_val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

    obs_mean = (sum(values) / total_draws) if total_draws > 0 else 0.0
    z_score = 0.0
    if total_draws > 0 and expected_std > 0:
        z_score = round((obs_mean - expected_mean) / (expected_std / math.sqrt(total_draws)), 4)

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_sum': s_min,
        'max_possible_sum': s_max,
        'mean_edge_shoulder_sum': round(obs_mean, 4),
        'median_edge_shoulder_sum': round(median_val, 4),
        'expected_edge_shoulder_sum': expected_mean,
        'expected_std': expected_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_rate_pct': round((balanced_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'expected_balanced_rate_pct': expected_balanced_pct,
        'latest_draw': draws[-1],
        'latest_left_edge_shoulder': left_shoulders[-1],
        'latest_right_edge_shoulder': right_shoulders[-1],
        'latest_edge_shoulder_sum': values[-1],
        'recent_edge_shoulder_sums': values[-12:],
        'distribution': distribution,
    }


def _min_edge_shoulder_counts(pool: int, drawn: int) -> dict[int, int]:
    """Compute exact combinatorial draw counts for min(a_2 - 2, N - a_{k-1} - 1)."""
    max_sum = max(0, pool - drawn)
    max_m = max_sum // 2
    if drawn < 4 or math.comb(pool, drawn) <= 0:
        return {}
    counts: dict[int, int] = {}
    for m in range(max_m + 1):
        rem_diag = pool - 4 - 2 * m
        count = (m + 1) ** 2 * math.comb(rem_diag, drawn - 4) if rem_diag >= drawn - 4 else 0
        for r in range(m + 1, max_sum - m + 1):
            rem = pool - 4 - m - r
            if rem >= drawn - 4:
                count += 2 * (m + 1) * (r + 1) * math.comb(rem, drawn - 4)
        counts[m] = count
    return counts


def _compute_min_edge_shoulder_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute exact combinatorial distribution and statistics for min(a_2 - 2, N - a_{k-1} - 1)."""
    m_min = 0
    m_max = max(0, (pool - drawn) // 2)
    total_draws = len(draws)
    left_shoulders = [int(d[1] - 2) for d in draws]
    right_shoulders = [int(pool - d[-2] - 1) for d in draws]
    values = [min(l_val, r_val) for l_val, r_val in zip(left_shoulders, right_shoulders)]

    obs_counts: dict[int, int] = {}
    for val in values:
        obs_counts[val] = obs_counts.get(val, 0) + 1

    total_combos = math.comb(pool, drawn)
    raw_counts = _min_edge_shoulder_counts(pool, drawn)
    pmf = {m: raw_counts.get(m, 0) / total_combos for m in range(m_min, m_max + 1)} if total_combos > 0 else {}

    expected_mean = round(sum(m * p for m, p in pmf.items()), 4)
    expected_var = sum(((m - expected_mean) ** 2) * p for m, p in pmf.items())
    expected_std = round(math.sqrt(max(expected_var, 0.0)), 4)

    band_low = m_min
    band_high = max(m_min, math.floor(expected_mean))
    expected_tight_pct = round(
        sum(p for m, p in pmf.items() if band_low <= m <= band_high) * 100.0,
        4,
    )
    tight_draws = sum(1 for v in values if band_low <= v <= band_high)

    chi_square = 0.0
    distribution = []
    for m in range(m_min, m_max + 1):
        obs = obs_counts.get(m, 0)
        theo_prob = pmf.get(m, 0.0)
        exp_count = total_draws * theo_prob
        if exp_count > 0:
            chi_square += ((obs - exp_count) ** 2) / exp_count
        obs_pct = (obs / total_draws * 100.0) if total_draws > 0 else 0.0
        theo_pct = theo_prob * 100.0
        distribution.append({
            'min_edge_shoulder': m,
            'draws': obs,
            'observed_pct': round(obs_pct, 4),
            'theoretical_pct': round(theo_pct, 4),
            'delta_pct': round(obs_pct - theo_pct, 4),
            'expected_draws': round(exp_count, 2),
        })

    sorted_vals = sorted(values)
    mid = total_draws // 2
    if total_draws == 0:
        median_val = 0.0
    elif total_draws % 2 == 1:
        median_val = float(sorted_vals[mid])
    else:
        median_val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

    obs_mean = (sum(values) / total_draws) if total_draws > 0 else 0.0
    z_score = 0.0
    if total_draws > 0 and expected_std > 0:
        z_score = round((obs_mean - expected_mean) / (expected_std / math.sqrt(total_draws)), 4)

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_value': m_min,
        'max_possible_value': m_max,
        'mean_min_edge_shoulder': round(obs_mean, 4),
        'median_min_edge_shoulder': round(median_val, 4),
        'expected_min_edge_shoulder': expected_mean,
        'expected_std': expected_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'tight_band': [band_low, band_high],
        'tight_draws': tight_draws,
        'tight_rate_pct': round((tight_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'expected_tight_rate_pct': expected_tight_pct,
        'latest_draw': draws[-1],
        'latest_left_edge_shoulder': left_shoulders[-1],
        'latest_right_edge_shoulder': right_shoulders[-1],
        'latest_min_edge_shoulder': values[-1],
        'recent_min_edge_shoulders': values[-12:],
        'distribution': distribution,
    }


def _max_edge_shoulder_counts(pool: int, drawn: int) -> dict[int, int]:
    """Compute exact combinatorial draw counts for max(a_2 - 2, N - a_{k-1} - 1)."""
    max_sum = max(0, pool - drawn)
    if drawn < 4 or math.comb(pool, drawn) <= 0:
        return {}
    counts: dict[int, int] = {}
    for m in range(max_sum + 1):
        count = 0
        if 2 * m <= max_sum:
            count += (m + 1) ** 2 * math.comb(pool - 4 - 2 * m, drawn - 4)
        upper_r = min(m - 1, max_sum - m)
        for r in range(0, upper_r + 1):
            count += 2 * (m + 1) * (r + 1) * math.comb(pool - 4 - m - r, drawn - 4)
        counts[m] = count
    return counts


def _compute_max_edge_shoulder_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute exact combinatorial distribution and statistics for max(a_2 - 2, N - a_{k-1} - 1)."""
    m_min = 0
    m_max = max(0, pool - drawn)
    total_draws = len(draws)
    left_shoulders = [int(d[1] - 2) for d in draws]
    right_shoulders = [int(pool - d[-2] - 1) for d in draws]
    values = [max(l_val, r_val) for l_val, r_val in zip(left_shoulders, right_shoulders)]

    obs_counts: dict[int, int] = {}
    for val in values:
        obs_counts[val] = obs_counts.get(val, 0) + 1

    total_combos = math.comb(pool, drawn)
    raw_counts = _max_edge_shoulder_counts(pool, drawn)
    pmf = {m: raw_counts.get(m, 0) / total_combos for m in range(m_min, m_max + 1)} if total_combos > 0 else {}

    expected_mean = round(sum(m * p for m, p in pmf.items()), 4)
    expected_var = sum(((m - expected_mean) ** 2) * p for m, p in pmf.items())
    expected_std = round(math.sqrt(max(expected_var, 0.0)), 4)

    band_low = math.floor(expected_mean)
    band_high = m_max
    expected_wide_pct = round(
        sum(p for m, p in pmf.items() if band_low <= m <= band_high) * 100.0,
        4,
    )
    wide_draws = sum(1 for v in values if band_low <= v <= band_high)

    chi_square = 0.0
    distribution = []
    for m in range(m_min, m_max + 1):
        obs = obs_counts.get(m, 0)
        theo_prob = pmf.get(m, 0.0)
        exp_count = total_draws * theo_prob
        if exp_count > 0:
            chi_square += ((obs - exp_count) ** 2) / exp_count
        obs_pct = (obs / total_draws * 100.0) if total_draws > 0 else 0.0
        theo_pct = theo_prob * 100.0
        distribution.append({
            'max_edge_shoulder': m,
            'draws': obs,
            'observed_pct': round(obs_pct, 4),
            'theoretical_pct': round(theo_pct, 4),
            'delta_pct': round(obs_pct - theo_pct, 4),
            'expected_draws': round(exp_count, 2),
        })

    sorted_vals = sorted(values)
    mid = total_draws // 2
    if total_draws == 0:
        median_val = 0.0
    elif total_draws % 2 == 1:
        median_val = float(sorted_vals[mid])
    else:
        median_val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

    obs_mean = (sum(values) / total_draws) if total_draws > 0 else 0.0
    z_score = 0.0
    if total_draws > 0 and expected_std > 0:
        z_score = round((obs_mean - expected_mean) / (expected_std / math.sqrt(total_draws)), 4)

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_value': m_min,
        'max_possible_value': m_max,
        'mean_max_edge_shoulder': round(obs_mean, 4),
        'median_max_edge_shoulder': round(median_val, 4),
        'expected_max_edge_shoulder': expected_mean,
        'expected_std': expected_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'wide_band': [band_low, band_high],
        'wide_draws': wide_draws,
        'wide_rate_pct': round((wide_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'expected_wide_rate_pct': expected_wide_pct,
        'latest_draw': draws[-1],
        'latest_left_edge_shoulder': left_shoulders[-1],
        'latest_right_edge_shoulder': right_shoulders[-1],
        'latest_max_edge_shoulder': values[-1],
        'recent_max_edge_shoulders': values[-12:],
        'distribution': distribution,
    }


def _edge_shoulder_abs_asymmetry_counts(pool: int, drawn: int) -> dict[int, int]:
    """Compute exact combinatorial draw counts for |(a_2 - 2) - (N - a_{k-1} - 1)|."""
    max_sum = max(0, pool - drawn)
    if drawn < 4 or math.comb(pool, drawn) <= 0:
        return {}
    counts: dict[int, int] = {}
    for d in range(max_sum + 1):
        count = 0
        max_r = (max_sum - d) // 2
        mult = 1 if d == 0 else 2
        for r in range(max_r + 1):
            l = r + d
            count += mult * (l + 1) * (r + 1) * math.comb(pool - 4 - l - r, drawn - 4)
        counts[d] = count
    return counts


def _compute_edge_shoulder_abs_asymmetry_stats(pool: int, drawn: int, draws: list[list[int]]) -> dict:
    """Compute exact combinatorial distribution and statistics for |(a_2 - 2) - (N - a_{k-1} - 1)|."""
    d_min = 0
    d_max = max(0, pool - drawn)
    total_draws = len(draws)
    left_shoulders = [int(d[1] - 2) for d in draws]
    right_shoulders = [int(pool - d[-2] - 1) for d in draws]
    values = [abs(l_val - r_val) for l_val, r_val in zip(left_shoulders, right_shoulders)]

    obs_counts: dict[int, int] = {}
    for val in values:
        obs_counts[val] = obs_counts.get(val, 0) + 1

    total_combos = math.comb(pool, drawn)
    raw_counts = _edge_shoulder_abs_asymmetry_counts(pool, drawn)
    pmf = {d: raw_counts.get(d, 0) / total_combos for d in range(d_min, d_max + 1)} if total_combos > 0 else {}

    expected_mean = round(sum(d * p for d, p in pmf.items()), 4)
    expected_var = sum(((d - expected_mean) ** 2) * p for d, p in pmf.items())
    expected_std = round(math.sqrt(max(expected_var, 0.0)), 4)

    band_low = 0
    band_high = min(d_max, math.ceil(expected_mean))
    expected_balanced_pct = round(
        sum(p for d, p in pmf.items() if band_low <= d <= band_high) * 100.0,
        4,
    )
    balanced_draws = sum(1 for v in values if band_low <= v <= band_high)

    chi_square = 0.0
    distribution = []
    for d in range(d_min, d_max + 1):
        obs = obs_counts.get(d, 0)
        theo_prob = pmf.get(d, 0.0)
        exp_count = total_draws * theo_prob
        if exp_count > 0:
            chi_square += ((obs - exp_count) ** 2) / exp_count
        obs_pct = (obs / total_draws * 100.0) if total_draws > 0 else 0.0
        theo_pct = theo_prob * 100.0
        distribution.append({
            'edge_shoulder_abs_asymmetry': d,
            'draws': obs,
            'observed_pct': round(obs_pct, 4),
            'theoretical_pct': round(theo_pct, 4),
            'delta_pct': round(obs_pct - theo_pct, 4),
            'expected_draws': round(exp_count, 2),
        })

    sorted_vals = sorted(values)
    mid = total_draws // 2
    if total_draws == 0:
        median_val = 0.0
    elif total_draws % 2 == 1:
        median_val = float(sorted_vals[mid])
    else:
        median_val = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0

    obs_mean = (sum(values) / total_draws) if total_draws > 0 else 0.0
    z_score = 0.0
    if total_draws > 0 and expected_std > 0:
        z_score = round((obs_mean - expected_mean) / (expected_std / math.sqrt(total_draws)), 4)

    return {
        'total_draws': total_draws,
        'pool_size': pool,
        'numbers_drawn': drawn,
        'min_possible_value': d_min,
        'max_possible_value': d_max,
        'mean_edge_shoulder_abs_asymmetry': round(obs_mean, 4),
        'median_edge_shoulder_abs_asymmetry': round(median_val, 4),
        'expected_edge_shoulder_abs_asymmetry': expected_mean,
        'expected_std': expected_std,
        'z_score': z_score,
        'chi_square': round(chi_square, 4),
        'balanced_band': [band_low, band_high],
        'balanced_draws': balanced_draws,
        'balanced_rate_pct': round((balanced_draws / total_draws * 100.0) if total_draws > 0 else 0.0, 2),
        'expected_balanced_rate_pct': expected_balanced_pct,
        'latest_draw': draws[-1],
        'latest_left_edge_shoulder': left_shoulders[-1],
        'latest_right_edge_shoulder': right_shoulders[-1],
        'latest_edge_shoulder_abs_asymmetry': values[-1],
        'recent_edge_shoulder_abs_asymmetries': values[-12:],
        'distribution': distribution,
    }


@app.route('/api/max-flank/<game_type>')
def get_max_flank(game_type):
    """Return maximum 2-step outer-flank span max(X_(3)-X_(1), X_(k)-X_(k-2)) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_max_flank_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/flank-sum/<game_type>')
def get_flank_sum(game_type):
    """Return 2-step outer-flank sum (X_(3)-X_(1)) + (X_(k)-X_(k-2)) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_flank_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/gap-contrast/<game_type>')
def get_gap_contrast(game_type):
    """Return outer-vs-inner gap contrast ((X_(2)-X_(1))+(X_(k)-X_(k-1))) - ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_gap_contrast_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/edge-gap-contrast/<game_type>')
def get_edge_gap_contrast(game_type):
    """Return edge-vs-outer-gap contrast ((X_(1)-1)+(N-X_(k))) - ((X_(2)-X_(1))+(X_(k)-X_(k-1))) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_edge_gap_contrast_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/margin-shoulder-contrast/<game_type>')
def get_margin_shoulder_contrast(game_type):
    """Return margin-vs-shoulder-gap contrast ((X_(1)-1)+(N-X_(k))) - ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_margin_shoulder_contrast_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/margin-shoulder-sum/<game_type>')
def get_margin_shoulder_sum(game_type):
    """Return combined margin + shoulder-gap sum ((X_(1)-1)+(N-X_(k))) + ((X_(3)-X_(2))+(X_(k-1)-X_(k-2))) vs exact Vandermonde odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_margin_shoulder_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/edge-shoulder-asymmetry/<game_type>')
def get_edge_shoulder_asymmetry(game_type):
    """Return left-vs-right outer edge+shoulder asymmetry (a_2 - 2) - (N - a_{k-1} - 1) vs exact symmetric odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_edge_shoulder_asymmetry_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/edge-shoulder-sum/<game_type>')
def get_edge_shoulder_sum(game_type):
    """Return combined left+right outer edge+shoulder span (a_2 - 2) + (N - a_{k-1} - 1) vs exact Vandermonde odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_edge_shoulder_sum_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/min-edge-shoulder/<game_type>')
def get_min_edge_shoulder(game_type):
    """Return exact minimum outer edge+shoulder span min(a_2 - 2, N - a_{k-1} - 1) distribution vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_min_edge_shoulder_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/max-edge-shoulder/<game_type>')
def get_max_edge_shoulder(game_type):
    """Return exact maximum outer edge+shoulder span max(a_2 - 2, N - a_{k-1} - 1) distribution vs exact combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_max_edge_shoulder_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/edge-shoulder-abs-asymmetry/<game_type>')
def get_edge_shoulder_abs_asymmetry(game_type):
    """Return exact outer edge+shoulder absolute asymmetry |(a_2 - 2) - (N - a_{k-1} - 1)| vs combinatorial odds."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    limit, limit_err = _parse_limit_param(request.args.get('limit'), maximum=5000)
    if limit_err is not None:
        return limit_err

    pool, drawn, draws = _load_valid_sorted_draws(game_type, limit)
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    payload = _compute_edge_shoulder_abs_asymmetry_stats(pool, drawn, draws)
    payload['game_type'] = game_type
    payload['limit'] = limit
    payload['generated_at'] = datetime.now().isoformat()
    return jsonify(payload)


@app.route('/api/summary')
def get_summary():
    """Return lightweight per-game dataset counts, latest draws, and minimum-jackpot economics."""
    games_summary = {}
    for game_type, cfg in GAME_CONFIG.items():
        raw = load_data(f'{game_type}.json')
        records = raw.get('draws', []) if isinstance(raw, dict) else (raw or [])
        latest = None
        if records and isinstance(records[-1], dict):
            last_row = records[-1]
            latest = {
                'id': last_row.get('id'),
                'date': last_row.get('date'),
                'numbers': last_row.get('numbers'),
            }
        games_summary[game_type] = {
            'name': cfg['name'],
            'draws': len(records),
            'latest': latest,
        }

    economics_min = {}
    for game_type in sorted(RISK_GAME_TYPES):
        jp = float(GAMES[game_type]['min_jackpot'])
        ev = ticket_value(game_type, jackpot=jp)
        economics_min[game_type] = {
            'jackpot_vnd': jp,
            'expected_value': ev['expected_value'],
            'return_ratio': ev['return_ratio'],
            'break_even_jackpot': break_even_jackpot(game_type),
        }

    return jsonify({
        'games': games_summary,
        'artifacts': {
            'predictions': os.path.exists(os.path.join(DATA_DIR, 'predictions.json')),
            'economics': os.path.exists(os.path.join(DATA_DIR, 'economics.json')),
        },
        'economics_min_jackpot': economics_min,
        'generated_at': datetime.now().isoformat(),
    })


if __name__ == '__main__':
    print("\n" + "=" * 60)
    print("  VIETLOTT AI PREDICTOR SERVER")
    print("=" * 60)

    # Auto-collect data if not exists
    if not os.path.exists(os.path.join(DATA_DIR, 'power655.json')):
        print("\nFirst run - collecting data...")
        collect_all_data()

    # Auto-train if predictions don't exist
    if not os.path.exists(os.path.join(DATA_DIR, 'predictions.json')):
        print("\nTraining AI models...")
        from ai_engine import train_and_predict_all
        train_and_predict_all()

    print("\n🚀 Server starting at http://localhost:5000")
    print("=" * 60 + "\n")

    app.run(host='0.0.0.0', port=5000, debug=False)
