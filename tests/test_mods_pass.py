"""The mod pass after a game download or repair: install every mod the
server offers that is not up to date, and never touch anything when the
server's list cannot be fetched.

It also breaks a loop: tc_update owns the exe, the live exe is gone (an
antivirus), a repair puts the vanilla exe into mod-originals/ by design, and
the folder stays "exe missing" until the mod is reinstalled.
"""

import json
import os
import zipfile

from tclauncher import verify
from tclauncher.config import GAME_EXE_RELPATH, ConfigManager
from tclauncher.mods import MOD_FILE, ORIGINALS_DIR, ModManager, ModPassResult, ModStatus

EXE = GAME_EXE_RELPATH.replace(os.sep, "/")
PAK_A = "Prospect/Content/Paks/a_P.pak"
PAK_B = "Prospect/Content/Paks/b_P.pak"


class _Backend:
    """remote_mods() returns `remote` (None = the fetch failed). Nothing is
    ever downloaded: archives are put in the cache, and a mod whose archive is
    missing fails its download."""

    def __init__(self, remote):
        self.remote = remote

    def remote_mods(self):
        return None if self.remote is None else dict(self.remote)

    def download(self, url, path, on_progress=None):
        raise OSError(f"no network in tests: {url}")


def _setup(tmp_path, monkeypatch, remote=None):
    monkeypatch.setattr("tclauncher.mods.LAUNCHER_USERDIR", str(tmp_path / "user"))
    game = tmp_path / "game"
    (game / EXE).parent.mkdir(parents=True)
    (game / EXE).write_bytes(b"vanilla exe")
    config = ConfigManager(config_file=str(tmp_path / "config.json"))
    config.game_dir = str(game)
    backend = _Backend(remote if remote is not None else {})
    return ModManager(config, backend), backend, game


def _release(manager, mod_id, name, files, cached=True):
    """A mod release; its archive sits in the cache unless `cached` is False.
    `integrity` is what a correct install hashes to."""
    remote = {"id": mod_id, "name": name, "author": "a", "version": "1",
              "hash": "", "integrity": "", "url": f"https://example.invalid/{name}"}
    path = os.path.join(manager.cache_dir, manager._archive_name(remote))
    with zipfile.ZipFile(path, "w") as z:
        for member, data in files.items():
            z.writestr(member, data)
    remote["hash"] = verify.get_file_xxh128(path)
    # The integrity of a correct install, computed the way check_mod_integrity does.
    scratch = os.path.join(os.path.dirname(manager.cache_dir), f"scratch-{name}")
    with zipfile.ZipFile(path) as z:
        z.extractall(scratch)
    from pathlib import Path
    remote["integrity"] = verify.get_files_xxh128(Path(scratch), [Path(m) for m in files], None)
    if not cached:
        os.remove(path)
    return remote


def test_pass_installs_not_installed_and_corrupted(tmp_path, monkeypatch):
    manager, backend, game = _setup(tmp_path, monkeypatch)
    a = _release(manager, "x/a", "Mod A", {PAK_A: b"a"})
    b = _release(manager, "x/b", "Mod B", {PAK_B: b"b"})
    backend.remote = {a["id"]: a, b["id"]: b}
    # B is installed, then corrupted.
    manager.load_mods()
    manager.install_mod(next(m for m in manager.get_mods_with_statuses(False) if m.id == "x/b"))
    (game / PAK_B).write_bytes(b"tampered")
    assert {m.id: m.status for m in manager.get_mods_with_statuses()} == {
        "x/a": ModStatus.NOT_INSTALLED, "x/b": ModStatus.CORRUPTED_INSTALLATION}
    assert [m.id for m in manager.pending_mods()] == ["x/a", "x/b"]

    seen = []
    result = manager.install_pending(seen.append)

    assert result == ModPassResult(ok=True, installed=("Mod A", "Mod B"))
    assert (game / PAK_A).read_bytes() == b"a"
    assert (game / PAK_B).read_bytes() == b"b"
    assert manager.pending_mods() == []
    assert seen and all(0 <= f <= 1 for f in seen)
    assert seen == sorted(seen)
    assert seen[-1] == 1


def test_pass_with_nothing_pending_installs_nothing(tmp_path, monkeypatch):
    manager, backend, game = _setup(tmp_path, monkeypatch)
    a = _release(manager, "x/a", "Mod A", {PAK_A: b"a"})
    backend.remote = {a["id"]: a}
    assert manager.install_pending().installed == ("Mod A",)
    assert manager.install_pending() == ModPassResult(ok=True)


