"""Game download from the R2 bucket: manifest model and validation.

UI-free. The manifest is untrusted input -- every path in it becomes a file
written under the game folder -- so `parse_manifest` is strict.
"""

from __future__ import annotations

import collections
import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable
from urllib.parse import quote, urljoin

import requests

import xxhash
import zstandard
from requests.adapters import HTTPAdapter

from . import mods
from .backend import USER_AGENT
from .config import DOWNLOAD_STAGING_DIR, INSTALL_MARKER, is_game_dir, is_partial_install

MANIFEST_FORMAT = 1
CONCURRENCY = 4
HASH_CHUNK = 4 * 1024 * 1024
DOWNLOAD_CHUNK = 1024 * 1024
# Waits between attempts that moved no bytes: about five minutes in all (plus the
# attempts' own timeouts), so an outage of a few minutes doesn't end a download.
RETRY_DELAYS: tuple[float, ...] = (1, 2, 4, 8, 15) + (30,) * 9
STALL_AFTER = 5.0  # no bytes from any file for this long: tell the player
HTTP_TIMEOUT = (5, 30)  # connect, read
PROGRESS_INTERVAL = 0.1
SPEED_WINDOW = 5.0
_HASH_RE = re.compile(r"[0-9a-f]{32}")
# Names Windows maps to a device whatever the folder or extension.
_DEVICE_RE = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")


class ManifestError(Exception):
    """The manifest could not be fetched or is not one we accept."""


class ManifestUnreachable(ManifestError):
    """The server did not answer, or not usefully: worth another try."""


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
    if any(p in ("", ".", "..") for p in parts):
        raise ManifestError(f"unsafe path in manifest: {path!r}")
    # Legal on Linux, something else on Windows: a drive or a data stream
    # (":"), a name Windows silently trims (trailing dot or space), a device.
    if any(":" in p or p.endswith((".", " ")) or _DEVICE_RE.fullmatch(p) for p in parts):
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
        # A malformed URL is also a ValueError; retrying that is pointless.
        kind = ManifestError if isinstance(e, ValueError) else ManifestUnreachable
        raise kind(f"could not fetch the manifest: {e}") from e
    if resp.status_code >= 500 or resp.status_code in (408, 429):
        raise ManifestUnreachable(f"manifest fetch answered HTTP {resp.status_code}")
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
    # "connecting" (no totals yet), "checking" (bytes hashed) or "downloading"
    # (compressed bytes)
    phase: str
    done: int
    total: int
    bytes_per_sec: float = 0.0
    stalled: bool = False  # nothing is arriving; retrying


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


# --- the downloader ---------------------------------------------------------

logger = logging.getLogger(__name__)


class DownloadError(Exception):
    """A file could not be downloaded or placed; the message names it."""


class _Retry(Exception):
    """A network-shaped failure: retry the file, resuming its part."""


class _Stopped(Exception):
    """Another file failed; this worker gave up between chunks."""


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        logger.warning("could not remove %s: %s", path, e)


def _part_path(game_dir: str, entry: FileEntry) -> str:
    return os.path.join(game_dir, DOWNLOAD_STAGING_DIR, *entry.path.split("/")) + ".zst.part"


def _part_size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _decompress(part: str, tmp: str, entry: FileEntry, check: Callable[[], None]) -> bool:
    """Decompress `part` into `tmp`; True when size and hash match `entry`.
    Raises zstandard.ZstdError on a broken object, OSError on a write failure."""
    h = xxhash.xxh128()
    n = 0
    with open(part, "rb") as src, open(tmp, "wb") as out:
        with zstandard.ZstdDecompressor().stream_reader(
                src, read_across_frames=True, closefd=False) as reader:
            while chunk := reader.read(DOWNLOAD_CHUNK):
                check()
                n += len(chunk)
                if n > entry.size:
                    return False
                h.update(chunk)
                out.write(chunk)
    return n == entry.size and h.hexdigest() == entry.xxh128


