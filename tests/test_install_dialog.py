"""The 'where to install' dialog: default folder, the size line from the
manifest (fetched off the GUI thread), and the folder it resolves to."""

import os

import pytest

from tclauncher.config import DOWNLOAD_STAGING_DIR, INSTALL_MARKER, ConfigManager
from tclauncher.gamedownload import FileEntry, Manifest, ManifestError, ManifestUnreachable
from tclauncher.ui import install_dialog
from tclauncher.ui.install_dialog import InstallDialog

GB = 1024 ** 3


@pytest.fixture
def sync_worker(monkeypatch):
    """run_worker, but synchronous, so the dialog's answer is in before asserts."""
    def run(fn, *a, on_finished=None, on_failed=None, **k):
        try:
            result = fn(*a, **k)
        except Exception as e:  # mirrors Worker: failures go to on_failed
            if on_failed:
                on_failed(e)
            return
        if on_finished:
            on_finished(result)
    monkeypatch.setattr(install_dialog, "run_worker", run)


def _manifest():
    files = [FileEntry(path="a.pak", size=3 * GB, zsize=1 * GB, xxh128="0" * 32),
             FileEntry(path="b.pak", size=2 * GB, zsize=GB // 2, xxh128="1" * 32)]
    return Manifest(build="t", base_url="http://x/objects/", files=tuple(files))


@pytest.fixture(autouse=True)
def no_real_home(monkeypatch, tmp_path):
    """Nothing here reads the real home folder or disk."""
    monkeypatch.setattr(install_dialog, "default_install_dir",
                        lambda: str(tmp_path / "default" / "The Cycle"))
    monkeypatch.setattr(install_dialog, "available_space", lambda path: 120 * GB)


class Captured:
    """run_worker that keeps the callbacks, to answer later (or never)."""
    def __init__(self):
        self.calls = []

    def __call__(self, fn, *a, on_finished=None, on_failed=None, **k):
        self.calls.append((fn, a, on_finished, on_failed))

    def finish(self, i=-1):
        fn, a, on_finished, _ = self.calls[i]
        on_finished(fn(*a))

    def fail(self, i=-1):
        self.calls[i][3](RuntimeError("boom"))


@pytest.fixture
def config(tmp_path):
    return ConfigManager(config_file=str(tmp_path / "c.json"))


def test_default_folder_is_the_platform_default(qapp, config, sync_worker, monkeypatch, tmp_path):
    monkeypatch.setattr(install_dialog, "default_install_dir", lambda: str(tmp_path / "Games" / "The Cycle"))
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    dialog = InstallDialog(config)
    assert dialog.folder_edit.text() == str(tmp_path / "Games" / "The Cycle")


def test_default_folder_is_a_partial_game_dir(qapp, config, sync_worker, monkeypatch, tmp_path):
    partial = tmp_path / "half"
    (partial / DOWNLOAD_STAGING_DIR).mkdir(parents=True)
    (partial / DOWNLOAD_STAGING_DIR / INSTALL_MARKER).write_text("")
    config.game_dir = str(partial)
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    assert InstallDialog(config).folder_edit.text() == str(partial)


def test_chosen_dir_appends_the_cycle_for_a_non_empty_folder(qapp, config, sync_worker,
                                                            monkeypatch, tmp_path):
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    busy = tmp_path / "Downloads"
    busy.mkdir()
    (busy / "photo.jpg").write_bytes(b"x")
    dialog = InstallDialog(config)
    dialog.folder_edit.setText(str(busy))
    assert dialog.chosen_dir() == os.path.join(str(busy), "The Cycle")
    empty = tmp_path / "empty"
    empty.mkdir()
    dialog.folder_edit.setText(str(empty))
    assert dialog.chosen_dir() == str(empty)


def test_size_line_from_the_manifest(qapp, config, sync_worker, monkeypatch, tmp_path):
    monkeypatch.setattr(install_dialog, "default_install_dir", lambda: str(tmp_path / "new"))
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    monkeypatch.setattr(install_dialog, "available_space", lambda path: 120 * GB)
    dialog = InstallDialog(config)
    # 1.5 GB to download; 5 GB of files + both compressed files in flight.
    assert dialog.size_label.text() == "Download 1.5 GB · needs 6.5 GB free · 120.0 GB available"
    assert dialog.install_button.isEnabled()


def test_install_disabled_when_the_manifest_cannot_be_read(qapp, config, sync_worker, monkeypatch):
    def boom(url):
        raise ManifestError("could not fetch the manifest")
    monkeypatch.setattr(install_dialog, "fetch_manifest", boom)
    dialog = InstallDialog(config)
    assert dialog.size_label.text() == "Couldn't read the download list"
    assert not dialog.install_button.isEnabled()


def test_unreachable_server_is_retried_until_it_answers(qapp, config, sync_worker, monkeypatch):
    answers = [ManifestUnreachable("timed out"), _manifest()]

    def fetch(url):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(install_dialog, "fetch_manifest", fetch)
    dialog = InstallDialog(config)
    assert dialog.size_label.text() == "Can't reach the download server, retrying…"
    assert not dialog.install_button.isEnabled()
    assert dialog._retry_timer.isActive()
    dialog._retry_timer.timeout.emit()
    assert dialog.size_label.text().startswith("Download ")
    assert dialog.install_button.isEnabled()


def test_no_retry_for_a_bad_list_or_after_closing(qapp, config, sync_worker, monkeypatch):
    errors = [ManifestError("not JSON"), ManifestUnreachable("timed out")]

    def fetch(url):
        raise errors.pop(0)
    monkeypatch.setattr(install_dialog, "fetch_manifest", fetch)
    assert not InstallDialog(config)._retry_timer.isActive()
    dialog = InstallDialog(config)
    assert dialog._retry_timer.isActive()
    dialog.reject()
    assert not dialog._retry_timer.isActive()


def test_fetch_runs_off_the_gui_thread(qapp, config, monkeypatch):
    calls = []
    monkeypatch.setattr(install_dialog, "run_worker", lambda fn, *a, **k: calls.append(fn))
    dialog = InstallDialog(config)
    assert len(calls) == 1
    assert not dialog.install_button.isEnabled()  # until the answer arrives


def test_install_disabled_for_an_empty_folder(qapp, config, sync_worker, monkeypatch):
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    dialog = InstallDialog(config)
    dialog.folder_edit.setText("  ")
    assert not dialog.install_button.isEnabled()


def test_install_waits_for_a_remeasure(qapp, config, monkeypatch, tmp_path):
    captured = Captured()
    monkeypatch.setattr(install_dialog, "run_worker", captured)
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    dialog = InstallDialog(config)
    captured.finish()
    assert dialog.install_button.isEnabled()
    dialog.folder_edit.setText(str(tmp_path / "elsewhere"))
    assert not dialog.install_button.isEnabled()  # the line is about the old folder
    dialog._remeasure()
    assert len(captured.calls) == 2
    assert not dialog.install_button.isEnabled()
    captured.finish()
    assert dialog.install_button.isEnabled()


def test_a_failed_remeasure_keeps_install_disabled(qapp, config, monkeypatch, tmp_path):
    captured = Captured()
    monkeypatch.setattr(install_dialog, "run_worker", captured)
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    dialog = InstallDialog(config)
    captured.finish()
    dialog.folder_edit.setText(str(tmp_path / "elsewhere"))
    dialog._remeasure()
    captured.fail()
    assert not dialog.install_button.isEnabled()
    assert dialog.size_label.text() == install_dialog.FOLDER_UNREADABLE
    assert dialog.size_label.objectName() == "fieldError"


def test_not_enough_space_disables_install(qapp, config, sync_worker, monkeypatch):
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    monkeypatch.setattr(install_dialog, "available_space", lambda path: 2 * GB)
    dialog = InstallDialog(config)
    assert not dialog.install_button.isEnabled()
    assert dialog.size_label.text() == ("Not enough free space — Download 1.5 GB · "
                                        "needs 6.5 GB free · 2.0 GB available")
    assert dialog.size_label.objectName() == "fieldError"


def test_a_late_result_after_close_does_nothing(qapp, config, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent

    captured = Captured()
    monkeypatch.setattr(install_dialog, "run_worker", captured)
    monkeypatch.setattr(install_dialog, "fetch_manifest", lambda url: _manifest())
    dialog = InstallDialog(config)
    dialog.reject()
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    captured.finish()  # must neither raise nor touch the deleted widgets
    captured.fail()
