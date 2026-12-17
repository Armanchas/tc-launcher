"""The settings overlay's sections. Each one saves as the user goes.

The logic is moved from the dialogs these replace (SettingsDialog, ModsDialog,
ServerDialog). Rules every section follows:

- A change saves when it is committed (toggle flipped, editing finished, row
  added/removed). A value that fails validation shows an inline error and is
  not saved; `revert_invalid()` (called when the overlay closes) puts the
  saved value back.
- `set_locked(True)` while the game runs disables the controls whose change
  would break the running session, and shows LOCK_NOTE. The rest stay live:
  they only take effect at the next launch.
- Windows: the Proton section is never built, so nothing here may read or
  write the Linux-only keys there.
"""

import shlex
import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..backend import BackendClient, ServerDiscoveryStatus
from ..community import (NAMES_SHOWN, MatchRow, count_label, is_ongoing, player_line,
                         relative_time, summarize_all)
from ..config import (DISCORD_INVITE, OFFICIAL_SERVER, ConfigManager, current_server_addr, is_game_dir,
                      is_game_without_exe, is_partial_install)
from ..desktop import open_url
from ..mods import Mod, ModManager, ModStatus
from ..platforms import IS_WINDOWS
from ..updater import DEFAULT_REPO
from ..version import APP_VERSION
from . import icons
from .theme import ACCENT, EXPAND_BUTTON_PX, OK, TEXT, TEXT_DIM, WARN
from .widgets import Switch
from .workers import run_worker

# The Game folder field's inline errors; the folder is not saved.
GAME_DIR_NOT_GAME = ("That folder doesn't contain the game. Pick the folder usually "
                     "named 'Release', the one holding Prospect/. Not saved.")
GAME_DIR_EXE_MISSING = ("The game's exe is missing in this folder. Use Repair game on the "
                        "main screen to download it again.")
GAME_DIR_PARTIAL = ("The game download in this folder isn't finished. "
                    "Use Resume download on the main screen.")

LOCK_NOTE = "Close the game to change this"
LOCK_NOTE_DOWNLOAD = "Finish or cancel the download to change this"
LOCK_NOTE_MODS = "Wait for the mods to finish installing to change this"
GITHUB_URL = f"https://github.com/{DEFAULT_REPO}"
WEBSITE_URL = "https://tc-stormrunners.xyz/"

STATUS_STYLE = {
    ModStatus.UP_TO_DATE: OK,
    ModStatus.UPDATE_AVAILABLE: WARN,
    ModStatus.CORRUPTED_INSTALLATION: "#e5533c",
    ModStatus.NOT_INSTALLED: TEXT_DIM,
}


def find_proton_installs():
    # Deferred: Windows never imports the Linux runner.
    from ..runner_linux import find_proton_installs as find
    return find()


def parse_gamescope_args(text: str) -> list[str]:
    from ..runner_linux import parse_gamescope_args as parse
    return parse(text)


