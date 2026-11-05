#!/usr/bin/env python3
"""Build the static site: collect data, train models, backtest, export to ``dist/``.

Exit codes: 0 success, 1 pipeline failure, 2 configuration error, 130 interrupted.
Each step is idempotent; ``--skip-*`` flags let operators re-run a single stage.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Callable
from typing import Any

from backend.config import Settings, load_settings
from backend.errors import ConfigError, VietlottError
from backend.logging_setup import configure_logging

logger = logging.getLogger("build")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Vietlott AI Predictor - static build")
    parser.add_argument("--skip-collect", action="store_true", help="reuse existing data/ instead of pulling upstream")
    parser.add_argument("--skip-train", action="store_true", help="reuse existing predictions.json")
    parser.add_argument("--skip-autoplay", action="store_true", help="reuse existing *_autoplay.json backtests")
    parser.add_argument("--skip-site", action="store_true", help="do not assemble dist/ (data pipeline only)")
    return parser.parse_args(argv)


def _step(name: str, action: Callable[[], Any]) -> None:
    logger.info("step started", extra={"step": name})
    started = time.perf_counter()
    action()
    logger.info("step finished", extra={"step": name, "duration_s": round(time.perf_counter() - started, 1)})


def build(settings: Settings, args: argparse.Namespace) -> None:
    # Heavy imports (torch, sklearn) are deferred so ``--help`` and config errors stay fast.
    from backend.ai_autoplay_engine import generate_all_autoplay
    from backend.ai_engine import train_and_predict_all
    from backend.scraper import collect_all_data
    from backend.static_export import build_site

    if not args.skip_collect:
        _step("collect", lambda: collect_all_data(settings))
    if not args.skip_train:
        _step("train", lambda: train_and_predict_all(settings))
    if not args.skip_autoplay:
        _step("autoplay", lambda: generate_all_autoplay(settings=settings))
    if not args.skip_site:
        _step("site", lambda: build_site(settings))


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return 2
    configure_logging(settings.log_level, settings.log_format)
    try:
        build(settings, args)
    except KeyboardInterrupt:
        logger.warning("build interrupted")
        return 130
    except VietlottError:
        logger.exception("build failed")
        return 1
    logger.info("build complete", extra={"dist": str(settings.dist_dir)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
