"""Mod install/uninstall/integrity logic (no UI), ported from prospect-og.

Local install state lives in mods.json inside the game directory; downloaded
archives are cached under ~/.tclauncher/mods, and only each mod's current
version is kept there (prune_cache).
"""

import json
import logging
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, NamedTuple, TypedDict
from zipfile import ZipFile

from . import verify
from .backend import BackendClient
from .config import LAUNCHER_USERDIR, ConfigManager

logger = logging.getLogger(__name__)

MOD_FILE = "mods.json"
ORIGINALS_DIR = "mod-originals"


def mod_file_paths(game_dir: str) -> set[str]:
    """Every file the install record says a mod put into the game, as
    lower-cased posix paths (Windows and Wine resolve names case-insensitively).
    Never raises: an unreadable record means no mod files."""
    try:
        with open(os.path.join(game_dir, MOD_FILE), encoding="utf-8") as f:
            record = json.load(f)
        return {str(name).replace("\\", "/").lower()
                for mod in record.values() for name in mod.get("files", [])}
    except Exception:
        return set()


def installed_by_mod(game_dir: str, relpath: str) -> bool:
    """Whether an installed mod put `relpath` (e.g. a replacement DLL) into the game."""
    return relpath.replace("\\", "/").lower() in mod_file_paths(game_dir)


class ModStatus(Enum):
    NOT_INSTALLED = "Not installed"
    UPDATE_AVAILABLE = "Update available"
    CORRUPTED_INSTALLATION = "Corrupted installation"
    UP_TO_DATE = "Up-to-date"


class RemoteModManifest(TypedDict):
    id: str
    author: str
    name: str
    version: str
    hash: str        # xxh128 of the mod archive
    integrity: str   # xxh128 of all installed files
    url: str


class LocalModManifest(RemoteModManifest):
    files: list[str]


class Mod(NamedTuple):
    id: str
    local: LocalModManifest | None
    remote: RemoteModManifest
    status: ModStatus


@dataclass(frozen=True)
class ModPassResult:
    """What install_pending() did. Names are the mods' display names.
    `unavailable`: the server's mod list could not be fetched, so nothing
    was touched."""
    ok: bool
    installed: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    unavailable: bool = False