class _Tracker:
    """Thread-safe progress over compressed bytes, throttled to ~10 per second."""

    def __init__(self, total: int, done: int, on_progress: Callable[[Progress], None]):
        self._lock = threading.Lock()
        self._on_progress = on_progress
        self.total = total
        self.done = done
        self._downloaded = 0  # only grows; the speed is measured on it
        self._samples: collections.deque[tuple[float, int]] = collections.deque()
        self._last: float | None = None
        self._last_bytes: float | None = None

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n
            if n <= 0:  # a part dropped or restarted: shown with the next chunk
                return
            self._downloaded += n
            now = time.monotonic()
            self._last_bytes = now
            if self._last is not None and now - self._last < PROGRESS_INTERVAL:
                return
            snapshot = self._snapshot(now)
        self._on_progress(snapshot)  # never under the lock

    def stalled(self) -> None:
        """An attempt failed: report it, unless other files are still flowing."""
        with self._lock:
            now = time.monotonic()
            if self._last_bytes is not None and now - self._last_bytes < STALL_AFTER:
                return
            self._samples.clear()  # the speed starts over once bytes flow again
            self._last = None
            done = max(0, min(self.done, self.total))
        self._on_progress(Progress("downloading", done, self.total, stalled=True))

    def finish(self) -> None:
        with self._lock:
            self.done = self.total
            snapshot = self._snapshot(time.monotonic())
        self._on_progress(snapshot)

    def _snapshot(self, now: float) -> Progress:
        self._last = now
        self._samples.append((now, self._downloaded))
        while len(self._samples) > 1 and now - self._samples[1][0] >= SPEED_WINDOW:
            self._samples.popleft()
        t0, d0 = self._samples[0]
        speed = (self._downloaded - d0) / (now - t0) if now > t0 else 0.0
        done = max(0, min(self.done, self.total))
        return Progress("downloading", done, self.total, speed)


