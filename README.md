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
- AI Auto-Play backtest: simulated plays scored against real draw results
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
```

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
