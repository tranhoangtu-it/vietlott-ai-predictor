"""
Fixed-prize games (Bingo18, Max 3D, Keno level 10) - exact expected return per
10,000 VND bet from the official prize tables on vietlott.vn, plus the return a
bettor would actually have realized over the real draw history. Pure stdlib.
"""
import math
from itertools import product

STAKE = 10_000  # VND per bet

# ---------------------------------------------------------------------------
# Bingo18: three fair dice (1-6)
# ---------------------------------------------------------------------------
BINGO18_SUM_PRIZES = {
    3: 1_200_000, 4: 400_000, 5: 200_000, 6: 120_000, 7: 80_000, 8: 55_000, 9: 47_000, 10: 44_000,
    11: 44_000, 12: 47_000, 13: 55_000, 14: 80_000, 15: 120_000, 16: 200_000, 17: 400_000, 18: 1_200_000,
}
BINGO18_SINGLE_PRIZES = {1: 12_000, 2: 20_000, 3: 30_000}  # by how many dice show the chosen face


def _bingo18_payouts(dice: tuple, face: int) -> dict:
    """Payout of every bet type for one roll; face-based bets use `face`."""
    count, total = dice.count(face), sum(dice)
    payouts = {
        'single': BINGO18_SINGLE_PRIZES.get(count, 0),
        'double': 75_000 if count >= 2 else 0,
        'triple': 1_200_000 if count == 3 else 0,
        'any_triple': 200_000 if len(set(dice)) == 1 else 0,
        'small': 15_000 if total <= 9 else 0,
        'draw': 20_000 if total in (10, 11) else 0,
        'big': 15_000 if total >= 12 else 0,
    }
    payouts.update({f'sum_{s}': prize if total == s else 0 for s, prize in BINGO18_SUM_PRIZES.items()})
    return payouts


BINGO18_LABELS = {
    'single': 'Chọn 1 số (trả theo số lần xuất hiện)', 'double': 'Chọn 2 số trùng', 'triple': 'Chọn 3 số trùng',
    'any_triple': 'Ba số trùng bất kỳ', 'small': 'Nhỏ (tổng 3–9)', 'draw': 'Hòa (tổng 10–11)', 'big': 'Lớn (tổng 12–18)',
    **{f'sum_{s}': f'Tổng = {s}' for s in BINGO18_SUM_PRIZES},
}


def bingo18_bets() -> list:
    """Exact win probability and expected return of every bet over all 216 outcomes."""
    outcomes = list(product(range(1, 7), repeat=3))
    rolls = [_bingo18_payouts(d, face=1) for d in outcomes]  # faces are symmetric
    bets = []
    for key, label in BINGO18_LABELS.items():
        paid = [r[key] for r in rolls]
        expected = sum(paid) / len(outcomes)
        bets.append({'bet': key, 'label': label, 'p_win': sum(1 for p in paid if p) / len(outcomes),
                     'expected_return': expected, 'return_ratio': expected / STAKE})
    return bets


def bingo18_realized(draws: list) -> list:
    """Return actually realized by betting each bet type on every real draw
    (face bets averaged over all six faces)."""
    totals = dict.fromkeys(BINGO18_LABELS, 0.0)
    for dice in draws:
        dice = tuple(dice[:3])
        per_face = [_bingo18_payouts(dice, face) for face in range(1, 7)]
        for key in totals:
            totals[key] += sum(p[key] for p in per_face) / 6
    n = len(draws)
    return [{'bet': key, 'realized_return': totals[key] / n / STAKE if n else 0.0} for key in BINGO18_LABELS]


# ---------------------------------------------------------------------------
# Max 3D: one 3-digit set in exact order; 2/4/6/8 sets drawn per tier
# ---------------------------------------------------------------------------
MAX3D_TIERS = {  # data key → (sets drawn, prize)
    'Giải Đặc biệt': (2, 1_000_000), 'Giải Nhất': (4, 350_000),
    'Giải Nhì': (6, 210_000), 'Giải ba': (8, 100_000),
}


def max3d_value() -> dict:
    """Expected return assuming each drawn set is uniform on 000-999 and independent."""
    tiers = []
    expected = 0.0
    for tier, (k, prize) in MAX3D_TIERS.items():
        p = 1 - (999 / 1000) ** k
        expected += p * prize
        tiers.append({'tier': tier, 'sets_drawn': k, 'prize': prize, 'p_win': p})
    return {'expected_return': expected, 'return_ratio': expected / STAKE, 'tiers': tiers}


def max3d_realized(prize_draws: list) -> dict:
    """Realized return of holding every one of the 1000 sets on every real draw:
    each distinct winning set in a tier pays that tier's prize once."""
    paid = 0
    for result in prize_draws:
        for tier, (_, prize) in MAX3D_TIERS.items():
            paid += prize * len(set(result.get(tier, [])))
    cost = 1000 * STAKE * len(prize_draws)
    return {'draws': len(prize_draws), 'realized_return': paid / cost if cost else 0.0}


# ---------------------------------------------------------------------------
# Keno level 10: pick 10 of 80, 20 drawn
# ---------------------------------------------------------------------------
KENO_LEVEL10_PRIZES = {10: 2_000_000_000, 9: 150_000_000, 8: 8_000_000, 7: 710_000,
                       6: 80_000, 5: 20_000, 0: 10_000}


def keno_level10_value() -> dict:
    """Exact expected return of a level-10 Keno ticket (ignores the 10-billion
    per-draw payout cap, so this is an upper bound)."""
    total = math.comb(80, 10)
    tiers, expected = [], 0.0
    for k, prize in sorted(KENO_LEVEL10_PRIZES.items(), reverse=True):
        p = math.comb(20, k) * math.comb(60, 10 - k) / total
        expected += p * prize
        tiers.append({'matches': k, 'prize': prize, 'p_win': p, 'one_in': round(1 / p)})
    return {'expected_return': expected, 'return_ratio': expected / STAKE, 'tiers': tiers}
