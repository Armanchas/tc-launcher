"""Game download from the R2 bucket: manifest model and validation.

UI-free. The manifest is untrusted input -- every path in it becomes a file
written under the game folder -- so `parse_manifest` is strict.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urljoin

import requests

from .backend import USER_AGENT

MANIFEST_FORMAT = 1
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
