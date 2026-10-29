# Marketing Overview — Vietlott AI Predictor

Updated: 2026-10-29 · Budget: 0đ (organic) · Channels: GitHub, LinkedIn

## Strategy

**Core message:** "Mình dùng LSTM + Random Forest phân tích hàng nghìn kỳ Vietlott — và đây là kết quả backtest trung thực." The hook is the honest negative result, not a promise of winning.

**Message pillars**
1. *Honest ML* — backtest P/L vs random baseline; what ML can't do on random data.
2. *Build in public* — architecture, data pipeline, free-tier CI/CD on GitHub Actions + Cloudflare Pages.
3. *Data stories* — hot/cold numbers, distribution facts per game, framed as curiosity not tips.
4. *Open source* — invite stars, issues, contributions.

**Tone:** technical, transparent, approachable. Every post ends with the disclaimer: "Xổ số là ngẫu nhiên — dự án chỉ phục vụ học tập/nghiên cứu."

## Channel priorities

| # | Channel | Role | Cadence | Audience |
|---|---|---|---|---|
| 1 | GitHub | Home of the project; conversion to star/sponsor | README polish once; release notes per feature | Devs, recruiters, intl ML |
| 2 | LinkedIn | Awareness + career; drives traffic to repo/site | 1–2 posts/week (VI + EN alternating) | Recruiters, VN devs, intl |
| 3 | Website | Proof/demo | Auto-updates 2×/day | Players, all |

Out of scope: paid ads (policy/legal), Facebook groups, Viblo/dev.to/Reddit (not selected — revisit after launch).

## Funnel

```
LinkedIn post / GitHub discovery
  → Live demo (vietlott-ai.pages.dev)
    → GitHub repo (star / fork / issue)
      → Sponsor (GitHub Sponsors / Buy Me a Coffee)
      → Profile contact (recruiter / client)
```

Tracking: Cloudflare Web Analytics (free), GitHub Insights traffic, LinkedIn post analytics. Add UTM params to links (`?utm_source=linkedin&utm_campaign=launch`).

## Campaign roadmap outline

1. **Pre-launch (by 2026-11-05):** make repo public, README with demo GIF, OG tags, topics, sponsor button, random baseline in backtest.
2. **Launch (2026-11-06 → 11-12):** LinkedIn launch post (EN) + VI post; GitHub release v1.0.
3. **Sustain (Nov–Dec 2026):** weekly LinkedIn series + monthly backtest report.
4. **Expand (Jan 2027):** decide on Viblo/dev.to/Reddit based on KPI data.

Details & dates: `docs/project-roadmap.md`.

## Content ideas (first 6)
1. Launch: "I tried to predict the Vietnamese lottery with an LSTM. Here's the honest backtest."
2. Architecture carousel: data → models → static site, $0 hosting.
3. "Tại sao AI không thể đoán xổ số — bằng chứng từ 200 lượt backtest."
4. GitHub Actions free-tier optimization story (19 min × 2/day).
5. Hot/cold numbers explained + gambler's fallacy.
6. Monthly backtest report (recurring).

## Risks
- Gambling association could hurt professional image → lead with ML/engineering angle, keep disclaimer prominent.
- Low organic reach with 2 channels → reuse each post across VI/EN, pin launch post, ask network for early stars.
- Site/data source downtime → monitor GitHub Actions runs.
