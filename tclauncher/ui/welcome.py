"""The one-time Discord invitation: a card over the art, above the bottom bar."""

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..config import DISCORD_INVITE
from ..desktop import open_url
from . import icons
from .theme import TEXT

logger = logging.getLogger(__name__)

TITLE = "Join the community"
BODY = ("The player base is small right now. Discord is where people say when they're "
        "hopping on, and where events and announcements go.")


def should_show_welcome(config) -> bool:
    """Only once, and only when the player has a game to play."""
    return bool(config.has_valid_game_dir() and not config.discord_welcome_shown)


class DiscordWelcome(QFrame):
    joined = Signal()
    dismissed = Signal()

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.setObjectName("welcomeCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        self.title = QLabel(TITLE)
        self.title.setObjectName("welcomeTitle")
        layout.addWidget(self.title)
        self.body = QLabel(BODY)
        self.body.setWordWrap(True)
        layout.addWidget(self.body)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_join = QPushButton("Join the Discord")
        self.btn_join.setObjectName("primary")
        self.btn_join.setFixedHeight(32)  # theme.py: radius is half of this
        self.btn_join.setCursor(Qt.PointingHandCursor)
        icons.apply(self.btn_join, icons.DISCORD, TEXT, 18)
        self.btn_join.clicked.connect(self._join)
        self.btn_later = QPushButton("Not now")
        self.btn_later.setObjectName("link")
        self.btn_later.setCursor(Qt.PointingHandCursor)
        self.btn_later.clicked.connect(self._later)
        row.addWidget(self.btn_join)
        row.addWidget(self.btn_later)
        row.addStretch()
        layout.addLayout(row)

    def _finish(self):
        self.config.discord_welcome_shown = True
        try:
            self.config.save()
        except OSError:
            logger.warning("Could not save discord_welcome_shown", exc_info=True)
        self.hide()

    def _join(self):
        self._finish()
        # open_url, not QDesktopServices: same reason as the About links.
        open_url(DISCORD_INVITE)
        self.joined.emit()

    def _later(self):
        self._finish()
        self.dismissed.emit()
