"""Kelly criterion sizing and Monte Carlo bankroll ruin simulation for Vietlott games. Pure stdlib."""

import bisect
import math
import random
from statistics import median

from ticket_economics import (
    GAMES,
    TICKET_PRICE,
    _jackpot_tiers,
    expected_jackpot_share,
    net_prize,
    tier_probabilities,
)


def _outcome_distribution(
    game_type: str,
    jackpot: float,
    jackpot2: float | None = None,
    tickets_sold: float | None = None,
) -> list[tuple[float, float]]:
    """Return [(probability, net_after_tax_payout), ...] including the zero-prize tail."""
    if game_type not in GAMES:
        raise ValueError(f'No prize model for {game_type}')
    g = GAMES[game_type]
    probs = tier_probabilities(game_type)
    prizes = {**g['fixed'], **_jackpot_tiers(game_type, jackpot, jackpot2)}

    outcomes: list[tuple[float, float]] = []
    prize_prob_sum = 0.0
    for tier, prob in probs.items():
        share = 1.0
        if tier.startswith('jackpot') and tickets_sold:
            share = expected_jackpot_share(tickets_sold * prob)
        payout = float(net_prize(prizes[tier] * share))
        outcomes.append((prob, payout))
        prize_prob_sum += prob

    loss_prob = max(0.0, 1.0 - prize_prob_sum)
    outcomes.append((loss_prob, 0.0))
    return outcomes


def kelly_fraction(
    game_type: str,
    jackpot: int | float,
    jackpot2: int | float | None = None,
    tickets_sold: float | None = None,
) -> float:
    """Optimal Kelly stake fraction in [0.0, 1.0] maximizing E[log(bankroll)].

    Returns 0.0 whenever expected after-tax return does not exceed ticket price.
    """
    if jackpot < 0:
        raise ValueError('jackpot must be non-negative')
    outcomes = _outcome_distribution(game_type, jackpot, jackpot2, tickets_sold)
    returns = [(prob, (payout - TICKET_PRICE) / TICKET_PRICE) for prob, payout in outcomes]
    expected_r = math.fsum(prob * r for prob, r in returns)
    if expected_r <= 0.0:
        return 0.0

    def growth_derivative(frac: float) -> float:
        return math.fsum(prob * r / (1.0 + frac * r) for prob, r in returns)

    lo = 0.0
    hi = 1.0 - 1e-12
    if growth_derivative(hi) >= 0.0:
        return hi
    for _ in range(90):
        mid = 0.5 * (lo + hi)
        if growth_derivative(mid) > 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = q * (len(sorted_vals) - 1)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return float(sorted_vals[lo])
    frac = idx - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def simulate_bankroll_ruin(
    game_type: str,
    budget_vnd: int,
    draws: int = 100,
    tickets_per_draw: int = 1,
    jackpot: int | None = None,
    trials: int = 2000,
    seed: int = 42,
) -> dict:
    """Deterministic Monte Carlo simulation of repeated play against exact tier odds."""
    if game_type not in GAMES:
        raise ValueError(f'No prize model for {game_type}')
    if budget_vnd <= 0 or draws <= 0 or tickets_per_draw <= 0 or trials <= 0:
        raise ValueError('budget_vnd, draws, tickets_per_draw, and trials must be positive')

    if jackpot is None:
        default_jp = GAMES[game_type]['min_jackpot']
        if default_jp is None:
            raise ValueError(f'jackpot is required for {game_type}')
        jackpot = int(default_jp)

    # Sort descending by payout so exact rare prize checks stay accurate near 0..1.
    outcomes = sorted(_outcome_distribution(game_type, jackpot), key=lambda item: item[1], reverse=True)
    cum_probs: list[float] = []
    payouts: list[float] = []
    acc = 0.0
    for prob, payout in outcomes:
        acc += prob
        cum_probs.append(acc)
        payouts.append(payout)
    cum_probs[-1] = 1.0

    rng = random.Random(seed)
    stake_per_draw = TICKET_PRICE * tickets_per_draw
    finals: list[float] = []
    staked_totals: list[int] = []
    loss_count = 0
    ruin_count = 0

    for _ in range(trials):
        bankroll = float(budget_vnd)
        staked = 0
        for _ in range(draws):
            if bankroll < stake_per_draw:
                ruin_count += 1
                break
            bankroll -= stake_per_draw
            staked += stake_per_draw
            for _ in range(tickets_per_draw):
                pos = bisect.bisect_left(cum_probs, rng.random())
                bankroll += payouts[pos]
        if bankroll < budget_vnd:
            loss_count += 1
        finals.append(bankroll)
        staked_totals.append(staked)

    finals.sort()
    return {
        'budget_vnd': budget_vnd,
        'draws': draws,
        'tickets_per_draw': tickets_per_draw,
        'total_staked_vnd': round(math.fsum(staked_totals) / trials),
        'median_final_vnd': round(median(finals)),
        'p05_final_vnd': round(_quantile(finals, 0.05)),
        'p95_final_vnd': round(_quantile(finals, 0.95)),
        'mean_final_vnd': round(math.fsum(finals) / trials),
        'prob_net_loss': round(loss_count / trials, 4),
        'prob_ruin': round(ruin_count / trials, 4),
    }
