# vietlott-ai-predictor

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-000?style=flat-square&logo=flask&logoColor=white)

Machine learning application for analyzing Vietlott lottery patterns using LSTM neural networks, Random Forest, and statistical modeling — with an honest backtest showing how the models actually perform against real draws.

**Live demo:** https://vietlott-ai.pages.dev (updated twice daily)

## Features

- LSTM neural network for sequence prediction
- Random Forest ensemble model
- Statistical frequency analysis
- AI Auto-Play backtest: simulated plays scored against real draw results, side by side with a random-pick baseline
- Walk-forward evaluation of every strategy (incl. LSTM and Random Forest) on real draws, with z-tests against chance and an out-of-sample check
- Ticket economics from live vietlott.vn jackpots: expected value per ticket after tax and jackpot sharing, break-even jackpot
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

## What the real data says (as of 2026-10-29)

Walk-forward test on the last 300 real draws per game, each model seeing only earlier draws:

| Strategy | Power 6/55 | Mega 6/45 | Power 5/35 |
|---|---|---|---|
| Chance (theory) | 0.654 | 0.800 | 0.714 |
| LSTM | 0.673 (p=0.66) | 0.777 (p=0.61) | 0.713 (p=0.98) |
| Random Forest + GB | 0.667 (p=0.77) | 0.813 (p=0.77) | 0.703 (p=0.80) |
| Statistical | 0.647 (p=0.85) | 0.787 (p=0.77) | 0.780 (p=0.12) |

Mean matched numbers per ticket. No strategy differs from chance, and the best strategy on the first half falls back to chance on the second. With live jackpots, a 10,000đ ticket is worth about 3,100–3,300đ in expectation after tax and jackpot sharing.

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