class Section(QWidget):
    """Common frame: a lock note on top, then the section's form."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("section")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self.lock_note = QLabel(LOCK_NOTE)
        self.lock_note.setObjectName("lockNote")
        self.lock_note.hide()
        self._layout.addWidget(self.lock_note)
        self._lockables: list[QWidget] = []
        self._locked = False

    def finish(self):
        self._layout.addStretch()

    def field(self, label: str, widget, error: QLabel | None = None):
        caption = QLabel(label)
        caption.setObjectName("fieldLabel")
        self._layout.addWidget(caption)
        if isinstance(widget, QWidget):
            self._layout.addWidget(widget)
        else:
            self._layout.addLayout(widget)
        if error is not None:
            self._layout.addWidget(error)

    def set_locked(self, locked: bool, note: str = LOCK_NOTE):
        self._locked = locked
        self.lock_note.setText(note)
        for widget in self._lockables:
            widget.setEnabled(not locked)
        self.lock_note.setVisible(locked and bool(self._lockables))

    def commit_pending(self):
        """Save text typed but not yet committed. Esc hides the overlay
        without moving focus, so editingFinished never fires for the field
        being edited; without this the field shows a value the config lacks."""

    def revert_invalid(self):
        pass


def _error_label() -> QLabel:
    label = QLabel("")
    label.setObjectName("fieldError")
    label.setWordWrap(True)
    label.hide()
    return label


def _browse_row(owner: QWidget, edit: QLineEdit, directory: bool, on_pick):
    row = QHBoxLayout()
    row.addWidget(edit, stretch=1)
    button = QPushButton("Browse…")

    def browse():
        if directory:
            path = QFileDialog.getExistingDirectory(owner, "Select directory", edit.text())
        else:
            path, _ = QFileDialog.getOpenFileName(owner, "Select file", edit.text())
        if path:
            edit.setText(path)
            edit.setModified(True)  # setText clears it; a pick is an edit
            on_pick()

    button.clicked.connect(browse)
    row.addWidget(button)
    return row, button


class GameSection(Section):
    repair_requested = Signal()

    def __init__(self, config: ConfigManager, parent: QWidget | None = None):
        super().__init__(parent)
        self.config = config
        # Two reasons to lock: the game (or a download) is running, or the
        # Mods section is installing -- a repair or a folder change would
        # race the install's writes and its mods.json.
        self._run_locked = False
        self._run_note = LOCK_NOTE
        self._mods_installing = False

        self.game_dir_edit = QLineEdit(config.game_dir)
        self.game_dir_edit.setPlaceholderText("The folder usually named 'Release'")
        self.game_dir_edit.editingFinished.connect(self._commit_game_dir)
        row, self.game_dir_browse = _browse_row(self, self.game_dir_edit, True, self._commit_game_dir)
        self.game_dir_error = _error_label()
        # Informational, not an error: the folder is saved (Repair game fixes it).
        self.game_dir_note = QLabel(GAME_DIR_EXE_MISSING)
        self.game_dir_note.setObjectName("dim")
        self.game_dir_note.setWordWrap(True)
        self.game_dir_note.hide()
        self.field("Game folder", row, self.game_dir_error)
        self._layout.addWidget(self.game_dir_note)

        self.repair_button = QPushButton("Verify and repair game files")
        self.repair_button.clicked.connect(self.repair_requested.emit)
        repair_row = QHBoxLayout()
        repair_row.addWidget(self.repair_button)
        repair_row.addStretch()
        self._layout.addLayout(repair_row)

        self.args_edit = QLineEdit(shlex.join(config.run_args))
        self.args_edit.setPlaceholderText("Extra game command-line flags, e.g. -log")
        self.args_edit.editingFinished.connect(self._commit_args)
        self.args_error = _error_label()
        self.field("Launch flags", self.args_edit, self.args_error)

        self.env_table = QTableWidget(0, 2)
        self.env_table.setHorizontalHeaderLabels(["Variable", "Value"])
        self.env_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.env_table.verticalHeader().hide()
        self.env_table.setMinimumHeight(110)
        for name, value in config.env_vars.items():
            self._add_env_row(name, value)
        self.env_table.itemChanged.connect(lambda _item: self._commit_env())
        buttons = QHBoxLayout()
        self.add_env_button = QPushButton("Add variable")
        self.add_env_button.clicked.connect(self._new_env_row)
        self.remove_env_button = QPushButton("Remove selected")
        self.remove_env_button.clicked.connect(self._remove_env_row)
        buttons.addWidget(self.add_env_button)
        buttons.addWidget(self.remove_env_button)
        buttons.addStretch()
        self.field("Environment variables", self.env_table)
        self._layout.addLayout(buttons)

        self.discord_check = Switch("Show game status on Discord")
        self.discord_check.setChecked(config.discord_presence)
        self.discord_check.toggled.connect(self._commit_discord)
        self._layout.addWidget(self.discord_check)

        self._lockables = [self.game_dir_edit, self.game_dir_browse, self.repair_button]
        self._refresh_repair()
        self.finish()

    def _refresh_repair(self):
        """Repair needs a game folder and an unlocked section; the note tells
        the saved folder lacks its exe."""
        self.repair_button.setEnabled(bool(self.config.game_dir) and not self._locked)
        folder = self.config.game_dir
        self.game_dir_note.setText(
            GAME_DIR_PARTIAL if is_partial_install(folder) else GAME_DIR_EXE_MISSING)
        self.game_dir_note.setVisible(is_game_without_exe(folder))

    def set_locked(self, locked: bool, note: str = LOCK_NOTE):
        self._run_locked, self._run_note = locked, note
        self._apply_lock()

    def set_mods_installing(self, installing: bool):
        self._mods_installing = installing
        self._apply_lock()

    def _apply_lock(self):
        note = LOCK_NOTE_MODS if self._mods_installing and not self._run_locked else self._run_note
        super().set_locked(self._run_locked or self._mods_installing, note)
        self._refresh_repair()

    def showEvent(self, event):
        # The main window's Locate... changes the folder behind this field's
        # back; show what the config holds now, not what it held at startup.
        super().showEvent(event)
        if not self.game_dir_edit.isModified():
            self.game_dir_edit.setText(self.config.game_dir)
        self._refresh_repair()

    def _commit_game_dir(self):
        # Only text the player edited is saved. The overlay commits every
        # section on close, and an untouched field may hold a folder from
        # before a Locate...: writing it back reverted a good folder to a stale
        # one (2026-12-02, "Game files not set" after toggling MangoHud).
        if not self.game_dir_edit.isModified():
            return
        value = self.game_dir_edit.text().strip()
        if value and not is_game_dir(value) and not is_game_without_exe(value):
            self.game_dir_error.setText(GAME_DIR_NOT_GAME)
            self.game_dir_error.show()
            return
        self.game_dir_error.hide()
        self.game_dir_edit.setModified(False)
        if value != self.config.game_dir:
            self.config.game_dir = value
            self.config.save()
        self._refresh_repair()

    def _commit_args(self):
        try:
            run_args = shlex.split(self.args_edit.text())
        except ValueError as e:
            self.args_error.setText(f"Can't read these flags: {e}. Not saved.")
            self.args_error.show()
            return
        self.args_error.hide()
        if run_args != self.config.run_args:
            self.config.run_args = run_args
            self.config.save()

    def _add_env_row(self, name: str, value: str):
        self.env_table.blockSignals(True)
        row = self.env_table.rowCount()
        self.env_table.insertRow(row)
        self.env_table.setItem(row, 0, QTableWidgetItem(name))
        self.env_table.setItem(row, 1, QTableWidgetItem(value))
        self.env_table.blockSignals(False)

    def _new_env_row(self):
        self._add_env_row("", "")
        self.env_table.setCurrentCell(self.env_table.rowCount() - 1, 0)

    def _remove_env_row(self):
        row = self.env_table.currentRow()
        if row >= 0:
            self.env_table.removeRow(row)
            self._commit_env()

    def _commit_env(self):
        env_vars = {}
        for row in range(self.env_table.rowCount()):
            name_item = self.env_table.item(row, 0)
            value_item = self.env_table.item(row, 1)
            name = name_item.text().strip() if name_item else ""
            if name:
                env_vars[name] = value_item.text() if value_item else ""
        if env_vars != self.config.env_vars:
            self.config.env_vars = env_vars
            self.config.save()

    def _commit_discord(self, checked: bool):
        self.config.discord_presence = checked
        self.config.save()

    def commit_pending(self):
        if not self._locked:
            self._commit_game_dir()
        self._commit_args()

    def revert_invalid(self):
        if not self.args_error.isHidden():
            self.args_edit.setText(shlex.join(self.config.run_args))
            self.args_error.hide()
        if not self.game_dir_error.isHidden():
            self.game_dir_edit.setText(self.config.game_dir)  # clears isModified
            self.game_dir_error.hide()


class ProtonSection(Section):
    """Linux only; never built on Windows."""

    def __init__(self, config: ConfigManager, parent: QWidget | None = None):
        super().__init__(parent)
        self.config = config

        proton_row = QHBoxLayout()
        self.proton_combo = QComboBox()
        proton_row.addWidget(self.proton_combo, stretch=1)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self._populate_protons)
        proton_row.addWidget(self.refresh_button)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.clicked.connect(self._browse_proton)
        proton_row.addWidget(self.browse_button)
        self.field("Proton version", proton_row)
        self.proton_combo.currentIndexChanged.connect(lambda _i: self._commit_proton())

        self.prefix_edit = QLineEdit(config.wine_prefix)
        self.prefix_edit.editingFinished.connect(self._commit_paths)
        prefix_row, prefix_browse = _browse_row(self, self.prefix_edit, True, self._commit_paths)
        self.field("Wine prefix", prefix_row)

        self.umu_edit = QLineEdit(config.umu_path)
        self.umu_edit.setPlaceholderText("Auto-detect umu-run on PATH")
        self.umu_edit.editingFinished.connect(self._commit_paths)
        umu_row, umu_browse = _browse_row(self, self.umu_edit, False, self._commit_paths)
        self.field("umu-run path", umu_row)

        self.gamemode_check = Switch("Run with GameMode (gamemoderun)")
        self.gamemode_check.setChecked(config.use_gamemode)
        self.gamemode_check.toggled.connect(lambda v: self._set("use_gamemode", v))
        self._layout.addWidget(self.gamemode_check)
        self.mangohud_check = Switch("Enable MangoHud overlay")
        self.mangohud_check.setChecked(config.use_mangohud)
        self.mangohud_check.toggled.connect(lambda v: self._set("use_mangohud", v))
        self._layout.addWidget(self.mangohud_check)
        self.gamescope_check = Switch("Run inside Gamescope")
        self.gamescope_check.setChecked(config.use_gamescope)
        self.gamescope_check.toggled.connect(lambda v: self._set("use_gamescope", v))
        self._layout.addWidget(self.gamescope_check)

        self.gamescope_args_edit = QLineEdit(config.gamescope_args)
        self.gamescope_args_edit.setPlaceholderText("e.g. -W 1920 -H 1080 -f")
        self.gamescope_args_edit.editingFinished.connect(self._commit_gamescope_args)
        self.gamescope_args_error = _error_label()
        self.field("Gamescope arguments", self.gamescope_args_edit, self.gamescope_args_error)

        self._lockables = [self.proton_combo, self.refresh_button, self.browse_button,
                           self.prefix_edit, prefix_browse, self.umu_edit, umu_browse,
                           self.gamescope_check, self.gamescope_args_edit]
        self._populate_protons()
        self.finish()

    def _set(self, key: str, value):
        setattr(self.config, key, value)
        self.config.save()

    def _populate_protons(self):
        if IS_WINDOWS:  # load-bearing if this is ever built on Windows
            return
        self.proton_combo.blockSignals(True)
        self.proton_combo.clear()
        installs = find_proton_installs()
        current = 0
        for i, install in enumerate(installs):
            self.proton_combo.addItem(install.name, install.path)
            if install.path == self.config.proton_path:
                current = i
        if self.config.proton_path and self.config.proton_path not in [i.path for i in installs]:
            self.proton_combo.addItem(self.config.proton_path, self.config.proton_path)
            current = self.proton_combo.count() - 1
        if self.proton_combo.count() == 0:
            self.proton_combo.addItem("No Proton installations found", "")
        self.proton_combo.setCurrentIndex(current)
        self.proton_combo.blockSignals(False)

    def showEvent(self, event):
        # The old dialog saved the combo's shown choice on Save; with
        # save-as-you-go that is "the user looked at it". Without this a first
        # run shows a Proton as selected while none is saved, and Play says
        # "No Proton version selected".
        super().showEvent(event)
        if not self._locked:
            self._commit_proton()

    def _browse_proton(self):
        path = QFileDialog.getExistingDirectory(self, "Select Proton directory")
        if path:
            self.proton_combo.addItem(path, path)
            self.proton_combo.setCurrentIndex(self.proton_combo.count() - 1)

    def _commit_proton(self):
        value = self.proton_combo.currentData() or ""
        if value and value != self.config.proton_path:
            self.config.proton_path = value
            self.config.save()

    def _commit_paths(self):
        prefix, umu = self.prefix_edit.text().strip(), self.umu_edit.text().strip()
        if (prefix, umu) != (self.config.wine_prefix, self.config.umu_path):
            self.config.wine_prefix, self.config.umu_path = prefix, umu
            self.config.save()

    def _commit_gamescope_args(self):
        text = self.gamescope_args_edit.text()
        try:
            parse_gamescope_args(text)
        except ValueError as e:
            self.gamescope_args_error.setText(f"Can't read these arguments: {e}. Not saved.")
            self.gamescope_args_error.show()
            return
        self.gamescope_args_error.hide()
        if text != self.config.gamescope_args:
            self.config.gamescope_args = text
            self.config.save()

    def commit_pending(self):
        if not self._locked:
            self._commit_paths()
            self._commit_gamescope_args()

    def revert_invalid(self):
        if not self.gamescope_args_error.isHidden():
            self.gamescope_args_edit.setText(self.config.gamescope_args)
            self.gamescope_args_error.hide()


class ModsSection(Section):
    checked = Signal(bool)  # True: some mod needs installing/updating
    # True while an install runs. The old dialog was modal; now Play and a
    # server change must wait, or load_mods() rewrites mods.json under the
    # install (losing its record, or pruning files being written).
    busy = Signal(bool)

    def __init__(self, mod_manager: ModManager, config: ConfigManager,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.mod_manager = mod_manager
        self.config = config
        self.buttons: list[QPushButton] = []
        self._installing = False
        self._pass_running = False  # the main window's mod pass

        self.message = QLabel("")
        self.message.setObjectName("dim")
        self.message.setWordWrap(True)
        self._layout.addWidget(self.message)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("sectionScroll")
        self.list_container = QWidget()
        self.list_container.setObjectName("section")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        self._layout.addWidget(scroll, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        self._layout.addWidget(self.progress_bar)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._installing and not self._pass_running:
            self.refresh()

    def set_pass_running(self, running: bool):
        """The main window's mod pass (after a download) is installing.
        Meanwhile the list is not read -- load_mods() would rewrite mods.json
        and the shared install record under the pass -- and nothing can be
        installed here; afterwards the list is read again if it is showing."""
        self._pass_running = running
        if running:
            # Dropped, not disabled: their statuses go stale under the pass,
            # and the unlock afterwards must have nothing old to enable.
            self._clear()
            self.message.setText("Installing mods…")
        elif self.isVisible() and not self._installing:
            self.refresh()

    def refresh(self):
        if not self.config.has_valid_game_dir():
            self._clear()
            self.message.setText("Locate your game files first.")
            return
        self.message.setText("Loading mods…")
        run_worker(self.mod_manager.get_mods_with_statuses, on_finished=self._populate,
                   on_failed=lambda e: self.message.setText(f"Failed to load mods: {e}"))

    def _clear(self):
        self.buttons = []
        while self.list_layout.count() > 1:
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _populate(self, mods: list[Mod]):
        self._clear()
        self.message.setText("")
        self.checked.emit(any(m.status != ModStatus.UP_TO_DATE for m in mods))
        if not mods:
            self.message.setText("The selected server does not use any mods.")
            return
        for mod in mods:
            row = QFrame()
            row.setObjectName("modRow")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(12, 10, 12, 10)
            row_layout.setSpacing(10)
            name = mod.remote["name"]
            if mod.remote["author"]:
                name += f" by {mod.remote['author']}"
            if mod.local is not None:
                name += f" ({mod.local['version']})"
            text = QVBoxLayout()
            text.setSpacing(2)
            text.addWidget(QLabel(name))
            status_label = QLabel(mod.status.value)
            status_label.setStyleSheet(f"color: {STATUS_STYLE[mod.status]}; font-size: 11px;")
            text.addWidget(status_label)
            row_layout.addLayout(text)
            row_layout.addStretch()
            if mod.status != ModStatus.UP_TO_DATE:
                action = "Install"
                if mod.status == ModStatus.UPDATE_AVAILABLE:
                    action = f"Update to {mod.remote['version']}"
                elif mod.status == ModStatus.CORRUPTED_INSTALLATION:
                    action = "Reinstall"
                button = QPushButton(action)
                button.clicked.connect(lambda checked=False, m=mod: self._install(m))
                button.setEnabled(not self._locked and not self._installing)
                row_layout.addWidget(button)
                self.buttons.append(button)
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
        self.lock_note.setVisible(self._locked and bool(self.buttons))

    def set_locked(self, locked: bool, note: str = LOCK_NOTE):
        self._locked = locked
        self.lock_note.setText(note)
        for button in self.buttons:
            button.setEnabled(not locked and not self._installing)
        self.lock_note.setVisible(locked and bool(self.buttons))

    def _install(self, mod: Mod):
        if self._installing:
            return
        self._installing = True
        self.busy.emit(True)
        for button in self.buttons:
            button.setEnabled(False)
        self.message.setText(f"Installing {mod.remote['name']}…")
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        run_worker(
            self.mod_manager.install_mod, mod,
            on_finished=lambda _: self._install_done(mod, ok=True),
            on_failed=lambda e: self._install_done(mod, ok=False),
            on_progress=lambda p: self.progress_bar.setValue(int(p * 100)),
        )

    def _install_done(self, mod: Mod, ok: bool):
        self._installing = False
        self.busy.emit(False)
        self.progress_bar.hide()
        self.refresh()
        self.message.setText(f"{mod.remote['name']} installed." if ok
                             else f"Failed to install {mod.remote['name']}.")


class OnlineSection(Section):
    """Who is online and the latest matches, from the server's public reads.

    Read-only, so it never locks. Fetches when shown, every REFRESH_MS while
    visible, and on the refresh button -- never from the main window's 5 s
    status poll, because /matches/history is rate-limited. A failed refresh
    keeps the last lists on screen rather than wiping them.
    """

    REFRESH_MS = 60_000
    MATCH_COUNT = 10

    def __init__(self, config: ConfigManager, backend: BackendClient,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.config = config
        self.backend = backend
        self._clock = time.time
        self._loading = False
        self._players: list[str] | None = None
        self._matches: list[MatchRow] | None = None
        self._expanded: set[str] = set()  # match ids whose full player list is open
        self._answered = False  # any answer since the last reset, good or bad
        # Bumped by reset(): an answer that set out before it belongs to the
        # previous server and is dropped on arrival.
        self._generation = 0

        top = QHBoxLayout()
        self.message = QLabel("")
        self.message.setObjectName("dim")
        self.message.setWordWrap(True)
        top.addWidget(self.message, 1)
        self.refresh_button = QPushButton()
        icons.apply(self.refresh_button, icons.REFRESH, TEXT, 16)
        self.refresh_button.setToolTip("Refresh")
        self.refresh_button.setObjectName("closeButton")
        self.refresh_button.setCursor(Qt.PointingHandCursor)
        self.refresh_button.clicked.connect(self.refresh)
        top.addWidget(self.refresh_button, 0, Qt.AlignTop)
        self._layout.addLayout(top)

        self.players_heading = QLabel("PLAYERS ONLINE")
        self.players_heading.setObjectName("fieldLabel")
        self._layout.addWidget(self.players_heading)
        self.players_layout = QVBoxLayout()
        self.players_layout.setSpacing(4)
        self._layout.addLayout(self.players_layout)

        matches_heading = QLabel("LATEST MATCHES")
        matches_heading.setObjectName("fieldLabel")
        self._layout.addWidget(matches_heading)
        self.matches_layout = QVBoxLayout()
        self.matches_layout.setSpacing(6)
        self._layout.addLayout(self.matches_layout)
        self.finish()

        self.timer = QTimer(self)
        self.timer.setInterval(self.REFRESH_MS)
        self.timer.timeout.connect(self._tick)

    # --- Section ---

    # No set_locked override: the section has no lockables, so the base class
    # leaves it all usable while the game runs. It is read-only.

    # --- public ---

    def reset(self):
        """Forget the lists: the server changed, and they were the old one's."""
        self._generation += 1
        self._loading = False
        self._answered = False
        self._players = None
        self._matches = None
        self._expanded.clear()
        self.message.setText("")
        self._render()

    def refresh(self):
        if self._loading:
            return
        if self.config.backend_data is None:
            if self._answered or self._players is not None or self._matches is not None:
                self.reset()
            self.message.setText("Select a server to see who's online.")
            return
        self._loading = True
        self._render()  # "Loading…" until the first answer
        backend, generation = self.backend, self._generation
        run_worker(lambda: (generation, backend.players_online(),
                            backend.recent_matches(self.MATCH_COUNT)),
                   on_finished=self._loaded, on_failed=self._load_failed)

    def shown_players(self) -> list[str]:
        return _label_texts(self.players_layout)

    def shown_matches(self) -> list[str]:
        return _label_texts(self.matches_layout)

    # --- internals ---

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def _tick(self):
        self._render()  # "12 min ago" moves on even if the fetch fails
        self.refresh()

    def _load_failed(self, _error: str):
        # The backend calls never raise, so this is a bug path; it carries no
        # generation and is taken to be the current fetch's.
        self._loaded((self._generation, None, None))

    def _loaded(self, result):
        generation, players, matches = result
        if generation != self._generation:
            return  # the previous server's answer
        self._loading = False
        self._answered = True
        # A failure is only "stale" for a list that had something to keep.
        stale = (players is None and self._players is not None) or \
                (matches is None and self._matches is not None)
        if players is not None:
            self._players = sorted(players, key=str.casefold)
        if matches is not None:
            self._matches = summarize_all(matches)
        self.message.setText("Couldn't refresh. Showing the last list." if stale else "")
        self._render()

    def _render(self):
        _clear_layout(self.players_layout)
        _clear_layout(self.matches_layout)
        # A list with nothing yet: loading, failed, or (no server, or just
        # reset) not asked for -- the last shows nothing at all.
        unavailable = ("Loading…" if self._loading
                       else "Couldn't load. Try refresh." if self._answered else "")
        if self._players is None:
            self.players_heading.setText("PLAYERS ONLINE")
            if unavailable:
                self.players_layout.addWidget(_dim(unavailable))
        else:
            self.players_heading.setText(f"PLAYERS ONLINE · {len(self._players)}")
            if not self._players:
                self.players_layout.addWidget(_dim("Nobody's online right now."))
            for name in self._players:
                self.players_layout.addWidget(_plain(name))
        if self._matches is None:
            if unavailable:
                self.matches_layout.addWidget(_dim(unavailable))
        elif not self._matches:
            self.matches_layout.addWidget(_dim("No matches yet."))
        else:
            now = self._clock()
            for row in self._matches:
                self.matches_layout.addWidget(
                    MatchCard(row, now, row.id in self._expanded, self._set_expanded))

    def _set_expanded(self, match_id: str, expanded: bool):
        (self._expanded.add if expanded else self._expanded.discard)(match_id)


