"""The re-laid-out main window: landscape, art-backed, bottom bar, chips, the
settings overlay, play time, and the while-playing lock. No network: every
run_worker call is recorded instead of run."""

import importlib.util
import json
import os
import time

import pytest

from tclauncher.backend import ServerDiscoveryStatus
from tclauncher.config import GAME_EXE_RELPATH, ConfigManager
from tclauncher.oidc import Protocol
from tclauncher.ui import main_window, settings_sections
from tclauncher.ui.main_window import MainWindow, account_title


def test_notice_says_exe_missing(window):
    """The folder is the game but the exe is gone (a mod uninstall on 1.2.2
    deleted it): say so, not "game files not set"."""
    win = window()
    os.remove(win.config.game_exe())
    win._refresh_account_ui()
    assert win.game_notice.isVisible()
    assert win.game_notice_text.text() == main_window.NOTICE_EXE_MISSING


def test_notice_says_not_set_for_an_unrelated_folder(window, tmp_path):
    win = window()
    other = tmp_path / "elsewhere"
    other.mkdir()
    win.config.game_dir = str(other)
    win._refresh_account_ui()
    assert win.game_notice.isVisible()
    assert win.game_notice_text.text() == main_window.NOTICE_NOT_SET


def test_notice_hidden_and_text_back_once_the_exe_returns(window):
    win = window()
    exe = win.config.game_exe()
    data = open(exe, "rb").read()
    os.remove(exe)
    win._refresh_account_ui()
    with open(exe, "wb") as f:
        f.write(data)
    win._refresh_account_ui()
    assert not win.game_notice.isVisible()


def test_locate_accepts_folder_without_exe(window, tmp_path, monkeypatch):
    win = window()
    picked = tmp_path / "other-install"
    (picked / "Prospect").mkdir(parents=True)
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory",
                        lambda *a, **k: str(picked))

    def fail(*a, **k):
        raise AssertionError("no warning box expected")
    monkeypatch.setattr(main_window.QMessageBox, "warning", fail)
    win.locate_game_files()
    assert win.config.game_dir == str(picked)
    assert win.game_notice.isVisible()
    assert win.game_notice_text.text() == main_window.NOTICE_EXE_MISSING
    assert main_window.download_label(win.config.game_dir) == "Repair game"
    assert "Repair game" in win.btn_download.text()


def test_locate_still_refuses_non_game_folder(window, tmp_path, monkeypatch):
    win = window()
    picked = tmp_path / "photos"
    picked.mkdir()
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory",
                        lambda *a, **k: str(picked))
    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "warning",
                        lambda parent, title, text: shown.append((title, text)))
    win.locate_game_files()
    assert shown and shown[0][0] == "The Cycle not found"


def test_account_title():
    assert account_title("signed_in", "Armin") == "Armin"
    assert account_title("signed_in", "") == "Signed in"
    assert account_title("expired", "Armin") == "Session expired — sign in again"
    assert account_title("signed_out", "Armin") == "Not signed in"


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(main_window, "run_worker",
                        lambda fn, *a, **k: calls.append((fn, a, k)))
    monkeypatch.setattr(main_window, "PLAYTIME_FILE", str(tmp_path / "playtime.json"))
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    game = tmp_path / "game"
    exe = game / GAME_EXE_RELPATH
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    config.game_dir = str(game)
    config.save()

    made = []

    def build(prepare=None):
        if prepare:
            prepare(config, tmp_path)
        win = MainWindow(config)
        win.worker_calls = calls
        win.show()
        made.append(win)
        return win

    yield build
    for win in made:
        win.status_timer.stop()
        if isinstance(win.download, FakeDownload):
            win.download.running = False  # else close() asks about the download
        win._mod_pass_running = False  # likewise for a mod pass left running
        win.close()


def test_window_builds_landscape(window):
    win = window()
    assert win.width() > win.height()
    for gone in ("settings_dialog", "mods_dialog", "server_dialog"):
        assert importlib.util.find_spec(f"tclauncher.ui.{gone}") is None


def test_cog_opens_overlay_on_game(window):
    win = window()
    win.btn_settings.click()
    assert win.overlay.isVisible()
    assert win.overlay.current_section() == "game"


def test_mods_chip_opens_mods_section(window):
    win = window()
    win.chip_mods.click()
    assert win.overlay.isVisible()
    assert win.overlay.current_section() == "mods"


def test_mods_chip_shows_attention(window):
    win = window()
    assert win.chip_mods.icon().isNull()
    win.overlay.mods_checked.emit(True)
    assert not win.chip_mods.icon().isNull()
    win.overlay.mods_checked.emit(False)
    assert win.chip_mods.icon().isNull()
    assert win.chip_mods.text() == "Mods"


def test_logout_disabled_and_overlay_locked_while_running(window, monkeypatch):
    win = window()
    monkeypatch.setattr(win.runner, "is_running", lambda: True)
    win._update_primary_enabled()
    assert not win.btn_logout.isEnabled()
    assert not win.overlay.game.game_dir_edit.isEnabled()
    assert win.btn_play.text() == "Stop game"
    monkeypatch.setattr(win.runner, "is_running", lambda: False)
    win._update_primary_enabled()
    assert win.btn_logout.isEnabled()
    assert win.overlay.game.game_dir_edit.isEnabled()


def test_play_time_labels_from_store(window):
    def prepare(config, tmp_path):
        (tmp_path / "playtime.json").write_text(json.dumps(
            {"total_seconds": 42 * 3600 + 17 * 60, "last_played": time.time()}))

    win = window(prepare)
    assert win.play_time_value.text() == "42 h 17 min"
    assert win.last_played_value.text() == "Today"


def test_play_time_never_without_history(window):
    win = window()
    assert win.play_time_value.text() == "0 min"
    assert win.last_played_value.text() == "Never"