def test_pass_unavailable_when_list_fails(tmp_path, monkeypatch):
    manager, backend, game = _setup(tmp_path, monkeypatch)
    a = _release(manager, "x/a", "Mod A", {PAK_A: b"a"})
    backend.remote = {a["id"]: a}
    manager.install_pending()
    record = (game / MOD_FILE).read_text()
    cached = sorted(os.listdir(manager.cache_dir))

    backend.remote = None
    result = manager.install_pending()

    assert result == ModPassResult(ok=False, unavailable=True)
    assert (game / MOD_FILE).read_text() == record   # nothing pruned
    assert (game / PAK_A).read_bytes() == b"a"         # nothing uninstalled
    assert sorted(os.listdir(manager.cache_dir)) == cached


def test_pass_continues_after_one_failure(tmp_path, monkeypatch):
    manager, backend, game = _setup(tmp_path, monkeypatch)
    a = _release(manager, "x/a", "Mod A", {PAK_A: b"a"}, cached=False)  # download fails
    b = _release(manager, "x/b", "Mod B", {PAK_B: b"b"})
    backend.remote = {a["id"]: a, b["id"]: b}

    result = manager.install_pending()

    assert result == ModPassResult(ok=False, installed=("Mod B",), failed=("Mod A",))
    assert not (game / PAK_A).exists()
    assert (game / PAK_B).read_bytes() == b"b"


def test_pass_never_raises(tmp_path, monkeypatch):
    manager, backend, game = _setup(tmp_path, monkeypatch)

    def boom():
        raise RuntimeError("broken")
    monkeypatch.setattr(manager, "load_mods", boom)
    assert manager.install_pending() == ModPassResult(ok=False, unavailable=True)


def test_mod_owned_exe_restored_by_pass(tmp_path, monkeypatch):
    """The loop: tc_update owns the exe, the live one is deleted, the vanilla
    one is kept in mod-originals/ -- the folder is "exe missing". The pass
    reinstalls the mod and the folder is the game again."""
    manager, backend, game = _setup(tmp_path, monkeypatch)
    mod = _release(manager, "antykoko/tc_update", "TC Update",
                   {EXE: b"modded exe", PAK_A: b"pak"})
    backend.remote = {mod["id"]: mod}
    manager.install_pending()
    assert (game / ORIGINALS_DIR / EXE).read_bytes() == b"vanilla exe"
    os.remove(game / EXE)  # an antivirus quarantines the edited exe
    assert manager.config.game_exe_missing()
    assert not manager.config.has_valid_game_dir()

    result = manager.install_pending()

    assert result == ModPassResult(ok=True, installed=("TC Update",))
    assert (game / EXE).read_bytes() == b"modded exe"
    assert (game / ORIGINALS_DIR / EXE).read_bytes() == b"vanilla exe"
    from tclauncher.config import is_game_dir
    assert is_game_dir(manager.config.game_dir)
    assert not manager.config.game_exe_missing()
    assert json.loads((game / MOD_FILE).read_text())[mod["id"]]["version"] == "1"


def test_failed_reinstall_leaves_the_mod_uninstalled_with_the_original_back(tmp_path, monkeypatch):
    """A reinstall uninstalls first; if its extraction then fails, the record
    must not still list the mod -- or the next attempt "uninstalls" it again
    and deletes the vanilla exe that was just put back."""
    manager, backend, game = _setup(tmp_path, monkeypatch)
    mod = _release(manager, "antykoko/tc_update", "TC Update", {EXE: b"modded exe"})
    backend.remote = {mod["id"]: mod}
    assert manager.install_pending().ok
    (game / EXE).write_bytes(b"tampered")  # corrupted: a reinstall is due

    def broken_extract(self, *a, **k):
        raise OSError("disk full")
    from zipfile import ZipFile
    real_extract = ZipFile.extractall
    monkeypatch.setattr(ZipFile, "extractall", broken_extract)
    result = manager.install_pending()
    assert result == ModPassResult(ok=False, failed=("TC Update",))
    assert (game / EXE).read_bytes() == b"vanilla exe"
    assert mod["id"] not in json.loads((game / MOD_FILE).read_text())
    assert [m.status for m in manager.pending_mods()] == [ModStatus.NOT_INSTALLED]

    monkeypatch.setattr(ZipFile, "extractall", real_extract)
    assert manager.install_pending() == ModPassResult(ok=True, installed=("TC Update",))
    assert (game / EXE).read_bytes() == b"modded exe"
    assert (game / ORIGINALS_DIR / EXE).read_bytes() == b"vanilla exe"
