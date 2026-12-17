"""The official server address: the default, and the move off retired ones."""

import json

import pytest

from tclauncher.config import OFFICIAL_SERVER, ConfigManager, current_server_addr


@pytest.mark.parametrize("old", [
    "http://145.239.1.165", "http://145.239.1.165/", "http://145.239.1.165:80",
    "http://play.tc-stormrunners.xyz", " HTTP://Play.TC-StormRunners.xyz/ "])
def test_retired_addresses_become_the_official_one(old):
    assert current_server_addr(old) == OFFICIAL_SERVER == "https://play.tc-stormrunners.xyz"


@pytest.mark.parametrize("other", [
    OFFICIAL_SERVER, "http://127.0.0.1:40001", "http://127.0.0.1:8080",
    "http://100.120.190.85:40001", "http://145.239.1.165:40001",
    "http://145.239.1.165/dev", "http://145.239.1.1650", "http://[bad", "nonsense",
    "http://145.239.1.165:port"])
def test_every_other_address_is_left_alone(other):
    assert current_server_addr(other) == other


def write(path, **data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return ConfigManager(config_file=str(path))


OLD_SESSION = dict(session_id="s", access_token="a", refresh_token="r", exp=9,
                   steam_id="1", steam_name="n",
                   backend_data={"backend_api": "http://145.239.1.165"})


def test_load_moves_an_old_config_and_drops_its_session(tmp_path):
    path = tmp_path / "c.json"
    c = write(path, server_discovery_addr="http://145.239.1.165", run_args=["-log"],
              **OLD_SESSION)
    c.load()
    assert c.server_moved
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["server_discovery_addr"] == OFFICIAL_SERVER
    assert saved["backend_data"] is None  # it named the old address everywhere
    for key in ("session_id", "access_token", "refresh_token", "steam_id", "steam_name"):
        assert saved[key] == ""
    assert saved["run_args"] == ["-log"]
    again = ConfigManager(config_file=str(path))
    again.load()
    assert not again.server_moved


def test_load_keeps_another_server_and_its_session(tmp_path):
    c = write(tmp_path / "c.json", server_discovery_addr="http://127.0.0.1:40001", **OLD_SESSION)
    c.load()
    assert c.server_discovery_addr == "http://127.0.0.1:40001"
    assert c.refresh_token == "r" and c.backend_data and not c.server_moved


def test_no_server_means_the_official_one(tmp_path):
    fresh = ConfigManager(config_file=str(tmp_path / "new.json"))
    fresh.load()
    assert fresh.server_discovery_addr == OFFICIAL_SERVER and not fresh.server_moved
    unset = write(tmp_path / "c.json", server_discovery_addr=None)
    unset.load()
    assert unset.server_discovery_addr == OFFICIAL_SERVER and not unset.server_moved


def test_a_move_that_cannot_be_saved_still_applies(tmp_path, monkeypatch):
    c = write(tmp_path / "c.json", server_discovery_addr="http://145.239.1.165")

    def full():
        raise OSError("disk full")
    monkeypatch.setattr(c, "save", full)
    c.load()
    assert c.server_discovery_addr == OFFICIAL_SERVER
