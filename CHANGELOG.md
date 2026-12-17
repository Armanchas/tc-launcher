# Changelog

What changed for players in each launcher version, newest first. Each version's
section becomes the text of its GitHub release.

## 1.3.0 - 2026-12-16

### New

- **Download the game from the launcher.** Press Download game and pick a
  folder. Downloads resume where they stopped, every file is checked, and an
  unstable connection is retried for several minutes before giving up.
- **Verify and repair game files** (Settings, Game) downloads only what is
  missing or damaged. It also brings back a missing game exe.
- The server's mods are installed right after a download or repair, and Play
  offers to install missing or outdated ones.
- The official server is set by default, with a button in Settings, Server to
  switch back to it.
- A one-time invitation to the community Discord.

### Fixed

- Old configs pointing at the server's previous address are updated
  automatically. You log in with Steam once more afterwards.
- A mod update that failed partway could leave the game without its exe.
- The launcher connects by itself once the server is back, instead of needing a
  restart when the server was down on the first start.

## 1.2.3 - 2026-12-02

### New

- Online section: who is playing, and the latest matches.
- Discord shows when you are in the pre-match lobby.
- Play is refused while the game's pak folders hold files that belong to neither
  the game nor a mod.
- Linux: a mod's own controller support file (`xinput1_3.dll`) is now used
  instead of Proton's.

### Fixed

- Removing a mod puts back the original game files it had replaced.
- Closing the settings no longer brings back an old game folder.
- A missing game exe is named as the problem, instead of "Game files not set".
- Slow connections are no longer signed out while waiting for the sign-in server.

## 1.2.2 - 2026-11-08

- New icons throughout the launcher.
- The number of players online keeps updating while you play.
- More information in the About section.

## 1.2.1 - 2026-11-06

- Old mod downloads are deleted instead of piling up on disk.

## 1.2.0 - 2026-11-06

- New look with background art, and settings inside the main window.
- Play time, and your Steam name and avatar.
- Support for the server's new sign-in system.
- Linux: Gamescope support.

## 1.1.2 to 1.1.9 - 2026-09-01

- Fixes to the launcher's self-update, mainly on Windows: replacing the old
  version and restarting afterwards.

## 1.1.1 - 2026-09-01

- **Windows support**, as a single `launcher.exe`.
- The launcher updates itself.
- The game folder is found automatically when the launcher sits inside it.
- Steam is detected more reliably, with a warning when nobody is signed in.

## 1.0.6 and 1.0.7 - 2026-08-30

- Discord shows what you are doing in the game.

## 1.0.5 - 2026-07-23

- Fixed Steam sign-in failing in the game on a new Proton prefix.

## 1.0.4 - 2026-07-21

- Steam sign-in problems are explained in `game.log`.

## 1.0.2 - 2026-07-19

- Fixed the login button not opening the browser.

## 1.0.1 - 2026-07-19

- Fixed the game not starting from the AppImage.

## 1.0.0 - 2026-07-19

- First release, for Linux.