class _Run:
    def __init__(self, manifest: Manifest, game_dir: str, session: requests.Session,
                 cancel: threading.Event, tracker: _Tracker):
        self.manifest = manifest
        self.game_dir = game_dir
        self.session = session
        self.cancel = cancel
        self.stop = threading.Event()
        self.tracker = tracker

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()
        if self.stop.is_set():
            raise _Stopped()

    def wait(self, delay: float) -> None:
        """Back off for `delay`, waking at once on cancel or another job's failure."""
        end = time.monotonic() + delay
        while not self.stop.is_set():
            left = end - time.monotonic()
            if left <= 0 or self.cancel.wait(min(left, 0.05)):
                return

    def job(self, job: FileJob) -> None:
        try:
            self._job(job)
        except BaseException:
            self.stop.set()  # before the pool starts the next queued job
            raise

    def _job(self, job: FileJob) -> None:
        entry, name = job.entry, job.entry.path
        part = _part_path(self.game_dir, entry)
        tmp = job.dest + ".tctmp"
        attempts = 0
        retried_corrupt = False
        while True:
            self.check()
            before = _part_size(part)
            try:
                self._fetch(entry, part)
            except (_Retry, requests.RequestException) as e:
                if _part_size(part) > before:
                    attempts = 0  # the budget is per stall, not per file
                if attempts >= len(RETRY_DELAYS):
                    reason = str(e) if isinstance(e, _Retry) else "network error"
                    logger.warning("download of %s failed: %r", name, e)
                    raise DownloadError(
                        f"Couldn't download {name} ({reason}). "
                        "Check your connection and try again.") from e
                logger.info("download of %s interrupted (%r); retrying", name, e)
                self.tracker.stalled()
                self.wait(RETRY_DELAYS[attempts])
                attempts += 1
                continue
            except OSError as e:
                raise DownloadError(f"Couldn't write {name}: {e.strerror or e}") from e

            if self._place(entry, part, tmp, job.dest):
                _remove(part)
                return
            _remove(part)
            self.tracker.add(-entry.zsize)
            if retried_corrupt:
                raise DownloadError(
                    f"{name} failed its check after downloading twice. "
                    "Try again later.")
            logger.warning("%s failed its check after download; retrying from zero", name)
            retried_corrupt = True

    def _drop_part(self, part: str, have: int) -> None:
        _remove(part)
        self.tracker.add(-have)

    def _fetch(self, entry: FileEntry, part: str) -> None:
        """Bring the part to `entry.zsize` bytes, resuming what is on disk."""
        name = entry.path
        have = _part_size(part)
        if have > entry.zsize:  # never counted in progress
            _remove(part)
            have = 0
        headers = {"User-Agent": USER_AGENT}
        if have:
            headers["Range"] = f"bytes={have}-"
        with self.session.get(self.manifest.object_url(entry), headers=headers,
                              stream=True, timeout=HTTP_TIMEOUT) as resp:
            status = resp.status_code
            if status == 416:
                if have == entry.zsize:
                    return
                self._drop_part(part, have)
                raise _Retry("the server's copy changed")
            if status == 404:
                raise DownloadError(f"{name} isn't on the download server.")
            if status in (401, 403):
                raise DownloadError(
                    f"The download server refused {name} (HTTP {status}).")
            if 400 <= status < 500 and status not in (408, 429):
                raise DownloadError(f"Download of {name} failed (HTTP {status}).")
            if status == 206 and have and _range_start(resp) == have:
                mode = "ab"
            elif status == 200:
                self.tracker.add(-have)
                have = 0
                mode = "wb"
            elif status == 206:
                self._drop_part(part, have)
                raise _Retry("the server answered a range we didn't ask for")
            else:
                raise _Retry(f"HTTP {status}")

            os.makedirs(os.path.dirname(part), exist_ok=True)
            overflow = False
            with open(part, mode) as f:
                for chunk in resp.iter_content(DOWNLOAD_CHUNK):
                    self.check()
                    if not chunk:
                        continue
                    if have + len(chunk) > entry.zsize:
                        overflow = True
                        break
                    f.write(chunk)
                    have += len(chunk)
                    self.tracker.add(len(chunk))
        if overflow:
            self._drop_part(part, have)
            raise _Retry("the server sent more than expected")
        if have != entry.zsize:
            raise _Retry("the download was cut short")

    def _place(self, entry: FileEntry, part: str, tmp: str, dest: str) -> bool:
        """Decompress and verify into `tmp`, then move it over `dest`.
        False on a hash/size mismatch or a broken object (tmp removed)."""
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            ok = _decompress(part, tmp, entry, self.check)
            if ok:
                os.replace(tmp, dest)
                return True
        except zstandard.ZstdError as e:
            logger.warning("%s: broken compressed object: %s", entry.path, e)
            ok = False
        except OSError as e:
            _remove(tmp)
            raise DownloadError(f"Couldn't write {entry.path}: {e.strerror or e}") from e
        except BaseException:
            _remove(tmp)
            raise
        _remove(tmp)
        return ok


def _range_start(resp: requests.Response) -> int | None:
    m = re.match(r"bytes (\d+)-", resp.headers.get("Content-Range", ""))
    return int(m.group(1)) if m else None


def run_jobs(manifest: Manifest, jobs: list[FileJob], game_dir: str,
             on_progress: Callable[[Progress], None], cancel: threading.Event,
             session: requests.Session | None = None,
             concurrency: int = CONCURRENCY) -> None:
    """Download, verify and place every job. Raises Cancelled or DownloadError;
    returns once every file is in place. Parts are kept for the next run.

    `on_progress` is called from worker threads (never under a lock), at most
    ~10 times a second, and once with done == total on success. An exception
    it raises inside a job is reported as a DownloadError; one raised by the
    final call propagates as-is."""
    own = session is None
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_maxsize=max(1, concurrency))
        session.mount("http://", adapter)
        session.mount("https://", adapter)
    try:
        initial = 0
        for j in jobs:
            have = _part_size(_part_path(game_dir, j.entry))
            if have <= j.entry.zsize:
                initial += have
        tracker = _Tracker(sum(j.entry.zsize for j in jobs), initial, on_progress)
        run = _Run(manifest, game_dir, session, cancel, tracker)
        errors: list[BaseException] = []
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            futures = [pool.submit(run.job, j) for j in jobs]
            for fut in as_completed(futures):
                e = fut.exception()
                if e is not None:
                    run.stop.set()
                    errors.append(e)
        if cancel.is_set():
            raise Cancelled()
        real = [e for e in errors if not isinstance(e, _Stopped)]
        if real:
            e = real[0]
            if isinstance(e, (DownloadError, Cancelled)):
                raise e
            logger.error("unexpected download failure", exc_info=e)
            raise DownloadError(f"Download failed: {e}") from e
        tracker.finish()
    finally:
        if own:
            session.close()


