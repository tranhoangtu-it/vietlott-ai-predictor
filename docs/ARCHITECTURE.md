# Architecture

This document explains how the system is put together and why. For setup and operations see the
[README](../README.md); for the history of changes see the [CHANGELOG](../CHANGELOG.md).

## 1. Context

The product is a **static dashboard** (Cloudflare Pages) regenerated twice a day by GitHub Actions.
An optional **Flask API** serves the same dashboard plus a JSON API for local use or self-hosting.
There is no database: the system of record is a set of JSON documents in `data/`.

```mermaid
sequenceDiagram
    autonumber
    participant GA as GitHub Actions (cron / push)
    participant B as build.py
    participant UP as github.com/vietvudanh/vietlott-data
    participant FS as data/*.json
    participant CF as Cloudflare Pages
    GA->>B: python build.py
    B->>UP: git fetch --depth 1 (retry, timeout, hardened env)
    UP-->>B: JSONL per game
    B->>FS: validated <game>.json + game_config.json (atomic)
    B->>FS: train models -> predictions.json, <game>_analysis.json
    B->>FS: rolling backtest -> <game>_autoplay.json
    B->>B: static_export: allow-listed JSON + frontend + _headers -> dist/
    GA->>CF: wrangler pages deploy dist (pinned version)
```

## 2. Layers and boundaries

```
           ┌───────────────────────────── delivery ─────────────────────────────┐
           │  build.py (CLI, exit codes)        backend/app.py (Flask factory)  │
           └───────────────┬───────────────────────────────┬────────────────────┘
                           │                               │
           ┌───────────── application / domain ────────────┴────────────────────┐
           │  scraper  ·  ai_engine  ·  ai_autoplay_engine  ·  static_export     │
           └───────────────┬────────────────────────────────────────────────────┘
                           │
           ┌───────────── foundation ───────────────────────────────────────────┐
           │  config · errors · games · storage · security · logging_setup      │
           └────────────────────────────────────────────────────────────────────┘
```

Dependencies only point downwards. The foundation modules import nothing heavy (no torch/sklearn), so
the CLI parses arguments and validates configuration instantly; `build.py` imports the ML stack only
when it actually runs a stage.

| Boundary | Rule |
|----------|------|
| Configuration | Read once by `load_settings()` into a frozen `Settings`; everything else receives `Settings` explicitly (easy to test, no globals) |
| Game identifiers | Any externally supplied id passes `games.validate_game_type()` before touching a path |
| Files | Only `storage` touches disk; file names must match `^[a-z0-9_]+\.json$`; writes are atomic |
| Frontend contract | `static_export.static_data_files()` is the single allow-list used by both the static build and `/data/<file>` |
| Errors | Domain code raises `VietlottError` subclasses carrying an HTTP status, a stable code and a safe public message |

## 3. Data model

All documents are UTF-8 JSON.

| File | Shape |
|------|-------|
| `<game>.json` | `[{"draw_id": "#00001", "date": "YYYY-MM-DD", "numbers": [...], ...game-specific}]`, oldest first. Power games add `power`; Bingo 18 adds `total`, `large_small`; Max 3D/3D+ add `prize_1st/2nd/3rd`, `all_prizes` |
| `game_config.json` | `{game: {name, max_number, pick_count, has_power, digit_game, schedule, total_draws}}` |
| `predictions.json` | `{game: {game_type, total_draws, last_draw, recent_draws, predictions: {ensemble, lstm, ml, statistical \| digit_ai}, analysis, generated_at}}` |
| `<game>_analysis.json` | Statistical (`frequency`, `hot_numbers`, `cold_numbers`, `overdue_numbers`, `pairs`, `sum_range`, `odd_even`, `decade_distribution`) or digit (`digit_frequency`, `top_numbers`, `last_digit_freq`, `digit_sum`) |
| `<game>_autoplay.json` | Backtest summary + `plays[]` (`ai_numbers`, `actual_numbers`, `matches`, `prize`, `cumulative_profit`, …) |
| `<game>_history.json` | Published only: newest-first, trimmed to `VIETLOTT_MAX_HISTORY` |

Validation of upstream records (scraper): numbers must be real ints (not bools/floats/strings) within
the game's range and unique (dice may repeat), digit numbers must be 3-digit strings, ids/dates are
stripped of non-printable characters and length-capped. Invalid records are dropped and counted.

## 4. Models

