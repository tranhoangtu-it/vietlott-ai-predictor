# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

Vietlott AI Predictor — educational ML project that analyzes Vietnamese Vietlott lottery draw history and publishes predictions/backtests as a static dashboard. Lottery outcomes are random; all copy and features must keep the "educational/research only, gamble responsibly" framing.

## Architecture

```
vietvudanh/vietlott-data (GitHub, daily JSONL)
  └─ backend/scraper.py        clone/pull → parse per game → data/<game>.json, game_config.json
       └─ backend/ai_engine.py  LSTM (PyTorch) + RandomForest + Statistical + DigitPredictor
            │                   → EnsemblePredictor → data/predictions.json, <game>_analysis.json
            └─ backend/ai_autoplay_engine.py  backtest N plays vs real draws + seeded random-pick
                                              baseline → <game>_autoplay.json (scoring: backtest_scoring.py)
            └─ backend/model_evaluation.py   walk-forward test of every strategy (random/hot/cold/overdue/
                                              statistical/RF/LSTM) vs hypergeometric chance + holdout
                                              selection + randomness tests → <game>_evaluation.json
backend/vietlott_prize_scraper.py  live jackpots + winners per tier from vietlott.vn
  └─ backend/ticket_economics.py   exact tier odds, 10% PIT, jackpot sharing, EV, break-even → economics.json
build.py   runs all steps above, copies data (history trimmed to 1000) + frontend/ → dist/
frontend/  static vanilla JS dashboard; reads ./data/*.json (DATA_BASE in app.js)
backend/app.py  optional Flask dev server: serves frontend + /api/* (status, collect-data, train,
                predictions, history, analysis, quick-predict)
```

Games (`GAME_CONFIG` in `backend/scraper.py`): `power655`, `mega645`, `max3d`, `max3dplus`, `keno`, `bingo18`, `power535`. Digit games (max3d*) use `DigitPredictor`; others use the ensemble.

## Commands

```bash
pip install -r requirements.txt     # CI installs CPU-only torch separately
python build.py                     # full pipeline → dist/ (static site)
python backend/app.py               # dev server at http://localhost:5000 (auto-collects/trains on first run)
python -m unittest discover tests   # stdlib unittest; no torch/numpy needed (runs in CI before build)
python backend/model_evaluation.py --no-ml   # fast evaluation (stdlib only); drop --no-ml for RF/LSTM (~5 min)
EVAL_ML=0 python build.py           # skip RF/LSTM evaluation in the build
```

Tests stub `scraper`/`ai_engine` via `sys.modules`; keep scoring logic in `backend/backtest_scoring.py` (pure stdlib) so it stays testable. No linter is configured.

## Deployment

`.github/workflows/build-deploy.yml`: on push to `main`, cron 05:00 & 14:00 UTC (12:00 / 21:00 VN), or manual → `python build.py` → `wrangler pages deploy dist --project-name=vietlott-ai` (Cloudflare Pages). Secrets: `CLOUDFLARE_REFRESH_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`. Runs are capped at 2/day to stay within the GitHub Actions free tier (~19 min/run) — don't add schedules without checking minutes.

## Gotchas

- `frontend/data` is a tracked symlink to an absolute path on the author's machine; for local static preview, serve `dist/` after `python build.py` instead.
- `scraper.py` clones into `/tmp/vietlott-data` (POSIX path); on Windows use Git Bash/WSL or adjust, and set `PYTHONIOENCODING=utf-8` (console prints `→`).
- Bingo18 data is 3 dice (1–6, repeats) but `GAME_CONFIG` models it as 3 distinct numbers in 1–18, so its AI predictions are not meaningful; it is excluded from `model_evaluation.py` and the autoplay backtest. Its real odds (every bet type) live in `fixed_odds_economics.py`, as do Max 3D and Keno level 10 — all from official vietlott.vn tables and checked against realized returns on the real draw history.
- `PRIZE_TABLE` (backend `backtest_scoring.py` and `frontend/app.js`) only holds official match-count tables: Power 6/55, Mega 6/45, Keno level 10. Games without one are skipped by the autoplay backtest. Never add guessed prize values. The `max3dplus` data actually comes from `3d_pro.jsonl` (Max 3D Pro), a different product from Max 3D+.
- Evaluation results on real data (2026-10-29): no strategy reliably beats chance; on Power 6/55 and Mega 6/45 the first-half "best" strategy regresses to chance on the holdout. Only exception: statistical on Power 5/35 (p≈0.04, holdout p≈0.04), consistent with the ~1 false positive expected from ~25 tests; results also shift with retrain interval/seed. UI copy must not claim either "AI predicts" or "nothing ever differs" — render conclusions from the JSON.
- `data/`, `dist/`, `models/` are build outputs (gitignored) — never commit them.
- `frontend/ai-autoplay-tab.js` depends on globals from `app.js` (`DATA_BASE`, `currentGame`, `fetchJSON`, `isDigitGame`, `showToast`); load order in `index.html` matters.
- Adding a game: update `GAME_FILES` + `GAME_CONFIG` + a `parse_<game>` in `scraper.py`, prize table in `backtest_scoring.py` (and `PRIZE_TABLE` in `frontend/app.js`), and frontend game selector.

## Marketing context

Role when doing marketing work: technical marketer for a solo-author OSS/portfolio project. Positioning: "the honest, auditable ML lottery lab for Vietnam" — lead with the transparent backtest and engineering story, never with winning.

- Audiences: VN devs/data scientists, curious Vietlott players, recruiters/clients, international ML community. Content in VI and EN.
- Channels: GitHub + LinkedIn only, 0đ budget, organic. No paid ads (Google/Meta lottery policy, Luật Quảng cáo 16/2012).
- Revenue: donate/sponsor only; no ads, affiliate, betting, or ticket links.
- Copy rules: always include the disclaimer; banned words "soi cầu", "chắc trúng", "bí kíp", "đổi đời"; no accuracy/win claims.
- Brand: violet `#7C3AED`, cyan `#06B6D4`, amber `#F59E0B`; Inter + JetBrains Mono.
- Docs: `docs/project-overview-pdr.md` (PDR, KPIs, audiences), `docs/marketing-overview.md` (strategy, funnel, content), `docs/project-roadmap.md` (milestones; launch by 2026-11-12).
