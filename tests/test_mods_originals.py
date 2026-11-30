"""A mod that overwrites a vanilla game file gives it back when it goes.

tc_update is about to carry an edited Prospect-Win64-Shipping.exe and a
replacement xinput1_3.dll. Uninstalling used to delete every file a mod wrote,
so dropping the mod -- the server stops offering it, the player switches
servers, or a later release no longer carries the file -- left the game with
no exe at all. Installing now moves each file it is about to overwrite into
`mod-originals/` inside the game folder, and uninstalling moves it back.
"""

import json
import zipfile

import pytest

from tclauncher import verify
from tclauncher.config import ConfigManager
from tclauncher.mods import ORIGINALS_DIR, ModManager

EXE = "Prospect/Binaries/Win64/Prospect-Win64-Shipping.exe"
DLL = "Prospect/Binaries/Win64/xinput1_3.dll"
PAK = "Prospect/Content/Paks/ProspectPak_P.pak"


class _StubBackend:
    def __init__(self, remote):
        self.remote = remote

    def remote_mods(self):
        return self.remote

    def download(self, url, path, on_progress=None):
        raise AssertionError("tests put every archive in the cache first")


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr("tclauncher.mods.LAUNCHER_USERDIR", str(tmp_path / "user"))
    game = tmp_path / "game"
    for rel, data in ((EXE, b"vanilla exe"), (DLL, b"vanilla dll")):
        (game / rel).parent.mkdir(parents=True, exist_ok=True)
        (game / rel).write_bytes(data)
    config = ConfigManager(config_file=str(tmp_path / "config.json"))
    config.game_dir = str(game)
    manager = ModManager(config, _StubBackend({}))
    return manager, game


def _release(manager, version, files):
    """A mod release whose archive is already in the cache, so nothing downloads."""
    remote = {"id": "antykoko/tc_update", "name": "M", "author": "a", "version": version,
              "hash": "", "integrity": "i", "url": "u"}
    path = f"{manager.cache_dir}/{manager._archive_name(remote)}"
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    remote["hash"] = verify.get_file_xxh128(path)
    manager.remote_mods = {remote["id"]: remote}
    return remote


def _install(manager, remote):
    mods = manager.get_mods_with_statuses(refresh=False)
    manager.install_mod(next(m for m in mods if m.id == remote["id"]))


def test_install_keeps_the_vanilla_file_it_overwrites(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    _install(manager, _release(manager, "1", {EXE: b"modded exe"}))
    assert (game / EXE).read_bytes() == b"modded exe"
    assert (game / ORIGINALS_DIR / EXE).read_bytes() == b"vanilla exe"


def test_uninstall_puts_the_vanilla_file_back(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    _install(manager, _release(manager, "1", {EXE: b"modded exe", PAK: b"pak"}))
    manager.uninstall_mod(manager.installed_mods["antykoko/tc_update"])
    assert (game / EXE).read_bytes() == b"vanilla exe"
    assert not (game / ORIGINALS_DIR / EXE).exists()
    assert not (game / PAK).exists()


def test_an_update_that_drops_the_file_restores_it(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    _install(manager, _release(manager, "1", {EXE: b"modded exe", DLL: b"modded dll"}))
    _install(manager, _release(manager, "2", {DLL: b"modded dll 2"}))
    assert (game / EXE).read_bytes() == b"vanilla exe"
    assert (game / DLL).read_bytes() == b"modded dll 2"
    assert (game / ORIGINALS_DIR / DLL).read_bytes() == b"vanilla dll"


def test_a_repair_keeps_the_vanilla_original(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    remote = _release(manager, "1", {EXE: b"modded exe"})
    _install(manager, remote)
    (game / EXE).write_bytes(b"edited by hand")
    _install(manager, remote)
    assert (game / EXE).read_bytes() == b"modded exe"
    assert (game / ORIGINALS_DIR / EXE).read_bytes() == b"vanilla exe"


def test_a_server_that_stops_offering_the_mod_gets_vanilla_back(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    _install(manager, _release(manager, "1", {EXE: b"modded exe"}))
    manager.backend.remote = {}
    assert manager.load_mods() is True
    assert (game / EXE).read_bytes() == b"vanilla exe"
    assert json.loads((game / "mods.json").read_text()) == {}


def test_an_existing_original_is_never_replaced(tmp_path, monkeypatch):
    """Left over from an install that never recorded itself: what sits in the
    game folder may be a mod file, and the original already kept is the vanilla one."""
    manager, game = _setup(tmp_path, monkeypatch)
    kept = game / ORIGINALS_DIR / EXE
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"vanilla exe")
    (game / EXE).write_bytes(b"half-written modded exe")
    _install(manager, _release(manager, "1", {EXE: b"modded exe"}))
    assert kept.read_bytes() == b"vanilla exe"
    manager.uninstall_mod(manager.installed_mods["antykoko/tc_update"])
    assert (game / EXE).read_bytes() == b"vanilla exe"


def test_a_failed_extraction_puts_the_originals_back(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    remote = _release(manager, "1", {EXE: b"modded exe"})

    def broken_extract(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(zipfile.ZipFile, "extractall", broken_extract)
    with pytest.raises(OSError):
        _install(manager, remote)
    assert (game / EXE).read_bytes() == b"vanilla exe"
    assert not (game / ORIGINALS_DIR / EXE).exists()
    assert "antykoko/tc_update" not in manager.installed_mods


def test_an_archive_path_cannot_reach_outside_the_game_folder(tmp_path, monkeypatch):
    manager, game = _setup(tmp_path, monkeypatch)
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"not the game's")
    _install(manager, _release(manager, "1", {"../outside.txt": b"x"}))
    assert outside.read_bytes() == b"not the game's"
    # Nothing inside the game was overwritten, so nothing may be kept. (The
    # old check, mod-originals/../outside.txt, could not fail on Linux: the
    # path resolves only if mod-originals exists. Windows resolves ".." by
    # text, to the game/outside.txt extraction rightly wrote.)
    assert not (game / ORIGINALS_DIR).exists()
    manager.uninstall_mod(manager.installed_mods["antykoko/tc_update"])
    assert outside.read_bytes() == b"not the game's"