class MatchCard(QFrame):
    """One match. Over NAMES_SHOWN players, the names line collapses to
    "A, B, C, D +N more" and a chevron (or a click on the card) opens it."""

    def __init__(self, row: MatchRow, now: float, expanded: bool, on_toggle):
        super().__init__()
        self.setObjectName("modRow")
        self._row = row
        self._expanded = expanded
        self._on_toggle = on_toggle
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        top = QHBoxLayout()
        top.addWidget(_plain(row.title))
        top.addStretch()
        if is_ongoing(row, now):
            ongoing = QLabel("Ongoing")
            ongoing.setObjectName("ongoing")
            top.addWidget(ongoing)
        top.addWidget(_dim(f"{relative_time(row.created_at, now)} · {count_label(len(row.players))}"))
        layout.addLayout(top)

        self.names = _dim("")
        self.names.setWordWrap(True)
        # At least the chevron's height, so a card with one is no taller than
        # one without -- Windows' font gives a shorter line than the chevron.
        self.names.setMinimumHeight(EXPAND_BUTTON_PX)
        self.expand_button: QPushButton | None = None
        if row.players:
            bottom = QHBoxLayout()
            bottom.addWidget(self.names, 1)
            if len(row.players) > NAMES_SHOWN:
                self.expand_button = QPushButton()
                self.expand_button.setObjectName("expandButton")
                self.expand_button.setCursor(Qt.PointingHandCursor)
                self.expand_button.clicked.connect(self.toggle)
                self.setCursor(Qt.PointingHandCursor)
                bottom.addWidget(self.expand_button, 0, Qt.AlignVCenter)
            layout.addLayout(bottom)
        self._show()

    def toggle(self):
        self._expanded = not self._expanded
        self._on_toggle(self._row.id, self._expanded)
        self._show()

    def mousePressEvent(self, event):
        if self.expand_button is not None:
            self.toggle()
            return
        super().mousePressEvent(event)

    def _show(self):
        players = self._row.players
        self.names.setText(", ".join(players) if self._expanded else player_line(players))
        self.names.setVisible(bool(players))
        if self.expand_button is not None:
            icons.apply(self.expand_button, icons.COLLAPSE if self._expanded else icons.EXPAND,
                        TEXT_DIM, 14)
            self.expand_button.setToolTip("Show fewer" if self._expanded else "Show all players")


