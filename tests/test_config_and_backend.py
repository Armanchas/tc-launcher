import json

from tclauncher.backend import BackendClient, ServerDiscoveryStatus
from tclauncher.config import DEFAULT_DISCORD_CLIENT_ID, GAME_EXE_RELPATH, ConfigManager


def test_config_roundtrip(tmp_path):
    path = str(tmp_path / "config.json")
    config = ConfigManager(config_file=path)
    config.server_discovery_addr = "http://example.com"
    config.session_id = "abc"
    config.access_token = "tok"
    config.run_args = ["-log"]
    config.env_vars = {"A": "1"}
    config.use_mangohud = True
    config.save()

    loaded = ConfigManager(config_file=path)
    loaded.load()
    assert loaded.server_discovery_addr == "http://example.com"
    assert loaded.session_id == "abc"
    assert loaded.access_token == "tok"
    assert loaded.run_args == ["-log"]
    assert loaded.env_vars == {"A": "1"}
    assert loaded.use_mangohud is True


def test_game_exe_missing(tmp_path):
    """True only when the folder is the game (it has Prospect/) and the exe is
    gone -- a mod uninstall or an antivirus took it. Never for an unset or
    unrelated folder, which still reads as "game files not set"."""
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    config.game_dir = ""
    assert not config.game_exe_missing()

    game = tmp_path / "game"
    game.mkdir()
    config.game_dir = str(game)
    assert not config.game_exe_missing()          # no Prospect/ at all

    (game / "Prospect").write_text("not a folder")
    assert not config.game_exe_missing()          # Prospect is a file
    (game / "Prospect").unlink()

    exe = game / GAME_EXE_RELPATH
    exe.parent.mkdir(parents=True)
    assert config.game_exe_missing()              # the game, minus its exe
    assert not config.has_valid_game_dir()

    exe.write_bytes(b"MZ")
    assert not config.game_exe_missing()
    assert config.has_valid_game_dir()


def test_game_exe_missing_ignores_cwd_when_unset(tmp_path, monkeypatch):
    """An empty game_dir must not resolve Prospect/ against the cwd."""
    (tmp_path / "Prospect").mkdir()
    monkeypatch.chdir(tmp_path)
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    config.game_dir = ""
    assert not config.game_exe_missing()


