# vietlott-ai-predictor

[![CI](https://github.com/tranhoangtu-it/vietlott-ai-predictor/actions/workflows/build-deploy.yml/badge.svg)](https://github.com/tranhoangtu-it/vietlott-ai-predictor/actions/workflows/build-deploy.yml)
[![Release](https://img.shields.io/github/v/release/tranhoangtu-it/vietlott-ai-predictor?color=f5a623)](https://github.com/tranhoangtu-it/vietlott-ai-predictor/releases)
![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000?style=flat-square&logo=flask&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-blue?style=flat-square)

Machine learning application for analyzing Vietlott lottery patterns using LSTM neural networks, Random Forest, and statistical modeling — with an honest backtest showing how the models actually perform against real draws.

<p align="center">
  <img src="assets/quickstart-demo.svg" alt="Vietlott AI Predictor Walk-Forward Evaluation &amp; Ticket Economics" width="820" />
</p>

**Live demo:** https://vietlott-ai.pages.dev (updated twice daily)

## Features

- LSTM neural network for sequence prediction
- Random Forest ensemble model
- Statistical frequency analysis
- AI Auto-Play backtest: simulated plays scored against real draw results, side by side with a random-pick baseline
- Walk-forward evaluation of every strategy (incl. LSTM and Random Forest) on real draws, with z-tests against chance and an out-of-sample check
- Ticket economics from live vietlott.vn jackpots: expected value per ticket after tax and jackpot sharing, break-even jackpot
- Bankroll & Kelly-criterion risk modeling: exact optimal Kelly stake fraction and deterministic Monte Carlo bankroll ruin quantiles (`backend/bankroll_risk.py`)
- Interactive historical ticket backtester in the Insights tab (`frontend/insights-tab.js`) & `GET /api/backtest-ticket/<game_type>` / `GET /api/summary` APIs
- Static web dashboard, auto-rebuilt twice daily via GitHub Actions

Supported games: Power 6/55, Mega 6/45, Power 5/35, Max 3D, Max 3D+, Keno, Bingo18.

## Tech Stack

- **ML**: PyTorch, scikit-learn, NumPy, pandas
- **Backend**: Python Flask (dev server), static build for production
- **Frontend**: Vanilla JS dashboard
- **Data**: [vietvudanh/vietlott-data](https://github.com/vietvudanh/vietlott-data)
- **Hosting**: Cloudflare Pages

## Getting Started

```bash
pip install -r requirements.txt
python backend/app.py      # dev server at http://localhost:5000
python build.py            # full pipeline → static site in dist/
python -m unittest discover tests
```

### API Endpoints (`backend/app.py`)

| Endpoint | Description |
|---|---|
| `GET /api/status` | System readiness & dataset availability |
| `GET /api/predictions/<game_type>` | Latest model predictions (`power655`, `mega645`, `max3d`) |
| `GET /api/history/<game_type>` | Paginated draw history (`page`, `per_page`) |
| `GET /api/history/<game_type>/export` | Download draw history as RFC-4180 CSV (`limit` optional, newest first) |
| `GET /api/analysis/<game_type>` | Statistical distribution & frequency metrics |
| `GET /api/economics` | After-tax expected value (`ticket_value`) & `kelly_fraction` |
| `GET /api/bankroll-risk/<game_type>` | Monte Carlo bankroll ruin quantiles (`power655`, `mega645`) |
| `GET /api/fixed-odds` | Exact theoretical & realized returns for Bingo18, Max 3D, and Keno level 10 |
| `GET /api/evaluation/<game_type>` | Walk-forward strategy comparison & randomness chi-square/repeat diagnostics |
| `GET`/`POST /api/backtest-ticket/<game_type>` | Score a custom ticket across real draw history with P/L & hypergeometric z-test |
| `GET /api/gaps/<game_type>` | Per-number frequency & overdue draw-gap analytics (`?limit=` supported) |
| `GET /api/pairs/<game_type>` | Co-occurring number pairs/triplets with `lift_ratio` (`?top=`, `?limit=`) |
| `GET /api/positions/<game_type>` | Sorted-slot quantiles (`p10`/`p50`/`p90`) & last-digit distribution |
| `GET /api/deltas/<game_type>` | Adjacent sorted-ball delta gaps & prime-count distribution (`?limit=`) |
| `GET /api/modulo/<game_type>` | Modulo residue counts & chi-square uniformity diagnostics (`?divisor=2..20`, `?limit=`) |
| `GET /api/sum-ranges/<game_type>` | Ticket sum-range histogram & theoretical hypergeometric bell moments (`?bucket_size=5..100`, `?limit=`) |
| `GET /api/consecutive/<game_type>` | Within-draw consecutive runs, adjacent pairs & ±1 carryover transitions (`?top=1..50`, `?limit=`) |
| `GET /api/digit-endings/<game_type>` | Unit-digit (`0..9`) ending frequencies & same-ending collision stats (`?limit=`) |
| `GET /api/high-low/<game_type>` | Low/high split distribution vs exact hypergeometric odds (`?limit=`) |
| `GET /api/spread/<game_type>` | Draw min-to-max span stats (`mean_span`, `median_span`, `span_bands`) vs theoretical order-statistic expectation (`?limit=`) |
| `GET /api/parity/<game_type>` | Odd/even ball distribution vs exact hypergeometric odds plus alternating-parity share (`?limit=`) |
| `GET /api/primes/<game_type>` | Prime-number ball distribution, zero-prime & prime-heavy shares vs hypergeometric odds (`?limit=`) |
| `GET /api/quadrants/<game_type>` | 4-zone pool ball shares and exact inclusion-exclusion full-coverage odds (`?limit=`) |
| `GET /api/triplets/<game_type>` | Top co-occurring 3-number triplets, draw share, and hypergeometric lift (`?top=`, `?limit=`) |
| `GET /api/digital-roots/<game_type>` | Digital-root (mod-9) ball & draw-sum shares plus exact distinct-root odds (`?limit=`) |
| `GET /api/squares/<game_type>` | Perfect-square ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/fibonacci/<game_type>` | Fibonacci ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/triangular/<game_type>` | Triangular-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/palindromes/<game_type>` | Palindromic number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/twin-primes/<game_type>` | Twin-prime ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/harshad/<game_type>` | Harshad-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/semiprimes/<game_type>` | Semiprime ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/abundant/<game_type>` | Abundant-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/pentagonal/<game_type>` | Pentagonal-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/tetrahedral/<game_type>` | Tetrahedral-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/cubes/<game_type>` | Perfect-cube ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/hexagonal/<game_type>` | Hexagonal-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/heptagonal/<game_type>` | Heptagonal-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET /api/octagonal/<game_type>` | Octagonal-number ball frequencies & exact hypergeometric draw-count odds (`?limit=`) |
| `GET/POST /api/ticket-profile/<game_type>` | Multi-dimensional hypergeometric ticket structural profile & prize-sharing crowding warnings |
| `GET/POST /api/wheel-coverage/<game_type>` | Greedy abbreviated wheel builder & t-subset coverage evaluator (`?numbers=`, `?guarantee=`, `?max_tickets=`, `?limit=`) |
| `GET /api/carryover/<game_type>` | Consecutive-draw carryover repeat counts, latest draw & exact hypergeometric repeat odds (`?limit=`) |
| `GET /api/first-last/<game_type>` | Min/max ball boundary distributions vs exact order-statistic hypergeometric odds (`?limit=`) |
| `GET /api/max-gap/<game_type>` | Maximum adjacent gap distribution, balanced band & exact inclusion-exclusion odds (`?limit=`) |
| `GET /api/min-gap/<game_type>` | Minimum adjacent gap distribution, non-consecutive spacing & exact combinatorial tail odds (`?limit=`) |
| `GET /api/span/<game_type>` | Ticket range/span (`max - min`) distribution, balanced band & exact order-statistic odds (`?limit=`) |
| `GET /api/median-ball/<game_type>` | Order-statistic middle/slot ball distribution, central band & exact hypergeometric odds (`?slot=`, `?limit=`) |
| `GET /api/interquartile/<game_type>` | Order-statistic interquartile spread (`Q3 - Q1`) distribution, balanced band & exact combinatorial odds (`?limit=`) |
| `GET /api/extremes-sum/<game_type>` | Order-statistic extremes sum (`min + max`) symmetry distribution, balanced band & exact combinatorial odds (`?limit=`) |
| `GET /api/quartile-sum/<game_type>` | Order-statistic quartile sum (`Q1 + Q3`) distribution, balanced band & exact combinatorial odds (`?limit=`) |
| `GET /api/trimmed-sum/<game_type>` | Interior trimmed-sum (excluding min & max) distribution, balanced band & exact weighted-DP odds (`?limit=`) |
| `GET /api/interior-span/<game_type>` | Interior order-statistic span (`X_(k-1) - X_(2)`) distribution, balanced band & exact combinatorial odds (`?limit=`) |
| `GET /api/second-extremes/<game_type>` | Order-statistic second-extremes sum (`X_(2) + X_(k-1)`) reflection-symmetry distribution & exact combinatorial odds (`?limit=`) |
| `GET /api/outer-gaps/<game_type>` | Outer boundary gaps sum (`(X_(2) - X_(1)) + (X_(k) - X_(k-1))`) distribution, tight-wings rate & exact combinatorial odds (`?limit=`) |
| `GET /api/edge-clearance/<game_type>` | Edge clearance (`min(X_(1) - 1, N - X_(k))`) distribution, wall-touch rate & exact telescoping combinatorial odds (`?limit=`) |
| `GET /api/center-asymmetry/<game_type>` | Center asymmetry (`|X_(1) + X_(k) - (N + 1)|`) distribution, perfect-symmetry rate & exact order-statistic combinatorial odds (`?limit=`) |
| `GET /api/wing-asymmetry/<game_type>` | Wing gap asymmetry (`|(X_(2) - X_(1)) - (X_(k) - X_(k-1))|`) distribution, equal-wings rate & exact bijection combinatorial odds (`?limit=`) |
| `GET /api/max-edge-margin/<game_type>` | Max outer edge margin (`max(X_(1) - 1, N - X_(k))`) distribution, both-edges-pinned rate & exact inclusion-exclusion odds (`?limit=`) |
| `GET /api/min-outer-gap/<game_type>` | Min outer wing gap (`min(X_(2) - X_(1), X_(k) - X_(k-1))`) distribution, wing-adjacent rate & exact bijection odds (`?limit=`) |
| `GET /api/max-outer-gap/<game_type>` | Max outer wing gap (`max(X_(2) - X_(1), X_(k) - X_(k-1))`) distribution, both-wings-paired rate & exact inclusion-exclusion odds (`?limit=`) |
| `GET /api/second-center-asymmetry/<game_type>` | Second-order center asymmetry (`|X_(2) + X_(k-1) - (N + 1)|`) distribution, perfect-symmetry rate & exact joint order-statistic combinatorial odds (`?limit=`) |
| `GET /api/second-edge-clearance/<game_type>` | Second-edge clearance (`min(X_(2) - 1, N - X_(k-1))`) distribution, 4-bin chi-square goodness-of-fit & exact telescoping combinatorial odds (`?limit=`) |
| `GET /api/second-edge-margin/<game_type>` | Second-edge max margin (`max(X_(2) - 1, N - X_(k-1))`) distribution, 4-bin quantile chi-square goodness-of-fit & exact joint combinatorial odds (`?limit=`) |
| `GET /api/inner-gaps/<game_type>` | Inner-shoulder gap sum (`(X_(3) - X_(2)) + (X_(k-1) - X_(k-2))`) distribution, both-shoulders-adjacent rate, 4-bin quantile chi-square & exact exchangeable combinatorial odds (`?limit=`) |
| `GET /api/shoulder-asymmetry/<game_type>` | Inner-shoulder gap asymmetry (`|(X_(3) - X_(2)) - (X_(k-1) - X_(k-2))|`) distribution, symmetric-shoulders rate, 4-bin quantile chi-square & exact exchangeable combinatorial odds (`?limit=`) |
| `GET /api/min-inner-gap/<game_type>` | Minimum inner-shoulder gap (`min(X_(3) - X_(2), X_(k-1) - X_(k-2))`) distribution, inner-shoulder-adjacent rate, 4-bin quantile chi-square & exact exchangeable combinatorial odds (`?limit=`) |
| `GET /api/max-inner-gap/<game_type>` | Maximum inner-shoulder gap (`max(X_(3) - X_(2), X_(k-1) - X_(k-2))`) distribution, both-shoulders-adjacent rate, 4-bin quantile chi-square & exact inclusion-exclusion odds (`?limit=`) |
| `GET /api/third-edge-clearance/<game_type>` | Third-edge clearance (`min(X_(3) - 1, N - X_(k-2))`) distribution, edge-packed rate, 4-bin quantile chi-square & exact joint order-statistic combinatorial odds (`?limit=`) |
| `GET /api/third-edge-margin/<game_type>` | Third-edge max margin (`max(X_(3) - 1, N - X_(k-2))`) distribution, minimum-margin rate, 4-bin quantile chi-square & exact joint order-statistic combinatorial odds (`?limit=`) |
| `GET /api/third-center-asymmetry/<game_type>` | Third-order center asymmetry (`|X_(3) + X_(k-2) - (N + 1)|`) distribution, exact-symmetry rate, 4-bin quantile chi-square & exact joint order-statistic combinatorial odds (`?limit=`) |
| `GET /api/third-extremes-sum/<game_type>` | Third-extremes sum (`X_(3) + X_(k-2)`) symmetry distribution, balanced band & exact combinatorial odds (`?limit=`) |
| `GET /api/flank-asymmetry/<game_type>` | Two-step outer-flank asymmetry (`|(X_(3) - X_(1)) - (X_(k) - X_(k-2))|`) distribution, directional dominance & exact combinatorial odds (`?limit=`) |
| `GET /api/min-flank/<game_type>` | Minimum two-step outer-flank span (`min(X_(3) - X_(1), X_(k) - X_(k-2))`) distribution, tight triple-cluster rate & exact combinatorial odds (`?limit=`) |
| `GET /api/max-flank/<game_type>` | Maximum two-step outer-flank span (`max(X_(3) - X_(1), X_(k) - X_(k-2))`) distribution, wide-flank rate & exact combinatorial odds (`?limit=`) |
| `GET /api/flank-sum/<game_type>` | Combined two-step outer-flank sum (`(X_(3) - X_(1)) + (X_(k) - X_(k-2))`) distribution, balanced band & exact closed-form combinatorial odds (`?limit=`) |
| `GET /api/gap-contrast/<game_type>` | Outer-vs-inner gap contrast (`((X_(2) - X_(1)) + (X_(k) - X_(k-1))) - ((X_(3) - X_(2)) + (X_(k-1) - X_(k-2)))`) distribution, balanced band & exact joint combinatorial odds (`?limit=`) |
| `GET /api/edge-gap-contrast/<game_type>` | Edge-vs-outer-gap contrast (`((X_(1) - 1) + (N - X_(k))) - ((X_(2) - X_(1)) + (X_(k) - X_(k-1)))`) distribution, universal mean `-2.0` & exact joint combinatorial odds (`?limit=`) |
| `GET /api/margin-shoulder-contrast/<game_type>` | Margin-vs-shoulder-gap contrast (`((X_(1) - 1) + (N - X_(k))) - ((X_(3) - X_(2)) + (X_(k-1) - X_(k-2)))`) distribution, universal mean `-2.0` & exact joint combinatorial odds (`?limit=`) |
| `GET /api/margin-shoulder-sum/<game_type>` | Combined margin + shoulder-gap sum (`((X_(1) - 1) + (N - X_(k))) + ((X_(3) - X_(2)) + (X_(k-1) - X_(k-2)))`) distribution, balanced band & exact Vandermonde combinatorial odds (`?limit=`) |
| `GET /api/edge-shoulder-asymmetry/<game_type>` | Left-vs-right combined outer edge+shoulder asymmetry (`(a_2 - 2) - (N - a_{k-1} - 1)`) exact zero-mean symmetric distribution & chi-square diagnostic (`?limit=`) |
| `GET /api/edge-shoulder-sum/<game_type>` | Combined left+right outer edge+shoulder span (`(a_2 - 2) + (N - a_{k-1} - 1)`) exact Vandermonde distribution, balanced band & chi-square diagnostic (`?limit=`) |
| `GET /api/min-edge-shoulder/<game_type>` | Minimum outer edge+shoulder span (`min(a_2 - 2, N - a_{k-1} - 1)`) exact order-statistic combinatorial distribution, tight band & chi-square diagnostic (`?limit=`) |
| `GET /api/max-edge-shoulder/<game_type>` | Maximum outer edge+shoulder span (`max(a_2 - 2, N - a_{k-1} - 1)`) exact order-statistic combinatorial distribution, wide band & chi-square diagnostic (`?limit=`) |
| `GET /api/edge-shoulder-abs-asymmetry/<game_type>` | Outer edge+shoulder absolute asymmetry (`|(a_2 - 2) - (N - a_{k-1} - 1)|`) exact order-statistic combinatorial distribution, balanced band & chi-square diagnostic (`?limit=`) |
| `GET /api/summary` | Lightweight per-game dataset counts, latest draws, artifact readiness & break-even overview |

## What the real data says (as of 2026-10-29)

Walk-forward test on the last 300 real draws per game, each model seeing only earlier draws:

| Strategy | Power 6/55 | Mega 6/45 | Power 5/35 |
|---|---|---|---|
| Chance (theory) | 0.654 | 0.800 | 0.714 |
| LSTM | 0.643 (p=0.79) | 0.763 (p=0.42) | 0.697 (p=0.68) |
| Random Forest + GB | 0.703 (p=0.25) | 0.847 (p=0.30) | 0.640 (p=0.08) |
| Statistical | 0.647 (p=0.85) | 0.780 (p=0.66) | 0.800 (p=0.04) |

Mean matched numbers per ticket, models retrained every 100 draws. The best strategy on the first half of Power 6/55 and Mega 6/45 falls back to chance (or below) on the second half. The one exception is the statistical strategy on Power 5/35, a game that started in 06/2025 (p=0.04, holdout p=0.04). That is roughly the one false positive expected from ~25 tests, and ML results shift between runs with different retrain intervals, so treat it as a signal to re-check as draws accumulate, not as skill. With live jackpots, a 10,000đ ticket of Power 6/55, Mega 6/45 or Lotto 5/35 is worth about 3,100–3,400đ in expectation after tax and jackpot sharing. Fixed-prize games return more per đồng but still lose: Keno level 10 57.8%, Bingo18 50–57% depending on the bet, Max 3D 54.5%, each matching what the real draw history actually paid to within 0.1–0.5 points for the bets checked.

## Models

| Model | Method |
|-------|--------|
| LSTM | Recurrent neural network for sequence patterns |
| Random Forest | Ensemble learning on historical features |
| Statistical | Frequency and distribution analysis |

## Documentation

- [Project overview & requirements](./docs/project-overview-pdr.md)
- [Marketing overview](./docs/marketing-overview.md)
- [Roadmap](./docs/project-roadmap.md)

## Disclaimer

This project is for **educational and research purposes only**. Lottery outcomes are random — no model can reliably predict results. Please gamble responsibly.

## License

See [LICENSE](./LICENSE) for details.
