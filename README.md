# vietlott-ai-predictor

![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-CPU-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.1-000?style=flat-square&logo=flask&logoColor=white)
![Coverage](https://img.shields.io/badge/coverage-98%25-brightgreen?style=flat-square)
![License](https://img.shields.io/badge/license-MIT-blue?style=flat-square)

Machine-learning playground for **Vietlott** lottery data: an LSTM network, Random Forest + Gradient
Boosting, frequency statistics and a digit-pattern model are combined into an ensemble, backtested
against real historical draws and published as a fast static dashboard.

> [!IMPORTANT]
> **Educational and research use only.** Lottery draws are independent random events — no model can
> predict them, and the backtests in this project consistently lose money. Please gamble responsibly.

---

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [Configuration reference](#configuration-reference)
- [HTTP API](#http-api)
- [Security model](#security-model)
- [Performance](#performance)
- [Production runbook](#production-runbook)
- [Development](#development)
- [Known limitations](#known-limitations)

## Features

| Area | What you get |
|------|--------------|
| Games | Power 6/55, Mega 6/45, Power 5/35, Keno, Bingo 18, Max 3D, Max 3D+ (≈ 195k real draws) |
| Models | LSTM (PyTorch), Random Forest + Gradient Boosting (scikit-learn), hot/cold/overdue statistics, per-position digit model, weighted ensemble |
| Backtest | "AI auto-play": every play is predicted only from draws *before* it, then scored with a prize table |
| Dashboard | Static HTML/JS site on Cloudflare Pages, rebuilt twice a day by GitHub Actions |
| API | Optional Flask server (waitress) with the same dashboard plus a JSON API |
| Quality | 180 tests, 98 % branch coverage, ruff, mypy, bandit, pip-audit in CI |

## Architecture

```mermaid
flowchart LR
    subgraph Upstream
        GH[(vietvudanh/vietlott-data<br/>JSONL, daily)]
    end
    subgraph Pipeline["build.py (GitHub Actions, 2x/day)"]
        S[scraper<br/>git fetch + retry<br/>validate records]
        T[ai_engine<br/>LSTM · RF/GB · Stats · Digit<br/>ensemble]
        A[ai_autoplay_engine<br/>O(n) rolling backtest]
        X[static_export<br/>allow-listed JSON + _headers]
    end
    D[(data/*.json<br/>atomic writes)]
    CF[Cloudflare Pages<br/>dist/]
    API[Flask API · waitress<br/>auth · rate limit · CSP]
    U((Browser))

    GH --> S --> D
    D --> T --> D
    D --> A --> D
    D --> X --> CF --> U
    D --> API --> U
```

| Module | Responsibility |
|--------|----------------|
| `backend/config.py` | Immutable `Settings` from `VIETLOTT_*` env vars, validated at start-up |
| `backend/errors.py` | Exception hierarchy mapped to exit codes / HTTP statuses (no internal detail leaks) |
| `backend/games.py` | Single registry of games; `validate_game_type` guards every user-supplied game id |
| `backend/storage.py` | Atomic JSON writes, mtime-validated read cache, safe file names |
| `backend/scraper.py` | `git clone/fetch` (no shell, timeouts, retries, stale-cache fallback) + strict record validation |
| `backend/ai_engine.py` | Predictors with injectable seeded RNG; confidence derived from data |
| `backend/ai_autoplay_engine.py` | Backtest using `RollingStatistics` (O(n) instead of O(n²)) |
| `backend/static_export.py` | The frontend data contract, shared by the static build and the API |
| `backend/security.py` | CSP/security headers (Flask + Pages `_headers`), bearer-token check, rate limiter |
| `backend/logging_setup.py` | Text/JSON logs, request-id correlation, secret masking |
| `backend/app.py` | Flask application factory and CLI |

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · history: [CHANGELOG.md](CHANGELOG.md).

## Quickstart

Requires **Python 3.12+** and **git**.

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt

# Option A - full static build (collect -> train -> backtest -> dist/)
python build.py
python -m http.server -d dist 8080                         # open http://localhost:8080

# Option B - API server (collects + trains on first run, then serves on :5000)
python -m backend.app
```

### Docker

```bash
docker build -t vietlott-ai .
docker volume create vietlott-data
docker run --rm -v vietlott-data:/app/data vietlott-ai python build.py --skip-site   # one-shot data job
docker run -d --name vietlott -p 8000:8000 -v vietlott-data:/app/data vietlott-ai   # serve
curl -fsS localhost:8000/readyz
```

The image is multi-stage (CPU-only torch), runs as UID `10001`, keeps application code root-owned
and read-only, and ships a `HEALTHCHECK` on `/healthz`.

## Configuration reference

All settings are environment variables; invalid values abort start-up with a clear message (exit code `2`).

| Variable | Default | Description |
|----------|---------|-------------|
| `VIETLOTT_DATA_DIR` | `./data` | Generated JSON (draws, analysis, predictions, backtests) |
| `VIETLOTT_DIST_DIR` | `./dist` | Static site output |
| `VIETLOTT_SOURCE_REPO_URL` | `https://github.com/vietvudanh/vietlott-data.git` | Upstream data repo. HTTPS on `github.com` only, no embedded credentials |
| `VIETLOTT_SOURCE_DIR` | `~/.cache/vietlott-predictor/vietlott-data` | Local checkout of the upstream repo (per-user; must not overlap data/dist/frontend, the project root or `$HOME`) |
| `VIETLOTT_GIT_TIMEOUT` | `120` | Seconds per git command (5–3600) |
| `VIETLOTT_GIT_RETRIES` | `3` | Attempts with exponential backoff (1–10) |
| `VIETLOTT_SEED` | *(unset)* | Integer seed for fully reproducible predictions/backtests |
| `VIETLOTT_LSTM_EPOCHS` | `30` | LSTM training epochs |
| `VIETLOTT_MAX_TRAIN_DRAWS` | `2000` | Most recent draws used for model training (Bingo 18 uses 5000) |
| `VIETLOTT_AUTOPLAY_PLAYS` | `200` | Plays per game in the backtest |
| `VIETLOTT_MAX_HISTORY` | `1000` | Draws published per game in `*_history.json` |
| `VIETLOTT_ADMIN_TOKEN` | *(unset)* | Bearer token (≥ 32 chars) for admin endpoints; unset = admin endpoints disabled |
| `VIETLOTT_CORS_ORIGINS` | *(empty)* | Comma-separated explicit origins allowed to call `/api/*` (`*` rejected) |
| `VIETLOTT_RATE_LIMIT_PER_MINUTE` | `30` | POST requests per client per minute (separate budgets for admin and quick-predict) |
| `VIETLOTT_TRUSTED_PROXIES` | `0` | Number of reverse-proxy hops whose `X-Forwarded-For/Proto/Host` are trusted (0–5). Set it behind Cloudflare/nginx so rate limits key on the real client and HTTPS is detected |
| `VIETLOTT_HOST` / `VIETLOTT_PORT` | `127.0.0.1` / `5000` | API bind address (Docker: `0.0.0.0:8000`) |
| `VIETLOTT_LOG_LEVEL` | `INFO` | `DEBUG` … `CRITICAL` |
| `VIETLOTT_LOG_FORMAT` | `text` | `text` or `json` (one object per line, with `request_id`) |

Generate an admin token with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

## HTTP API

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/healthz` | – | Liveness |
| GET | `/readyz` | – | `200` once `game_config.json` and `predictions.json` exist, else `503` |
| GET | `/data/<file>` | – | Exactly the documents the static site publishes (allow-listed) |
| GET | `/api/status` | – | Data availability per game |
| GET | `/api/predictions[/<game>]` | – | Stored predictions |
| GET | `/api/history/<game>?page=&per_page=` | – | Newest-first history; `per_page` ≤ 100 |
| GET | `/api/analysis/<game>` | – | Statistical / digit analysis (cached) |
| POST | `/api/quick-predict/<game>` | rate limited | 5 fresh statistical predictions |
| POST | `/api/collect-data` | bearer + rate limited | Refresh upstream data |
| POST | `/api/train` | bearer + rate limited | Retrain models and regenerate predictions |

Errors share one envelope: `{"error": "<code>", "message": "<safe text>", "request_id": "<id>"}`.
Every response carries `X-Request-ID` (a valid incoming one is propagated).

```bash
curl -X POST -H "Authorization: Bearer $VIETLOTT_ADMIN_TOKEN" localhost:5000/api/train
```

## Security model

- **Untrusted upstream data** — every record is type- and range-checked (ints in range, unique where
  required, 3-digit strings for digit games, printable/length-capped ids and dates); malformed lines
  are skipped and counted. The frontend escapes every data-derived value before inserting HTML.
- **Command execution** — `git` runs without a shell, with `--` before positional arguments and a
  fixed executable; the repo URL is allow-listed to `https://github.com`, blocking `ext::`/`file://`
  helpers and SSRF targets. Every git call gets a minimal environment (no inherited `GIT_*`, no
  credential prompts, no system gitconfig), hooks and fsmonitor disabled, and only the URL's protocol
  allowed — so a tampered checkout cannot execute code.
- **Admin endpoints** — disabled unless `VIETLOTT_ADMIN_TOKEN` is set; constant-time token comparison;
  rate limited *before* authentication (slows brute force); one heavy job at a time (`409` otherwise).
- **Input validation** — game ids are checked against the registry; pagination is bounded; request
  bodies over 16 KiB are rejected; file names served from disk are allow-listed.
- **Headers** — strict CSP (`script-src 'self'`, `frame-ancestors 'none'`), `nosniff`, `DENY` framing,
  referrer and permissions policies, HSTS over HTTPS. The same policy is emitted to Cloudflare Pages
  through a generated `_headers` file. Font Awesome is loaded with Subresource Integrity.
- **Secrets** — never logged: the log formatter masks bearer tokens and `token=/password=/api_key=`
  values; `Settings.__repr__` hides the admin token; error responses never include exception text.
- **Supply chain** — pinned Python dependencies audited with `pip-audit`, GitHub Actions pinned to
  commit SHAs, base image pinned by digest, pinned `wrangler` version, least-privilege workflow
  permissions, deploy gated on CI for code changes.
- **Transport** — waitress serves plain HTTP; terminate TLS at a reverse proxy before exposing the
  admin endpoints, and set `VIETLOTT_TRUSTED_PROXIES` accordingly.

## Performance

Measured on the real dataset (Keno 90 772 draws, Bingo 18 98 760 draws) on a desktop CPU:

| Stage | Before | After |
|-------|--------|-------|
| Backtest, all 7 games × 200 plays | ≈ 15 min (one full Keno re-analysis = 2.28 s, repeated per play) | **5.0 s** (`RollingStatistics`, O(n)) |
| ML prediction feature extraction | whole history (≈ 100k windows) for one row | last window only |
| API history page | full reversed copy of the history per request | slice of the requested page |
| API analysis / data reads | re-parse multi-MB JSON per request | mtime-validated in-process cache |

## Production runbook

| Symptom | Check | Action |
|---------|-------|--------|
| `/readyz` returns `503` | `checks` field in the response | Run the data job: `python build.py --skip-site` (or the Docker one-shot command) |
| Deploy shows stale data | Workflow logs: `using cached upstream data (refresh failed)` | Upstream/GitHub outage; the build continues on the cached checkout. Re-run when upstream recovers |
| Build exits `1` | JSON log line `build failed` with `exc` | `DataSourceError` = upstream; `StorageError` = disk/corrupt file; fix and re-run the failed stage with `--skip-*` flags |
| Build exits `2` | stderr `Configuration error: ...` | Fix the named `VIETLOTT_*` variable |
| API returns `429` | `Retry-After` header | Expected throttling; raise `VIETLOTT_RATE_LIMIT_PER_MINUTE` if legitimate |
| API returns `409` on train | Another job running | Wait for `job finished` log line |
| Need to trace a request | `X-Request-ID` response header | `grep` the id in JSON logs (`request_id` field) |

Build stages are idempotent and individually skippable:
`python build.py [--skip-collect] [--skip-train] [--skip-autoplay] [--skip-site]`.
Exit codes: `0` ok · `1` pipeline failure · `2` configuration error · `130` interrupted.

## Development

```bash
pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-dev.txt

ruff check . && ruff format --check .        # lint + format
mypy backend build.py --ignore-missing-imports
bandit -q -r backend build.py -ll
pytest --cov --cov-fail-under=80             # full suite (~1 min)
pytest -m "not slow"                         # skip real model-training tests
pip-audit -r requirements.txt
```

CI (`.github/workflows/ci.yml`) runs lint, types, tests with an 80 % coverage gate, dependency audit
and a Docker build + smoke test on every pull request; pushes to `main` run it before deploying.

## Known limitations

- Predictions are not better than chance; "confidence" is the mean model probability / historical hit
  rate (%) of the chosen numbers, **not** a probability of winning.
- The Bingo 18 and Keno backtests use a simplified prize table that does not model their real bet
  types (Bingo 18 draws are three dice); their ROI figures are therefore not meaningful.
- Power-ball numbers are parsed and displayed but not predicted.

## License

[MIT](./LICENSE)