def test_config_reads_prospect_og_style_file(tmp_path):
    """A config written by the original Windows launcher must load cleanly."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "backend_data": {"backend_api": "http://api"},
        "server_discovery_addr": "http://server",
        "session_id": "s",
        "refresh_token": "r",
        "exp": 123,
        "run_args": [],
    }))
    config = ConfigManager(config_file=str(path))
    config.load()
    assert config.server_discovery_addr == "http://server"
    assert config.refresh_token == "r"
    assert config.access_token == ""  # key absent in a legacy-era file
    assert config.wine_prefix  # Linux default filled in


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.headers = {}
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_discover_handles_426(tmp_path, monkeypatch):
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    client = BackendClient(config)
    monkeypatch.setattr(client.session, "get", lambda url, timeout=None: _FakeResponse(426))
    assert client.discover("http://x") == ServerDiscoveryStatus.LAUNCHER_OUTDATED


def test_discover_ok_stores_backend_data(tmp_path, monkeypatch):
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    client = BackendClient(config)
    payload = {"backend_game": "g", "steam_auth": "s", "analytics": "a", "backend_api": "api"}
    monkeypatch.setattr(client.session, "get", lambda url, timeout=None: _FakeResponse(200, payload))
    assert client.discover("http://x") == ServerDiscoveryStatus.OK
    assert config.backend_data == payload


def test_discover_error(tmp_path, monkeypatch):
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    client = BackendClient(config)

    def boom(url, timeout=None):
        raise ConnectionError("no route")

    monkeypatch.setattr(client.session, "get", boom)
    assert client.discover("http://x") == ServerDiscoveryStatus.UNKNOWN_ERROR


def test_save_replaces_atomically(tmp_path, monkeypatch):
    import os as os_mod
    path = str(tmp_path / "config.json")
    config = ConfigManager(config_file=path)
    config.session_id = "abc"

    replaced = []
    real_replace = os_mod.replace

    def recording_replace(src, dst):
        replaced.append((src, dst))
        real_replace(src, dst)

    monkeypatch.setattr("tclauncher.config.os.replace", recording_replace)
    config.save()

    assert replaced == [(path + ".tmp", path)]
    assert not os_mod.path.exists(path + ".tmp")
    with open(path) as f:
        assert json.load(f)["session_id"] == "abc"


def test_failed_save_preserves_existing_config(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    first = ConfigManager(config_file=str(path))
    first.session_id = "keep-me"
    first.save()

    second = ConfigManager(config_file=str(path))
    second.load()
    second.session_id = "lost-on-crash"

    def exploding_dump(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("tclauncher.config.json.dump", exploding_dump)
    try:
        second.save()
        assert False, "save() should have raised"
    except OSError:
        pass

    assert json.loads(path.read_text())["session_id"] == "keep-me"
    assert not (tmp_path / "config.json.tmp").exists()


def test_discord_presence_defaults_on_and_round_trips(tmp_path):
    from tclauncher.config import ConfigManager

    path = str(tmp_path / "config.json")
    c = ConfigManager(path)
    assert c.discord_presence is True
    assert c.discord_client_id == DEFAULT_DISCORD_CLIENT_ID

    c.discord_presence = False
    c.discord_client_id = "123456789012345678"
    c.save()

    reloaded = ConfigManager(path)
    reloaded.load()
    assert reloaded.discord_presence is False
    assert reloaded.discord_client_id == "123456789012345678"


def test_a_fresh_config_has_a_usable_discord_client_id(tmp_path):
    c = ConfigManager(config_file=str(tmp_path / "config.json"))
    assert c.discord_client_id == DEFAULT_DISCORD_CLIENT_ID
    assert DEFAULT_DISCORD_CLIENT_ID.isdigit()


def test_an_empty_stored_id_falls_back_to_the_default(tmp_path):
    """Existing Linux configs already have this key on disk, often empty.
    An empty string must not beat the shipped default."""
    path = tmp_path / "config.json"
    path.write_text('{"discord_client_id": ""}')
    c = ConfigManager(config_file=str(path))
    c.load()
    assert c.discord_client_id == DEFAULT_DISCORD_CLIENT_ID


def test_a_user_set_id_still_wins(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"discord_client_id": "999"}')
    c = ConfigManager(config_file=str(path))
    c.load()
    assert c.discord_client_id == "999"


def test_concurrent_saves_never_fail_or_corrupt(tmp_path):
    """The keep-alive saves from its own thread while the GUI or a worker may
    save too; a shared temp file let two writers trample each other."""
    import threading

    path = tmp_path / "config.json"
    config = ConfigManager(config_file=str(path))
    errors = []

    def writer():
        for _ in range(50):
            try:
                config.save()
            except Exception as e:  # noqa: BLE001 -- the failure is the finding
                errors.append(e)

    threads = [threading.Thread(target=writer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert json.loads(path.read_text())["exp"] == 0


def test_gamescope_keys_roundtrip(tmp_path):
    path = str(tmp_path / "config.json")
    config = ConfigManager(config_file=path)
    config.load()
    assert config.use_gamescope is False and config.gamescope_args == ""
    config.use_gamescope = True
    config.gamescope_args = "-f"
    config.save()
    again = ConfigManager(config_file=path)
    again.load()
    assert again.use_gamescope is True and again.gamescope_args == "-f"


def test_identity_keys_roundtrip(tmp_path):
    path = str(tmp_path / "config.json")
    config = ConfigManager(config_file=path)
    config.load()
    assert (config.steam_id, config.steam_name) == ("", "")
    config.steam_id, config.steam_name = "76561198000000000", "Armin"
    config.save()
    again = ConfigManager(config_file=path)
    again.load()
    assert (again.steam_id, again.steam_name) == ("76561198000000000", "Armin")


# --- the Online section's public reads ---

def _online_client(tmp_path, monkeypatch, response):
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    config.backend_data = {"backend_api": "http://s"}
    client = BackendClient(config)
    calls = []

    def get(url, params=None, timeout=None):
        calls.append((url, params))
        return response

    monkeypatch.setattr(client.session, "get", get)
    return client, calls


def test_players_online_returns_names(tmp_path, monkeypatch):
    client, calls = _online_client(tmp_path, monkeypatch,
                                   _FakeResponse(200, {"success": True, "players": ["A", "B"]}))
    assert client.players_online() == ["A", "B"]
    assert calls[0][0] == "http://s/players/online"


def test_players_online_rejects_non_list(tmp_path, monkeypatch):
    client, _ = _online_client(tmp_path, monkeypatch, _FakeResponse(200, {"players": "A"}))
    assert client.players_online() is None
    client, _ = _online_client(tmp_path, monkeypatch, _FakeResponse(200, {"players": ["A", 3]}))
    assert client.players_online() == ["A"]


def test_players_online_without_server_is_none(tmp_path, monkeypatch):
    client, calls = _online_client(tmp_path, monkeypatch, _FakeResponse(200, {"players": []}))
    client.config.backend_data = None
    assert client.players_online() is None
    assert client.recent_matches() is None
    assert calls == []


def test_recent_matches_query_and_shape(tmp_path, monkeypatch):
    matches = [{"id": "m", "created_at": 1}]
    client, calls = _online_client(tmp_path, monkeypatch,
                                   _FakeResponse(200, {"success": True, "matches": matches}))
    assert client.recent_matches(10) == matches
    url, params = calls[0]
    assert url == "http://s/matches/history"
    assert params == {"page_size": 10, "include_players": "true"}


def test_recent_matches_rejects_non_list(tmp_path, monkeypatch):
    client, _ = _online_client(tmp_path, monkeypatch, _FakeResponse(200, {"matches": {}}))
    assert client.recent_matches() is None


def test_recent_matches_429_is_none(tmp_path, monkeypatch):
    client, _ = _online_client(tmp_path, monkeypatch, _FakeResponse(429))
    assert client.recent_matches() is None
    assert client.players_online() is None


def test_download_config_keys_roundtrip(tmp_path):
    path = str(tmp_path / "config.json")
    config = ConfigManager(config_file=path)
    config.game_manifest_url = "https://x.example/m.json"
    config.discord_welcome_shown = True
    config.save()
    loaded = ConfigManager(config_file=path)
    loaded.load()
    assert loaded.game_manifest_url == "https://x.example/m.json"
    assert loaded.discord_welcome_shown is True
    assert loaded.manifest_url() == "https://x.example/m.json"


def test_manifest_url_falls_back_to_the_constant(tmp_path):
    from tclauncher.config import GAME_MANIFEST_URL
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    assert config.game_manifest_url == ""
    assert config.discord_welcome_shown is False
    assert config.manifest_url() == GAME_MANIFEST_URL


def test_both_build_scripts_bundle_zstandard():
    """PyInstaller cannot see zstandard's C backend; a build without the hidden
    import would only fail at the first download."""
    import pathlib
    scripts = pathlib.Path(__file__).resolve().parent.parent / "scripts"
    for name in ("build-appimage.sh", "build-windows.ps1"):
        assert "zstandard.backend_c" in (scripts / name).read_text(encoding="utf-8"), name
