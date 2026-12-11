"""The main window's primary button derives its action from account state
plus whether a valid game directory is configured (see CLAUDE.md UX notes)."""

from tclauncher.config import DOWNLOAD_STAGING_DIR, INSTALL_MARKER
from tclauncher.ui.main_window import download_label, primary_action


def test_signed_out_logs_in_regardless_of_game_dir():
    assert primary_action("signed_out", game_dir_ok=False) == "login"
    assert primary_action("signed_out", game_dir_ok=True) == "login"


def test_expired_session_logs_in_regardless_of_game_dir():
    assert primary_action("expired", game_dir_ok=False) == "login"
    assert primary_action("expired", game_dir_ok=True) == "login"


def test_signed_in_without_game_dir_downloads():
    assert primary_action("signed_in", game_dir_ok=False) == "download"


def test_signed_in_with_game_dir_plays():
    assert primary_action("signed_in", game_dir_ok=True) == "play"


def test_download_label(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert download_label(str(empty)) == "Download game"
    assert download_label("") == "Download game"

    partial = tmp_path / "partial"
    (partial / DOWNLOAD_STAGING_DIR).mkdir(parents=True)
    (partial / DOWNLOAD_STAGING_DIR / INSTALL_MARKER).write_text("")
    (partial / "Prospect").mkdir()  # partial wins over "exe missing"
    assert download_label(str(partial)) == "Resume download"

    no_exe = tmp_path / "no-exe"
    (no_exe / "Prospect").mkdir(parents=True)
    assert download_label(str(no_exe)) == "Repair game"
