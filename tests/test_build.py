"""Static export and the build CLI."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import build
from backend import static_export
from backend.config import Settings
from backend.errors import DataNotFoundError, DataSourceError
from backend.storage import write_json_atomic


def test_static_data_allow_list() -> None:
    names = static_export.static_data_files()
    assert "predictions.json" in names and "keno_history.json" in names and "max3d_autoplay.json" in names
    assert "keno.json" not in names
    assert len(names) == 2 + 7 * 3


def test_resolve_static_data(settings: Settings, write_game: Callable[..., Any]) -> None:
    records = write_game("power655", 70)
    history = static_export.resolve_static_data(settings, "power655_history.json")
    assert history == list(reversed(records))[: settings.max_history]
    with pytest.raises(DataNotFoundError):
        static_export.resolve_static_data(settings, "../power655.json")
    with pytest.raises(DataNotFoundError):
        static_export.resolve_static_data(settings, "predictions.json")


def test_build_site_assembles_dist(settings: Settings, write_game: Callable[..., Any]) -> None:
    write_game("mega645", 40)
    write_json_atomic(settings.data_dir / "predictions.json", {"mega645": {}})
    write_json_atomic(settings.data_dir / "game_config.json", {"mega645": {"name": "Mega 6/45"}})
    dist = static_export.build_site(settings)
    assert (dist / "index.html").is_file() and (dist / "app.js").is_file()
    assert (dist / ".nojekyll").is_file()
    assert "Content-Security-Policy" in (dist / "_headers").read_text(encoding="utf-8")
    assert json.loads((dist / "data" / "predictions.json").read_text(encoding="utf-8")) == {"mega645": {}}
    assert len(json.loads((dist / "data" / "mega645_history.json").read_text(encoding="utf-8"))) == 40
    assert not (dist / "data" / "mega645.json").exists()


def test_build_site_without_data_fails(settings: Settings) -> None:
    with pytest.raises(DataNotFoundError):
        static_export.build_site(settings)


def test_copy_frontend_skips_symlinks_and_data_dir(tmp_path: Path) -> None:
    src = tmp_path / "frontend"
    (src / "data").mkdir(parents=True)
    (src / "data" / "private.json").write_text("{}", encoding="utf-8")
    (src / "assets").mkdir()
    (src / "assets" / "a.css").write_text("body{}", encoding="utf-8")
    (src / "index.html").write_text("<html></html>", encoding="utf-8")
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    # Symlinks need privileges on Windows; the remaining assertions still apply without one.
    with contextlib.suppress(OSError, NotImplementedError):
        os.symlink(secret, src / "leak.txt")
    out = tmp_path / "out"
    static_export.copy_frontend(src, out)
    assert sorted(p.name for p in out.iterdir()) == ["assets", "index.html"]


@pytest.fixture
def env_for(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("VIETLOTT_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("VIETLOTT_DIST_DIR", str(settings.dist_dir))
    return settings


def test_build_main_runs_selected_steps(env_for: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr("backend.scraper.collect_all_data", lambda _s: calls.append("collect"))
    monkeypatch.setattr("backend.ai_engine.train_and_predict_all", lambda _s: calls.append("train"))
    monkeypatch.setattr("backend.ai_autoplay_engine.generate_all_autoplay", lambda settings: calls.append("autoplay"))
    monkeypatch.setattr("backend.static_export.build_site", lambda _s: calls.append("site"))
    assert build.main([]) == 0
    assert calls == ["collect", "train", "autoplay", "site"]
    calls.clear()
    assert build.main(["--skip-collect", "--skip-train", "--skip-site"]) == 0
    assert calls == ["autoplay"]


def test_build_main_exit_codes(env_for: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_s: Settings) -> None:
        raise DataSourceError("upstream down")

    monkeypatch.setattr("backend.scraper.collect_all_data", fail)
    assert build.main([]) == 1

    def interrupt(_s: Settings) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("backend.scraper.collect_all_data", interrupt)
    assert build.main([]) == 130

    monkeypatch.setenv("VIETLOTT_SEED", "not-a-number")
    assert build.main([]) == 2


@pytest.mark.slow
def test_build_end_to_end_without_network(
    settings: Settings, write_game: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real train + autoplay + export on synthetic data (collection skipped)."""
    for game_type in ("mega645", "max3d"):
        write_game(game_type, 70)
    write_json_atomic(settings.data_dir / "game_config.json", {})
    monkeypatch.setattr(build, "load_settings", lambda: replace(settings))
    assert build.main(["--skip-collect"]) == 0
    data = settings.dist_dir / "data"
    assert {"predictions.json", "mega645_autoplay.json", "max3d_analysis.json"} <= {p.name for p in data.iterdir()}