def test_server_change_resets_session_and_protocol(window):
    def prepare(config, tmp_path):
        config.server_discovery_addr = "http://new"
        config.access_token, config.refresh_token = "a", "r"
        config.steam_id, config.steam_name = "76561198000000000", "Armin"

    win = window(prepare)
    win.session_manager.protocol = Protocol.OIDC
    win.mod_manager.remote_mods = {"m": {}}
    win._set_mods_attention(True)
    win.overlay.server_changed.emit()
    assert win.config.refresh_token == ""
    assert win.config.steam_id == ""
    assert win.session_manager.protocol is Protocol.UNKNOWN
    assert win.mod_manager.remote_mods == {}
    assert win.chip_mods.text() == "Mods"


def test_signed_in_shows_name_and_fetches_avatar(window):
    def prepare(config, tmp_path):
        config.server_discovery_addr = "http://server"
        config.access_token, config.refresh_token = "a", "r"
        config.steam_id, config.steam_name = "76561198000000000", "Armin"

    win = window(prepare)
    assert win.account_title.text() == "Armin"
    fetched = [c for c in win.worker_calls if c[0] is main_window.resolve_avatar]
    assert len(fetched) == 1 and fetched[0][1] == ("76561198000000000",)
    win._refresh_account_ui()
    assert len([c for c in win.worker_calls if c[0] is main_window.resolve_avatar]) == 1


def test_legacy_session_shows_placeholder_without_fetch(window):
    def prepare(config, tmp_path):
        config.server_discovery_addr = "http://server"
        config.session_id, config.refresh_token = "s", "r"
        config.exp = int(time.time()) + 600

    win = window(prepare)
    assert win.account_title.text() == "Signed in"
    assert not [c for c in win.worker_calls if c[0] is main_window.resolve_avatar]
    assert not win.avatar.pixmap().isNull()


def test_server_line_shows_host(window):
    def prepare(config, tmp_path):
        config.server_discovery_addr = "https://play.example.xyz"

    assert window().account_server.text() == "No server selected"
    assert window(prepare).account_server.text() == "play.example.xyz"


def test_transient_status_goes_to_status_line_population_to_chip(window):
    win = window()
    win._set_status("Checking mods and session…", "waiting")
    assert win.status_line.text() == "Checking mods and session…"
    assert not win.status_line.isHidden()
    win._set_status("23 players online", "online", population=True)
    assert "23 players online" in win.chip_online.text()
    assert win.status_line.isHidden()


def test_play_disabled_while_a_mod_installs(window):
    win = window()
    win._server_online = True
    win._primary_action = "play"
    win._update_primary_enabled()
    assert win.btn_play.isEnabled()
    win.overlay.mods_busy.emit(True)
    assert not win.btn_play.isEnabled()
    win.overlay.mods_busy.emit(False)
    assert win.btn_play.isEnabled()


def test_wordmark_says_storm_runners(window):
    from PySide6.QtWidgets import QLabel
    win = window()
    texts = [l.text() for l in win.findChildren(QLabel) if l.objectName() == "subtitle"]
    assert texts == ["Storm Runners"]


def test_play_button_is_a_pill(window):
    """Qt drops a border-radius larger than half the height (it does not clamp
    like CSS), so the pill needs a fixed height and a radius of exactly half."""
    import re

    from tclauncher.ui.theme import STYLESHEET

    win = window()
    radius = int(re.search(r"QPushButton#primary \{[^}]*border-radius: (\d+)px", STYLESHEET).group(1))
    assert win.btn_play.minimumHeight() == win.btn_play.maximumHeight()
    assert radius * 2 == win.btn_play.height()


def test_cog_and_close_are_icons_not_text(window):
    win = window()
    for button in (win.btn_settings, win.overlay.close_button):
        assert button.text() == ""
        assert not button.icon().isNull()


def test_status_chips_carry_their_symbol_as_an_icon(window):
    win = window()
    win._set_status("23 players online", "online", population=True)
    assert win.chip_online.text() == "23 players online"
    assert not win.chip_online.icon().isNull()


def test_placeholder_avatar_draws_the_person_icon(qapp):
    from PySide6.QtGui import QColor

    from tclauncher.ui.theme import TEXT

    image = main_window.placeholder_avatar("", 40).toImage()
    text = QColor(TEXT)
    drawn = sum(image.pixelColor(x, y).lightness() >= text.lightness() - 20
                for x in range(40) for y in range(40))
    assert drawn > 10


