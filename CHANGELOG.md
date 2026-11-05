# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [2.0.0] - 2026-11-05 — production hardening

### Breaking

- Python **3.12+** required (was unpinned, CI used 3.11).
- Backend is a package: run `python -m backend.app` (the old `python backend/app.py` still works).
  Library functions take an explicit `Settings` instead of module-level `DATA_DIR`.
- `POST /api/train` and `POST /api/collect-data` now require `Authorization: Bearer $VIETLOTT_ADMIN_TOKEN`
  and are disabled when the token is unset.
- Removed the absolute `frontend/data` symlink; the API serves the same documents at `/data/<file>`.
- `confidence` of statistical and digit predictions is now the mean historical hit rate (%) instead
  of a random number, so values are lower (≈ 10 % for 6/55) and honest.
- Unused dependencies removed: `pandas`, `requests`, `beautifulsoup4`. `waitress` added.

### Added

- `config.py`: validated, immutable settings from `VIETLOTT_*` environment variables.
- `errors.py`, `games.py`, `storage.py`, `security.py`, `logging_setup.py`, `static_export.py`.
- Structured logging (text/JSON) with request ids and secret masking; `/healthz` and `/readyz`.
- Rate limiting (per client, separate admin/public budgets), job lock (`409`), body-size limit,
  CORS opt-in, CSP and security headers (Flask and generated Cloudflare Pages `_headers`), SRI for
  Font Awesome, optional trusted-proxy support (`VIETLOTT_TRUSTED_PROXIES`).
- Reproducible runs with `VIETLOTT_SEED`.
- `build.py` flags `--skip-collect/--skip-train/--skip-autoplay/--skip-site` and exit codes 0/1/2/130.
- Test suite: 180 tests (unit, integration with real git and the Flask client, fuzzed parsers,
  concurrency), 98 % branch coverage.
- `pyproject.toml` (ruff, pytest, coverage), pinned `requirements.txt` + `requirements-dev.txt`.
- Multi-stage, non-root `Dockerfile` with health check; `.dockerignore`.
- `.github/workflows/ci.yml`: ruff, bandit, mypy, pytest with 80 % coverage gate, pip-audit, Docker
  build + smoke test.

### Changed

- Backtest uses `RollingStatistics`: 7-game backtest ≈ 15 min → ≈ 5 s on the real dataset.
- ML prediction computes features for the latest window only.
- API history pagination slices instead of copying the whole history; JSON reads are cached.
- Deploy workflow runs the CI gate on pushes, installs pinned dependencies, pins `wrangler`,
  pins GitHub Actions to commit SHAs; Docker base image pinned by digest.

### Fixed

- Upstream JSONL read without `encoding="utf-8"` (broke on Windows); one malformed line aborted the import.
- git failures were silently ignored; `/tmp` path hard-coded (broke on Windows); leftover checkouts
  with read-only git objects could not be removed on Windows.
- ML prediction ignored the most recent draw.
- Odd/even strategy always picked 3 + 3 numbers regardless of the game's pick count.
- `analyze([])` crashed with division by zero; unknown game types silently fell back to Power 6/55.
- `POST /api/quick-predict/<digit game>` and `/api/analysis/<digit game>` crashed.
- Invalid `page`/`per_page` returned `500`; internal exception text was returned to clients.
- Non-atomic JSON writes could leave truncated files.
- Several analysis renderers inserted data into `innerHTML` without escaping.

### Security

Findings from the internal audit and an independent red-team review (no critical/high issues remain):
unauthenticated job triggering (DoS), missing input validation, error-detail leakage, XSS sinks,
wildcard CORS, missing CSP/headers, unpinned `wrangler@latest`, shared-`/tmp` git checkout,
inherited git environment, rate-limit key collapse behind proxies, uncapped CPU on digit
quick-predict, and recursive deletion of a misconfigured source directory — all addressed above.

## [1.0.0]

- Initial PoC: LSTM, Random Forest, statistical and digit models; static dashboard on Cloudflare Pages.
