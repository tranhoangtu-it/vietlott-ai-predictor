"""Vietlott Predictor - Flask API server.

Serves the dashboard (``frontend/``), its data documents (``/data/*``) and a JSON API.

Hardening:
* Read-only endpoints are public; data-mutating jobs (collect, train) require
  ``Authorization: Bearer $VIETLOTT_ADMIN_TOKEN`` and are disabled when no token is set.
* All POST endpoints are rate limited per client; only one heavy job runs at a time.
* Inputs (game type, pagination) are validated; errors never leak internal details.
* Security headers + CSP on every response, request IDs for tracing, health probes.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar

if __package__ in (None, ""):  # allow ``python backend/app.py``
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from flask import Flask, Response, g, jsonify, request, send_from_directory
from flask_cors import CORS
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from backend.ai_engine import DigitPredictor, StatisticalPredictor, make_rng, train_and_predict_all
from backend.config import Settings, load_settings
from backend.errors import DataNotFoundError, VietlottError
from backend.games import GAME_CONFIG, number_range, player_pick_count, validate_game_type
from backend.logging_setup import configure_logging, request_id_var
from backend.scraper import collect_all_data
from backend.security import DATA_CACHE_CONTROL, HSTS_VALUE, SECURITY_HEADERS, RateLimiter, bearer_token_matches
from backend.static_export import resolve_static_data
from backend.storage import load_data

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

MAX_PER_PAGE = 100
DEFAULT_PER_PAGE = 20
QUICK_PREDICTIONS = 5
MAX_BODY_BYTES = 16 * 1024
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class BadRequestError(VietlottError):
    """Invalid query parameter; the message is safe to show to the client."""

    http_status = 400
    code = "bad_request"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.public_message = message


class JobConflictError(VietlottError):
    """A collect/train job is already running in this process."""

    http_status = 409
    code = "job_in_progress"
    public_message = "Another data job is already running"


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> tuple[Response, int]:
    response = jsonify({"error": code, "message": message, "request_id": request_id_var.get()})
    for name, value in (headers or {}).items():
        response.headers[name] = value
    return response, status


def _int_arg(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = request.args.get(name)
    if raw is None or raw == "":
        return default
    if not raw.isascii() or not raw.isdigit():
        raise BadRequestError(f"'{name}' must be a positive integer")
    value = int(raw)
    if not minimum <= value <= maximum:
        raise BadRequestError(f"'{name}' must be between {minimum} and {maximum}")
    return value


class _JobRunner:
    """Ensures only one heavy job (collect/train) runs at a time in this process."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def run(self, name: str, job: Callable[[], Any]) -> Any:
        """Run ``job``; raise :class:`JobConflictError` if another job is in progress."""
        if not self._lock.acquire(blocking=False):
            raise JobConflictError(f"job {name} rejected: another job is running")
        logger.info("job started", extra={"job": name})
        started = time.perf_counter()
        try:
            return job()
        finally:
            self._lock.release()
            logger.info("job finished", extra={"job": name, "duration_s": round(time.perf_counter() - started, 1)})


def _draws(settings: Settings, game_type: str) -> list[list[Any]]:
    records = load_data(settings.data_dir, f"{game_type}.json")
    if not isinstance(records, list) or not records:
        raise DataNotFoundError(f"no draw history for {game_type}")
    is_digit = bool(GAME_CONFIG[game_type]["digit_game"])
    low, high = (0, 0) if is_digit else number_range(game_type)
    draws: list[list[Any]] = []
    for record in records:
        nums = record.get("numbers") if isinstance(record, dict) else None
        if not isinstance(nums, list):
            continue
        if is_digit:
            clean: list[Any] = [str(n) for n in nums]
        else:
            clean = [n for n in nums if isinstance(n, int) and not isinstance(n, bool) and low <= n <= high]
        if clean:
            draws.append(clean)
    return draws


