"""HTTP API integration tests (Flask test client)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from conftest import ADMIN_TOKEN
from flask import Flask
from flask.testing import FlaskClient

from backend import app as app_module
from backend.config import Settings
from backend.errors import DataSourceError
from backend.storage import write_json_atomic

AUTH = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
def app(settings: Settings) -> Flask:
    return app_module.create_app(settings)


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


# ----------------------------------------------------------------------------- probes & headers
def test_health_and_readiness(client: FlaskClient, settings: Settings) -> None:
    assert client.get("/healthz").get_json() == {"status": "ok"}
    not_ready = client.get("/readyz")
    assert not_ready.status_code == 503
    write_json_atomic(settings.data_dir / "game_config.json", {})
    write_json_atomic(settings.data_dir / "predictions.json", {})
    assert client.get("/readyz").status_code == 200


def test_security_headers_and_request_id(client: FlaskClient) -> None:
    resp = client.get("/healthz")
    assert "default-src 'self'" in resp.headers["Content-Security-Policy"]
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert len(resp.headers["X-Request-ID"]) == 32
    assert "Strict-Transport-Security" not in resp.headers  # plain HTTP
    assert client.get("/healthz", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    # Hostile request IDs are replaced, preventing log/header injection.
    for hostile in ("<script>alert(1)</script>", "a" * 65, "id with spaces", "ü"):
        replaced = client.get("/healthz", headers={"X-Request-ID": hostile}).headers["X-Request-ID"]
        assert replaced != hostile and len(replaced) == 32


def test_hsts_on_https(client: FlaskClient) -> None:
    assert "max-age" in client.get("/healthz", base_url="https://localhost").headers["Strict-Transport-Security"]


def test_api_responses_are_not_cached(client: FlaskClient) -> None:
    assert client.get("/api/status").headers["Cache-Control"] == "no-store"


# ----------------------------------------------------------------------------- frontend & data
def test_index_and_assets_served(client: FlaskClient) -> None:
    assert b"<html" in client.get("/").data.lower()
    assert client.get("/app.js").status_code == 200


@pytest.mark.parametrize("path", ["/../backend/config.py", "/..%2fbackend%2fconfig.py", "/%2e%2e/README.md", "/nope.js"])
def test_path_traversal_blocked(client: FlaskClient, path: str) -> None:
    resp = client.get(path)
    assert resp.status_code == 404
    assert b"PROJECT_ROOT" not in resp.data


def test_data_route_serves_allow_listed_files(client: FlaskClient, settings: Settings, write_game: Callable[..., Any]) -> None:
    records = write_game("mega645", 80)
    resp = client.get("/data/mega645_history.json")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"].startswith("public")
    history = resp.get_json()
    assert len(history) == settings.max_history
    assert history[0] == records[-1]  # newest first
    assert client.get("/data/mega645.json").status_code == 404  # raw file not published
    assert client.get("/data/predictions.json").status_code == 404  # not generated yet
    assert client.get("/data/..%2Fsecret.json").status_code == 404


# ----------------------------------------------------------------------------- read API
def test_status_lists_every_game(client: FlaskClient) -> None:
    body = client.get("/api/status").get_json()
    assert body["status"] == "running"
    assert len(body["data_available"]) == 7
    assert body["admin_enabled"] is True


def test_predictions_endpoints(client: FlaskClient, settings: Settings) -> None:
    assert client.get("/api/predictions").status_code == 404
    write_json_atomic(settings.data_dir / "predictions.json", {"mega645": {"predictions": {"ensemble": []}}})
    assert client.get("/api/predictions").get_json() == {"mega645": {"predictions": {"ensemble": []}}}
    assert client.get("/api/predictions/mega645").status_code == 200
    assert client.get("/api/predictions/keno").status_code == 404
    unknown = client.get("/api/predictions/evil")
    assert unknown.status_code == 404 and unknown.get_json()["error"] == "unknown_game"


def test_history_pagination(client: FlaskClient, write_game: Callable[..., Any]) -> None:
    records = write_game("mega645", 45)
    first = client.get("/api/history/mega645?per_page=20").get_json()
    assert first["total"] == 45 and first["total_pages"] == 3
    assert first["data"][0] == records[-1] and len(first["data"]) == 20
    last = client.get("/api/history/mega645?page=3&per_page=20").get_json()
    assert last["data"] == list(reversed(records[:5]))
    beyond = client.get("/api/history/mega645?page=99").get_json()
    assert beyond["data"] == []


@pytest.mark.parametrize("query", ["page=0", "page=-1", "page=abc", "per_page=101", "per_page=0", "page=1e3", "page=١"])
def test_history_rejects_bad_pagination(client: FlaskClient, write_game: Callable[..., Any], query: str) -> None:
    write_game("mega645", 10)
    resp = client.get(f"/api/history/mega645?{query}")
    assert resp.status_code == 400
    assert resp.get_json()["error"] == "bad_request"


def test_history_missing_data(client: FlaskClient) -> None:
    assert client.get("/api/history/mega645").status_code == 404


def test_analysis_computed_and_cached(
    client: FlaskClient, write_game: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    write_game("mega645", 40)
    calls = {"n": 0}
    original = app_module._compute_analysis

    def counting(*args: Any) -> Any:
        calls["n"] += 1
        return original(*args)

    monkeypatch.setattr(app_module, "_compute_analysis", counting)
    first = client.get("/api/analysis/mega645").get_json()
    second = client.get("/api/analysis/mega645").get_json()
    assert first == second and "hot_numbers" in first
    assert calls["n"] == 1


def test_analysis_digit_game(client: FlaskClient, write_game: Callable[..., Any]) -> None:
    write_game("max3d", 40)
    assert "digit_frequency" in client.get("/api/analysis/max3d").get_json()


def test_quick_predict_number_and_digit_games(client: FlaskClient, write_game: Callable[..., Any]) -> None:
    write_game("keno", 40)
    write_game("max3dplus", 40)
    keno = client.post("/api/quick-predict/keno").get_json()
    assert len(keno["predictions"]) == 5 and all(len(p["numbers"]) == 10 for p in keno["predictions"])
    digit = client.post("/api/quick-predict/max3dplus").get_json()  # crashed with AttributeError before
    assert all(len(p["numbers"]) == 6 for p in digit["predictions"])
    assert client.post("/api/quick-predict/mega645").status_code == 404
    wrong_method = client.get("/api/quick-predict/keno")  # falls through to the static handler
    assert wrong_method.status_code == 404 and wrong_method.get_json()["error"] == "not_found"


# ----------------------------------------------------------------------------- admin API
def test_admin_endpoints_disabled_without_token(settings_no_admin: Settings) -> None:
    client = app_module.create_app(settings_no_admin).test_client()
    for path in ("/api/train", "/api/collect-data"):
        resp = client.post(path, headers=AUTH)
        assert resp.status_code == 403 and resp.get_json()["error"] == "admin_disabled"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Basic {ADMIN_TOKEN}"}])
def test_admin_endpoints_require_valid_token(client: FlaskClient, headers: dict[str, str]) -> None:
    resp = client.post("/api/train", headers=headers)
    assert resp.status_code == 401
    assert resp.headers["WWW-Authenticate"] == "Bearer"


def test_train_with_token(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_module, "train_and_predict_all", lambda _s: {"mega645": {}, "keno": {}})
    body = client.post("/api/train", headers=AUTH).get_json()
    assert body == {"success": True, "games_trained": ["mega645", "keno"], "message": "Models trained and predictions generated"}


def test_collect_failure_does_not_leak_details(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_s: Settings) -> None:
        raise DataSourceError("git clone failed: fatal: /home/runner/secret-path")

    monkeypatch.setattr(app_module, "collect_all_data", boom)
    resp = client.post("/api/collect-data", headers=AUTH)
    assert resp.status_code == 502
    assert b"secret-path" not in resp.data
    assert resp.get_json()["error"] == "data_source_error"


def test_unexpected_exception_returns_generic_500(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(_s: Settings) -> None:
        raise RuntimeError("password=hunter2 in stack")

    monkeypatch.setattr(app_module, "train_and_predict_all", crash)
    resp = client.post("/api/train", headers=AUTH)
    assert resp.status_code == 500
    assert resp.get_json()["message"] == "Internal server error"
    assert b"hunter2" not in resp.data


def test_concurrent_jobs_are_rejected_with_409(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    started, release = threading.Event(), threading.Event()

    def slow_train(_s: Settings) -> dict[str, Any]:
        started.set()
        release.wait(5)
        return {}

    monkeypatch.setattr(app_module, "train_and_predict_all", slow_train)
    results: dict[str, int] = {}
    worker = threading.Thread(target=lambda: results.update(first=app.test_client().post("/api/train", headers=AUTH).status_code))
    worker.start()
    assert started.wait(5)
    second = app.test_client().post("/api/collect-data", headers=AUTH)
    release.set()
    worker.join(5)
    assert second.status_code == 409 and second.get_json()["error"] == "job_in_progress"
    assert results["first"] == 200
    # Lock is released afterwards.
    assert app.test_client().post("/api/train", headers=AUTH).status_code == 200


def test_rate_limit_applies_to_posts_including_failed_auth(settings: Settings) -> None:
    client = app_module.create_app(replace(settings, rate_limit_per_minute=3)).test_client()
    codes = [client.post("/api/train", headers={"Authorization": "Bearer guess"}).status_code for _ in range(4)]
    assert codes == [401, 401, 401, 429]
    assert int(client.post("/api/train").headers["Retry-After"]) >= 1
    # Admin abuse does not consume the public quick-predict budget (separate bucket).
    assert client.post("/api/quick-predict/keno").status_code == 404  # no data, but not 429
    assert client.get("/api/status").status_code == 200  # reads are not limited


def test_rate_limit_keys_on_forwarded_client_only_when_proxy_trusted(settings: Settings) -> None:
    def codes(app_settings: Settings) -> list[int]:
        client = app_module.create_app(replace(app_settings, rate_limit_per_minute=1)).test_client()
        return [
            client.post(
                "/api/train", headers={"X-Forwarded-For": f"203.0.113.{i}"}, environ_base={"REMOTE_ADDR": "10.0.0.1"}
            ).status_code
            for i in range(2)
        ]

    assert codes(settings) == [401, 429]  # untrusted header ignored: one shared key
    assert codes(replace(settings, trusted_proxies=1)) == [401, 401]  # real clients distinguished


def test_hsts_behind_trusted_tls_proxy(settings: Settings) -> None:
    client = app_module.create_app(replace(settings, trusted_proxies=1)).test_client()
    assert "Strict-Transport-Security" in client.get("/healthz", headers={"X-Forwarded-Proto": "https"}).headers


def test_oversized_body_rejected(client: FlaskClient) -> None:
    resp = client.post("/api/train", data=b"x" * (app_module.MAX_BODY_BYTES + 1), headers=AUTH)
    assert resp.status_code == 413


def test_cors_disabled_by_default_and_opt_in(settings: Settings) -> None:
    default = app_module.create_app(settings).test_client()
    assert "Access-Control-Allow-Origin" not in default.get("/api/status", headers={"Origin": "https://evil.example"}).headers
    allowed = app_module.create_app(replace(settings, cors_origins=("https://ok.example",))).test_client()
    ok = allowed.get("/api/status", headers={"Origin": "https://ok.example"})
    assert ok.headers["Access-Control-Allow-Origin"] == "https://ok.example"
    evil = allowed.get("/api/status", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in evil.headers


def test_main_returns_2_on_bad_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIETLOTT_PORT", "nope")
    assert app_module.main(["--no-bootstrap"]) == 2


def test_main_bootstraps_and_serves(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    calls: list[str] = []
    monkeypatch.setenv("VIETLOTT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(app_module, "collect_all_data", lambda _s: calls.append("collect"))
    monkeypatch.setattr(app_module, "train_and_predict_all", lambda _s: calls.append("train"))
    import waitress

    monkeypatch.setattr(waitress, "serve", lambda *_a, **_k: calls.append("serve"))
    assert app_module.main([]) == 0
    assert calls == ["collect", "train", "serve"]