def _in_game(win, monkeypatch, clock):
    win.config.backend_data = {"backend_api": "http://server"}
    monkeypatch.setattr(main_window.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(win.runner, "is_running", lambda: True)
    win._set_status("Game running…", "online")
    win.worker_calls.clear()


def _status_requests(win):
    return [c for c in win.worker_calls if c[0] == win.backend.server_status]


def test_player_count_keeps_updating_while_the_game_runs(window, monkeypatch):
    win = window()
    _in_game(win, monkeypatch, [1_000_000.0])
    win._poll_status()
    assert len(_status_requests(win)) == 1
    _status_requests(win)[0][2]["on_finished"]({"online": 7})
    assert win.chip_online.text() == "7 players online"
    assert win.status_line.text() == "Game running…"
    assert not win.status_line.isHidden()


def test_in_game_the_count_refreshes_once_a_minute(window, monkeypatch):
    win = window()
    clock = [1_000_000.0]
    _in_game(win, monkeypatch, clock)
    win._poll_status()
    clock[0] += 59
    win._poll_status()
    assert len(_status_requests(win)) == 1
    clock[0] += 2
    win._poll_status()
    assert len(_status_requests(win)) == 2


def test_launcher_logs_open_the_launcher_folder(window, monkeypatch):
    win = window()
    opened = []
    monkeypatch.setattr(win, "_open_host_path", opened.append)
    win.overlay.about.logs_button.click()
    assert opened == [main_window.LAUNCHER_USERDIR]


def test_game_logs_open_the_folder_holding_prospect_log(window, monkeypatch, tmp_path):
    win = window()
    log = tmp_path / "Logs" / "Prospect.log"
    log.parent.mkdir()
    monkeypatch.setattr(main_window, "game_log_path", lambda config: str(log))
    opened = []
    monkeypatch.setattr(win, "_open_host_path", opened.append)
    win.overlay.about.game_logs_button.click()
    assert opened == [str(log.parent)]


def test_game_logs_before_the_first_run_explains_itself(window, monkeypatch, tmp_path):
    win = window()
    monkeypatch.setattr(main_window, "game_log_path",
                        lambda config: str(tmp_path / "nope" / "Prospect.log"))
    opened, told = [], []
    monkeypatch.setattr(win, "_open_host_path", opened.append)
    monkeypatch.setattr(main_window.QMessageBox, "information",
                        lambda *a, **k: told.append(a))
    win.overlay.about.game_logs_button.click()
    assert opened == []
    assert len(told) == 1


def test_online_chip_opens_online_section(window, monkeypatch):
    fetched = []
    monkeypatch.setattr(settings_sections, "run_worker", lambda fn, *a, **k: fetched.append(fn))
    win = window()
    win.config.server_discovery_addr = "http://server"
    win.config.backend_data = {"backend_api": "http://server"}
    win.chip_online.click()
    assert win.overlay.current_section() == "online"
    assert len(fetched) == 1  # through the patched worker: no real request


def test_online_chip_without_a_server_opens_server(window):
    win = window()
    win.config.server_discovery_addr = None
    win.config.backend_data = None
    win.chip_online.click()
    assert win.overlay.current_section() == "server"


def test_unknown_paks_refuse_play_with_the_list(window, monkeypatch):
    from tclauncher.gamefiles import GameFileProblem, describe
    win = window()
    shown, launched = [], []
    monkeypatch.setattr(main_window.QMessageBox, "critical",
                        lambda parent, title, text: shown.append((title, text)))
    monkeypatch.setattr(win.runner, "launch", lambda **k: launched.append(k))
    problems = [GameFileProblem("unknown", "Prospect/Content/Paks/melee_P.pak")]
    win._on_preflight_done(("game_files", problems))
    assert shown == [("Game files changed", describe(problems))]
    assert launched == []


def test_a_game_file_refusal_is_logged(window, monkeypatch, caplog):
    """Testers send launcher.log, not screenshots: the refusal must be in it."""
    import logging
    from tclauncher.gamefiles import GameFileProblem
    win = window()
    monkeypatch.setattr(main_window.QMessageBox, "critical", lambda *a: None)
    with caplog.at_level(logging.WARNING, logger="tclauncher.ui.main_window"):
        win._on_preflight_done(("game_files", [
            GameFileProblem("unknown", "Prospect/Content/Paks/melee_P.pak")]))
    assert "Prospect/Content/Paks/melee_P.pak" in caplog.text


def test_a_game_file_refusal_clears_a_stale_mods_warning(window, monkeypatch):
    """The mod check passed to get here: a warning on the Mods chip from an
    earlier failure would point at the wrong problem."""
    from tclauncher.gamefiles import GameFileProblem
    win = window()
    attention = []
    monkeypatch.setattr(win, "_set_mods_attention", attention.append)
    monkeypatch.setattr(main_window.QMessageBox, "critical", lambda *a: None)
    win._on_preflight_done(("game_files", [GameFileProblem("unknown", "x.pak")]))
    assert attention == [False]


def test_preflight_checks_game_files_before_the_mod_report(window, monkeypatch):
    from tclauncher.gamefiles import GameFileProblem
    win = window()
    problems = [GameFileProblem("unknown", "Prospect/Content/Paks/melee_P.pak")]
    checked, reported = [], []
    monkeypatch.setattr(main_window, "steam_preflight_issue", lambda *a: None)
    monkeypatch.setattr(win.mod_manager, "load_mods", lambda: True)
    monkeypatch.setattr(win.mod_manager, "are_mods_installed", lambda refresh: True)
    monkeypatch.setattr(main_window, "check_game_files",
                        lambda game_dir, saved: checked.append((game_dir, saved)) or problems)
    monkeypatch.setattr(win.session_manager, "prepare_launch", reported.append)
    win.worker_calls.clear()
    win._start_play()
    preflight = win.worker_calls[-1][0]
    assert preflight() == ("game_files", problems)
    assert checked == [(win.config.game_dir, main_window.saved_paks_dir(win.config))]
    assert reported == []


# --- game download ---

from PySide6.QtCore import QObject, Signal  # noqa: E402

from tclauncher.config import DOWNLOAD_STAGING_DIR, INSTALL_MARKER  # noqa: E402
from tclauncher.gamedownload import DownloadResult, Progress  # noqa: E402


class FakeDownload(QObject):
    """Stands in for DownloadController: records start/cancel, and is running
    from start() until finished is delivered, like the real one."""
    progress = Signal(object)
    finished = Signal(object)

    def __init__(self):
        super().__init__()
        self.started = []
        self.cancelled = 0
        self.running = False
        self.finished.connect(self._clear)

    def start(self, mode, game_dir, manifest_url):
        self.started.append((mode, game_dir, manifest_url))
        self.running = True

    def cancel(self):
        self.cancelled += 1

    def is_running(self):
        return self.running

    def _clear(self, _result):
        self.running = False


def _no_game(config, tmp_path):
    config.game_dir = ""


def _partial(config, tmp_path):
    folder = tmp_path / "partial"
    (folder / DOWNLOAD_STAGING_DIR).mkdir(parents=True)
    (folder / DOWNLOAD_STAGING_DIR / INSTALL_MARKER).write_text("")
    config.game_dir = str(folder)


def _attach_fake(win):
    fake = FakeDownload()
    win._use_download_controller(fake)
    return fake


def test_card_offers_the_download_signed_out_without_a_game_dir(window):
    win = window(_no_game)
    assert win.game_notice.isVisible()
    assert win.game_notice_text.text() == main_window.NOTICE_NOT_SET
    assert win.btn_download.isVisible()
    assert win.btn_download.objectName() == "primary"
    assert win.btn_download.text() == "Download game"
    assert win.btn_download.isEnabled()
    assert win.btn_play.text() == "Log in with Steam"


def test_card_button_is_a_pill(window):
    import re

    from tclauncher.ui.theme import STYLESHEET

    win = window(_no_game)
    radius = int(re.search(r"QFrame#banner QPushButton#primary \{[^}]*border-radius: (\d+)px",
                           STYLESHEET).group(1))
    assert win.btn_download.minimumHeight() == win.btn_download.maximumHeight()
    assert radius * 2 == win.btn_download.height()


def test_partial_folder_offers_resume(window):
    win = window(_partial)
    assert win.game_notice_text.text() == main_window.NOTICE_PARTIAL
    assert win.btn_download.text() == "Resume download"


def test_signed_in_without_game_the_main_button_downloads(window):
    def prepare(config, tmp_path):
        _partial(config, tmp_path)
        config.server_discovery_addr = "http://server"
        config.access_token, config.refresh_token = "a", "r"

    win = window(prepare)
    assert win.btn_play.text() == "Resume download"
    assert win.btn_play.isEnabled()
    fake = _attach_fake(win)
    win.btn_play.click()
    assert fake.started == [("install", win.config.game_dir, win.config.manifest_url())]


def test_partial_resumes_without_a_dialog(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    monkeypatch.setattr(main_window, "InstallDialog",
                        lambda *a, **k: pytest.fail("no dialog for a resume"))
    win.btn_download.click()
    assert fake.started == [("install", win.config.game_dir, win.config.manifest_url())]


def test_exe_missing_repairs_without_a_dialog(window, monkeypatch):
    win = window()
    os.remove(win.config.game_exe())
    win._refresh_account_ui()
    assert win.btn_download.text() == "Repair game"
    fake = _attach_fake(win)
    monkeypatch.setattr(main_window, "InstallDialog",
                        lambda *a, **k: pytest.fail("no dialog for a repair"))
    win.btn_download.click()
    assert fake.started[0][0] == "repair"


class _Dialog:
    def __init__(self, result, chosen):
        self.result, self.chosen = result, chosen

    def exec(self):
        return self.result

    def chosen_dir(self):
        return self.chosen

    def deleteLater(self):
        self.deleted = True


def test_fresh_download_asks_where_then_saves_and_starts(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog

    win = window(_no_game)
    fake = _attach_fake(win)
    target = str(tmp_path / "Games" / "The Cycle")
    dialog = _Dialog(QDialog.Accepted, target)
    monkeypatch.setattr(main_window, "InstallDialog", lambda *a, **k: dialog)
    win.btn_download.click()
    assert dialog.deleted
    assert fake.started == [("install", target, win.config.manifest_url())]
    saved = ConfigManager(config_file=win.config.config_file)
    saved.load()
    assert saved.game_dir == target


def test_cancelled_dialog_changes_nothing(window, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QDialog

    win = window(_no_game)
    fake = _attach_fake(win)
    monkeypatch.setattr(main_window, "InstallDialog",
                        lambda *a, **k: _Dialog(QDialog.Rejected, str(tmp_path / "x")))
    win.btn_download.click()
    assert fake.started == []
    assert win.config.game_dir == ""


def test_while_downloading_the_button_cancels_and_settings_lock(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    assert win.btn_play.text() == "Cancel download"
    assert win.btn_play.isEnabled()
    assert not win.btn_logout.isEnabled()
    assert not win.overlay.game.game_dir_edit.isEnabled()
    assert not win.btn_download.isEnabled()
    assert not win.btn_locate.isEnabled()
    assert win.download_bar.isVisible()
    assert win.download_bar.objectName() == "downloadBar"
    # A status poll must not unlock the overlay mid-download (R3).
    win._update_primary_enabled()
    assert not win.overlay.game.game_dir_edit.isEnabled()
    win.btn_play.click()
    assert fake.cancelled == 1


def test_progress_shows_on_the_bar_and_status_line(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    gb = 1024 ** 3
    p = Progress("downloading", 2 * gb, 8 * gb, 0)
    fake.progress.emit(p)
    assert win.download_bar.maximum() == 1000
    assert win.download_bar.value() == 250
    assert win.status_line.text() == main_window.format_progress(p)
    assert win._status_hold
    # The population poll is held off for the whole download.
    win.worker_calls.clear()
    win._poll_status()
    assert win.worker_calls == []
    # An answer already in flight must not hide the progress line.
    win._set_status("3 players online", "online", population=True)
    assert not win.status_line.isHidden()


def test_finished_ok_hides_the_card_once_the_folder_is_valid(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    game = win.config.game_dir
    exe = os.path.join(game, GAME_EXE_RELPATH)
    os.makedirs(os.path.dirname(exe))
    open(exe, "wb").close()
    os.remove(os.path.join(game, DOWNLOAD_STAGING_DIR, INSTALL_MARKER))
    fake.finished.emit(DownloadResult(ok=True, files_fixed=218))
    assert not win.game_notice.isVisible()
    assert not win.download_bar.isVisible()
    assert win.status_line.text() == "Game installed"
    assert win.btn_play.text() == "Log in with Steam"
    assert win.btn_logout.isHidden()  # signed out: nothing to log out of
    assert win.btn_logout.isEnabled()  # but no longer locked
    assert win.overlay.game.game_dir_edit.isEnabled()


def test_repair_reports_what_it_fixed(window):
    win = window()
    os.remove(win.config.game_exe())
    win._refresh_account_ui()
    fake = _attach_fake(win)
    win.btn_download.click()
    open(win.config.game_exe(), "wb").close()
    fake.finished.emit(DownloadResult(ok=True, files_fixed=3))
    assert win.status_line.text() == "Repaired 3 files"
    fake.start("repair", win.config.game_dir, "")
    win._download_mode = "repair"
    fake.finished.emit(DownloadResult(ok=True, files_fixed=0))
    assert win.status_line.text() == "Game files are fine"


def test_success_runs_through_one_hook(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    seen = []
    monkeypatch.setattr(win, "_on_download_succeeded", seen.append)
    win.btn_download.click()
    result = DownloadResult(ok=True)
    fake.finished.emit(result)
    assert seen == [result]


def test_cancelled_download_says_paused(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    fake.finished.emit(DownloadResult(ok=False, cancelled=True))
    assert win.status_line.text() == "Download paused — resume any time"
    assert win.btn_download.text() == "Resume download"
    assert win.btn_download.isEnabled()


def test_failed_download_warns(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "warning",
                        lambda parent, title, text: shown.append((title, text)))
    win.btn_download.click()
    fake.finished.emit(DownloadResult(ok=False, error="Not enough free space: 2.0 GB more needed"))
    assert shown == [("Download failed", "Not enough free space: 2.0 GB more needed")]
    assert not win._status_hold
    assert not win.download_bar.isVisible()


def test_closing_mid_download_asks(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent

    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    asked = []

    def answer(reply):
        def question(parent, title, text, *a, **k):
            asked.append(text)
            return reply
        return question

    monkeypatch.setattr(main_window.QMessageBox, "question", answer(main_window.QMessageBox.No))
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted()
    assert fake.cancelled == 0
    assert asked == ["The game is still downloading. You can resume it next time you open "
                     "the launcher. Quit anyway?"]

    monkeypatch.setattr(main_window.QMessageBox, "question", answer(main_window.QMessageBox.Yes))
    event = QCloseEvent()
    win.closeEvent(event)
    assert event.isAccepted()
    assert fake.cancelled == 1


def test_locate_still_works(window, monkeypatch, tmp_path):
    win = window(_no_game)
    game = tmp_path / "Release"
    exe = game / GAME_EXE_RELPATH
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory",
                        lambda *a, **k: str(game))
    win.btn_locate.click()
    assert win.config.game_dir == str(game)
    assert not win.game_notice.isVisible()


def test_success_leaves_the_server_state_alone(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win._server_online = False
    win.btn_download.click()
    fake.finished.emit(DownloadResult(ok=True))
    assert win.status_line.text() == "Game installed"
    assert win._server_online is False
    win._server_online = True
    win._download_mode = "repair"
    fake.start("repair", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True, files_fixed=2))
    assert win._server_online is True


def test_download_refused_while_the_game_runs(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    monkeypatch.setattr(win.runner, "is_running", lambda: True)
    win._update_primary_enabled()
    assert not win.btn_download.isEnabled()
    win.start_download()
    assert fake.started == []


def test_cancel_disables_after_the_first_click(window):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    win.btn_play.click()
    assert fake.cancelled == 1
    assert win.btn_play.text() == "Cancel download"
    assert not win.btn_play.isEnabled()
    assert win.status_line.text() == "Pausing download…"
    # A progress tick in between must not re-enable it.
    fake.progress.emit(Progress("downloading", 1, 10, 0))
    assert not win.btn_play.isEnabled()
    fake.finished.emit(DownloadResult(ok=False, cancelled=True))
    assert win.btn_play.text() == "Log in with Steam"
    assert win.btn_download.isEnabled()
    win.btn_download.click()  # the flag was reset: a resume can be cancelled again
    win.btn_play.click()
    assert fake.cancelled == 2


def test_download_refused_while_the_launcher_updates(window, monkeypatch):
    def prepare(config, tmp_path):
        _partial(config, tmp_path)
        config.server_discovery_addr = "http://server"
        config.access_token, config.refresh_token = "a", "r"

    win = window(prepare)
    fake = _attach_fake(win)
    win._update_info = type("Info", (), {"version": "9.9.9", "url": "u", "sha256": "s"})()
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a, **k: main_window.QMessageBox.Yes)
    monkeypatch.setattr(main_window, "running_bundle_path", lambda: "/x/launcher")
    win._start_update()
    assert not win.btn_download.isEnabled()
    assert not win.btn_play.isEnabled()
    win.start_download()
    assert fake.started == []
    monkeypatch.setattr(main_window.QMessageBox, "warning", lambda *a, **k: None)
    win._update_failed("boom")
    assert win.btn_download.isEnabled()
    win.start_download()
    assert len(fake.started) == 1


def test_update_refused_during_a_download_before_asking(window, monkeypatch):
    win = window(_partial)
    _attach_fake(win)
    win.btn_download.click()
    win._update_info = type("Info", (), {"version": "9.9.9", "url": "u", "sha256": "s"})()
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a, **k: pytest.fail("asked before refusing"))
    told = []
    monkeypatch.setattr(main_window.QMessageBox, "information",
                        lambda parent, title, text: told.append(text))
    win._start_update()
    assert told == [main_window.UPDATE_DURING_DOWNLOAD]
    assert not any(c[0] is main_window.download for c in win.worker_calls)


def test_lock_note_names_the_download(window):
    from tclauncher.ui.settings_sections import LOCK_NOTE, LOCK_NOTE_DOWNLOAD

    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    assert win.overlay.game.lock_note.text() == LOCK_NOTE_DOWNLOAD
    assert LOCK_NOTE_DOWNLOAD == "Finish or cancel the download to change this"
    fake.finished.emit(DownloadResult(ok=False, cancelled=True))
    assert win.overlay.game.lock_note.text() == LOCK_NOTE


def test_progress_ticks_skip_the_lock_work(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    win.btn_download.click()
    calls = []
    monkeypatch.setattr(win.overlay, "set_game_running", lambda *a: calls.append(a))
    styled = []
    original = win.status_line.setStyleSheet
    monkeypatch.setattr(win.status_line, "setStyleSheet",
                        lambda css: (styled.append(css), original(css)))
    for i in range(5):
        fake.progress.emit(Progress("downloading", i, 10, 0))
    assert calls == []
    assert styled == []  # the colour did not change
    assert win.status_line.text() == main_window.format_progress(Progress("downloading", 4, 10, 0))


def test_repair_request_from_settings_starts_a_repair(window):
    win = window(lambda config, tmp_path: None)
    fake = _attach_fake(win)
    win.overlay.open_section("game")
    win.overlay.repair_requested.emit()
    assert win.overlay.isHidden()
    assert fake.started == [("repair", win.config.game_dir, win.config.manifest_url())]


def test_repair_request_goes_through_the_guards(window, monkeypatch):
    win = window(lambda config, tmp_path: None)
    fake = _attach_fake(win)
    monkeypatch.setattr(win.runner, "is_running", lambda: True)
    win.overlay.repair_requested.emit()
    assert fake.started == []
    monkeypatch.setattr(win.runner, "is_running", lambda: False)
    win.overlay.repair_requested.emit()
    win.overlay.repair_requested.emit()  # a download is now running
    assert len(fake.started) == 1


def test_no_repair_while_the_mods_section_installs(window):
    # A repair plans from mods.json; a mod install rewrites it and the files.
    win = window(lambda config, tmp_path: None)
    fake = _attach_fake(win)
    win.overlay.mods_busy.emit(True)
    win.start_repair()
    win.start_download()
    assert fake.started == []
    win.overlay.mods_busy.emit(False)
    win.start_repair()
    assert len(fake.started) == 1


# --- Discord welcome card ---

def test_window_shows_card_on_startup(window):
    win = window()
    assert win.welcome_card.isVisible()


def test_window_hides_card_when_already_shown(window):
    def prep(config, tmp_path):
        config.discord_welcome_shown = True
    assert not window(prep).welcome_card.isVisible()


def test_window_card_dismiss_hides_it(window):
    win = window()
    win.welcome_card.btn_later.click()
    assert not win.welcome_card.isVisible()
    assert win.config.discord_welcome_shown


def test_card_shown_after_install_only(window):
    def prep(config, tmp_path):
        config.discord_welcome_shown = True
    win = window(prep)
    win.config.discord_welcome_shown = False
    win._download_mode = "repair"
    win._on_download_succeeded(type("R", (), {"files_fixed": 0})())
    assert not win.welcome_card.isVisible()
    win._download_mode = "install"
    win._on_download_succeeded(type("R", (), {"files_fixed": 0})())
    assert win.welcome_card.isVisible()


def test_settings_overlay_stacks_above_card(window):
    win = window()
    children = win.centralWidget().children()
    assert children.index(win.overlay) > children.index(win.welcome_card)



def test_card_hidden_when_game_dir_becomes_invalid(window):
    win = window()
    assert win.welcome_card.isVisible()
    win.config.game_dir = ""
    win._refresh_account_ui()
    assert not win.welcome_card.isVisible()
    assert win.game_notice.isVisible()


# --- the mod pass after a download or repair (Task 11) ---

from tclauncher.mods import ModPassResult  # noqa: E402


def _with_server(prepare=None):
    def prep(config, tmp_path):
        if prepare:
            prepare(config, tmp_path)
        config.server_discovery_addr = "https://server.invalid"
    return prep


def _finish_install(win, fake):
    """Start a resumed install, make the folder a valid game, finish it."""
    win.btn_download.click()
    game = win.config.game_dir
    exe = os.path.join(game, GAME_EXE_RELPATH)
    os.makedirs(os.path.dirname(exe), exist_ok=True)
    open(exe, "wb").close()
    os.remove(os.path.join(game, DOWNLOAD_STAGING_DIR, INSTALL_MARKER))
    fake.finished.emit(DownloadResult(ok=True, files_fixed=218))


def _pass_call(win):
    calls = [c for c in win.worker_calls if c[0] == win.mod_manager.install_pending]
    assert len(calls) == 1
    return calls[0][2]


def _record_pass(win, monkeypatch):
    done = []
    monkeypatch.setattr(win, "_run_mod_pass", done.append)
    return done


def test_mod_pass_runs_after_install_when_a_server_is_set(window, monkeypatch):
    def prep(config, tmp_path):
        config.discord_welcome_shown = True  # hidden on startup
    win = window(_with_server(lambda c, t: (prep(c, t), _partial(c, t))))
    win.config.discord_welcome_shown = False
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _finish_install(win, fake)
    assert len(passes) == 1
    assert win.status_line.text() != "Game installed"
    assert not win.welcome_card.isVisible()  # only after the pass
    passes[0](ModPassResult(ok=True, installed=("TC Update",)))
    assert win.status_line.text() == "Game installed, mods installed"
    assert win.welcome_card.isVisible()


def test_mod_pass_with_nothing_to_install_says_game_installed(window, monkeypatch):
    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _finish_install(win, fake)
    passes[0](ModPassResult(ok=True))
    assert win.status_line.text() == "Game installed"


def test_mod_pass_skipped_without_a_server(window, monkeypatch):
    win = window(_partial)
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _finish_install(win, fake)
    assert passes == []
    assert win.status_line.text() == "Game installed"


def test_without_a_server_a_missing_exe_asks_for_one(window, monkeypatch):
    win = window()
    os.remove(win.config.game_exe())
    win._refresh_account_ui()
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    win.btn_download.click()
    assert win._download_mode == "repair"
    # The repair kept the vanilla exe in mod-originals/; the live one is still gone.
    fake.finished.emit(DownloadResult(ok=True, files_fixed=0))
    assert passes == []
    assert win.status_line.text() == "Select a server so the launcher can reinstall its mods"
    assert win._download_line_state == "waiting"


def test_repair_messages_after_the_pass(window, monkeypatch):
    win = window(_with_server())
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    win._download_mode = "repair"
    fake.start("repair", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True, files_fixed=2))
    passes[-1](ModPassResult(ok=True, installed=("TC Update",)))
    assert win.status_line.text() == "Repaired 2 files, mods reinstalled"
    fake.start("repair", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True, files_fixed=0))
    passes[-1](ModPassResult(ok=True))
    assert win.status_line.text() == "Game files are fine"
    fake.start("repair", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True, files_fixed=0))
    passes[-1](ModPassResult(ok=False, installed=("A",), failed=("B",)))
    assert win.status_line.text() == main_window.MOD_PASS_FAILED_REPAIR
    assert win._download_line_state == "waiting"
    assert win._mods_attention


def test_install_failure_and_unavailable_messages(window, monkeypatch):
    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _finish_install(win, fake)
    passes[-1](ModPassResult(ok=False, failed=("TC Update",)))
    assert win.status_line.text() == (
        "Game installed, but some mods failed to install — open Mods to retry")
    assert win._download_line_state == "waiting"
    win._download_mode = "install"
    fake.start("install", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True))
    passes[-1](ModPassResult(ok=False, unavailable=True))
    assert win.status_line.text() == (
        "Game installed. Couldn't get the mod list — mods will install when you press Play")


def test_locks_held_during_the_mod_pass(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent

    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    _finish_install(win, fake)
    k = _pass_call(win)
    assert win._status_hold
    assert win.btn_play.text() == "Installing mods…"
    assert not win.btn_play.isEnabled()
    assert not win.btn_logout.isEnabled()
    assert not win.overlay.game.game_dir_edit.isEnabled()
    assert win.overlay.game.lock_note.text() == \
        "Wait for the mods to finish installing to change this"
    assert not win.btn_download.isEnabled()
    assert not win.btn_locate.isEnabled()
    assert win._download_blocked()
    # A status poll neither takes the line nor unlocks anything.
    win.worker_calls.clear()
    win._poll_status()
    assert win.worker_calls == []
    win._update_primary_enabled()
    assert not win.btn_play.isEnabled()
    assert not win.overlay.game.game_dir_edit.isEnabled()
    # Progress, delivered on the GUI thread by run_worker.
    k["on_progress"](0.5)
    assert win.status_line.text() == "Installing mods… 50%"
    assert win.download_bar.isVisible()
    assert win.download_bar.value() == 500
    # A click does nothing: a mod install cannot be interrupted safely.
    win.on_primary_clicked()
    assert fake.cancelled == 0
    # Quitting asks the download question.
    asked = []
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda parent, title, text, *a, **kw:
                        asked.append(text) or main_window.QMessageBox.No)
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted()
    assert asked == ["Mods are still installing. Quitting now can leave a mod "
                     "half-installed. Quit anyway?"]
    # A launcher update waits.
    shown = []
    monkeypatch.setattr(main_window.QMessageBox, "information",
                        lambda parent, title, text: shown.append(text))
    win._update_info = type("U", (), {"version": "9.9.9", "url": "u", "sha256": ""})()
    win._start_update()
    assert shown == [main_window.UPDATE_DURING_DOWNLOAD]

    k["on_finished"](ModPassResult(ok=True, installed=("TC Update",)))
    assert win.status_line.text() == "Game installed, mods installed"
    assert not win.download_bar.isVisible()
    assert win.btn_logout.isEnabled()
    assert win.overlay.game.game_dir_edit.isEnabled()
    assert win.btn_play.text() != "Installing mods…"
    assert not win._download_blocked()


def test_mod_pass_skipped_while_the_mods_section_installs(window, monkeypatch):
    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    win._on_mods_busy(True)
    _finish_install(win, fake)
    assert [c for c in win.worker_calls if c[0] == win.mod_manager.install_pending] == []
    assert win.status_line.text() == (
        "Game installed. Couldn't get the mod list — mods will install when you press Play")


def test_the_mods_section_waits_for_the_mod_pass(window, monkeypatch):
    win = window(_with_server(_partial))
    monkeypatch.setattr(settings_sections, "run_worker",
                        lambda fn, *a, **k: win.worker_calls.append((fn, a, k)))
    fake = _attach_fake(win)
    _finish_install(win, fake)
    k = _pass_call(win)
    win.worker_calls.clear()
    win.chip_mods.click()
    assert win.overlay.mods.isVisible()
    # No list read under the pass: load_mods() would rewrite mods.json.
    assert [c for c in win.worker_calls
            if c[0] == win.mod_manager.get_mods_with_statuses] == []
    assert win.overlay.mods.message.text() == "Installing mods…"
    assert win.overlay.mods.buttons == []  # nothing stale to enable afterwards
    order = []
    real_set = win.overlay.mods.set_pass_running
    monkeypatch.setattr(win.overlay.mods, "set_pass_running",
                        lambda running: (order.append("mods"), real_set(running)))
    real_lock = win.overlay.set_game_running
    monkeypatch.setattr(win.overlay, "set_game_running",
                        lambda *a: (order.append(("lock", a[0])), real_lock(*a)))
    k["on_finished"](ModPassResult(ok=True))
    # The section starts its refresh before the lock comes off.
    assert order.index("mods") < order.index(("lock", False))
    assert [c for c in win.worker_calls
            if c[0] == win.mod_manager.get_mods_with_statuses] != []


def test_closing_during_the_mod_pass_defaults_to_no(window, monkeypatch):
    from PySide6.QtGui import QCloseEvent

    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    _finish_install(win, fake)
    seen = []
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda parent, title, text, buttons, default:
                        seen.append((title, default)) or default)
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted()
    assert seen == [("Mods still installing", main_window.QMessageBox.No)]
    assert fake.cancelled == 0


def _exe_missing_repair(win, fake, passes, passed):
    os.remove(win.config.game_exe())
    win._download_mode = "repair"
    fake.start("repair", win.config.game_dir, "")
    fake.finished.emit(DownloadResult(ok=True, files_fixed=0))
    passes[-1](passed)


def test_exe_still_missing_after_a_failed_pass_points_at_repair(window, monkeypatch):
    win = window(_with_server())
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _exe_missing_repair(win, fake, passes, ModPassResult(ok=False, failed=("TC Update",)))
    assert win.status_line.text() == (
        "Game files repaired, but some mods failed to install — use Repair game to try again")


def test_exe_still_missing_after_an_unavailable_pass_points_at_repair(window, monkeypatch):
    win = window(_with_server())
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _exe_missing_repair(win, fake, passes, ModPassResult(ok=False, unavailable=True))
    assert win.status_line.text() == "Couldn't get the mod list — use Repair game to try again"


def test_install_failure_with_the_exe_missing_points_at_repair(window, monkeypatch):
    win = window(_with_server(_partial))
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _finish_install(win, fake)
    os.remove(win.config.game_exe())
    passes[-1](ModPassResult(ok=False, failed=("TC Update",)))
    assert win.status_line.text() == (
        "Game installed, but some mods failed to install — use Repair game to try again")


def test_exe_still_missing_after_a_good_pass_points_at_repair(window, monkeypatch):
    win = window(_with_server())
    fake = _attach_fake(win)
    passes = _record_pass(win, monkeypatch)
    _exe_missing_repair(win, fake, passes, ModPassResult(ok=True))
    assert win.status_line.text() == "The game's exe is still missing — use Repair game to try again"
    assert win._download_line_state == "waiting"


# --- Play offers to install missing mods ---

def _offer(win, monkeypatch, answer, names=("TC Update", "Maps")):
    from types import SimpleNamespace
    pending = [SimpleNamespace(remote={"name": n}) for n in names]
    monkeypatch.setattr(win.mod_manager, "pending_mods", lambda refresh=True: pending)
    asked, shown, plays = [], [], []
    monkeypatch.setattr(main_window.QMessageBox, "question",
                        lambda *a: asked.append(a) or answer)
    monkeypatch.setattr(main_window.QMessageBox, "critical",
                        lambda parent, title, text: shown.append((title, text)))
    monkeypatch.setattr(win, "_start_play", lambda: plays.append(1))
    passes = _record_pass(win, monkeypatch)
    return asked, shown, plays, passes


def test_mods_outcome_asks_then_installs_then_plays_again_once(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes)
    win._on_preflight_done(("mods", ""))
    assert len(asked) == 1 and asked[0][1] == "Mods need installing"
    assert asked[0][2] == ("These mods need installing or updating before you can play:"
                           "\n\nTC Update\nMaps\n\nInstall them now?")
    assert asked[0][4] == main_window.QMessageBox.Yes
    assert len(passes) == 1 and plays == []
    passes[0](ModPassResult(ok=True, installed=("TC Update",)))
    assert plays == [1]
    # The retry's own preflight still says "mods": critical box, no loop.
    win._on_preflight_done(("mods", ""))
    assert len(asked) == 1 and len(passes) == 1 and plays == [1]
    assert [t for t, _ in shown] == ["Mods verification failed"]


def test_a_later_play_gets_the_offer_again(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes)
    win._on_preflight_done(("mods", ""))
    passes[0](ModPassResult(ok=True))
    win._on_preflight_done(("game_files", []))  # retry finished otherwise
    monkeypatch.setattr(main_window.QMessageBox, "critical", lambda *a: None)
    win._on_preflight_done(("mods", ""))
    assert len(asked) == 2


def test_no_sets_attention_without_a_pass_or_box(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.No)
    attention = []
    monkeypatch.setattr(win, "_set_mods_attention", attention.append)
    win._on_preflight_done(("mods", ""))
    assert passes == [] and plays == [] and shown == []
    assert attention == [True]


def test_failed_pass_shows_the_critical_box(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes)
    win._on_preflight_done(("mods", ""))
    passes[0](ModPassResult(ok=False, failed=("Maps",)))
    assert plays == []
    assert [t for t, _ in shown] == ["Mods verification failed"]


def test_nothing_pending_falls_back_to_the_critical_box(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes, names=())
    win._on_preflight_done(("mods", ""))
    assert asked == [] and passes == []
    assert [t for t, _ in shown] == ["Mods verification failed"]


def test_no_offer_while_a_pass_is_running(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes)
    win._mod_pass_running = True
    win._on_preflight_done(("mods", ""))
    assert asked == [] and passes == []
    assert [t for t, _ in shown] == ["Mods verification failed"]


def test_failed_pass_releases_the_status_hold(window, monkeypatch):
    win = window()
    asked, shown, plays, passes = _offer(win, monkeypatch, main_window.QMessageBox.Yes)
    win._on_preflight_done(("mods", ""))
    win._status_hold = True
    win._show_line("Installing mods… 100%", "waiting")
    passes[0](ModPassResult(ok=False, unavailable=True))
    assert win._status_hold is False
    # The released hold resumes the poll, whose population message hides the line.
    assert win.status_line.isHidden()


# --- server address and discovery ---

def _discoveries(win):
    return [(a, k) for fn, a, k in win.worker_calls
            if getattr(fn, "__name__", "") == "discover"]


def _on_server(config, tmp_path):
    config.server_discovery_addr = "http://server.example"


def test_moved_player_is_told_to_log_in(window):
    def prep(config, tmp_path):
        _on_server(config, tmp_path)
        config.server_moved = True
    win = window(prep)
    assert win.status_line.text() == "Server address updated. Log in with Steam to continue."
    assert win.status_line.isVisible() and win._status_hold
    assert win.btn_play.isEnabled() and win.btn_play.text() == "Log in with Steam"


def test_discovery_is_asked_again_while_it_fails(window):
    win = window(_on_server)
    assert "Select a server" not in win.chip_online.text()
    assert len(_discoveries(win)) == 1
    win._poll_status()
    assert len(_discoveries(win)) == 1  # one at a time
    _discoveries(win)[0][1]["on_finished"](ServerDiscoveryStatus.UNKNOWN_ERROR)
    assert win.chip_online.text() == "Server offline"
    win._poll_status()
    assert len(_discoveries(win)) == 1  # not on every 5 s poll
    win._last_discovery -= main_window.REDISCOVER_SECONDS
    win._poll_status()
    assert len(_discoveries(win)) == 2
    win.config.backend_data = {"backend_api": "http://server.example"}
    _discoveries(win)[1][1]["on_finished"](ServerDiscoveryStatus.OK)
    assert any(getattr(fn, "__name__", "") == "server_status" for fn, _, _ in win.worker_calls)


def test_discovery_answer_for_a_replaced_server_is_not_kept(window):
    win = window(_on_server)
    win.config.server_discovery_addr = "http://dev.example"
    win.config.backend_data = {"backend_api": "http://server.example"}  # the late answer
    _discoveries(win)[0][1]["on_finished"](ServerDiscoveryStatus.OK)
    assert _discoveries(win)[-1][0] == ("http://dev.example",)
    assert len(_discoveries(win)) == 2
