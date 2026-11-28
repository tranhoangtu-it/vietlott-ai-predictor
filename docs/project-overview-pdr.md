# Project Overview & PDR — Vietlott AI Predictor

Updated: 2026-10-29

## 1. Overview

| Field | Value |
|---|---|
| Name | Vietlott AI Predictor |
| Tagline | Phân tích xổ số Vietlott bằng AI — minh bạch, có backtest, vì mục đích học tập |
| Category | Open-source ML / data visualization (educational) |
| Positioning | Author portfolio + OSS project |
| Website | https://vietlott-ai.pages.dev (Cloudflare Pages; reachability to re-verify) |
| Repo | https://github.com/tranhoangtu-it/vietlott-ai-predictor (currently **private**) |
| License | MIT |
| Pricing | Free; optional donate/sponsor |

Free static dashboard that ingests real Vietlott draw history, runs an ensemble of ML/statistical models, and publishes predictions plus an honest backtest of how those predictions would have performed against actual draws. Lottery is random — the product teaches ML limits, it does not promise wins.

## 2. Product

**Games:** Power 6/55, Mega 6/45, Power 5/35, Max 3D, Max 3D+, Keno, Bingo18.

**Features**
- Ensemble: LSTM (PyTorch) + Random Forest + statistical frequency; digit predictor for Max 3D games.
- Statistical analysis: hot/cold numbers, distributions per game.
- AI Auto-Play backtest: 200 simulated plays vs real results, prize-table P/L.
- Auto-refresh 2×/day via GitHub Actions; static hosting, no signup, no ads.

**USPs (ranked)**
1. Transparent backtest — shows real (usually negative) P/L; no VN competitor found publishing this.
2. Multi-model ensemble across 7 games.
3. Free & self-updating.
4. Open source, verifiable.

**Product requirements for marketing readiness**
- R1 Repo public, homepage URL + relevant topics set (`machine-learning`, `lstm`, `pytorch`, `vietlott`, `lottery-analysis`, `data-visualization`).
- R2 Live site reachable; disclaimer visible on every view.
- R3 Backtest shows random-pick baseline next to model results.
- R4 README: live demo link, screenshot/GIF, architecture, disclaimer.
- R5 OG meta tags (title, description, image) for link previews on LinkedIn/GitHub.
- R6 Sponsor entry point (GitHub Sponsors / Buy Me a Coffee) — no betting/affiliate links.

## 3. Objectives & KPIs

| Objective | KPI | Target (by 2027-01-31) |
|---|---|---|
| Brand awareness | LinkedIn post impressions | 10k cumulative |
| Traffic | Monthly unique visitors (CF analytics) | 1,000/month |
| GitHub community | Stars / forks / external contributors | 100 / 15 / 2 |
| Revenue | Sponsors / donations | ≥1 recurring sponsor |
| Career (implicit) | Inbound recruiter/client contacts | ≥3 |

Targets are initial estimates for an organic, zero-budget launch — revise after first 30 days of data.

## 4. Target audiences

| Segment | Profile | Needs | Where |
|---|---|---|---|
| VN dev / data scientist | 22–35, ML learners, side-project builders | Real-world ML example, readable code | GitHub, LinkedIn |
| Curious Vietlott players | 25–50, enjoy number stats | Free stats per draw, honest view | Search, word of mouth |
| Recruiters / clients | HR, tech leads, freelance clients | Evidence of end-to-end skills | LinkedIn, GitHub profile |
| International ML community | English-speaking devs | Novel dataset, honest negative result | GitHub, LinkedIn |

Geography: Vietnam primary, global secondary. Content bilingual (VI for players/VN devs, EN for international).

## 5. Competitive landscape

See `plans/reports/researcher-261029-2300-competitor-compliance-scan-report.md`.
- VN "soi cầu"/KQXS sites: prediction claims, likely ad-funded, no backtest.
- OSS predictors (yangboz/LotteryPrediction, zients/tw-lottery-recommendation, takarakuji-ai): non-VN games.
- Positioning goal: **the honest, auditable ML lottery lab for Vietnam.**

## 6. Brand summary

No formal brand assets yet; derived from current UI (`frontend/style.css`).
- Colors: violet `#7C3AED` (primary), light violet `#A78BFA`, cyan `#06B6D4` (accent), amber `#F59E0B`/`#FBBF24` (highlight), green `#10B981` (positive), rose `#F43F5E` (negative).
- Fonts: Inter (UI/text), JetBrains Mono (numbers/code).
- Voice: technical, honest, slightly playful; never hype wins. Banned words: "soi cầu", "chắc trúng", "bí kíp", "đổi đời".
- Logo: TBD.

## 7. Constraints & compliance

- Paid ads out of scope: Google Ads VN lottery ads limited to Vietlott-authorized advertisers; Meta disallows online gambling ads in VN; Luật Quảng cáo 16/2012 restricts gambling ads.
- No affiliate, betting, or ticket-purchase links.
- Disclaimer mandatory on site, README, and every post.
- Budget: 0đ/month. Channels: GitHub, LinkedIn.

## Unresolved questions
- Site reachability (curl from dev machine failed on 2026-10-29) — verify in browser.
- License/maintenance status of upstream data `vietvudanh/vietlott-data`.
- Rename "AI Auto-Play" to "Backtest Simulator"? (author decision)
- Sponsor platform choice.
