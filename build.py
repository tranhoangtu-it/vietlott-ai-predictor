#!/usr/bin/env python3
"""
Build script: Generates static site with pre-computed predictions for all Vietlott games.
"""
import json, os, shutil, sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'backend'))
from scraper import collect_all_data, load_data, save_data, DATA_DIR, GAME_CONFIG
from ai_engine import train_and_predict_all
from ai_autoplay_engine import generate_all_autoplay
from model_evaluation import chi_square_uniformity, evaluate_all
from fixed_odds_economics import (bingo18_bets, bingo18_realized, keno_level10_value,
                                  max3d_realized, max3d_value)
from bankroll_risk import kelly_fraction, simulate_bankroll_ruin
from ticket_economics import GAMES, break_even_jackpot, estimate_tickets_sold, ticket_value
from vietlott_prize_scraper import fetch_latest_prizes

BUILD_DIR = os.path.join(os.path.dirname(__file__), 'dist')
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), 'frontend')


def write_economics():
    """Live jackpots + winner counts from vietlott.vn → per-ticket EV and break-even jackpot.
    Falls back to minimum jackpots (no sharing estimate) when the site is unreachable."""
    games = {}
    for game_type, g in GAMES.items():
        live = fetch_latest_prizes(game_type)
        if live:
            tiers = live['tiers']
            jackpot = tiers['jackpot']['prize']
            jackpot2 = tiers.get('jackpot2', {}).get('prize')
            tickets = estimate_tickets_sold(game_type, tiers[g['sales_tier']]['winners'])
        elif g['min_jackpot'] is None:
            print(f"  [{game_type}] no live prizes and no published minimum jackpot, skipped")
            continue
        else:
            jackpot, jackpot2, tickets = g['min_jackpot'], g.get('min_jackpot2'), None
        games[game_type] = {
            'name': g['name'], 'live': bool(live), 'draw_id': live['draw_id'] if live else None,
            'jackpot': jackpot, 'jackpot2': jackpot2, 'tickets_sold': tickets,
            'value': ticket_value(game_type, jackpot, jackpot2, tickets),
            'break_even_jackpot': break_even_jackpot(game_type, jackpot2, tickets),
            'kelly_fraction': kelly_fraction(game_type, jackpot, jackpot2, tickets),
            'bankroll_100_draws': simulate_bankroll_ruin(
                game_type, budget_vnd=1_000_000, draws=100, jackpot=jackpot, seed=42
            ),
        }
        v = games[game_type]['value']
        print(f"  [{game_type}] jackpot={jackpot:,} EV/ticket={v['expected_value']:,.0f} "
              f"return={v['return_ratio']:.1%} live={bool(live)}")
    save_data({'generated_at': datetime.now().isoformat(), 'games': games,
               'fixed_odds': fixed_odds_report()}, 'economics.json')


def fixed_odds_report():
    """Exact returns of fixed-prize games, checked against what real draws actually paid."""
    report = {'keno': {'name': 'Keno bậc 10', **keno_level10_value()}}

    bingo = [r['numbers'] for r in load_data('bingo18.json') or [] if len(r.get('numbers', [])) >= 3]
    if bingo:
        realized = {b['bet']: b['realized_return'] for b in bingo18_realized(bingo)}
        report['bingo18'] = {
            'name': 'Bingo18', 'draws': len(bingo), 'dice_fairness': chi_square_uniformity(bingo, 6),
            'bets': [{**b, 'realized_return': realized[b['bet']]} for b in bingo18_bets()],
        }

    max3d = [r['all_prizes'] for r in load_data('max3d.json') or [] if isinstance(r.get('all_prizes'), dict)]
    if max3d:
        report['max3d'] = {'name': 'Max 3D', **max3d_value(), 'realized': max3d_realized(max3d)}
    return report


def build():
    print("=" * 60)
    print("  VIETLOTT AI PREDICTOR - STATIC BUILD")
    print("=" * 60)

    print("\n[1/7] Collecting data...")
    collect_all_data()

    print("\n[2/7] Training AI models & generating predictions...")
    train_and_predict_all()

    print("\n[3/7] Generating AI Auto-Play backtests...")
    generate_all_autoplay(n_plays=200)

    print("\n[4/7] Walk-forward evaluation of every strategy on real draws...")
    evaluate_all(include_ml=os.environ.get('EVAL_ML', '1') == '1')

    print("\n[5/7] Live prizes & ticket economics...")
    write_economics()

    print("\n[6/7] Preparing static data...")
    os.makedirs(BUILD_DIR, exist_ok=True)
    data_out = os.path.join(BUILD_DIR, 'data')
    os.makedirs(data_out, exist_ok=True)

    # Copy predictions
    for fname in ['predictions.json', 'game_config.json', 'economics.json']:
        src = os.path.join(DATA_DIR, fname)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(data_out, fname))

    # Per-game files (trim large datasets for static site performance)
    MAX_HISTORY = 1000
    for game_type in GAME_CONFIG:
        gd = load_data(f'{game_type}.json')
        if gd:
            history = list(reversed(gd))[:MAX_HISTORY]
            with open(os.path.join(data_out, f'{game_type}_history.json'), 'w', encoding='utf-8') as f:
                json.dump(history, f, ensure_ascii=False)
        for suffix in ['_analysis.json', '_autoplay.json', '_evaluation.json']:
            fpath = os.path.join(DATA_DIR, f'{game_type}{suffix}')
            if os.path.exists(fpath):
                shutil.copy2(fpath, os.path.join(data_out, f'{game_type}{suffix}'))

    # Copy frontend
    print("\n[7/7] Building static site...")
    for item in os.listdir(FRONTEND_DIR):
        src = os.path.join(FRONTEND_DIR, item)
        dst = os.path.join(BUILD_DIR, item)
        if os.path.isfile(src):
            shutil.copy2(src, dst)
        elif os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)

    # Marker file for static hosting (no Jekyll processing)
    with open(os.path.join(BUILD_DIR, '.nojekyll'), 'w'):
        pass

    total_files = sum(len(f) for _, _, f in os.walk(BUILD_DIR))
    print(f"\n{'=' * 60}")
    print(f"  BUILD COMPLETE! ({total_files} files in dist/)")
    print(f"{'=' * 60}")


if __name__ == '__main__':
    build()