class ModManager:
    def __init__(self, config: ConfigManager, backend: BackendClient):
        self.config = config
        self.backend = backend
        self.installed_mods: dict[str, LocalModManifest] = {}
        self.remote_mods: dict[str, RemoteModManifest] = {}
        self.cache_dir = os.path.join(LAUNCHER_USERDIR, "mods")
        os.makedirs(self.cache_dir, exist_ok=True)

    def _mod_file(self) -> str:
        return os.path.join(self.config.game_dir, MOD_FILE)

    def _read_installed_mods(self):
        try:
            with open(self._mod_file(), "r", encoding="utf-8") as f:
                self.installed_mods = json.load(f)
        except FileNotFoundError:
            # No mods installed yet. The normal first-run state -- logging a
            # traceback here made a tester's log open on a scary non-problem.
            logger.debug("No mods.json yet; treating as no mods installed")
            self.installed_mods = {}
        except Exception as e:
            logger.exception(e)
            self.installed_mods = {}

    def _write_installed_mods(self):
        with open(self._mod_file(), "w", encoding="utf-8") as f:
            json.dump(self.installed_mods, f, indent=2)

    def load_mods(self) -> bool:
        """Sync local state with the server: drop mods the server no longer lists.

        Returns whether the server's list was fetched. A failed fetch prunes
        nothing and keeps the last known list; without that, an unreachable
        server deleted every installed mod.
        """
        self._read_installed_mods()
        remote = self.backend.remote_mods()
        if remote is None:
            return False
        self.remote_mods = remote

        new_mods = {}
        for mod_id, mod in self.installed_mods.items():
            if mod_id in self.remote_mods:
                new_mods[mod_id] = mod
                continue
            self.uninstall_mod(mod)
        self.installed_mods = new_mods
        self._write_installed_mods()
        self.prune_cache()
        return True

    @staticmethod
    def _archive_name(mod: RemoteModManifest) -> str:
        return f"{mod['id'].replace('/', '_')}_{mod['version']}.zip"

    def prune_cache(self):
        """Delete cached archives no mod can use any more.

        Kept: the server's current version of each offered mod (a repair
        re-extracts it without a download) and the installed version (until
        an update replaces it). Everything else is an old version or another
        server's mod; at ~100 MB per tc_update release it adds up fast. Call
        only with a freshly fetched remote list. Never raises.
        """
        keep = {self._archive_name(m) for m in self.remote_mods.values()}
        keep |= {self._archive_name(m) for m in self.installed_mods.values()}
        try:
            names = os.listdir(self.cache_dir)
        except OSError:
            return
        for name in names:
            path = os.path.join(self.cache_dir, name)
            if name in keep or not name.endswith(".zip") or not os.path.isfile(path):
                continue
            try:
                os.remove(path)
                logger.info("Removed old mod archive %s", name)
            except OSError as e:
                logger.warning("Couldn't remove old mod archive %s: %s", name, e)

    def check_mod_integrity(self, local_mod: LocalModManifest, remote_mod: RemoteModManifest) -> bool:
        paths = [Path(file) for file in local_mod["files"]]
        local_integrity = verify.get_files_xxh128(Path(self.config.game_dir), paths, None)
        return local_integrity == remote_mod["integrity"]

    def get_mods_with_statuses(self, refresh: bool = True) -> list[Mod]:
        if refresh:
            self.load_mods()

        mods: list[Mod] = []
        for mod_id, remote_mod in self.remote_mods.items():
            local_mod = self.installed_mods.get(mod_id)
            status = ModStatus.UP_TO_DATE
            if not local_mod:
                status = ModStatus.NOT_INSTALLED
            elif local_mod["version"] != remote_mod["version"]:
                status = ModStatus.UPDATE_AVAILABLE
            elif not self.check_mod_integrity(local_mod, remote_mod):
                status = ModStatus.CORRUPTED_INSTALLATION
            mods.append(Mod(mod_id, local_mod, remote_mod, status))
        return mods

    def are_mods_installed(self, refresh: bool = True) -> bool:
        mods = self.get_mods_with_statuses(refresh)
        return all(mod.status == ModStatus.UP_TO_DATE for mod in mods)

    def pending_mods(self, refresh: bool = True) -> list[Mod]:
        """The offered mods that are not up to date (missing, outdated or corrupted)."""
        return [mod for mod in self.get_mods_with_statuses(refresh)
                if mod.status != ModStatus.UP_TO_DATE]

    def install_pending(self, on_progress: Callable[[float], None] | None = None) -> ModPassResult:
        """Install or reinstall every pending mod, in order, after a fresh
        fetch of the server's list. A failed fetch touches nothing (load_mods
        prunes only on a good one). A mod that fails is logged and the pass
        goes on. Progress is 0..1 over the whole pass. Never raises."""
        try:
            if not self.load_mods():
                return ModPassResult(ok=False, unavailable=True)
            pending = self.pending_mods(refresh=False)
        except Exception:
            logger.exception("Couldn't work out which mods to install")
            return ModPassResult(ok=False, unavailable=True)

        installed: list[str] = []
        failed: list[str] = []
        count = len(pending)
        for index, mod in enumerate(pending):
            name = mod.remote.get("name") or mod.id

            def step(fraction: float, index: int = index):
                if on_progress is not None:
                    on_progress((index + min(max(fraction, 0.0), 1.0)) / count)

            try:
                self.install_mod(mod, step)
                installed.append(name)
            except Exception:
                logger.exception("Mod pass: couldn't install %s", name)
                failed.append(name)
            step(1.0)
        return ModPassResult(ok=not failed, installed=tuple(installed), failed=tuple(failed))

    def attestation(self) -> str:
        """The mod digest reported to the server (`PUT /launcher/attestation`).

        Call only right after are_mods_installed() returned True. Then every
        offered mod's installed files hash to its server `integrity`, so the
        server's expected value -- manifest_digest over the offered mods'
        integrity, skipping mods without one -- is exactly what hashing the
        installation would give, without re-reading the files.
        """
        return verify.manifest_digest({
            mod_id: mod["integrity"]
            for mod_id, mod in self.remote_mods.items()
            if mod.get("integrity")
        })

    def get_mod_file_paths(self) -> set[Path]:
        paths = set()
        for mod in self.installed_mods.values():
            for file in mod["files"]:
                paths.add(Path(file))
        return paths

    def _member_path(self, root: str, name: str) -> str | None:
        """Where `extractall` puts archive member `name` under `root`, or None
        if nothing would land there. Same rules as zipfile: drive and leading
        separators dropped, and every "", "." and ".." component skipped -- so
        a recorded "../x" names the file extraction wrote, never one outside."""
        parts = [p for p in os.path.splitdrive(name)[1].replace("\\", "/").split("/")
                 if p not in ("", ".", "..")]
        return os.path.join(root, *parts) if parts else None

    def _original_path(self, name: str) -> str | None:
        return self._member_path(os.path.join(self.config.game_dir, ORIGINALS_DIR), name)

    def _keep_originals(self, names: list[str]) -> list[str]:
        """Move each game file the archive is about to overwrite into
        ORIGINALS_DIR, and return the names moved. A file whose original is
        already kept is left to be overwritten: the kept one is the vanilla
        file, and what sits in the game may be a mod's, from an install that
        never recorded itself."""
        moved = []
        for name in names:
            target = self._member_path(self.config.game_dir, name)
            kept = self._original_path(name)
            if target is None or kept is None or not os.path.isfile(target) or os.path.exists(kept):
                continue
            os.makedirs(os.path.dirname(kept), exist_ok=True)
            os.replace(target, kept)
            moved.append(name)
        return moved

    def _restore_original(self, name: str):
        target = self._member_path(self.config.game_dir, name)
        kept = self._original_path(name)
        if target is not None and kept is not None and os.path.isfile(kept):
            os.replace(kept, target)

    def uninstall_mod(self, mod: LocalModManifest):
        """Delete what the mod wrote and put back any game file it replaced."""
        for file in mod["files"]:
            filepath = self._member_path(self.config.game_dir, file)
            if filepath is not None and os.path.exists(filepath):
                os.remove(filepath)
            self._restore_original(file)

    def install_mod(self, mod: Mod, on_progress: Callable | None = None):
        """Install or reinstall a mod; updates mods.json. Raises on failure."""
        if mod.status != ModStatus.NOT_INSTALLED and mod.local is not None:
            self.uninstall_mod(mod.local)
            # Recorded as gone before extracting: if extraction fails, the
            # record must not list files that are no longer the mod's, or the
            # next attempt "uninstalls" them again -- deleting the vanilla
            # files uninstall_mod just put back.
            self.installed_mods.pop(mod.id, None)
            self._write_installed_mods()
        files = self._download_and_extract(mod.remote, on_progress)
        self.installed_mods[mod.id] = {**mod.remote, "files": files}
        self._write_installed_mods()
        self.prune_cache()

    def _download_and_extract(self, mod: RemoteModManifest, on_progress: Callable | None = None) -> list[str]:
        cache_path = os.path.join(self.cache_dir, self._archive_name(mod))

        def _cached_hash_ok(path: str, expected_hash: str) -> bool:
            h = verify.get_file_xxh128(path)
            if h != expected_hash:
                logger.warning(f"Mod hash mismatch, got: {h}, expected: {expected_hash}")
                return False
            return True

        if not os.path.exists(cache_path) or not _cached_hash_ok(cache_path, mod["hash"]):
            self.backend.download(mod["url"], cache_path, on_progress)

        with ZipFile(cache_path) as z:
            files = [name for name in z.namelist() if not name.endswith("/")]
            moved = self._keep_originals(files)
            try:
                z.extractall(self.config.game_dir)
            except BaseException:
                # mods.json will not list these files, so nothing would ever
                # put the originals back: do it now, over whatever was written.
                for name in moved:
                    self._restore_original(name)
                raise
        return files
