"""Where to install the game: a folder, its size line, Install / Cancel.

The manifest fetch (and the plan behind "needs … free") runs through
run_worker, never on the GUI thread."""

from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from ..config import ConfigManager, is_partial_install
from ..gamedownload import (Manifest, ManifestUnreachable, fetch_manifest, free_space_needed,
                            plan_install, resolve_install_dir)
from ..platforms import default_install_dir
from .game_download import GB, UNREACHABLE
from .workers import run_worker

MANIFEST_UNREADABLE = "Couldn't read the download list"
FOLDER_UNREADABLE = "Couldn't check that folder"
NOT_ENOUGH_SPACE = "Not enough free space"
#: Typing re-measures the folder once it has been still this long.
REMEASURE_MS = 400
#: An unreachable server is asked again this often while the dialog is open.
RETRY_MS = 5000


def available_space(path: str) -> int:
    """Free bytes on the nearest existing ancestor of `path`."""
    probe = os.path.abspath(path)
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return shutil.disk_usage(probe).free


def size_line(download: int, needed: int, available: int) -> str:
    return (f"Download {download / GB:.1f} GB · needs {needed / GB:.1f} GB free"
            f" · {available / GB:.1f} GB available")


def measure(manifest_url: str, folder: str, manifest: Manifest | None = None):
    """Worker job: (manifest, download bytes, bytes needed, bytes available)."""
    if manifest is None:
        manifest = fetch_manifest(manifest_url)
    jobs = plan_install(manifest, folder)
    return manifest, manifest.total_zsize, free_space_needed(jobs), available_space(folder)


class InstallDialog(QDialog):
    def __init__(self, config: ConfigManager, parent=None):
        super().__init__(parent)
        self.config = config
        self._manifest: Manifest | None = None
        self._generation = 0
        self._measuring = False
        self._fits = False  # the last measure succeeded and needed <= available
        self._closed = False  # results arriving after close are dropped
        self.setWindowTitle("Download The Cycle")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        label = QLabel("Install folder")
        label.setObjectName("fieldLabel")
        layout.addWidget(label)
        row = QHBoxLayout()
        start = config.game_dir if is_partial_install(config.game_dir) else default_install_dir()
        self.folder_edit = QLineEdit(start)
        self._remeasure_timer = QTimer(self)
        self._remeasure_timer.setSingleShot(True)
        self._remeasure_timer.setInterval(REMEASURE_MS)
        self._remeasure_timer.timeout.connect(self._remeasure)
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.setInterval(RETRY_MS)
        self._retry_timer.timeout.connect(self._measure)
        self.folder_edit.textChanged.connect(self._on_folder_edited)
        row.addWidget(self.folder_edit, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        layout.addLayout(row)

        self.size_label = QLabel("Reading the download list…")
        self.size_label.setObjectName("dim")
        layout.addWidget(self.size_label)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.install_button = QPushButton("Install")
        self.install_button.setDefault(True)
        self.install_button.setEnabled(False)
        self.install_button.clicked.connect(self.accept)
        buttons.addWidget(self.install_button)
        layout.addLayout(buttons)

        self._measure()

    def done(self, result: int) -> None:
        self._closed = True
        self._remeasure_timer.stop()
        self._retry_timer.stop()
        super().done(result)

    def chosen_dir(self) -> str:
        text = self.folder_edit.text().strip()
        return resolve_install_dir(os.path.abspath(os.path.expanduser(text)))

    # --- internals ---

    def _browse(self):
        path = QFileDialog.getExistingDirectory(
            self, "Choose where to install The Cycle", self.folder_edit.text())
        if path:
            self.folder_edit.setText(path)
            self._remeasure()

    def _on_folder_edited(self):
        # The size line describes the old folder until it is measured again.
        self._fits = False
        self._update_install_enabled()
        self._remeasure_timer.start()

    def _update_install_enabled(self):
        self.install_button.setEnabled(
            self._manifest is not None and self._fits and not self._measuring
            and bool(self.folder_edit.text().strip()))

    def _remeasure(self):
        self._remeasure_timer.stop()
        if self._manifest is not None and self.folder_edit.text().strip():
            self._measure()

    def _measure(self):
        self._generation += 1
        generation = self._generation
        self._measuring = True
        self._update_install_enabled()
        folder = self.chosen_dir() if self.folder_edit.text().strip() else default_install_dir()
        run_worker(measure, self.config.manifest_url(), folder, self._manifest,
                   on_finished=lambda r: self._measured(generation, r),
                   on_failed=lambda e: self._failed(generation, e))

    def _current(self, generation: int) -> bool:
        # Closed (and maybe deleted), or an older folder's answer.
        return not self._closed and generation == self._generation

    def _measured(self, generation: int, result):
        if not self._current(generation):
            return
        self._measuring = False
        self._manifest, download, needed, available = result
        self._fits = needed <= available
        line = size_line(download, needed, available)
        if not self._fits:
            line = f"{NOT_ENOUGH_SPACE} — {line}"
        self.size_label.setText(line)
        self.size_label.setObjectName("dim" if self._fits else "fieldError")
        self._restyle(self.size_label)
        self._update_install_enabled()

    def _failed(self, generation: int, error: Exception):
        if not self._current(generation):
            return
        self._measuring = False
        self._fits = False
        if isinstance(error, ManifestUnreachable):
            text = UNREACHABLE
            self._retry_timer.start()
        else:
            text = FOLDER_UNREADABLE if self._manifest is not None else MANIFEST_UNREADABLE
        self.size_label.setText(text)
        self.size_label.setObjectName("fieldError")
        self._restyle(self.size_label)
        self._update_install_enabled()

    @staticmethod
    def _restyle(widget):
        # An objectName change needs a re-polish for the stylesheet to follow.
        widget.style().unpolish(widget)
        widget.style().polish(widget)