| Predictor | Input | Output / confidence |
|-----------|-------|---------------------|
| `LSTMPredictor` | Multi-hot sequences of the last 20 draws | Top-k of predicted per-number probabilities; confidence = mean probability of the picked numbers |
| `MLPredictor` | 10-draw window features (frequency, gap, sum mean/std, consecutive, odd and high ratios) | One RF + GB classifier per number; prediction uses the **latest** window |
| `StatisticalPredictor` | Full history | Five strategies (hot, hot+overdue, odd/even balance, uniform, top pair); confidence = mean historical hit rate |
| `DigitPredictor` | Digit strings | Per-position digit distribution sampling; confidence = mean per-position frequency |
| `EnsemblePredictor` | The three number models | Weighted vote (0.4 / 0.35 / 0.25) + noise; confidence capped at 60 |

All randomness flows through one `numpy.random.Generator` (and `torch.manual_seed`) created by
`make_rng(VIETLOTT_SEED)`, so a seeded run is bit-for-bit reproducible.

### Backtest complexity

The original backtest re-ran `analyze()` over the full history for every play: O(plays × n × k²)
with k = numbers per draw. For Keno (n ≈ 90 000, k = 20) that is ≈ 2.3 s per play. `RollingStatistics`
maintains the frequency counter, pair counter and a 20-draw recent window incrementally, producing
exactly the fields `predict_from_analysis` needs (a test asserts equality with `analyze()` at
several points). The full 7-game backtest dropped from ≈ 15 minutes to ≈ 5 seconds.

## 5. API runtime

`create_app(settings)` assembles the app from small installers:

1. **Middleware** — request id (validated `X-Request-ID` or a new UUID) stored in a `ContextVar` for
   log correlation; early `Content-Length` check (16 KiB); security headers on every response;
   `Cache-Control: no-store` for `/api/*`; one access-log line per request with duration.
2. **Error handlers** — `VietlottError` → its status/code/public message; `HTTPException` → JSON;
   anything else → logged with stack trace, generic `500` to the client.
3. **Routes** — frontend + `/data/*` + probes; read API; admin API.
4. **Guards** — `make_rate_limited` (sliding window, per client, bounded memory; separate budgets for
   admin and quick-predict), `make_admin_required` (constant-time bearer check; disabled without a
   token), `_JobRunner` (non-blocking lock → `409` while a heavy job runs).
5. **Proxy awareness** — `ProxyFix` is installed only when `VIETLOTT_TRUSTED_PROXIES > 0`, so spoofed
   `X-Forwarded-For` headers are ignored by default.

Reads are served from an mtime/size-validated in-process JSON cache; analyses computed on the fly
are memoised per draw-file signature. waitress runs 8 threads with request-body and channel limits.

## 6. Resilience

| Failure | Behaviour |
|---------|-----------|
| GitHub unreachable during refresh | 3 attempts with 2 s / 4 s backoff, then continue on the cached checkout (warning logged) |
| GitHub unreachable on first clone | `DataSourceError` → build exit code `1` (nothing is deployed) |
| git hangs | Per-command timeout (`VIETLOTT_GIT_TIMEOUT`) |
| Corrupt upstream line / value | Line or record skipped and counted |
| Crash mid-write | Atomic `os.replace`: readers see the old or the new file, never a partial one |
| Leftover partial checkout (incl. read-only git objects on Windows) | Removed before re-cloning |
| Misconfigured `VIETLOTT_SOURCE_DIR` | Rejected at start-up if it overlaps data/dist/frontend or is the project root / `$HOME` |
| Concurrent train/collect requests | Second request gets `409` |

## 7. Security decisions

See the README "Security model". Key decisions and their rationale:

- **Admin endpoints off by default** — the static deployment does not need them; self-hosters opt in
  with a ≥ 32-character token.
- **Rate limit before authentication** — failed guesses consume budget, slowing brute force.
- **Repo URL allow-list instead of block-list** — git supports many transports (`ext::`, `file://`,
  `ssh://`); allowing only `https://github.com` closes all of them, plus SSRF.
- **Hardened git invocation** — `protocol.allow=never` plus the URL's own protocol, hooks and
  fsmonitor disabled, `GIT_CONFIG_NOSYSTEM=1`, a minimal environment and a per-user cache directory,
  so neither a tampered checkout nor inherited `GIT_*` variables can execute code.
- **One header policy, two renderers** — `security.SECURITY_HEADERS` feeds both Flask and the
  generated Cloudflare Pages `_headers`, so the static site and the API cannot drift apart.

## 8. Known limitations

- Bingo 18 and Keno prize tables are simplified; their backtest ROI is not meaningful.
- Power-ball numbers are not predicted.
- The in-process rate limiter and caches are per process; run a single API process or put a shared
  limiter (e.g. at the proxy) in front when scaling horizontally.
