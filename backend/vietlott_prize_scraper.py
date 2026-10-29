"""
Live prize scraper - reads the latest jackpot values and winner counts per tier
from the official vietlott.vn result pages (server-rendered HTML).
"""
import re

import requests
from bs4 import BeautifulSoup

RESULT_URLS = {
    'power655': 'https://vietlott.vn/vi/trung-thuong/ket-qua-trung-thuong/655',
    'mega645': 'https://vietlott.vn/vi/trung-thuong/ket-qua-trung-thuong/645',
    'power535': 'https://vietlott.vn/vi/trung-thuong/ket-qua-trung-thuong/535',
}

# Tier labels as printed on vietlott.vn → keys used by ticket_economics
TIER_LABELS = {
    'Jackpot': 'jackpot', 'Jackpot 1': 'jackpot', 'Jackpot 2': 'jackpot2', 'Giải Độc Đắc': 'jackpot',
    'Giải Nhất': 'first', 'Giải Nhì': 'second', 'Giải Ba': 'third',
    'Giải Tư': 'fourth', 'Giải Năm': 'fifth', 'Giải Khuyến Khích': 'consolation',
}

HEADERS = {'User-Agent': 'Mozilla/5.0 (vietlott-ai-predictor; educational research)'}


def _to_int(text: str) -> int:
    """'33.944.640.150' → 33944640150"""
    digits = re.sub(r'\D', '', text)
    return int(digits) if digits else 0


def parse_prize_page(html: str) -> dict:
    """Extract {draw_id, tiers: {tier: {winners, prize}}} from a result page."""
    soup = BeautifulSoup(html, 'html.parser')
    tiers = {}
    for row in soup.select('tr'):
        cells = [td.get_text(' ', strip=True) for td in row.find_all('td')]
        if len(cells) == 4 and cells[0] in TIER_LABELS:
            tiers[TIER_LABELS[cells[0]]] = {'winners': _to_int(cells[2]), 'prize': _to_int(cells[3])}

    draw_id = None
    match = re.search(r'Kỳ quay thưởng\s*#?(\d+)', soup.get_text(' ', strip=True))
    if match:
        draw_id = match.group(1)
    return {'draw_id': draw_id, 'tiers': tiers}


def fetch_latest_prizes(game_type: str, timeout: int = 20) -> dict | None:
    """Fetch and parse the latest result page; None if unreachable or unparseable."""
    try:
        resp = requests.get(RESULT_URLS[game_type], headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f'  [{game_type}] prize page fetch failed: {exc}')
        return None
    parsed = parse_prize_page(resp.text)
    if 'jackpot' not in parsed['tiers'] or 'third' not in parsed['tiers']:
        print(f'  [{game_type}] prize table not found on page')
        return None
    return parsed
