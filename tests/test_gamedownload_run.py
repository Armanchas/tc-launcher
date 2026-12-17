"""run_jobs: download, resume, verify and place game files (local server only)."""

import errno
import os
import threading

import pytest
import xxhash
import zstandard

from tclauncher import config, gamedownload as gd
from tclauncher.gamedownload import FileJob, parse_manifest


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(gd, "RETRY_DELAYS", (0, 0, 0))
    monkeypatch.setattr(gd, "DOWNLOAD_CHUNK", 4096)


def zst(data: bytes) -> bytes:
    return zstandard.ZstdCompressor().compress(data)


def make(server, files: dict[str, bytes], root: str):
    """Serve `files` (manifest path -> content); return (manifest, jobs)."""
    entries = []
    for path, data in files.items():
        z = zst(data)
        server.files["/game/b1/" + path + ".zst"] = z
        entries.append({"path": path, "size": len(data),
                        "xxh128": xxhash.xxh128(data).hexdigest(), "zsize": len(z)})
    m = parse_manifest({"format": 1, "build": "b1", "base": "b1/", "files": entries},
                       server.url + "/game/manifest.json")
    jobs = [FileJob(e, local(root, e.path)) for e in m.files]
    return m, jobs


def local(root, path):
    return os.path.join(root, *path.split("/"))


def part(root, path):
    return os.path.join(root, config.DOWNLOAD_STAGING_DIR, *path.split("/")) + ".zst.part"