def _compute_analysis(settings: Settings, game_type: str) -> dict[str, Any]:
    cfg = GAME_CONFIG[game_type]
    draws = _draws(settings, game_type)
    if cfg["digit_game"]:
        return DigitPredictor(int(cfg["max_number"]), int(cfg["pick_count"])).analyze(draws)
    return StatisticalPredictor(number_range(game_type)[1]).analyze(draws)


class _AnalysisCache:
    """Per-game analysis: the stored training output if present, else computed and memoised
    by the draw-history file signature (so repeated requests stay cheap)."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[tuple[int, int], dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def get(self, settings: Settings, game_type: str) -> dict[str, Any]:
        stored = load_data(settings.data_dir, f"{game_type}_analysis.json")
        if isinstance(stored, dict) and stored:
            return stored
        try:
            stat = (settings.data_dir / f"{game_type}.json").stat()
        except FileNotFoundError as exc:
            raise DataNotFoundError(f"no draw history for {game_type}") from exc
        signature = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            cached = self._entries.get(game_type)
        if cached and cached[0] == signature:
            return cached[1]
        analysis = _compute_analysis(settings, game_type)
        with self._lock:
            self._entries[game_type] = (signature, analysis)
        return analysis


# ------------------------------------------------------------------------- guards
def make_rate_limited(limiter: RateLimiter) -> Callable[[F], F]:
    """Decorator factory: reject with 429 once a client exceeds the limiter budget."""

    def decorator(view: F) -> F:
        @wraps(view)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            retry_after = limiter.check(request.remote_addr or "unknown")
            if retry_after:
                return _error(429, "rate_limited", "Too many requests", {"Retry-After": str(int(retry_after) + 1)})
            return view(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


def make_admin_required(settings: Settings) -> Callable[[F], F]:
    """Decorator factory: require ``Authorization: Bearer <VIETLOTT_ADMIN_TOKEN>``."""

    def decorator(view: F) -> F:
        @wraps(view)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if settings.admin_token is None:
                return _error(403, "admin_disabled", "Admin endpoints are disabled (VIETLOTT_ADMIN_TOKEN not set)")
            if not bearer_token_matches(request.headers.get("Authorization"), settings.admin_token):
                logger.warning("admin auth failed", extra={"client": request.remote_addr})
                return _error(401, "unauthorized", "Invalid or missing bearer token", {"WWW-Authenticate": "Bearer"})
            return view(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


# ------------------------------------------------------------------------- installers
def _install_middleware(app: Flask) -> None:
    @app.before_request
    def _start_request() -> None:
        supplied = request.headers.get("X-Request-ID", "")
        rid = supplied if _REQUEST_ID_RE.fullmatch(supplied) else uuid.uuid4().hex
        g.request_id_token = request_id_var.set(rid)
        g.started = time.perf_counter()
        # Reject oversized bodies up front: no endpoint reads a body, so Flask's lazy
        # MAX_CONTENT_LENGTH check would otherwise never fire.
        if (request.content_length or 0) > MAX_BODY_BYTES:
            raise RequestEntityTooLarge()

    @app.after_request
    def _finish_request(response: Response) -> Response:
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", HSTS_VALUE)
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Request-ID"] = request_id_var.get()
        elapsed_ms = round((time.perf_counter() - g.get("started", time.perf_counter())) * 1000, 1)
        logger.info(
            "request",
            extra={"method": request.method, "path": request.path, "status": response.status_code, "duration_ms": elapsed_ms},
        )
        return response

    @app.teardown_request
    def _reset_request_id(_exc: BaseException | None) -> None:
        token = g.pop("request_id_token", None)
        if token is not None:
            request_id_var.reset(token)


def _install_error_handlers(app: Flask) -> None:
    @app.errorhandler(VietlottError)
    def _app_error(exc: VietlottError) -> tuple[Response, int]:
        log = logger.error if exc.http_status >= 500 else logger.info
        log("request failed", extra={"error_code": exc.code, "detail": str(exc)})
        return _error(exc.http_status, exc.code, exc.public_message)

    @app.errorhandler(HTTPException)
    def _http_error(exc: HTTPException) -> tuple[Response, int]:
        status = exc.code or 500
        return _error(status, (exc.name or "error").lower().replace(" ", "_"), exc.description or "")

    @app.errorhandler(Exception)
    def _unexpected(exc: Exception) -> tuple[Response, int]:
        logger.exception("unhandled error")
        return _error(500, "internal_error", "Internal server error")


def _install_frontend_routes(app: Flask, settings: Settings) -> None:
    frontend_dir = str(settings.frontend_dir)

    @app.get("/")
    def index() -> Response:
        return send_from_directory(frontend_dir, "index.html")

    @app.get("/data/<string:filename>")
    def static_data(filename: str) -> Response:
        response = jsonify(resolve_static_data(settings, filename))
        response.headers["Cache-Control"] = DATA_CACHE_CONTROL
        return response

    @app.get("/<path:path>")
    def serve_static(path: str) -> Response:
        # send_from_directory uses safe_join: traversal outside frontend/ yields 404.
        return send_from_directory(frontend_dir, path)

    @app.get("/healthz")
    def healthz() -> Response:
        return jsonify({"status": "ok"})

    @app.get("/readyz")
    def readyz() -> tuple[Response, int]:
        checks = {name: (settings.data_dir / name).is_file() for name in ("game_config.json", "predictions.json")}
        ready = all(checks.values())
        return jsonify({"status": "ready" if ready else "not_ready", "checks": checks}), 200 if ready else 503


def _install_admin_routes(app: Flask, settings: Settings) -> None:
    # Own budget: hammering admin endpoints cannot starve public quick-predict users.
    limiter = RateLimiter(settings.rate_limit_per_minute, 60.0)
    rate_limited = make_rate_limited(limiter)
    admin_required = make_admin_required(settings)
    jobs = _JobRunner()

    @app.post("/api/collect-data")
    @rate_limited
    @admin_required
    def api_collect_data() -> Response:
        data = jobs.run("collect-data", lambda: collect_all_data(settings))
        counts = {k: len(v) for k, v in data.items()}
        return jsonify({"success": True, "counts": counts, "message": "Data collected successfully"})

    @app.post("/api/train")
    @rate_limited
    @admin_required
    def api_train() -> Response:
        results = jobs.run("train", lambda: train_and_predict_all(settings))
        return jsonify({"success": True, "games_trained": list(results), "message": "Models trained and predictions generated"})


def _install_read_routes(app: Flask, settings: Settings) -> None:
    limiter = RateLimiter(settings.rate_limit_per_minute, 60.0)
    rate_limited = make_rate_limited(limiter)
    analyses = _AnalysisCache()
    rng = make_rng(settings.seed)

    @app.get("/api/status")
    def status() -> Response:
        return jsonify(
            {
                "status": "running",
                "data_available": {gt: (settings.data_dir / f"{gt}.json").is_file() for gt in GAME_CONFIG},
                "predictions_available": (settings.data_dir / "predictions.json").is_file(),
                "admin_enabled": settings.admin_enabled,
                "timestamp": datetime.now().isoformat(),
            }
        )

    @app.get("/api/predictions")
    def get_all_predictions() -> Response:
        predictions = load_data(settings.data_dir, "predictions.json")
        if not isinstance(predictions, dict):
            raise DataNotFoundError("predictions not generated")
        return jsonify(predictions)

    @app.get("/api/predictions/<string:game_type>")
    def get_predictions(game_type: str) -> Response:
        validate_game_type(game_type)
        predictions = load_data(settings.data_dir, "predictions.json")
        if not isinstance(predictions, dict) or game_type not in predictions:
            raise DataNotFoundError(f"no predictions for {game_type}")
        return jsonify(predictions[game_type])

    @app.get("/api/history/<string:game_type>")
    def get_history(game_type: str) -> Response:
        validate_game_type(game_type)
        page = _int_arg("page", 1, 1, 1_000_000)
        per_page = _int_arg("per_page", DEFAULT_PER_PAGE, 1, MAX_PER_PAGE)
        records = load_data(settings.data_dir, f"{game_type}.json")
        if not isinstance(records, list) or not records:
            raise DataNotFoundError(f"no draw history for {game_type}")
        total = len(records)
        # Newest first without copying the whole (possibly ~100k) history.
        end = max(total - (page - 1) * per_page, 0)
        start = max(end - per_page, 0)
        return jsonify(
            {
                "data": records[start:end][::-1],
                "total": total,
                "page": page,
                "per_page": per_page,
                "total_pages": (total + per_page - 1) // per_page,
            }
        )

    @app.get("/api/analysis/<string:game_type>")
    def get_analysis(game_type: str) -> Response:
        return jsonify(analyses.get(settings, validate_game_type(game_type)))

    @app.post("/api/quick-predict/<string:game_type>")
    @rate_limited
    def quick_predict(game_type: str) -> Response:
        validate_game_type(game_type)
        cfg = GAME_CONFIG[game_type]
        # Both branches reuse the cached analysis: per-request cost is independent of history size.
        analysis = analyses.get(settings, game_type)
        if cfg["digit_game"]:
            predictor = DigitPredictor(int(cfg["max_number"]), int(cfg["pick_count"]), rng)
            predictions = predictor.predict_from_analysis(analysis, QUICK_PREDICTIONS)
        else:
            stat = StatisticalPredictor(number_range(game_type)[1], rng)
            predictions = stat.predict_from_analysis(analysis, player_pick_count(game_type), QUICK_PREDICTIONS)
        return jsonify({"predictions": predictions, "game_type": game_type, "generated_at": datetime.now().isoformat()})


def create_app(settings: Settings | None = None) -> Flask:
    """Application factory."""
    settings = settings or load_settings()
    app = Flask(__name__, static_folder=None)
    app.config.update(MAX_CONTENT_LENGTH=MAX_BODY_BYTES)
    app.json.sort_keys = False  # type: ignore[attr-defined]
    app.extensions["vietlott_settings"] = settings
    if settings.cors_origins:
        CORS(app, resources={r"/api/*": {"origins": list(settings.cors_origins)}})

    if settings.trusted_proxies:
        # Only trust X-Forwarded-* from the configured number of proxy hops, so rate limiting
        # keys on the real client and HTTPS is detected (HSTS) behind a TLS-terminating proxy.
        n = settings.trusted_proxies
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)  # type: ignore[method-assign]
    _install_middleware(app)
    _install_error_handlers(app)
    _install_frontend_routes(app, settings)
    _install_admin_routes(app, settings)
    _install_read_routes(app, settings)
    return app


def _bootstrap(settings: Settings) -> None:
    """First run: collect data and train models if they are missing (original behaviour)."""
    if not (settings.data_dir / "power655.json").is_file():
        logger.info("first run: collecting data")
        collect_all_data(settings)
    if not (settings.data_dir / "predictions.json").is_file():
        logger.info("first run: training models")
        train_and_predict_all(settings)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: ``python -m backend.app [--no-bootstrap]``."""
    import argparse

    from waitress import serve

    parser = argparse.ArgumentParser(description="Vietlott AI Predictor server")
    parser.add_argument("--no-bootstrap", action="store_true", help="do not collect/train when data is missing")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
    except VietlottError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        return 2
    configure_logging(settings.log_level, settings.log_format)
    if not args.no_bootstrap:
        try:
            _bootstrap(settings)
        except VietlottError:
            logger.exception("bootstrap failed; serving whatever data is available")
    logger.info("server starting", extra={"host": settings.host, "port": settings.port})
    serve(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        threads=8,
        ident="vietlott",
        max_request_body_size=MAX_BODY_BYTES,
        channel_timeout=60,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
