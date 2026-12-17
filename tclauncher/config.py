"""Launcher configuration, stored as JSON in ~/.tclauncher/config.json.

Keys shared with the original Windows launcher (prospect-og) keep the same
names so a config written by either launcher stays readable by the other.
"""

import json
import logging
import os
import sys
import threading
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# Protocol version we present to servers. Must track prospect-og's VERSION:
# servers answer HTTP 426 on /launcher/discover for versions they reject.
PROTOCOL_VERSION = "1.0.3"
LAUNCHER_USERDIR = os.path.join(os.path.expanduser("~"), ".tclauncher")
CONFIG_FILE = os.path.join(LAUNCHER_USERDIR, "config.json")
DEFAULT_WINE_PREFIX = os.path.join(LAUNCHER_USERDIR, "prefix")
GAME_LOG = os.path.join(LAUNCHER_USERDIR, "game.log")

GAME_EXE_RELPATH = os.path.join("Prospect", "Binaries", "Win64", "Prospect-Win64-Shipping.exe")

# Our Discord application id. Public and safe to commit -- no secret, no OAuth.
# Shipped as a default so Windows players (who never hand-edit config.json) get
# presence without configuration.
DEFAULT_DISCORD_CLIENT_ID = "1542185056418660362"

# The community's live server: the default, and where retired addresses lead.
OFFICIAL_SERVER = "https://play.tc-stormrunners.xyz"
# Hosts that served the live server over plain http on port 80. Old configs
# still hold them, and they half work: discovery answers, sign-in fails.
RETIRED_HTTP_HOSTS = frozenset({"145.239.1.165", "play.tc-stormrunners.xyz"})

# Game download (R2 bucket behind the maintainer's domain).
GAME_MANIFEST_URL = "https://dl.tc-stormrunners.xyz/game/manifest.json"
DOWNLOAD_STAGING_DIR = ".tcdownload"
INSTALL_MARKER = "installing"
DISCORD_INVITE = "https://discord.gg/8hNgwXc9m2"


def current_server_addr(addr: str) -> str:
    """OFFICIAL_SERVER for a retired address of it, else `addr` unchanged. Any
    other port, path or host may be someone's own server and is left alone."""
    try:
        url = urlsplit(addr.strip())
        retired = (url.scheme == "http" and url.hostname in RETIRED_HTTP_HOSTS
                   and url.port in (None, 80) and url.path in ("", "/"))
    except ValueError:  # malformed host or port
        return addr
    return OFFICIAL_SERVER if retired else addr


def default_game_dir() -> str:
    """The launcher's own folder, if the game lives there.

    prospect-og has no game-dir setting at all: it sits inside the game's
    Release folder and derives everything from its own location. Players drop
    the launcher in beside Prospect/ and expect it to just work, so adopt that
    folder when it looks right and fall back to the Locate flow otherwise.

    Harmless on Linux, where the AppImage almost never sits in the game folder.
    """
    try:
        if getattr(sys, "frozen", False):
            # os.path.abspath("") is the cwd, so an empty sys.executable would
            # otherwise resolve to the cwd's parent and adopt a folder the
            # player never chose.
            exe = getattr(sys, "executable", "")
            base = os.path.dirname(os.path.abspath(exe)) if exe else ""
        else:
            base = os.getcwd()
        if base and os.path.isfile(os.path.join(base, GAME_EXE_RELPATH)):
            return base
    except OSError:
        pass
    return ""


def is_partial_install(path: str) -> bool:
    """A launcher download into `path` started and has not finished."""
    return bool(path) and os.path.isfile(
        os.path.join(path, DOWNLOAD_STAGING_DIR, INSTALL_MARKER))


def is_game_dir(path: str) -> bool:
    """`path` is a game folder: it holds the game's exe and is not a
    half-finished download (the exe may be there while paks are missing)."""
    return (bool(path)
            and os.path.isfile(os.path.join(path, GAME_EXE_RELPATH))
            and not is_partial_install(path))


def is_game_without_exe(path: str) -> bool:
    """`path` is the game (it has Prospect/) but the exe is gone.

    A mod that replaced the exe and was uninstalled by a launcher without
    mod-originals/ (1.2.2 and older) deletes it; an antivirus can quarantine an
    edited one. Repair (a download) is the fix, so the UI says that instead of "game
    files not set". The empty-path guard matters: os.path.join("", "Prospect")
    is relative to the cwd.
    """
    return (bool(path)
            and os.path.isdir(os.path.join(path, "Prospect"))
            and not is_game_dir(path))


