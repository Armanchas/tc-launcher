"""Game download from the R2 bucket: manifest model and validation.

UI-free. The manifest is untrusted input -- every path in it becomes a file
written under the game folder -- so `parse_manifest` is strict.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote, urljoin

import requests

import xxhash

from . import mods
from .backend import USER_AGENT
from .config import is_game_dir, is_partial_install

MANIFEST_FORMAT = 1
CONCURRENCY = 4
HASH_CHUNK = 4 * 1024 * 1024
_HASH_RE = re.compile(r"[0-9a-f]{32}")


class ManifestError(Exception):
    """The manifest could not be fetched or is not one we accept."""


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    xxh128: str
    zsize: int


@dataclass(frozen=True)
class Manifest:
    build: str
    base_url: str
    files: tuple[FileEntry, ...]

    def object_url(self, entry: FileEntry) -> str:
        return self.base_url + quote(entry.path, safe="/") + ".zst"

    @property
    def total_size(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def total_zsize(self) -> int:
        return sum(f.zsize for f in self.files)


def _safe_path(path: object) -> str:
    if not isinstance(path, str) or not path or "\\" in path or path.startswith("/"):
        raise ManifestError(f"unsafe path in manifest: {path!r}")
    parts = path.split("/")
    if ":" in parts[0] or any(p in ("", ".", "..") for p in parts):
        raise ManifestError(f"unsafe path in manifest: {path!r}")
    return path


def _count(value: object, what: str) -> int:
    # bool is an int subclass; a JSON `true` is not a size.
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ManifestError(f"bad {what} in manifest: {value!r}")
    return value


def parse_manifest(data: object, manifest_url: str) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("manifest is not a JSON object")
    if data.get("format") != MANIFEST_FORMAT or isinstance(data.get("format"), bool):
        raise ManifestError(f"unsupported manifest format: {data.get('format')!r}")
    build, base, raw = data.get("build"), data.get("base"), data.get("files")
    if not isinstance(build, str) or not build:
        raise ManifestError("manifest has no build")
    if not isinstance(base, str):
        raise ManifestError("manifest has no base")
    if not isinstance(raw, list) or not raw:
        raise ManifestError("manifest lists no files")

    files: list[FileEntry] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ManifestError("manifest file entry is not an object")
        path = _safe_path(item.get("path"))
        key = path.lower()
        if key in seen:
            raise ManifestError(f"duplicate path in manifest: {path!r}")
        seen.add(key)
        digest = item.get("xxh128")
        if not isinstance(digest, str) or not _HASH_RE.fullmatch(digest):
            raise ManifestError(f"bad xxh128 for {path!r}")
        files.append(FileEntry(path, _count(item.get("size"), "size"),
                               digest, _count(item.get("zsize"), "zsize")))
    return Manifest(build, urljoin(manifest_url, base), tuple(files))


def fetch_manifest(url: str, session: requests.Session | None = None) -> Manifest:
    getter = session or requests
    try:
        resp = getter.get(url, headers={"User-Agent": USER_AGENT}, timeout=(3, 10))
    except requests.RequestException as e:
        raise ManifestError(f"could not fetch the manifest: {e}") from e
    if resp.status_code != 200:
        raise ManifestError(f"manifest fetch answered HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise ManifestError("manifest is not JSON") from e
    return parse_manifest(data, url)


class Cancelled(Exception):
    """The user cancelled a check or download."""


@dataclass(frozen=True)
class FileJob:
    entry: FileEntry
    dest: str  # absolute target path


@dataclass(frozen=True)
class Progress:
    phase: str  # "checking" (bytes hashed) or "downloading" (compressed bytes)
    done: int
    total: int
    bytes_per_sec: float = 0.0


def _target(game_dir: str, entry: FileEntry, mod_paths: set[str]) -> str:
    parts = entry.path.split("/")
    if entry.path.lower() in mod_paths:
        return os.path.join(game_dir, mods.ORIGINALS_DIR, *parts)
    return os.path.join(game_dir, *parts)


def target_path(game_dir: str, entry: FileEntry) -> str:
    """Where `entry` belongs: the game path, or the kept original when an
    installed mod owns that path (the mod check verifies the live file)."""
    return _target(game_dir, entry, mods.mod_file_paths(game_dir))


def plan_install(manifest: Manifest, game_dir: str) -> list[FileJob]:
    """Jobs for targets that are missing or of the wrong size (no hashing)."""
    mod_paths = mods.mod_file_paths(game_dir)
    jobs = []
    for e in manifest.files:
        dest = _target(game_dir, e, mod_paths)
        try:
            ok = os.path.getsize(dest) == e.size
        except OSError:
            ok = False
        if not ok:
            jobs.append(FileJob(e, dest))
    return jobs


def _hash_matches(path: str, entry: FileEntry, tick: Callable[[int], None]) -> bool:
    h = xxhash.xxh128()
    with open(path, "rb") as f:
        while chunk := f.read(HASH_CHUNK):
            h.update(chunk)
            tick(len(chunk))
    return h.hexdigest() == entry.xxh128


def plan_repair(manifest: Manifest, game_dir: str,
                on_progress: Callable[[Progress], None] | None = None,
                cancel: threading.Event | None = None) -> list[FileJob]:
    """Hash every existing target; jobs for missing, wrong-size or wrong-hash
    files. Files not in the manifest are never looked at."""
    mod_paths = mods.mod_file_paths(game_dir)
    total = manifest.total_size
    done = 0

    def check_cancel() -> None:
        if cancel is not None and cancel.is_set():
            raise Cancelled()

    def tick(n: int) -> None:
        nonlocal done
        done += n
        if on_progress:
            on_progress(Progress("checking", done, total))
        check_cancel()

    jobs = []
    expected = 0
    for e in manifest.files:
        check_cancel()
        expected += e.size
        dest = _target(game_dir, e, mod_paths)
        try:
            ok = os.path.getsize(dest) == e.size
            if ok:
                ok = _hash_matches(dest, e, tick)
        except OSError:
            ok = False
        if not ok:
            jobs.append(FileJob(e, dest))
        if done < expected:  # skipped or unreadable: count it so progress ends at 100%
            done = expected
            if on_progress:
                on_progress(Progress("checking", done, total))
    return jobs


def free_space_needed(jobs: list[FileJob], concurrency: int = CONCURRENCY) -> int:
    """Final sizes plus the compressed files in flight at once."""
    sizes = sorted((j.entry.zsize for j in jobs), reverse=True)
    return sum(j.entry.size for j in jobs) + sum(sizes[:concurrency])


def free_space_shortfall(game_dir: str, jobs: list[FileJob]) -> int:
    """Bytes missing for `jobs` (0 when there is enough room), measured on the
    nearest existing ancestor of `game_dir`."""
    probe = os.path.abspath(game_dir)
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return max(0, free_space_needed(jobs) - shutil.disk_usage(probe).free)


def resolve_install_dir(path: str) -> str:
    """The folder to install into: `path` itself when it is new, empty or already
    ours, else a `The Cycle` subfolder so a download never mixes into other files."""
    if not os.path.exists(path):
        return path
    try:
        empty = os.path.isdir(path) and not os.listdir(path)
    except OSError:
        empty = False
    if empty or is_partial_install(path) or is_game_dir(path):
        return path
    return os.path.join(path, "The Cycle")