def _plain(text: str) -> QLabel:
    # Server text includes player-chosen Steam names: never let QLabel's
    # AutoText read "<b>..." in one as markup.
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    return label


def _dim(text: str) -> QLabel:
    label = _plain(text)
    label.setObjectName("dim")
    return label


def _clear_layout(layout):
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.setParent(None)  # gone now, not at the next event loop
            widget.deleteLater()


def _label_texts(layout) -> list[str]:
    """Each row's text, for tests and debugging: a label, or a row's labels joined."""
    texts = []
    for i in range(layout.count()):
        widget = layout.itemAt(i).widget()
        if isinstance(widget, QLabel):
            texts.append(widget.text())
        elif widget is not None:
            texts.append(" | ".join(label.text() for label in widget.findChildren(QLabel)))
    return texts


class ServerSection(Section):
    changed = Signal()

    def __init__(self, config: ConfigManager, backend: BackendClient,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.config = config
        self.backend = backend
        row = QHBoxLayout()
        self.url_edit = QLineEdit(config.server_discovery_addr or OFFICIAL_SERVER)
        self.url_edit.returnPressed.connect(self._save)
        row.addWidget(self.url_edit, stretch=1)
        self.save_button = QPushButton("Save")
        self.save_button.clicked.connect(self._save)
        row.addWidget(self.save_button)
        self.error = _error_label()
        self.field("Server address", row, self.error)
        self.saved_note = QLabel("")
        self.saved_note.setObjectName("dim")
        self._layout.addWidget(self.saved_note)
        self.official_button = QPushButton("Use official server")
        self.official_button.clicked.connect(self._use_official)
        official_row = QHBoxLayout()
        official_row.addWidget(self.official_button)
        official_row.addStretch()
        self._layout.addLayout(official_row)
        self._lockables = [self.url_edit, self.save_button, self.official_button]
        self._refresh_official()
        self.finish()

    def _refresh_official(self):
        # Saving the server already in use would only sign the player out.
        current = (self.config.server_discovery_addr or "").rstrip("/")
        self.official_button.setEnabled(not self._locked and current != OFFICIAL_SERVER)

    def set_locked(self, locked: bool, note: str = LOCK_NOTE):
        super().set_locked(locked, note)
        self._refresh_official()

    def _use_official(self):
        self.url_edit.setText(OFFICIAL_SERVER)
        self._save()

    def _fail(self, message: str):
        self.error.setText(message)
        self.error.show()
        self.saved_note.setText("")

    def _save(self):
        if self._locked:
            return
        url = self.url_edit.text().strip()
        if not url.startswith("http"):
            self._fail("Server address must start with 'http'.")
            return
        url = current_server_addr(url.rstrip("/"))
        self.error.hide()
        self.save_button.setEnabled(False)
        self.official_button.setEnabled(False)
        self.saved_note.setText("Checking the server…")
        run_worker(self.backend.discover, url,
                   on_finished=lambda status: self._on_discovered(url, status),
                   on_failed=lambda e: self._on_discovered(url, ServerDiscoveryStatus.UNKNOWN_ERROR))

    def _on_discovered(self, url: str, status: ServerDiscoveryStatus):
        self.save_button.setEnabled(not self._locked)
        self._refresh_official()
        if status == ServerDiscoveryStatus.LAUNCHER_OUTDATED:
            self._fail("Your launcher version is incompatible with this server.")
            return
        if status != ServerDiscoveryStatus.OK:
            self._fail("Failed to fetch server information. Make sure the address is correct.")
            return
        self.config.server_discovery_addr = url
        self.config.save()
        self.url_edit.setText(url)
        self.saved_note.setText("Saved.")
        self._refresh_official()
        self.changed.emit()

    def revert_invalid(self):
        self.error.hide()
        self.saved_note.setText("")
        self.url_edit.setText(self.config.server_discovery_addr or OFFICIAL_SERVER)


class AboutSection(Section):
    logs_requested = Signal()
    game_logs_requested = Signal()
    update_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._layout.addStretch()

        self.logo = QLabel()
        self.logo.setPixmap(icons.pixmap(icons.LOGO, TEXT, 96))
        self._layout.addWidget(self.logo, 0, Qt.AlignHCenter)
        title = QLabel("The Cycle: Storm Runners")
        title.setObjectName("aboutTitle")
        self._layout.addWidget(title, 0, Qt.AlignHCenter)

        platform = "Windows" if IS_WINDOWS else "Linux"
        self.info = QLabel(" &nbsp;|&nbsp; ".join(
            f"{label}: <span style='color: {ACCENT}; font-weight: 600;'>{value}</span>"
            for label, value in (("Version", APP_VERSION), ("Platform", platform))))
        self.info.setTextFormat(Qt.RichText)
        self._layout.addWidget(self.info, 0, Qt.AlignHCenter)
        blurb = QLabel("A community launcher for The Cycle, on Linux and Windows.")
        blurb.setObjectName("dim")
        self._layout.addWidget(blurb, 0, Qt.AlignHCenter)

        self.update_label = QLabel("")
        self.update_label.setObjectName("link")
        self.update_label.setTextFormat(Qt.RichText)
        self.update_label.setOpenExternalLinks(False)
        self.update_label.setCursor(Qt.PointingHandCursor)
        self.update_label.linkActivated.connect(lambda _href: self.update_requested.emit())
        self.update_label.hide()
        self._layout.addWidget(self.update_label, 0, Qt.AlignHCenter)

        self._layout.addSpacing(8)
        self.github_button = self._link_button("GitHub", icons.GITHUB, GITHUB_URL)
        self.discord_button = self._link_button("Join our Discord", icons.DISCORD, DISCORD_INVITE)
        self.website_button = self._link_button("Website", icons.WEBSITE, WEBSITE_URL)
        self._centered_row(self.github_button, self.discord_button, self.website_button)

        self.logs_button = QPushButton("Launcher logs")
        icons.apply(self.logs_button, icons.LOG_FILE, TEXT, 18)
        self.logs_button.clicked.connect(self.logs_requested.emit)
        self.game_logs_button = QPushButton("Game logs")
        icons.apply(self.game_logs_button, icons.FOLDER, TEXT, 18)
        self.game_logs_button.clicked.connect(self.game_logs_requested.emit)
        self._centered_row(self.logs_button, self.game_logs_button)

        self._layout.addSpacing(8)
        built_with = QLabel("Built with")
        built_with.setObjectName("dim")
        self.heart = QLabel()
        self.heart.setPixmap(icons.pixmap(icons.HEART, ACCENT, 18))
        self.credit_after = QLabel("by the TC: Storm Runners team")
        self.credit_after.setObjectName("dim")
        self._centered_row(built_with, self.heart, self.credit_after)
        self.finish()

    def _link_button(self, text: str, icon_name: str, url: str) -> QPushButton:
        button = QPushButton(text)
        icons.apply(button, icon_name, TEXT, 18)
        button.setToolTip(url)
        # open_url, not QDesktopServices: it strips the bundle's library
        # environment before handing the URL to the host's browser.
        button.clicked.connect(lambda: open_url(url))
        return button

    def _centered_row(self, *widgets: QWidget):
        row = QHBoxLayout()
        row.addStretch()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch()
        self._layout.addLayout(row)

    def set_update_text(self, text: str | None):
        if text:
            self.update_label.setText(f"<a href='#'>{text}</a>")
            self.update_label.show()
        else:
            self.update_label.hide()
