"""
Vietlott Predictor - Flask API Server
"""
from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS
import csv
import io
import json
import os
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
from model_evaluation import GAME_SPECS, evaluate_game, skill_test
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


@app.route('/api/history/<game_type>')
def get_history(game_type):
    """Get historical draw data"""
    if err := _validate_game_type(game_type):
        return err
    try:
        page = max(1, int(request.args.get('page', 1)))
        per_page = min(100, max(1, int(request.args.get('per_page', 20))))
    except ValueError:
        return jsonify({'error': 'Invalid pagination parameters'}), 400

    data = load_data(f'{game_type}.json')
    if data:
        # Reverse to show newest first
        data_reversed = list(reversed(data))
        start = (page - 1) * per_page
        end = start + per_page

        return jsonify({
            'data': data_reversed[start:end],
            'total': len(data),
            'page': page,
            'per_page': per_page,
            'total_pages': (len(data) + per_page - 1) // per_page
        })

    return jsonify({'error': 'No data available'}), 404


@app.route('/api/history/<game_type>/export')
def export_history_csv(game_type):
    """Download historical draw data as RFC-4180 CSV (newest draw first)."""
    if err := _validate_game_type(game_type):
        return err

    limit = None
    raw_limit = request.args.get('limit')
    if raw_limit is not None:
        try:
            limit = int(raw_limit)
        except ValueError:
            return jsonify({'error': 'Invalid limit parameter (1-5000)'}), 400
        if limit < 1 or limit > 5000:
            return jsonify({'error': 'Invalid limit parameter (1-5000)'}), 400

    data = load_data(f'{game_type}.json')
    if not data:
        return jsonify({'error': 'No data available'}), 404

    draws = list(reversed(data))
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
        from ai_engine import StatisticalPredictor
        from scraper import GAME_CONFIG
        cfg = GAME_CONFIG.get(game_type, {})
        max_num = cfg.get('max_number', 55)
        predictor = StatisticalPredictor(max_num)
        draws = [item['numbers'] for item in data if isinstance(item.get('numbers'), list)]
        analysis = predictor.analyze(draws)
        return jsonify(analysis)

    return jsonify({'error': 'No data available'}), 404


@app.route('/api/quick-predict/<game_type>', methods=['POST'])
def quick_predict(game_type):
    """Generate a quick new prediction without full retraining"""
    if err := _validate_game_type(game_type):
        return err
    try:
        from ai_engine import EnsemblePredictor
        ensemble = EnsemblePredictor(game_type)
        draws = ensemble.load_data()

        if not draws:
            return jsonify({'error': 'No data available'}), 404

        # Use statistical predictor for quick prediction
        predictions = ensemble.stat_predictor.predict(draws, ensemble.pick_count, 5)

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


def _parse_ticket_numbers(game_type: str) -> tuple[list[int] | None, tuple | None]:
    spec = GAME_SPECS[game_type]
    raw_nums = None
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
    if len(parsed) != pick or len(set(parsed)) != pick:
        return None, (jsonify({'error': f'{game_type} requires {pick} distinct numbers'}), 400)
    if any(n < 1 or n > pool for n in parsed):
        return None, (jsonify({'error': f'{game_type} numbers must be within 1..{pool}'}), 400)
    return sorted(parsed), None


@app.route('/api/backtest-ticket/<game_type>', methods=['GET', 'POST'])
def backtest_ticket(game_type):
    """Score a candidate ticket against historical draws with prize P/L and z-test stats."""
    if err := _validate_game_type(game_type, set(PRIZE_TABLE)):
        return err

    ticket, err_resp = _parse_ticket_numbers(game_type)
    if err_resp is not None:
        return err_resp

    spec = GAME_SPECS[game_type]
    drawn, pool, pick = spec['drawn'], spec['pool'], spec['pick']
    draws = [d[:drawn] for d in _extract_draw_numbers(load_data(f'{game_type}.json')) if len(d) >= drawn]
    if not draws:
        return jsonify({'error': f'No draw history available for {game_type}'}), 404

    matches = [count_matches(ticket, d, is_digit=False) for d in draws]
    prizes = [lookup_prize(game_type, m) for m in matches]
    distribution: dict[str, int] = {}
    for m in matches:
        key = str(m)
        distribution[key] = distribution.get(key, 0) + 1

    return jsonify({
        'game_type': game_type,
        'ticket': ticket,
        'draws_tested': len(draws),
        'summary': summarize(prizes, matches),
        'skill_test': skill_test(matches, pool, drawn, pick),
        'match_distribution': distribution,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/gaps/<game_type>')
def get_number_gaps(game_type):
    """Return per-ball frequency and draw-gap (overdue) statistics using stdlib only."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    spec = GAME_SPECS[game_type]
    pool, drawn = spec['pool'], spec['drawn']
    draws = [d[:drawn] for d in _extract_draw_numbers(load_data(f'{game_type}.json')) if len(d) >= drawn]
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
        'total_draws': total_draws,
        'most_overdue': sorted(stats, key=lambda r: (-r['gap_draws'], r['number']))[:10],
        'most_frequent': sorted(stats, key=lambda r: (-r['count'], r['number']))[:10],
        'least_frequent': sorted(stats, key=lambda r: (r['count'], r['number']))[:10],
        'numbers': stats,
        'generated_at': datetime.now().isoformat(),
    })


@app.route('/api/pairs/<game_type>')
def get_pairs(game_type):
    """Return top co-occurring number pairs and triplets for a lottery game."""
    if err := _validate_game_type(game_type, set(GAME_SPECS)):
        return err

    top_raw = request.args.get('top', '15')
    try:
        top = int(top_raw)
    except ValueError:
        return jsonify({'error': f'Invalid top parameter: {top_raw}'}), 400
    if top < 1:
        return jsonify({'error': 'top must be at least 1'}), 400
    top = min(50, top)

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
        'total_draws': total_draws,
        'expected_pair_pct': expected_pair_pct,
        'top_pairs': top_pairs,
        'top_triplets': top_triplets,
        'generated_at': datetime.now().isoformat(),
    })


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
