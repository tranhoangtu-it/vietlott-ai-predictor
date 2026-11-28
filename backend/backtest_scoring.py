"""
Backtest scoring helpers - prize lookup, match counting, random-pick baseline
and P/L summary. Pure stdlib so it can be tested without the ML stack.
"""
import random

# ---------------------------------------------------------------------------
# Prize table (VND) keyed by match count - official vietlott.vn values.
# Jackpot tiers use the minimum jackpot. Keno is the level-10 table (the AI
# picks 10 numbers). Max 3D/3D+ and Bingo18 are not "count the matches" games,
# so they have no entry here; see fixed_odds_economics.py for their real odds.
# Power 5/35's prize table is not verified, so it is not backtested either.
# ---------------------------------------------------------------------------
PRIZE_TABLE = {
    'power655': {6: 30_000_000_000, 5: 40_000_000, 4: 500_000, 3: 50_000},
    'mega645':  {6: 12_000_000_000, 5: 10_000_000, 4: 300_000, 3: 30_000},
    'keno':     {10: 2_000_000_000, 9: 150_000_000, 8: 8_000_000, 7: 710_000,
                 6: 80_000, 5: 20_000, 0: 10_000},
}

TICKET_PRICE = 10_000  # VND per play


def lookup_prize(game_type: str, matches: int) -> int:
    """Return prize amount for given match count; 0 if no prize."""
    return PRIZE_TABLE.get(game_type, {}).get(matches, 0)


def count_matches(predicted: list, actual: list, is_digit: bool) -> int:
    """Digit games: each predicted number found in the draw counts.
    Regular games: size of the set intersection."""
    if is_digit:
        actual_set = set(actual)
        return sum(1 for n in predicted if n in actual_set)
    return len(set(predicted) & set(actual))


def random_pick(rng: random.Random, max_number: int, pick_count: int, is_digit: bool) -> list:
    """Uniform random ticket in the same number space the AI predictors use:
    zero-padded digit strings for digit games, unique sorted 1..max_number otherwise."""
    if is_digit:
        width = len(str(max_number))
        return [f'{rng.randint(0, max_number):0{width}d}' for _ in range(pick_count)]
    return sorted(rng.sample(range(1, max_number + 1), pick_count))


def summarize(prizes: list, matches: list) -> dict:
    """P/L summary for a sequence of plays (one ticket per play)."""
    total_plays = len(prizes)
    total_spent = total_plays * TICKET_PRICE
    total_won = sum(prizes)
    profit = total_won - total_spent
    wins = sum(1 for p in prizes if p > 0)
    return {
        'total_plays': total_plays,
        'total_spent': total_spent,
        'total_won': total_won,
        'profit': profit,
        'roi': round(profit / total_spent * 100, 2) if total_spent else 0.0,
        'win_rate': round(wins / total_plays * 100, 2) if total_plays else 0.0,
        'best_match': max(matches, default=0),
    }