@dataclass(frozen=True)
class DownloadResult:
    ok: bool
    cancelled: bool = False
    error: str = ""
    files_fixed: int = 0


class GameDownloadTask:
    """One install or repair on a daemon thread (session-long work, like the
    presence tailer, not a `run_worker` job). `on_progress` runs on worker
    threads; `on_finished` runs once, on the task thread, whatever happens."""

    def __init__(self, mode: str, game_dir: str, manifest_url: str,
                 on_progress: Callable[[Progress], None],
                 on_finished: Callable[[DownloadResult], None]):
        if mode not in ("install", "repair"):
            raise ValueError(f"unknown mode {mode!r}")
        self.mode = mode
        self.game_dir = game_dir
        self.manifest_url = manifest_url
        self._on_progress = on_progress
        self._on_finished = on_finished
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("GameDownloadTask can only be started once")
        self._thread = threading.Thread(target=self._main, daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _main(self) -> None:
        try:
            result = self._run()
        except Exception as e:  # never let the UI wait forever
            logger.exception("game download failed")
            result = DownloadResult(ok=False, error=f"Download failed: {e}")
        try:
            self._on_finished(result)
        except Exception:
            logger.exception("download on_finished raised")

    def _fetch_manifest(self) -> Manifest:
        """fetch_manifest with the same patience as the files themselves."""
        for delay in RETRY_DELAYS:
            try:
                return fetch_manifest(self.manifest_url)
            except ManifestUnreachable as e:
                logger.info("%s; retrying", e)
            self._on_progress(Progress("connecting", 0, 0, stalled=True))
            if self._cancel.wait(delay):
                raise Cancelled()
        return fetch_manifest(self.manifest_url)

    def _run(self) -> DownloadResult:
        staging = os.path.join(self.game_dir, DOWNLOAD_STAGING_DIR)
        marker = os.path.join(staging, INSTALL_MARKER)
        os.makedirs(staging, exist_ok=True)
        if self.mode == "install":
            with open(marker, "w", encoding="utf-8"):
                pass
        if self._cancel.is_set():
            return DownloadResult(ok=False, cancelled=True)
        try:
            manifest = self._fetch_manifest()
        except Cancelled:
            return DownloadResult(ok=False, cancelled=True)
        except ManifestUnreachable as e:
            logger.warning("giving up on the manifest: %s", e)
            return DownloadResult(ok=False, error="Couldn't reach the download server. "
                                                  "Check your connection and try again.")
        except ManifestError:
            logger.exception("manifest unreadable")
            return DownloadResult(ok=False, error="Couldn't read the download list")
        try:
            if self.mode == "install":
                jobs = plan_install(manifest, self.game_dir)
            else:
                jobs = plan_repair(manifest, self.game_dir, self._on_progress, self._cancel)
            short = free_space_shortfall(self.game_dir, jobs)
            if short > 0:
                gb = short / 1024 ** 3
                return DownloadResult(ok=False,
                                      error=f"Not enough free space: {gb:.1f} GB more needed")
            if self._cancel.is_set():
                raise Cancelled()
            run_jobs(manifest, jobs, self.game_dir, self._on_progress, self._cancel)
        except Cancelled:
            return DownloadResult(ok=False, cancelled=True)
        except DownloadError as e:
            return DownloadResult(ok=False, error=str(e))
        # The marker must go (a leftover makes the folder unplayable); the rest
        # of the staging folder is only tidiness.
        try:
            if os.path.exists(marker):
                os.remove(marker)
        except OSError as e:
            logger.exception("could not remove the install marker")
            return DownloadResult(ok=False, error=f"Couldn't finish the install: {e}")
        try:
            shutil.rmtree(staging)
        except OSError:
            logger.exception("could not remove %s", staging)
        return DownloadResult(ok=True, files_fixed=len(jobs))