def seed(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def leftovers(root, suffix):
    return [os.path.join(d, n) for d, _, ns in os.walk(root) for n in ns if n.endswith(suffix)]


def run(m, jobs, root, cancel=None, progress=None):
    seen = progress if progress is not None else []
    gd.run_jobs(m, jobs, root, seen.append, cancel or threading.Event())
    return seen


FILES = {
    "Prospect/Content/Paks/pakchunk0-WindowsNoEditor.pak": os.urandom(50_000),
    "Prospect/Binaries/Win64/Prospect-Win64-Shipping.exe": os.urandom(30_000),
    "Engine/a.txt": b"hello " * 1000,
    "b.ini": b"[x]\n",
}


def test_fresh_install_writes_files_and_removes_parts(http_server, tmp_path):
    root = str(tmp_path)
    m, jobs = make(http_server, FILES, root)
    seen = run(m, jobs, root)
    for path, data in FILES.items():
        assert read(local(root, path)) == data
    assert leftovers(root, ".part") == []
    assert leftovers(root, ".tctmp") == []
    assert seen[-1].done == seen[-1].total == m.total_zsize
    assert all(p.phase == "downloading" for p in seen)
    for _, headers in http_server.requests:
        assert headers.get("User-Agent") == gd.USER_AGENT


def test_resume_sends_range_and_appends(http_server, tmp_path):
    root = str(tmp_path)
    path = "Prospect/big.pak"
    data = os.urandom(40_000)
    m, jobs = make(http_server, {path: data}, root)
    z = http_server.files["/game/b1/" + path + ".zst"]
    half = len(z) // 2
    seed(part(root, path), z[:half])
    seen = run(m, jobs, root)
    assert read(local(root, path)) == data
    assert http_server.requests[0][1].get("Range") == f"bytes={half}-"
    assert seen[0].done > half  # progress starts from the bytes already on disk
    assert not os.path.exists(part(root, path))


def test_server_ignoring_range_restarts_part(http_server, tmp_path):
    root = str(tmp_path)
    path = "x.pak"
    data = os.urandom(20_000)
    m, jobs = make(http_server, {path: data}, root)
    z = http_server.files["/game/b1/x.pak.zst"]
    seed(part(root, path), z[: len(z) // 2])
    http_server.ignore_range = True
    run(m, jobs, root)
    assert read(local(root, path)) == data


def test_416_treats_part_as_complete(http_server, tmp_path):
    root = str(tmp_path)
    path = "x.pak"
    data = os.urandom(20_000)
    m, jobs = make(http_server, {path: data}, root)
    z = http_server.files["/game/b1/x.pak.zst"]
    seed(part(root, path), z)
    seen = run(m, jobs, root)
    assert read(local(root, path)) == data
    assert len(http_server.requests) == 1
    assert http_server.requests[0][1].get("Range") == f"bytes={len(z)}-"
    assert seen[-1].done == seen[-1].total


def test_dropped_connection_resumes(http_server, tmp_path):
    root = str(tmp_path)
    path = "x.pak"
    data = os.urandom(30_000)
    m, jobs = make(http_server, {path: data}, root)
    http_server.cut_after["/game/b1/x.pak.zst"] = 10_000
    run(m, jobs, root)
    assert read(local(root, path)) == data
    assert len(http_server.requests) == 2
    assert http_server.requests[1][1].get("Range", "").startswith("bytes=")


def test_corrupt_object_retried_once_then_fails(http_server, tmp_path):
    root = str(tmp_path)
    path = "x.pak"
    data = os.urandom(20_000)
    m, jobs = make(http_server, {path: data}, root)
    wrong = zst(os.urandom(20_000))
    assert len(wrong) == m.files[0].zsize  # a valid object of the right size
    http_server.files["/game/b1/x.pak.zst"] = wrong
    seed(local(root, path), b"old")
    with pytest.raises(gd.DownloadError) as e:
        run(m, jobs, root)
    assert "x.pak" in str(e.value)
    assert read(local(root, path)) == b"old"
    assert len(http_server.requests) == 2
    assert leftovers(root, ".tctmp") == []
    assert leftovers(root, ".part") == []


def test_missing_object_fails_without_retry(http_server, tmp_path):
    root = str(tmp_path)
    m, jobs = make(http_server, {"x.pak": b"abc"}, root)
    del http_server.files["/game/b1/x.pak.zst"]
    with pytest.raises(gd.DownloadError) as e:
        run(m, jobs, root)
    assert "x.pak" in str(e.value)
    assert len(http_server.requests) == 1


def test_disk_full_fails_cleanly(http_server, tmp_path, monkeypatch):
    root = str(tmp_path)
    path = "x.pak"
    m, jobs = make(http_server, {path: os.urandom(10_000)}, root)

    def full(part_path, tmp, entry, check):
        with open(tmp, "wb") as f:
            f.write(b"partial")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gd, "_decompress", full)
    with pytest.raises(gd.DownloadError) as e:
        run(m, jobs, root)
    assert "x.pak" in str(e.value)
    assert os.path.exists(part(root, path))
    assert leftovers(root, ".tctmp") == []
    assert not os.path.exists(local(root, path))


def test_stale_tmp_from_killed_run(http_server, tmp_path):
    root = str(tmp_path)
    path = "a/x.pak"
    data = os.urandom(20_000)
    m, jobs = make(http_server, {path: data}, root)
    seed(part(root, path), http_server.files["/game/b1/a/x.pak.zst"])
    seed(local(root, path) + ".tctmp", b"garbage" * 5000)
    run(m, jobs, root)
    assert read(local(root, path)) == data
    assert leftovers(root, ".tctmp") == []


def test_cancel_keeps_parts(http_server, tmp_path):
    root = str(tmp_path)
    path = "x.pak"
    data = os.urandom(100_000)
    m, jobs = make(http_server, {path: data}, root)
    cancel = threading.Event()

    def on_progress(p):
        if p.done > 0:
            cancel.set()

    with pytest.raises(gd.Cancelled):
        gd.run_jobs(m, jobs, root, on_progress, cancel)
    assert os.path.exists(part(root, path))
    assert not os.path.exists(local(root, path))
    run(m, jobs, root)
    assert read(local(root, path)) == data
    assert not os.path.exists(part(root, path))


def test_failure_stops_other_workers(http_server, tmp_path):
    root = str(tmp_path)
    files = {f"f{i}.pak": os.urandom(5_000) for i in range(12)}
    m, jobs = make(http_server, files, root)
    del http_server.files["/game/b1/f0.pak.zst"]
    with pytest.raises(gd.DownloadError):
        gd.run_jobs(m, jobs, root, lambda p: None, threading.Event(), concurrency=1)
    assert len(http_server.requests) == 1  # f0 failed first; nothing else started


def test_spaced_filename_round_trip(http_server, tmp_path):
    root = str(tmp_path)
    path = "The Cycle Setup.exe"
    data = os.urandom(8_000)
    m, jobs = make(http_server, {path: data}, root)
    run(m, jobs, root)
    assert read(os.path.join(root, "The Cycle Setup.exe")) == data
    assert http_server.requests[0][0] == "/game/b1/The Cycle Setup.exe.zst"


def test_retry_budget_resets_when_a_retry_made_progress(http_server, tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "RETRY_DELAYS", (0,))  # one retry per stall
    root = str(tmp_path)
    data = os.urandom(60_000)
    m, jobs = make(http_server, {"x.pak": data}, root)
    http_server.cut_after["/game/b1/x.pak.zst"] = [10_000, 10_000, 10_000, 10_000]
    run(m, jobs, root)
    assert read(local(root, "x.pak")) == data
    assert len(http_server.requests) == 5


def test_stalls_without_progress_exhaust_the_budget(http_server, tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "RETRY_DELAYS", (0,))
    root = str(tmp_path)
    m, jobs = make(http_server, {"x.pak": os.urandom(5_000)}, root)
    http_server.statuses["/game/b1/x.pak.zst"] = [503, 503, 503]
    with pytest.raises(gd.DownloadError):
        run(m, jobs, root)
    assert len(http_server.requests) == 2


@pytest.mark.parametrize("status", [408, 429, 500, 503])
def test_retryable_status_then_success(http_server, tmp_path, status):
    root = str(tmp_path)
    data = os.urandom(5_000)
    m, jobs = make(http_server, {"x.pak": data}, root)
    http_server.statuses["/game/b1/x.pak.zst"] = [status]
    run(m, jobs, root)
    assert read(local(root, "x.pak")) == data
    assert len(http_server.requests) == 2


@pytest.mark.parametrize("status, text", [
    (404, "x.pak isn't on the download server"),
    (403, "The download server refused x.pak (HTTP 403)"),
    (401, "The download server refused x.pak (HTTP 401)"),
    (410, "Download of x.pak failed (HTTP 410)"),
])
def test_client_errors_fail_without_retry(http_server, tmp_path, status, text):
    root = str(tmp_path)
    m, jobs = make(http_server, {"x.pak": b"abc"}, root)
    http_server.statuses["/game/b1/x.pak.zst"] = [status] * 5
    with pytest.raises(gd.DownloadError) as e:
        run(m, jobs, root)
    assert text in str(e.value)
    assert len(http_server.requests) == 1


def test_failure_wakes_workers_in_backoff(http_server, tmp_path, monkeypatch):
    import time

    monkeypatch.setattr(gd, "RETRY_DELAYS", (30, 30, 30))
    root = str(tmp_path)
    m, jobs = make(http_server, {"a.pak": b"a" * 100, "b.pak": b"b" * 100}, root)
    http_server.statuses["/game/b1/a.pak.zst"] = [503] * 5  # a sits in a 30 s backoff
    http_server.statuses["/game/b1/b.pak.zst"] = [404]
    t0 = time.monotonic()
    with pytest.raises(gd.DownloadError) as e:
        gd.run_jobs(m, jobs, root, lambda p: None, threading.Event(), concurrency=2)
    assert "b.pak" in str(e.value)
    assert time.monotonic() - t0 < 5


def test_unexpected_error_is_wrapped(http_server, tmp_path, monkeypatch):
    root = str(tmp_path)
    m, jobs = make(http_server, {"x.pak": b"abc"}, root)

    def boom(*a, **k):
        raise ValueError("kaput")

    monkeypatch.setattr(gd, "_decompress", boom)
    with pytest.raises(gd.DownloadError) as e:
        run(m, jobs, root)
    assert "Download failed" in str(e.value) and "kaput" in str(e.value)
    assert leftovers(root, ".tctmp") == []


def test_progress_is_not_reported_under_the_lock(http_server, tmp_path, monkeypatch):
    root = str(tmp_path)
    m, jobs = make(http_server, {"x.pak": os.urandom(20_000)}, root)
    trackers, held = [], []

    class Spy(gd._Tracker):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            trackers.append(self)

    monkeypatch.setattr(gd, "_Tracker", Spy)
    gd.run_jobs(m, jobs, root, lambda p: held.append(trackers[0]._lock.locked()),
                threading.Event())
    assert held and not any(held)


class _Recorder:
    """Swap in a _Tracker that records its unclamped `done` after every change."""

    def __init__(self, monkeypatch):
        self.dones: list[int] = []
        self.total = None
        rec = self
        real = gd._Tracker

        class T(real):
            def __init__(self, total, done, on_progress):
                super().__init__(total, done, on_progress)
                rec.total = total
                rec.dones.append(done)

            def add(self, n):
                super().add(n)
                rec.dones.append(self.done)

        monkeypatch.setattr(gd, "_Tracker", T)


def test_progress_never_overshoots_on_a_200_restart(http_server, tmp_path, monkeypatch):
    rec = _Recorder(monkeypatch)
    root = str(tmp_path)
    data = os.urandom(40_000)
    m, jobs = make(http_server, {"x.pak": data}, root)
    z = http_server.files["/game/b1/x.pak.zst"]
    seed(part(root, "x.pak"), z[: len(z) // 2])
    http_server.ignore_range = True
    seen = run(m, jobs, root)
    assert read(local(root, "x.pak")) == data
    assert max(rec.dones) <= rec.total and rec.dones[-1] == rec.total
    assert all(p.done <= p.total for p in seen) and seen[-1].done == seen[-1].total


def test_progress_never_overshoots_on_a_corrupt_retry(http_server, tmp_path, monkeypatch):
    rec = _Recorder(monkeypatch)
    root = str(tmp_path)
    files = {"x.pak": os.urandom(30_000), "y.pak": os.urandom(30_000)}
    m, jobs = make(http_server, files, root)
    real = gd._decompress
    calls = []

    def once_bad(part_path, tmp, entry, check):
        if entry.path == "x.pak" and not calls:
            calls.append(1)
            return False
        return real(part_path, tmp, entry, check)

    monkeypatch.setattr(gd, "_decompress", once_bad)
    seen = run(m, jobs, root)
    for path, data in files.items():
        assert read(local(root, path)) == data
    assert calls == [1]
    assert max(rec.dones) <= rec.total and rec.dones[-1] == rec.total
    assert all(p.done <= p.total for p in seen) and seen[-1].done == seen[-1].total


def test_default_budget_rides_out_a_five_minute_outage():
    # The `fast` fixture patches the module value; read the real one fresh.
    import importlib.util
    spec = importlib.util.find_spec("tclauncher.gamedownload")
    source = open(spec.origin, encoding="utf-8").read()
    line = next(l for l in source.splitlines() if l.startswith("RETRY_DELAYS"))
    delays = eval(line.split("=", 1)[1])
    assert sum(delays) >= 300 and max(delays) <= 30
    assert delays[:3] == (1, 2, 4)


def test_a_stall_is_reported_until_bytes_flow_again(http_server, tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "STALL_AFTER", 0)
    root = str(tmp_path)
    data = os.urandom(30_000)
    m, jobs = make(http_server, {"x.pak": data}, root)
    http_server.statuses["/game/b1/x.pak.zst"] = [503, 503]
    seen = run(m, jobs, root)
    assert [p.stalled for p in seen[:2]] == [True, True]
    assert seen[0].bytes_per_sec == 0 and seen[0].total == m.total_zsize
    assert len(seen) > 2 and not any(p.stalled for p in seen[2:])


def test_no_stall_reported_while_other_files_flow(monkeypatch):
    seen = []
    t = gd._Tracker(100, 0, seen.append)
    t.add(10)
    t.stalled()  # another file's worker failed just after those bytes
    assert [p.stalled for p in seen] == [False]
    monkeypatch.setattr(gd, "STALL_AFTER", 0)
    t.stalled()
    assert seen[-1].stalled and seen[-1].done == 10
