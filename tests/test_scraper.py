"""Scraper: parsers (including hostile/fuzzed input) and git synchronisation."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from backend import scraper
from backend.config import Settings
from backend.errors import DataSourceError
from backend.games import GAME_FILES
from backend.storage import load_data


def write_jsonl(path: Path, rows: list[Any]) -> Path:
    lines = [r if isinstance(r, str) else json.dumps(r, ensure_ascii=False) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# ----------------------------------------------------------------------------- parsers
def test_power655_parses_main_and_power(tmp_path: Path) -> None:
    path = write_jsonl(
        tmp_path / "p.jsonl",
        [
            {"date": "2020-01-02", "id": "00001", "result": [38, 5, 10, 14, 23, 24, 35]},
            {"date": "2020-01-01", "id": "00000", "result": [1, 2, 3, 4, 5, 6]},  # no power
        ],
    )
    records = scraper.parse_power655(path)
    assert records[0] == {"draw_id": "#00001", "date": "2020-01-02", "numbers": [5, 10, 14, 23, 24, 38], "power": 35}
    assert records[1]["power"] == 0


@pytest.mark.parametrize(
    "result",
    [
        [1, 2, 3, 4, 5, 99, 7],  # out of range
        [1, 2, 3, 4, 5, 0, 7],
        [1, 1, 2, 3, 4, 5, 7],  # duplicate
        [1, 2, 3, 4, 5, "6", 7],  # wrong type
        [1, 2, 3, 4, 5, True, 7],  # bool is an int subclass
        [1, 2, 3, 4, 5, 6.0, 7],
        [1, 2, 3, 4, 5, 6, 56],  # power out of range
        [1, 2, 3],
        "1,2,3,4,5,6",
        None,
    ],
)
def test_power655_rejects_invalid_results(tmp_path: Path, result: Any) -> None:
    path = write_jsonl(tmp_path / "p.jsonl", [{"date": "2020-01-01", "id": "1", "result": result}])
    assert scraper.parse_power655(path) == []


def test_malformed_lines_are_skipped_not_fatal(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = write_jsonl(
        tmp_path / "m.jsonl",
        ["{broken", "[1,2,3]", "", '"just a string"', {"date": "2020-01-01", "id": "7", "result": [1, 2, 3, 4, 5, 6]}],
    )
    records = scraper.parse_mega645(path)
    assert [r["draw_id"] for r in records] == ["#7"]
    assert any("skipped malformed" in r.getMessage() for r in caplog.records)


def test_keno_requires_twenty_numbers_and_keeps_raw_id(tmp_path: Path) -> None:
    good = {"date": "2022-12-04", "id": "#0110271", "result": list(range(80, 60, -1))}
    short = {"date": "2022-12-04", "id": "#2", "result": list(range(1, 20))}
    records = scraper.parse_keno(write_jsonl(tmp_path / "k.jsonl", [good, short]))
    assert len(records) == 1
    assert records[0]["draw_id"] == "#0110271"
    assert records[0]["numbers"] == list(range(61, 81))


def test_bingo18_allows_repeated_dice_and_recomputes_bad_total(tmp_path: Path) -> None:
    rows = [
        {"date": "2024-12-03", "id": "1", "result": [2, 2, 6], "total": 10, "large_small": "Nhỏ"},
        {"date": "2024-12-03", "id": "2", "result": [1, 1, 1], "total": "x"},
        {"date": "2024-12-03", "id": "3", "result": [7, 1, 1]},  # not a die
    ]
    records = scraper.parse_bingo18(write_jsonl(tmp_path / "b.jsonl", rows))
    assert [r["numbers"] for r in records] == [[2, 2, 6], [1, 1, 1]]
    assert records[1]["total"] == 3
    assert records[0]["large_small"] == "Nhỏ"


def test_max3d_keeps_only_well_formed_digit_strings(tmp_path: Path) -> None:
    row = {
        "date": "2021-09-14",
        "id": "00001",
        "result": {"Giải Đặc biệt": ["740", "<script>", "12"], "Giải Nhất": ["355", 87], "Giải ba": ["001"]},
    }
    (record,) = scraper.parse_max3d(write_jsonl(tmp_path / "3d.jsonl", [row]))
    assert record["numbers"] == ["740", "355"]
    assert record["prize_1st"] == "740"
    assert record["prize_2nd"] == ""
    assert record["all_prizes"]["Giải Đặc biệt"] == ["740"]


def test_max3dplus_caps_numbers_at_six(tmp_path: Path) -> None:
    row = {
        "date": "2021-09-14",
        "id": "1",
        "result": {"Giải Đặc biệt": ["001", "002"], "Giải Nhất": ["003", "004", "005"], "Giải Nhì": ["006", "007", "008"]},
    }
    (record,) = scraper.parse_max3dplus(write_jsonl(tmp_path / "p.jsonl", [row]))
    assert record["numbers"] == ["001", "002", "003", "004", "006", "007"]


def test_digit_game_without_valid_numbers_is_skipped(tmp_path: Path) -> None:
    row = {"date": "2021-09-14", "id": "1", "result": {"Giải Đặc biệt": ["abc"]}}
    assert scraper.parse_max3d(write_jsonl(tmp_path / "p.jsonl", [row])) == []


def test_identifiers_are_sanitised(tmp_path: Path) -> None:
    row = {"date": "2020-01-01\x00<b>extra", "id": "1\n2" + "9" * 100, "result": [1, 2, 3, 4, 5, 6]}
    (record,) = scraper.parse_mega645(write_jsonl(tmp_path / "x.jsonl", [row]))
    assert record["date"] == "2020-01-01"
    assert "\n" not in record["draw_id"]
    assert len(record["draw_id"]) <= 33


def test_parsers_survive_fuzzed_input(tmp_path: Path) -> None:
    """Random junk must never raise, and anything accepted must be in range."""
    rng = random.Random(99)
    junk_values: list[Any] = [None, True, -1, 0, 1, 99999, 3.5, "1", "", [], {}, [1, 2], {"a": [1]}, "x" * 50]

    def junk() -> Any:
        kind = rng.random()
        if kind < 0.4:
            return [rng.choice([*junk_values, *range(1, 81)]) for _ in range(rng.randint(0, 25))]
        if kind < 0.6:
            return {rng.choice(["Giải Đặc biệt", "Giải Nhất", 1, ""]): [rng.choice([*junk_values, "123"])] for _ in range(3)}
        return rng.choice(junk_values)

    rows = [
        {"date": rng.choice(junk_values), "id": rng.choice(junk_values), "result": junk(), "total": junk()} for _ in range(400)
    ]
    path = write_jsonl(tmp_path / "fuzz.jsonl", rows)
    for game_type, parser in scraper.PARSERS.items():
        for record in parser(path):
            assert isinstance(record["date"], str) and isinstance(record["draw_id"], str)
            assert record["numbers"], game_type
            if game_type in ("max3d", "max3dplus"):
                assert all(isinstance(n, str) and len(n) == 3 and n.isdigit() for n in record["numbers"])
            else:
                assert all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in record["numbers"])


def test_parse_source_dir_sorts_and_skips_missing(tmp_path: Path) -> None:
    write_jsonl(
        tmp_path / GAME_FILES["mega645"],
        [
            {"date": "2020-02-01", "id": "2", "result": [1, 2, 3, 4, 5, 6]},
            {"date": "2020-01-01", "id": "1", "result": [1, 2, 3, 4, 5, 6]},
        ],
    )
    data = scraper.parse_source_dir(tmp_path)
    assert list(data) == ["mega645"]
    assert [r["draw_id"] for r in data["mega645"]] == ["#1", "#2"]
    cfg = scraper.frontend_game_config(data)
    assert cfg["mega645"]["total_draws"] == 2
    assert cfg["power655"]["total_draws"] == 0
    assert cfg["mega645"]["schedule"]["time"] == "21:00"


# ----------------------------------------------------------------------------- git sync
pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def upstream_repo(tmp_path: Path) -> Path:
    """A local git repository shaped like vietvudanh/vietlott-data."""
    repo = tmp_path / "upstream"
    (repo / "data").mkdir(parents=True)
    write_jsonl(repo / "data" / GAME_FILES["mega645"], [{"date": "2020-01-01", "id": "1", "result": [1, 2, 3, 4, 5, 6]}])
    _git("init", "-q", "-b", "master", cwd=repo)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "add", ".", cwd=repo)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init", cwd=repo)
    return repo


def _local(settings: Settings, repo: Path) -> Settings:
    # Settings constructed directly bypass the https allow-list (only load_settings enforces it).
    return replace(settings, source_repo_url=repo.as_uri())


@pytestmark_git
def test_collect_all_data_end_to_end_with_real_git(settings: Settings, upstream_repo: Path) -> None:
    local = _local(settings, upstream_repo)
    data = scraper.collect_all_data(local)
    assert list(data) == ["mega645"]
    assert load_data(local.data_dir, "mega645.json")[0]["numbers"] == [1, 2, 3, 4, 5, 6]
    assert load_data(local.data_dir, "game_config.json")["mega645"]["total_draws"] == 1

    # Upstream publishes a new draw -> refresh picks it up.
    write_jsonl(
        upstream_repo / "data" / GAME_FILES["mega645"],
        [
            {"date": "2020-01-01", "id": "1", "result": [1, 2, 3, 4, 5, 6]},
            {"date": "2020-01-03", "id": "2", "result": [7, 8, 9, 10, 11, 12]},
        ],
    )
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "new draw", cwd=upstream_repo)
    assert len(scraper.collect_all_data(local)["mega645"]) == 2


@pytestmark_git
def test_refresh_failure_falls_back_to_cached_checkout(settings: Settings, upstream_repo: Path) -> None:
    local = _local(settings, upstream_repo)
    scraper.sync_source_repo(local)
    upstream_repo.rename(upstream_repo.with_name("gone"))  # network/source "goes away"
    data_dir = scraper.sync_source_repo(local)
    assert (data_dir / GAME_FILES["mega645"]).is_file()


@pytestmark_git
def test_partial_checkout_with_readonly_objects_is_replaced(settings: Settings, upstream_repo: Path) -> None:
    """A leftover non-git directory (e.g. interrupted clone) must be removed before cloning,
    even when it contains read-only files such as git objects on Windows."""
    leftover = settings.source_dir / "objects" / "ab"
    leftover.mkdir(parents=True)
    (leftover / "obj").write_text("x", encoding="utf-8")
    (leftover / "obj").chmod(0o444)
    data_dir = scraper.sync_source_repo(_local(settings, upstream_repo))
    assert (data_dir / GAME_FILES["mega645"]).is_file()
    assert not (settings.source_dir / "objects").exists()


@pytestmark_git
def test_initial_clone_failure_raises(settings: Settings, tmp_path: Path) -> None:
    local = replace(settings, source_repo_url=(tmp_path / "missing").as_uri())
    with pytest.raises(DataSourceError, match="git clone failed"):
        scraper.sync_source_repo(local)


def test_repo_without_data_dir_raises(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_clone(args: list[str], timeout: int, scheme: str = "https") -> None:
        Path(args[-1]).mkdir(parents=True)

    monkeypatch.setattr(scraper, "_run_git", fake_clone)
    with pytest.raises(DataSourceError, match="no data/"):
        scraper.sync_source_repo(settings)


def test_no_records_raises(settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(scraper, "sync_source_repo", lambda _s: empty)
    with pytest.raises(DataSourceError, match="no valid draw records"):
        scraper.collect_all_data(settings)


def test_retries_with_backoff_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(scraper.time, "sleep", sleeps.append)
    attempts = {"n": 0}

    def flaky() -> None:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise DataSourceError("network down")

    scraper._with_retries(flaky, retries=3, description="op")
    assert attempts["n"] == 3
    assert sleeps == [2.0, 4.0]


def test_retries_exhausted_reraises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scraper.time, "sleep", lambda _s: None)

    def always_fail() -> None:
        raise DataSourceError("down")

    with pytest.raises(DataSourceError, match="down"):
        scraper._with_retries(always_fail, retries=2, description="op")


def test_run_git_timeout_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*_a: Any, **_k: Any) -> None:
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    monkeypatch.setattr(scraper.subprocess, "run", hang)
    monkeypatch.setattr(scraper.shutil, "which", lambda _n: "/usr/bin/git")
    with pytest.raises(DataSourceError, match="timed out"):
        scraper._run_git(["fetch"], timeout=1)


def test_run_git_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scraper.shutil, "which", lambda _n: None)
    with pytest.raises(DataSourceError, match="not found"):
        scraper._run_git(["clone"], timeout=1)


def test_run_git_never_uses_a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def capture(cmd: list[str], **kwargs: Any) -> None:
        seen.update(cmd=cmd, **kwargs)

    monkeypatch.setattr(scraper.subprocess, "run", capture)
    monkeypatch.setattr(scraper.shutil, "which", lambda _n: "/usr/bin/git")
    scraper._run_git(["clone", "--depth", "1", "--", "https://github.com/a/b", "/tmp/x"], timeout=5)
    cmd = seen["cmd"]
    assert cmd[0] == "/usr/bin/git"
    assert "shell" not in seen and seen["timeout"] == 5 and seen["check"] is True
    assert cmd[cmd.index("https://github.com/a/b") - 1] == "--"  # URL can never be parsed as an option
    assert "protocol.allow=never" in cmd and "protocol.https.allow=always" in cmd
    assert "core.fsmonitor=false" in cmd
    env = seen["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_CONFIG_NOSYSTEM"] == "1"


def test_git_env_drops_inherited_git_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", "/attacker/repo")
    monkeypatch.setenv("GIT_SSH_COMMAND", "touch /tmp/pwned")
    monkeypatch.setenv("VIETLOTT_ADMIN_TOKEN", "x" * 40)
    env = scraper._git_env()
    assert "GIT_DIR" not in env and "GIT_SSH_COMMAND" not in env and "VIETLOTT_ADMIN_TOKEN" not in env
    assert "PATH" in env


def test_sync_refuses_source_dir_overlapping_data(settings: Settings) -> None:
    from backend.errors import ConfigError

    with pytest.raises(ConfigError, match="VIETLOTT_SOURCE_DIR"):
        scraper.sync_source_repo(replace(settings, source_dir=settings.data_dir))
