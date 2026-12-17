"""GameDownloadTask (the session) and its Qt bridge, against a local server."""

import json
import os
import threading
import time

import pytest
import xxhash
import zstandard

from tclauncher import config, gamedownload as gd
from tclauncher.gamedownload import Progress

EXE = config.GAME_EXE_RELPATH.replace(os.sep, "/")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(gd, "RETRY_DELAYS", (0, 0, 0))


def serve(server, files):
    entries = []
    for path, data in files.items():
        z = zstandard.ZstdCompressor().compress(data)
        server.files["/game/b1/" + path + ".zst"] = z
        entries.append({"path": path, "size": len(data),
                        "xxh128": xxhash.xxh128(data).hexdigest(), "zsize": len(z)})
    server.files["/game/manifest.json"] = json.dumps(
        {"format": 1, "build": "b1", "base": "b1/", "files": entries}).encode()
    return server.url + "/game/manifest.json"


def run_task(mode, game_dir, url, cancel_on_progress=False, observe=None):
    done = threading.Event()
    results, progress = [], []
    holder = {}

    def on_progress(p):
        progress.append(p)
        if observe:
            observe()
        if cancel_on_progress:
            holder["t"].cancel()

    def on_finished(r):
        results.append(r)
        done.set()

    t = gd.GameDownloadTask(mode, game_dir, url, on_progress, on_finished)
    holder["t"] = t
    t.start()
    assert done.wait(30)
    t._thread.join(30)
    assert not t._thread.is_alive()
    assert len(results) == 1
    return results[0], progress


FILES = {EXE: os.urandom(20_000), "Prospect/Content/Paks/a.pak": os.urandom(30_000)}


def test_install_end_to_end(http_server, tmp_path):
    url = serve(http_server, FILES)
    root = str(tmp_path / "game")
    r, progress = run_task("install", root, url)
    assert r.ok and not r.cancelled and r.error == ""
    assert r.files_fixed == 2
    assert not os.path.exists(os.path.join(root, config.DOWNLOAD_STAGING_DIR))
    assert config.is_game_dir(root)
    assert progress and progress[-1].done == progress[-1].total


def test_install_marker_present_while_running(http_server, tmp_path):
    url = serve(http_server, FILES)
    root = str(tmp_path)
    seen = []
    r, _ = run_task("install", root, url, observe=lambda: seen.append(config.is_partial_install(root)))
    assert r.ok and seen and all(seen)
    assert not config.is_partial_install(root)


def test_install_marker_left_after_failure(http_server, tmp_path):
    url = serve(http_server, FILES)
    http_server.statuses["/game/b1/Prospect/Content/Paks/a.pak.zst"] = [500] * 20
    root = str(tmp_path)
    r, _ = run_task("install", root, url)
    assert not r.ok and r.error
    assert config.is_partial_install(root)


def test_repair_writes_no_marker(http_server, tmp_path):
    url = serve(http_server, FILES)
    root = str(tmp_path)
    r, _ = run_task("repair", root, url, cancel_on_progress=True)
    assert r.cancelled and not r.ok
    assert not config.is_partial_install(root)


def test_free_space_shortfall_reported(http_server, tmp_path, monkeypatch):
    import shutil
    url = serve(http_server, FILES)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10, 10, 0))
    r, _ = run_task("install", str(tmp_path), url)
    assert not r.ok
    assert r.error.startswith("Not enough free space: ") and r.error.endswith(" GB more needed")


def test_manifest_error_reported(http_server, tmp_path):
    http_server.files["/game/manifest.json"] = b"<html>nope</html>"
    r, _ = run_task("install", str(tmp_path), http_server.url + "/game/manifest.json")
    assert not r.ok
    assert r.error == "Couldn't read the download list"


def test_manifest_fetch_is_retried(http_server, tmp_path):
    url = serve(http_server, FILES)
    http_server.statuses["/game/manifest.json"] = [503, 503]
    r, progress = run_task("install", str(tmp_path), url)
    assert r.ok
    assert [p.stalled for p in progress[:2]] == [True, True]


def test_unreachable_manifest_names_the_connection(http_server, tmp_path):
    url = serve(http_server, FILES)
    http_server.statuses["/game/manifest.json"] = [503] * 20
    r, _ = run_task("install", str(tmp_path), url)
    assert not r.ok and not r.cancelled
    assert r.error == ("Couldn't reach the download server. "
                       "Check your connection and try again.")
    assert len(http_server.requests) == 1 + len(gd.RETRY_DELAYS)


def test_a_bad_manifest_is_not_retried(http_server, tmp_path):
    http_server.files["/game/manifest.json"] = b"<html>nope</html>"
    run_task("install", str(tmp_path), http_server.url + "/game/manifest.json")
    assert len(http_server.requests) == 1


def test_cancel_wakes_the_manifest_backoff(http_server, tmp_path, monkeypatch):
    monkeypatch.setattr(gd, "RETRY_DELAYS", (30, 30))
    url = serve(http_server, FILES)
    http_server.statuses["/game/manifest.json"] = [503] * 5
    t0 = time.monotonic()
    r, _ = run_task("install", str(tmp_path), url, cancel_on_progress=True)
    assert r.cancelled and time.monotonic() - t0 < 5


