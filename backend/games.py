"""Game registry: static description of every supported Vietlott game.

This module is the single source of truth for game identifiers. Any user-supplied game type
(URL segment, CLI flag) must go through :func:`validate_game_type` before it is used to build
a file path, which closes path-traversal style attacks at the boundary.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Final

from backend.errors import UnknownGameError

# Mapping from our game identifiers to upstream JSONL file names
# (https://github.com/vietvudanh/vietlott-data/tree/master/data).
GAME_FILES: Final = MappingProxyType(
    {
        "power655": "power655.jsonl",
        "mega645": "power645.jsonl",
        "max3d": "3d.jsonl",
        "max3dplus": "3d_pro.jsonl",
        "keno": "keno.jsonl",
        "bingo18": "bingo18.jsonl",
        "power535": "power535.jsonl",
    }
)

GAME_CONFIG: Final[dict[str, dict[str, Any]]] = {
    "power655": {"name": "Power 6/55", "max_number": 55, "pick_count": 6, "has_power": True, "digit_game": False},
    "mega645": {"name": "Mega 6/45", "max_number": 45, "pick_count": 6, "has_power": False, "digit_game": False},
    "max3d": {"name": "Max 3D", "max_number": 999, "pick_count": 3, "has_power": False, "digit_game": True},
    "max3dplus": {"name": "Max 3D+", "max_number": 999, "pick_count": 6, "has_power": False, "digit_game": True},
    "keno": {"name": "Keno", "max_number": 80, "pick_count": 20, "has_power": False, "digit_game": False},
    "bingo18": {"name": "Bingo 18", "max_number": 18, "pick_count": 3, "has_power": False, "digit_game": False},
    "power535": {"name": "Power 5/35", "max_number": 35, "pick_count": 5, "has_power": True, "digit_game": False},
}

# Draw schedule per game (days: 0=Sun, 1=Mon ... 6=Sat, matches JS Date.getDay()).
DRAW_SCHEDULE: Final[dict[str, dict[str, Any]]] = {
    "power655": {"days": [2, 4, 6], "time": "21:00", "frequency": "daily"},
    "mega645": {"days": [1, 3, 5, 0], "time": "21:00", "frequency": "daily"},
    "max3d": {"days": [1, 3, 5], "time": "21:00", "frequency": "daily"},
    "max3dplus": {"days": [2, 4, 6], "time": "21:00", "frequency": "daily"},
    "keno": {"days": [0, 1, 2, 3, 4, 5, 6], "time": "06:00-21:55", "frequency": "10min"},
    "bingo18": {"days": [0, 1, 2, 3, 4, 5, 6], "time": "06:00-21:55", "frequency": "10min"},
    "power535": {"days": [0, 1, 2, 3, 4, 5, 6], "time": "21:00", "frequency": "daily"},
}

GAME_TYPES: Final[tuple[str, ...]] = tuple(GAME_CONFIG)

# Bingo 18 draws three dice (1..6); its ``max_number`` (18) is the maximum *total*.
BINGO_DIE_MAX: Final = 6

# Keno: the house draws 20 numbers but a player picks (and we predict) at most 10.
MAX_PLAYER_PICK: Final = 10


def validate_game_type(game_type: object) -> str:
    """Return ``game_type`` if it is a registered game, otherwise raise :class:`UnknownGameError`."""
    if not isinstance(game_type, str) or game_type not in GAME_CONFIG:
        raise UnknownGameError(f"Unknown game type: {game_type!r}")
    return game_type


def game_config(game_type: str) -> dict[str, Any]:
    """Return a copy of the configuration for ``game_type`` (validated)."""
    return dict(GAME_CONFIG[validate_game_type(game_type)])


def number_range(game_type: str) -> tuple[int, int]:
    """Inclusive range of values the prediction models work with for a non-digit game.

    Bingo 18 keeps its historical 1..18 model space (draws themselves are dice 1..6 and are
    validated as such by the scraper); the backtest prize table was designed for that space.
    """
    return 1, int(game_config(game_type)["max_number"])


def player_pick_count(game_type: str) -> int:
    """How many numbers a player picks (and the engine predicts) for ``game_type``."""
    cfg = game_config(game_type)
    if cfg["digit_game"]:
        return int(cfg["pick_count"])
    return min(int(cfg["pick_count"]), MAX_PLAYER_PICK)
