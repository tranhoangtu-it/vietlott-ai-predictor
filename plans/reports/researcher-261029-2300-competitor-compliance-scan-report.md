# Competitor & compliance scan — Vietlott AI Predictor

Date: 2026-10-29. ~11 web searches + 1 fetch. Items marked UNVERIFIED not confirmed from primary source.

## VN Vietlott sites
- vietlott.vn (official): results/rules, no analysis.
- KQXS/"soi cầu" sites (ketquadientoan, minhngoc, xoso.me): results, frequency stats, tips. Monetization likely display ads (UNVERIFIED, sites not visited).
- Pattern: prediction claims, no backtest vs actual draws.

## OSS lottery predictors
| Repo | Approach | Honesty |
|---|---|---|
| vietvudanh/vietlott-data | crawler + stats, all VN games (our data source) | "just for fun", no backtest |
| yangboz/LotteryPrediction | Keras time-series (~291★, 3rd-party) | Gambler's fallacy framing |
| zients/tw-lottery-recommendation | Transformer, Taiwan | explicit "cannot predict" |
| kubokawa-dev/takarakuji-ai | Japan analytics | "transparency, not betting advice" |
| baychimo/loto | stats + Prophet | archived |

No found repo combines LSTM + RF + frequency + public draw-by-draw backtest on VN games (search only, not exhaustive).

## Legal / platform
- Luật Quảng cáo 16/2012/QH13 Art. 7(1), 8(1): ban ads for prohibited services → gambling ad ban by inference. https://thuvienphapluat.vn/van-ban/Thuong-mai/No-16-2012-QH13-On-advertising-142879.aspx
- Lottery business: Decree 30/2007 (amended 78/2012), Circular 75/2013/TT-BTC, penalties Decree 105/2010.
- Draft lottery decree (2022, enactment UNVERIFIED): bans ads promising wins.
- Google Ads VN (from 2026-06-24): online lottery ads only for Vietlott-authorized advertisers. https://support.google.com/adspolicy/answer/17094102
- Meta: VN listed as market where online gambling ads not allowed. https://transparency.meta.com/en-gb/policies/ad-standards/restricted-goods-services/gambling-games/
- Implication: paid ads out of scope; organic only. Not legal advice.

## Positioning gap (ranked)
1. Auditable null-result backtest vs random-pick baseline — no competitor does this.
2. VN-game specificity + reproducible open data.
3. Avoid gambling-adjacent wording ("soi cầu", "trúng", "Auto-Play" → "Backtest Simulator").
4. No ads/affiliate/betting links.
5. No accuracy claims; frame as education on randomness & ML limits.

## Unresolved questions
- vietvudanh/vietlott-data license compatible with MIT reuse? still maintained?
- 2022 lottery-ad draft enacted?
- Meta English policy: state-lottery exception for VN?
