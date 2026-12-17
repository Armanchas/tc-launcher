"""Qt bridge for the game download: one controller, two signals."""

from __future__ import annotations

import threading
from dataclasses import replace

from PySide6.QtCore import QObject, Signal

from ..gamedownload import DownloadResult, GameDownloadTask, Progress

GB = 1024 ** 3
MB = 1024 ** 2


UNREACHABLE = "Can't reach the download server, retrying…"


def format_progress(p: Progress) -> str:
    if p.stalled:
        if not p.total:
            return UNREACHABLE
        return f"Connection lost, retrying — {p.done / GB:.1f} / {p.total / GB:.1f} GB"
    verb = "Checking game files" if p.phase == "checking" else "Downloading game"
    text = f"{verb} — {p.done / GB:.1f} / {p.total / GB:.1f} GB"
    if p.phase == "downloading" and p.bytes_per_sec > 0:
        text += f" · {p.bytes_per_sec / MB:.0f} MB/s"
        seconds = max(0, p.total - p.done) / p.bytes_per_sec
        text += " · <1 min left" if seconds < 60 else f" · {round(seconds / 60)} min left"
    return text


class DownloadController(QObject):
    """Runs a GameDownloadTask; the signals are emitted from worker threads and
    reach slots on the GUI thread queued (this QObject lives there)."""

    progress = Signal(object)
    finished = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._task: GameDownloadTask | None = None
        self._lock = threading.Lock()
        self._phase = ""
        self._max_done = -1
        self._running = False
        # Connected first, so it runs before any other receiver of `finished`.
        self.finished.connect(self._clear)

    def start(self, mode: str, game_dir: str, manifest_url: str) -> None:
        if self._running:
            raise RuntimeError("a download is already running")
        self._running = True
        self._phase, self._max_done = "", -1
        # Held until finished is emitted, so the thread's callbacks always have
        # a live task and controller (gotcha 2's spirit).
        try:
            self._task = GameDownloadTask(mode, game_dir, manifest_url,
                                          self._on_progress, self._on_finished)
            self._task.start()
        except BaseException:
            # Nothing will ever emit finished: never stay "running".
            self._clear(None)
            raise

    def cancel(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def is_running(self) -> bool:
        return self._running

    def _clear(self, _result: object) -> None:
        # GUI thread: the download is over only once `finished` is delivered.
        self._running = False
        self._task = None

    def _on_progress(self, p: Progress) -> None:
        # Workers can report slightly out of order; never let the bar step back.
        with self._lock:
            if p.phase != self._phase:
                self._phase, self._max_done = p.phase, -1
            if p.phase == "downloading" and p.done < self._max_done:
                if not p.stalled:
                    return
                p = replace(p, done=self._max_done)
            self._max_done = max(self._max_done, p.done)
        self.progress.emit(p)

    def _on_finished(self, result: DownloadResult) -> None:
        self.finished.emit(result)
