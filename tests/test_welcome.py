"""The one-time Discord invitation card."""

import pytest

from tclauncher.config import DISCORD_INVITE, ConfigManager
from tclauncher.ui import welcome
from tclauncher.ui.welcome import DiscordWelcome, should_show_welcome


class Cfg:
    def __init__(self, valid, shown):
        self._valid = valid
        self.discord_welcome_shown = shown

    def has_valid_game_dir(self):
        return self._valid


@pytest.mark.parametrize("valid,shown,expected", [
    (True, False, True), (True, True, False), (False, False, False), (False, True, False),
])
def test_should_show_welcome_table(valid, shown, expected):
    assert should_show_welcome(Cfg(valid, shown)) is expected


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(welcome, "open_url", lambda url: urls.append(url) or True)
    return urls


def make_config(tmp_path):
    config = ConfigManager(config_file=str(tmp_path / "c.json"))
    return config


def test_copy_and_object_name(qapp, tmp_path):
    card = DiscordWelcome(make_config(tmp_path))
    assert card.objectName() == "welcomeCard"
    assert card.title.text() == "Join the community"
    assert "Discord is where people say when they're hopping on" in card.body.text()
    assert card.btn_join.text() == "Join the Discord"
    assert card.btn_later.text() == "Not now"


def test_not_now_sets_saves_and_hides(qapp, tmp_path, opened):
    config = make_config(tmp_path)
    card = DiscordWelcome(config)
    card.show()
    got = []
    card.dismissed.connect(lambda: got.append("d"))
    card.btn_later.click()
    assert config.discord_welcome_shown
    reloaded = ConfigManager(config_file=config.config_file)
    reloaded.load()
    assert reloaded.discord_welcome_shown
    assert not card.isVisible()
    assert got == ["d"] and opened == []


def test_join_opens_invite_sets_flag_and_hides(qapp, tmp_path, opened):
    config = make_config(tmp_path)
    card = DiscordWelcome(config)
    card.show()
    got = []
    card.joined.connect(lambda: got.append("j"))
    card.btn_join.click()
    assert opened == [DISCORD_INVITE]
    assert config.discord_welcome_shown
    assert not card.isVisible()
    assert got == ["j"]


def test_failing_save_still_hides_and_opens(qapp, tmp_path, opened):
    config = make_config(tmp_path)

    def boom():
        raise OSError("disk full")
    config.save = boom
    card = DiscordWelcome(config)
    card.show()
    card.btn_join.click()
    assert not card.isVisible()
    assert opened == [DISCORD_INVITE]
