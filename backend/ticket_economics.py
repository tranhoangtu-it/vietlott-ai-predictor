"""
Ticket economics for Vietlott jackpot games - exact tier probabilities, personal
income tax, jackpot sharing and expected value per ticket. Pure stdlib.

Prize values follow the official tables on vietlott.vn (fixed tiers); jackpot
values are passed in from live data (see vietlott_prize_scraper.py).
"""
import math

TICKET_PRICE = 10_000  # VND
TAX_FREE_THRESHOLD = 10_000_000  # VND; PIT is 10% of the part above this per prize
TAX_RATE = 0.10

# sales_tier: the most common prize tier, whose published winner count gives the best
# estimate of tickets sold. special_pool: separate drum for the special number (5/35).
GAMES = {
    'mega645': {
        'name': 'Mega 6/45', 'pool': 45, 'pick': 6, 'bonus': False, 'sales_tier': 'third',
        'min_jackpot': 12_000_000_000,
        'fixed': {'first': 10_000_000, 'second': 300_000, 'third': 30_000},
    },
    'power655': {
        'name': 'Power 6/55', 'pool': 55, 'pick': 6, 'bonus': True, 'sales_tier': 'third',
        'min_jackpot': 30_000_000_000, 'min_jackpot2': 3_000_000_000,
        'fixed': {'first': 40_000_000, 'second': 500_000, 'third': 50_000},
    },
    'power535': {
        'name': 'Lotto 5/35', 'pool': 35, 'pick': 5, 'bonus': False, 'special_pool': 12,
        'sales_tier': 'consolation', 'min_jackpot': None,  # minimum not published on the result page
        'fixed': {'first': 10_000_000, 'second': 5_000_000, 'third': 500_000,
                  'fourth': 100_000, 'fifth': 30_000, 'consolation': 10_000},
    },
}


def _game(game_type: str) -> dict:
    if game_type not in GAMES:
        raise ValueError(f'No prize model for {game_type}')
    return GAMES[game_type]


def tier_probabilities(game_type: str) -> dict:
    """Exact probability of each prize tier for one ticket.
    Power 6/55: Jackpot 2 = 5 main numbers + the ticket's 6th number equals the
    bonus ball, drawn uniformly from the 49 remaining numbers."""
    g = _game(game_type)
    pool, pick = g['pool'], g['pick']
    total = math.comb(pool, pick)

    def exactly(k: int) -> float:
        return math.comb(pick, k) * math.comb(pool - pick, pick - k) / total

    if 'special_pool' in g:
        # Lotto 5/35: special number from its own drum; tiers by (main matches, special hit)
        s = 1 / g['special_pool']
        return {
            'jackpot': exactly(5) * s, 'first': exactly(5) * (1 - s),
            'second': exactly(4) * s, 'third': exactly(4) * (1 - s),
            'fourth': exactly(3) * s, 'fifth': exactly(3) * (1 - s),
            'consolation': sum(exactly(k) for k in range(3)) * s,
        }

    probs = {'jackpot': exactly(6), 'first': exactly(5), 'second': exactly(4), 'third': exactly(3)}
    if g['bonus']:
        probs['jackpot2'] = pick / total
        probs['first'] -= probs['jackpot2']
    return probs


def net_prize(amount: float) -> float:
    """Prize after 10% personal income tax on the part above 10 million VND."""
    if amount <= TAX_FREE_THRESHOLD:
        return amount
    return amount - TAX_RATE * (amount - TAX_FREE_THRESHOLD)


def estimate_tickets_sold(game_type: str, sales_tier_winners: int) -> float:
    """Tickets in a draw, inferred from the published winner count of the game's most
    common tier (common enough that winners/probability is a tight estimate)."""
    return sales_tier_winners / tier_probabilities(game_type)[_game(game_type)['sales_tier']]


def expected_jackpot_share(expected_co_winners: float) -> float:
    """E[1 / (1 + X)] for X ~ Poisson(lambda) other winners: the expected fraction
    of a pari-mutuel jackpot you keep, given that you won it."""
    if expected_co_winners <= 0:
        return 1.0
    return (1 - math.exp(-expected_co_winners)) / expected_co_winners


def _jackpot_tiers(game_type: str, jackpot: float, jackpot2: float | None) -> dict:
    g = _game(game_type)
    tiers = {'jackpot': jackpot}
    if g['bonus']:
        tiers['jackpot2'] = jackpot2 if jackpot2 is not None else g['min_jackpot2']
    return tiers


def ticket_value(game_type: str, jackpot: float, jackpot2: float | None = None,
                 tickets_sold: float | None = None) -> dict:
    """Expected after-tax return of one ticket. Jackpots are split with expected
    co-winners when tickets_sold is known; fixed tiers are never split."""
    g = _game(game_type)
    probs = tier_probabilities(game_type)
    prizes = {**g['fixed'], **_jackpot_tiers(game_type, jackpot, jackpot2)}

    tiers = []
    expected_return = 0.0
    for tier, p in probs.items():
        share = 1.0
        if tier.startswith('jackpot') and tickets_sold:
            share = expected_jackpot_share(tickets_sold * p)
        value = net_prize(prizes[tier] * share)
        expected_return += p * value
        tiers.append({'tier': tier, 'probability': p, 'one_in': round(1 / p),
                      'prize': prizes[tier], 'expected_share': round(share, 4),
                      'net_prize': round(value), 'ev_contribution': p * value})

    return {
        'game_type': game_type,
        'ticket_price': TICKET_PRICE,
        'expected_return': expected_return,
        'expected_value': expected_return - TICKET_PRICE,
        'return_ratio': expected_return / TICKET_PRICE,
        'p_any_prize': sum(probs.values()),
        'tiers': tiers,
    }


def break_even_jackpot(game_type: str, jackpot2: float | None = None,
                       tickets_sold: float | None = None) -> float:
    """Jackpot 1 size at which a ticket's after-tax EV is zero, holding sales fixed.
    (In practice sales rise with the jackpot, so the real threshold is higher.)"""
    base = ticket_value(game_type, jackpot=0, jackpot2=jackpot2, tickets_sold=tickets_sold)
    rest = base['expected_return']  # everything except jackpot 1 (its net_prize(0) is 0)
    p = tier_probabilities(game_type)['jackpot']
    share = expected_jackpot_share(tickets_sold * p) if tickets_sold else 1.0
    # net_prize(J*share) = 0.9 * J * share + 1e6 above the tax-free threshold
    needed_net = (TICKET_PRICE - rest) / p
    return (needed_net - TAX_RATE * TAX_FREE_THRESHOLD) / ((1 - TAX_RATE) * share)