class ConfigManager:
    def __init__(self, config_file: str = CONFIG_FILE):
        self.config_file = config_file
        # The session keep-alive saves from its own thread; saves share one
        # temp file, so two at once would trample each other's write.
        self._save_lock = threading.Lock()
        # Keys shared with prospect-og
        self.backend_data: dict | None = None
        self.server_discovery_addr: str | None = None
        self.session_id: str = ""      # legacy (/idp/*) session
        self.access_token: str = ""    # OIDC session (server-repo launcher's key)
        self.refresh_token: str = ""
        self.exp: int = 0
        self.steam_id: str = ""        # from the OIDC ID token; cleared with the session
        self.steam_name: str = ""
        self.run_args: list[str] = []
        # Linux-only keys
        self.game_dir: str = ""
        self.proton_path: str = ""
        self.wine_prefix: str = DEFAULT_WINE_PREFIX
        self.umu_path: str = ""
        self.env_vars: dict[str, str] = {}
        self.use_gamemode: bool = False
        self.use_mangohud: bool = False
        self.use_gamescope: bool = False
        self.gamescope_args: str = ""   # raw text as typed; split at launch
        self.discord_presence: bool = True
        self.discord_client_id: str = DEFAULT_DISCORD_CLIENT_ID
        self.game_manifest_url: str = ""
        self.discord_welcome_shown: bool = False
        # Not stored: this load() replaced a retired server address.
        self.server_moved: bool = False

    def manifest_url(self) -> str:
        return self.game_manifest_url or GAME_MANIFEST_URL

    def load(self):
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.exception(e)
                self.server_discovery_addr = OFFICIAL_SERVER
                return
            self.backend_data = data.get("backend_data", None)
            self.server_discovery_addr = data.get("server_discovery_addr", None)
            self.session_id = data.get("session_id", "")
            self.access_token = data.get("access_token", "")
            self.refresh_token = data.get("refresh_token", "")
            self.exp = data.get("exp", 0)
            self.steam_id = data.get("steam_id", "")
            self.steam_name = data.get("steam_name", "")
            self.run_args = data.get("run_args", [])
            self.game_dir = data.get("game_dir", "")
            self.proton_path = data.get("proton_path", "")
            self.wine_prefix = data.get("wine_prefix", DEFAULT_WINE_PREFIX)
            self.umu_path = data.get("umu_path", "")
            self.env_vars = data.get("env_vars", {})
            self.use_gamemode = data.get("use_gamemode", False)
            self.use_mangohud = data.get("use_mangohud", False)
            self.use_gamescope = data.get("use_gamescope", False)
            self.gamescope_args = data.get("gamescope_args", "")
            self.discord_presence = data.get("discord_presence", True)
            self.game_manifest_url = data.get("game_manifest_url", "")
            self.discord_welcome_shown = bool(data.get("discord_welcome_shown", False))
            # An empty stored value means "unset", not "disabled" -- existing
            # Linux configs already carry this key, often blank.
            self.discord_client_id = (
                data.get("discord_client_id", "") or DEFAULT_DISCORD_CLIENT_ID
            )
            if not self.game_dir:
                self.game_dir = default_game_dir()
            self._settle_server()
        else:
            # First run: no config yet. This is the case the feature exists for.
            self.server_discovery_addr = OFFICIAL_SERVER
            if not self.game_dir:
                self.game_dir = default_game_dir()
            self.save()

    def _settle_server(self):
        """No server means the official one; a retired address moves to it.
        Moving drops what belongs to the old address: the session, and the
        cached endpoints, which all name it."""
        if not self.server_discovery_addr:
            self.server_discovery_addr = OFFICIAL_SERVER
            return
        addr = current_server_addr(self.server_discovery_addr)
        if addr == self.server_discovery_addr:
            return
        logger.info("Server address %s is retired; using %s", self.server_discovery_addr, addr)
        self.server_discovery_addr = addr
        self.backend_data = None
        self.session_id = self.access_token = self.refresh_token = ""
        self.steam_id = self.steam_name = ""
        self.exp = 0
        self.server_moved = True
        try:
            self.save()
        except OSError:
            logger.exception("Couldn't save the new server address")

    def save(self):
        os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
        payload = {
            "backend_data": self.backend_data,
            "server_discovery_addr": self.server_discovery_addr,
            "session_id": self.session_id,
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "exp": self.exp,
            "steam_id": self.steam_id,
            "steam_name": self.steam_name,
            "run_args": self.run_args,
            "game_dir": self.game_dir,
            "proton_path": self.proton_path,
            "wine_prefix": self.wine_prefix,
            "umu_path": self.umu_path,
            "env_vars": self.env_vars,
            "use_gamemode": self.use_gamemode,
            "use_mangohud": self.use_mangohud,
            "use_gamescope": self.use_gamescope,
            "gamescope_args": self.gamescope_args,
            "discord_presence": self.discord_presence,
            "discord_client_id": self.discord_client_id,
            "game_manifest_url": self.game_manifest_url,
            "discord_welcome_shown": self.discord_welcome_shown,
        }
        # Write-then-rename so a crash mid-write can't corrupt the config.
        tmp_path = self.config_file + ".tmp"
        with self._save_lock:
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(payload, f, indent=2)
            except BaseException:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                raise
            os.replace(tmp_path, self.config_file)

    def game_exe(self) -> str:
        return os.path.join(self.game_dir, GAME_EXE_RELPATH)

    def has_valid_game_dir(self) -> bool:
        return is_game_dir(self.game_dir)

    def game_exe_missing(self) -> bool:
        return is_game_without_exe(self.game_dir)
