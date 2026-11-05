"""Static data export shared by ``build.py`` (Cloudflare Pages) and the Flask ``/data`` route.

The frontend reads a fixed set of JSON documents from ``./data``. This module is the single
place that knows that contract, so the static build and the dev server stay identical and
only allow-listed file names are ever served.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from backend.config import Settings
from backend.errors import DataNotFoundError
from backend.games import GAME_CONFIG
from backend.security import pages_headers_file
from backend.storage import load_data, write_json_atomic

logger = logging.getLogger(__name__)

SHARED_FILES = ("predictions.json", "game_config.json")
PER_GAME_SUFFIXES = ("_analysis.json", "_autoplay.json")
HISTORY_SUFFIX = "_history.json"
# Frontend entries that must never be copied into the public site.
_EXCLUDED_FRONTEND_ENTRIES = frozenset({"data"})


def static_data_files() -> frozenset[str]:
    """Every file name the frontend may request under ``/data``."""
    names = set(SHARED_FILES)
    for game_type in GAME_CONFIG:
        names.add(f"{game_type}{HISTORY_SUFFIX}")
        names.update(f"{game_type}{suffix}" for suffix in PER_GAME_SUFFIXES)
    return frozenset(names)


def history_payload(data_dir: Path, game_type: str, max_history: int) -> list[Any] | None:
    """Newest-first draw history trimmed to ``max_history`` records."""
    records = load_data(data_dir, f"{game_type}.json")
    if not isinstance(records, list):
        return None
    return records[-max_history:][::-1]


def resolve_static_data(settings: Settings, filename: str) -> Any:
    """Return the document the frontend expects at ``data/<filename>``.

    Raises :class:`DataNotFoundError` for unknown names or files not generated yet.
    """
    if filename not in static_data_files():
        raise DataNotFoundError(f"not a published data file: {filename!r}")
    if filename.endswith(HISTORY_SUFFIX):
        payload = history_payload(settings.data_dir, filename.removesuffix(HISTORY_SUFFIX), settings.max_history)
    else:
        payload = load_data(settings.data_dir, filename)
    if payload is None:
        raise DataNotFoundError(f"data file not generated yet: {filename}")
    return payload


def export_static_data(settings: Settings, out_dir: Path) -> int:
    """Write every available data document into ``out_dir``; returns the number written."""
    written = 0
    for filename in sorted(static_data_files()):
        try:
            payload = resolve_static_data(settings, filename)
        except DataNotFoundError:
            logger.warning("static data file unavailable, skipped", extra={"file": filename})
            continue
        # History files are the largest; keep them compact.
        indent = None if filename.endswith(HISTORY_SUFFIX) else 2
        write_json_atomic(out_dir / filename, payload, indent=indent)
        written += 1
    return written


def copy_frontend(frontend_dir: Path, out_dir: Path) -> None:
    """Copy frontend assets into ``out_dir`` (symlinks and the dev ``data`` entry are skipped)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for src in sorted(frontend_dir.iterdir()):
        if src.name in _EXCLUDED_FRONTEND_ENTRIES or src.is_symlink():
            continue
        dst = out_dir / src.name
        if src.is_file():
            shutil.copy2(src, dst)
        elif src.is_dir():
            shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=False, ignore_dangling_symlinks=True)


def build_site(settings: Settings) -> Path:
    """Assemble the deployable static site in ``settings.dist_dir``."""
    dist = settings.dist_dir
    data_files = export_static_data(settings, dist / "data")
    if data_files == 0:
        raise DataNotFoundError("no data available to publish; run data collection first")
    copy_frontend(settings.frontend_dir, dist)
    (dist / ".nojekyll").touch()
    (dist / "_headers").write_text(pages_headers_file(), encoding="utf-8")
    total = sum(1 for p in dist.rglob("*") if p.is_file())
    logger.info("static site built", extra={"dist": str(dist), "files": total, "data_files": data_files})
    return dist