def test_on_finished_called_once_on_unexpected_exception(http_server, tmp_path, monkeypatch):
    url = serve(http_server, FILES)

    def boom(*a, **k):
        raise RuntimeError("kaput")

    monkeypatch.setattr(gd, "plan_install", boom)
    r, _ = run_task("install", str(tmp_path), url)
    assert not r.ok and "kaput" in r.error and r.error.startswith("Download failed: ")


def test_cancel_before_start_is_cancelled_not_ok(http_server, tmp_path):
    url = serve(http_server, FILES)
    results = []
    t = gd.GameDownloadTask("repair", str(tmp_path), url, lambda p: None, results.append)
    t.cancel()
    t.start()
    t._thread.join(30)
    assert len(results) == 1 and results[0].cancelled and not results[0].ok
    with pytest.raises(RuntimeError):
        t.start()


def test_cancel_after_empty_plan_is_cancelled(http_server, tmp_path, monkeypatch):
    url = serve(http_server, FILES)
    results = []
    t = gd.GameDownloadTask("install", str(tmp_path), url, lambda p: None, results.append)

    def plan(*a, **k):
        t.cancel()
        return []

    monkeypatch.setattr(gd, "plan_install", plan)
    t.start()
    t._thread.join(30)
    assert results[0].cancelled and not results[0].ok


def test_repair_fixes_only_damaged(http_server, tmp_path):
    url = serve(http_server, FILES)
    root = str(tmp_path)
    run_task("install", root, url)
    with open(os.path.join(root, "Prospect", "Content", "Paks", "a.pak"), "wb") as f:
        f.write(b"bad")
    r, _ = run_task("repair", root, url)
    assert r.ok and r.files_fixed == 1
    r, _ = run_task("repair", root, url)
    assert r.ok and r.files_fixed == 0


def test_format_progress():
    from tclauncher.ui.game_download import format_progress
    gb = 1024 ** 3
    assert format_progress(Progress("checking", int(12 * gb), int(21.8 * gb))) \
        == "Checking game files — 12.0 / 21.8 GB"
    assert format_progress(Progress("downloading", int(3.2 * gb), int(8.6 * gb),
                                    24 * 1024 ** 2, )) \
        == "Downloading game — 3.2 / 8.6 GB · 24 MB/s · 4 min left"
    assert format_progress(Progress("downloading", int(3.2 * gb), int(8.6 * gb))) \
        == "Downloading game — 3.2 / 8.6 GB"
    assert format_progress(Progress("downloading", 90, 100, 10)).endswith("· <1 min left")


def test_format_progress_while_stalled():
    from tclauncher.ui.game_download import format_progress
    gb = 1024 ** 3
    assert format_progress(Progress("downloading", int(3.2 * gb), int(8.6 * gb), stalled=True)) \
        == "Connection lost, retrying — 3.2 / 8.6 GB"
    assert format_progress(Progress("connecting", 0, 0, stalled=True)) \
        == "Can't reach the download server, retrying…"


def test_controller_passes_a_stall_without_stepping_back(qapp):
    from tclauncher.ui.game_download import DownloadController
    c = DownloadController()
    got = []
    c.progress.connect(got.append)
    c._on_progress(Progress("downloading", 50, 100, 5))
    c._on_progress(Progress("downloading", 40, 100, stalled=True))  # a part was dropped
    qapp.processEvents()
    assert [(p.done, p.stalled) for p in got] == [(50, False), (50, True)]


def test_controller_delivers_signals(qapp, http_server, tmp_path):
    from PySide6.QtCore import QThread
    from tclauncher.ui.game_download import DownloadController
    url = serve(http_server, FILES)
    c = DownloadController()
    got, prog, threads = [], [], []
    c.finished.connect(lambda r: (got.append(r), threads.append(QThread.currentThread())))
    c.progress.connect(lambda p: prog.append((p, QThread.currentThread())))
    c.start("install", str(tmp_path), url)
    deadline = time.time() + 30
    while not got and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert got and got[0].ok
    assert threads[0] is qapp.thread()
    assert prog and all(t is qapp.thread() for _, t in prog)
    assert not c.is_running()
    dones = [p.done for p, _ in prog if p.phase == "downloading"]
    assert dones == sorted(dones)


def test_controller_is_running_until_finished_delivered(qapp, http_server, tmp_path):
    from tclauncher.ui.game_download import DownloadController
    url = serve(http_server, FILES)
    c = DownloadController()
    states = []
    c.finished.connect(lambda r: states.append(c.is_running()))
    c.start("install", str(tmp_path), url)
    with pytest.raises(RuntimeError):
        c.start("install", str(tmp_path), url)
    c._task._thread.join(30)  # worker done, event loop not pumped yet
    assert c.is_running()
    deadline = time.time() + 10
    while not states and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert states == [False]
    assert not c.is_running()


def test_controller_not_left_running_when_start_fails(qapp, tmp_path, monkeypatch):
    # A task that cannot start (bad mode, no thread to spare) must not leave the
    # launcher stuck on "Cancel download" for the rest of the session.
    from tclauncher.ui import game_download
    c = game_download.DownloadController()
    with pytest.raises(ValueError):
        c.start("upgrade", str(tmp_path), "http://unused/")
    assert not c.is_running()

    def no_thread(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(game_download.GameDownloadTask, "start", no_thread)
    with pytest.raises(RuntimeError):
        c.start("install", str(tmp_path), "http://unused/")
    assert not c.is_running()
