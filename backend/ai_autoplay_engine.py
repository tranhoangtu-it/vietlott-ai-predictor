"""
AI Autoplay Engine - Backtests AI predictions against real Vietlott lottery data.
Reuses StatisticalPredictor / DigitPredictor from ai_engine and data helpers from scraper.
Every draw is also scored for a seeded random ticket so the AI result can be
compared against pure chance.
"""
import os
import random
import sys

# Allow sibling-module imports when run directly
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scraper import load_data, DATA_DIR, GAME_CONFIG, save_data
from ai_engine import StatisticalPredictor, DigitPredictor
from backtest_scoring import PRIZE_TABLE, TICKET_PRICE, count_matches, lookup_prize, random_pick, summarize


def generate_autoplay(game_type: str, n_plays: int = 200) -> dict | None:
    """
    Backtest AI predictions for a single game type against historical draws.

    Returns a result dict (suitable for JSON serialisation) or None when
    there are insufficient draws.
    """
    if game_type not in PRIZE_TABLE:
        print(f"  [{game_type}] no verified match-count prize table, not backtested")
        return None
    draws = load_data(f"{game_type}.json")
    if not draws or len(draws) < 50:
        print(f"  [{game_type}] insufficient data ({len(draws) if draws else 0} draws, need 50)")
        return None

    cfg = GAME_CONFIG[game_type]
    is_digit = cfg.get('digit_game', False)
    max_num = cfg['max_number']
    # Keno: player picks 10 numbers; house draws 20
    pick_count = 10 if game_type == 'keno' else cfg['pick_count']
    strategy_label = 'Digit Pattern AI' if is_digit else 'Statistical AI (Hot/Cold/Overdue)'

    start_idx = max(30, len(draws) - n_plays)
    plays = []
    cumulative_profit = 0
    # Seeded per game so the baseline is reproducible across builds
    rng = random.Random(f'{game_type}-baseline')
    baseline_prizes, baseline_matches = [], []

    for i in range(start_idx, len(draws)):
        history = draws[:i]
        actual = draws[i]
        actual_nums = actual.get('numbers', [])

        # Build history of numbers only (list of lists/strings)
        history_nums = [d['numbers'] for d in history]

        # Generate one prediction using historical data
        try:
            if is_digit:
                pred = DigitPredictor(max_num, pick_count).predict(history_nums, n_predictions=1)[0]
            else:
                pred = StatisticalPredictor(max_num).predict(history_nums, pick_count, n_predictions=1)[0]
        except Exception as exc:
            print(f"  [{game_type}] prediction error at draw {i}: {exc}")
            pred = {'numbers': []}

        ai_numbers = pred.get('numbers', [])
        matches = count_matches(ai_numbers, actual_nums, is_digit)
        prize = lookup_prize(game_type, matches)
        cost = TICKET_PRICE
        cumulative_profit += prize - cost

        random_numbers = random_pick(rng, max_num, pick_count, is_digit)
        random_matches = count_matches(random_numbers, actual_nums, is_digit)
        baseline_matches.append(random_matches)
        baseline_prizes.append(lookup_prize(game_type, random_matches))

        plays.append({
            'draw_id': actual.get('draw_id', ''),
            'date': actual.get('date', ''),
            'ai_numbers': ai_numbers,
            'actual_numbers': actual_nums,
            'actual_power': actual.get('power', None),
            'matches': matches,
            'prize': prize,
            'cost': cost,
            'cumulative_profit': cumulative_profit,
        })

    ai_summary = summarize([p['prize'] for p in plays], [p['matches'] for p in plays])

    return {
        'game_type': game_type,
        'strategy': strategy_label,
        'ticket_price': TICKET_PRICE,
        **ai_summary,
        'baseline': {'strategy': 'Random pick', **summarize(baseline_prizes, baseline_matches)},
        'plays': plays,
    }


def generate_all_autoplay(n_plays: int = 200) -> dict:
    """
    Run backtesting for every configured game type, save results to JSON,
    and return a summary dict keyed by game_type.
    """
    results = {}
    for game_type in GAME_CONFIG:
        print(f"Running autoplay backtest: {game_type} ...")
        result = generate_autoplay(game_type, n_plays=n_plays)
        if result is None:
            print(f"  [{game_type}] skipped.")
            continue
        save_data(result, f"{game_type}_autoplay.json")
        # Store summary without per-play list to keep memory lean
        results[game_type] = {k: v for k, v in result.items() if k != 'plays'}
        print(
            f"  [{game_type}] done: {result['total_plays']} plays, "
            f"ROI={result['roi']}% (random {result['baseline']['roi']}%), "
            f"win_rate={result['win_rate']}%"
        )
    return results


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description='Vietlott AI Autoplay Backtester')
    parser.add_argument('--game', default='all', help='Game type or "all"')
    parser.add_argument('--plays', type=int, default=200, help='Number of plays to backtest')
    args = parser.parse_args()

    if args.game == 'all':
        summary = generate_all_autoplay(n_plays=args.plays)
        print("\nSummary:")
        for gt, r in summary.items():
            print(f"  {gt}: ROI={r['roi']}%, win_rate={r['win_rate']}%, best_match={r['best_match']}")
    else:
        res = generate_autoplay(args.game, n_plays=args.plays)
        if res:
            print(f"Result: {res['total_plays']} plays, ROI={res['roi']}%, win_rate={res['win_rate']}%")
