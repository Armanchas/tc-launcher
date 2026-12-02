import os
import sys

import pytest

from tclauncher import platforms
from tclauncher.config import ConfigManager


def test_is_windows_matches_the_interpreter():
    assert platforms.IS_WINDOWS == sys.platform.startswith("win")


def test_get_runner_returns_a_runner_with_the_full_contract(tmp_path):
    config = ConfigManager(config_file=str(tmp_path / "config.json"))
    runner = platforms.get_runner(config)
    for name in ("is_running", "launch", "stop", "write_steam_appid",
                 "build_command", "needs_first_run_setup"):
        assert callable(getattr(runner, name)), f"runner is missing {name}()"
    assert runner.user_stopped is False


def test_runner_module_matches_the_platform():
    expected = "runner_windows" if platforms.IS_WINDOWS else "runner_linux"
    assert platforms._runner_module().__name__.endswith(expected)


def test_preflight_is_dispatched_and_returns_str_or_none():
    result = platforms.steam_preflight_issue("")
    assert result is None or isinstance(result, str)


def test_diagnostic_lines_is_dispatched_and_returns_a_list():
    lines = platforms.diagnostic_lines({}, "/tmp")
    assert isinstance(lines, list)
    assert all(isinstance(line, str) for line in lines)


# --- the game's local app data (Saved/Paks for the pre-Play check) ---

def test_saved_paks_dir_is_beside_the_game_log(tmp_path):

    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    config.wine_prefix = str(tmp_path / "prefix")
    logs = os.path.dirname(platforms.game_log_path(config))
    assert platforms.saved_paks_dir(config) == os.path.join(os.path.dirname(logs), "Paks")


@pytest.mark.skipif(not platforms.IS_WINDOWS, reason="LOCALAPPDATA is Windows-only")
def test_local_appdata_is_localappdata_on_windows(monkeypatch, tmp_path):

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    assert platforms.local_appdata_dir(config) == str(tmp_path)


@pytest.mark.skipif(platforms.IS_WINDOWS, reason="the prefix is Linux-only")
def test_local_appdata_is_inside_the_prefix_on_linux(tmp_path):

    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    config.wine_prefix = str(tmp_path / "prefix")
    assert platforms.local_appdata_dir(config) == os.path.join(
        str(tmp_path / "prefix"), "drive_c", "users", "steamuser", "AppData", "Local")
