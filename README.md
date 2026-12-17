# tc-launcher

A launcher for **The Cycle** community servers, for **Windows and Linux**.

It works with the same servers, logins, and mods as the old launcher, and reads
the same `config.json`, so an existing install carries its server and its login
straight over.

Both builds come from the same code, so the two platforms stay in step.

---

## Windows

### Install

1. Download `launcher.exe` from the
   [Releases page](https://github.com/Armanchas/tc-launcher/releases/latest).
   The file name has no version in it. That is deliberate, so the launcher can
   replace itself when it updates.
2. If you already have the game, move it into the game's `Release` folder, the one holding
   `Prospect\Binaries\Win64\Prospect-Win64-Shipping.exe`, so that `launcher.exe`
   sits next to the `Prospect` folder.
3. Double-click it. There is no installer. The launcher finds the game beside it
   and sets itself up.

Put it somewhere else and nothing breaks. The main screen shows a **Download
game** button and a **Locate...** link instead. If you do not have the game
yet, see [Getting the game](#getting-the-game); if you do, Locate it once.

You can keep the old launcher installed alongside this one. They share the same
`config.json`, so whichever you run finds the same server and login.

### Before you press Play

**Steam has to be running and signed in.** The game gets its login ticket from
Steam, so a closed Steam client (or one still sitting on its sign-in screen)
fails with an authentication error. The launcher warns you first if it cannot
see Steam running or cannot see an account signed in.

The launcher writes a small `steam_appid.txt` next to the game executable each
time it launches, so the game folder needs to be writable. If the game lives
somewhere like `C:\Program Files`, move it or run the launcher as administrator.

### First run

1. **The server** is already set to the official one, `https://play.tc-stormrunners.xyz`.
   To play on another, enter its address under Settings (the cog) → Server; **Use
   official server** there switches back. If you used the old launcher on this PC
   with the server's old address, it is updated for you and you log in once more.
2. **Log in with Steam.** Your browser opens Steam's sign-in page. An existing
   session from the old launcher carries over and needs no new login.
3. **Install mods** from the Mods chip at the top right, if the server uses them.
   Pressing Play with a mod missing or out of date also offers to install it.
4. **Press Play.** While the game runs, the button reads **Stop game**.

---

## Linux

### Requirements

- [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher) (`umu-run` on PATH)
- A Proton build, either Steam's or
  [Proton-GE](https://github.com/GloriousEggroll/proton-ge-custom). The launcher
  finds installs in Steam's `steamapps/common` and `compatibilitytools.d`.
- The **native Steam client**, running and signed in when you launch.
- The game files, in the folder holding
  `Prospect/Binaries/Win64/Prospect-Win64-Shipping.exe`.

Optional: `gamemoderun` and `mangohud` for the launch toggles.

The game signs in through Steam, and plain Wine has no Steam client for it to
talk to. Proton connects those calls to your native Linux Steam, which is why
umu and Proton are required rather than optional.

### Install

Download `TCLauncher-<version>-x86_64.AppImage` from the
[Releases page](https://github.com/Armanchas/tc-launcher/releases/latest), then:

```sh
chmod +x TCLauncher-*-x86_64.AppImage
./TCLauncher-*-x86_64.AppImage
```

The AppImage does not need to live in the game folder. Download the game from the
launcher, or point it at an existing copy once with the Locate link.

### First run

1. **Get the game files.** Press **Download game** (see
   [Getting the game](#getting-the-game)), or **Locate** an existing copy; the
   folder is usually called `Release`. You only need this before pressing Play,
   and Settings (the cog) can set it too.
2. **The server** is already set to the official one. Change it under Settings →
   Server only to play on another.
3. **Log in with Steam** in the browser window that opens.
4. **Pick a Proton version** under Settings → Proton. Use Refresh after
   installing one.
5. **Press Play**, with Steam running.

> **The first launch is slow.** umu downloads the Steam Linux Runtime and Proton
> builds its prefix, which can take several minutes with no game window. The
> launcher shows a "downloading runtime" message while it works. Later launches
> are quick. Everything goes to `~/.tclauncher/game.log` if you want to watch.

Keep the native Steam client running and signed in. The launcher handles the
rest of the Steam setup itself on every launch. If sign-in fails on a brand new
Steam install, open Steam, let it finish updating, turn on Steam Play in its
settings, and restart it once.

---

## Getting the game

You do not need a separate download any more. With no game files set, the
launcher shows **Download game** (on the card, and as the main button once you
are signed in; signing in is not needed to download).

1. Press **Download game** and pick a folder. The default is `Games/The Cycle`
   in your home folder (`%USERPROFILE%\Games\The Cycle` on Windows). The
   folder must be empty or new; if it holds other files the launcher makes a
   `The Cycle` subfolder in it. The dialog shows the free space and refuses to
   start without enough: about 10 GB is downloaded and about 22 GB ends up on disk. The launcher
   shows the exact size before it starts.
2. Watch the progress bar, or cancel it. **Closing the launcher or cancelling
   only pauses it.** The card then reads **Resume download** and continues where
   it stopped, even after a restart. A half-installed folder never offers Play.
3. When it finishes the launcher points at the folder. If a server is already
   chosen, it then installs that server's mods under the same progress bar;
   otherwise carry on with the first-run steps above.

Already have the game? **Locate...** (on the card, or Settings, Game) still works
and nothing is downloaded.

If a game file is damaged or missing, for example "The game's exe is missing"
or "Game files changed", use **Settings, Game, Verify and repair game files**
(or **Repair game** on the card). It checks every game file and downloads again
only what is wrong. It never touches files a mod installed, and your own files
(screenshots, ReShade) are left alone. Afterwards it reinstalls any of the
server's mods that are missing or damaged, so a mod that brings its own exe
puts it back. It is locked while the game runs.

The first time you open the launcher with a game, it also offers a one-time
invitation to the community **Discord**. Joining is recommended: with a small
player base it is where people say when they are playing, and where events and
announcements go. Press **Not now** and it never asks again; the link stays in
Settings, About.

---

## Updating

The launcher checks for a new release at startup. If one exists, an
"Update to …" chip appears at the top right (and under Settings → About). There
is no pop-up and no automatic download. Click it, confirm, and the launcher downloads the new build, closes, swaps itself, and
restarts.

- Nothing happens without your click.
- It will not update while the game is running. Close the game first.
- If the launcher cannot write to its own folder, it offers a download link
  instead of failing partway.

## Settings

The cog next to Play opens Settings over the launcher. Changes save as you make
them; press Esc, ✕ or click outside to close. A value the launcher can't read
(for example launch flags with an unclosed quote) is shown in red and not saved.

While the game is running, settings that would break it are locked until it
closes: Server, game folder, Verify and repair, Proton, prefix, umu-run, Gamescope, mod installs,
and Log out.

- **Game:** game folder, **Verify and repair game files**, launch flags (e.g. `-log`), environment variables, and
  **Show game status on Discord** (on by default)
- **Mods:** each mod's status, with Install / Update / Reinstall
- **Online:** who is online right now and the 10 latest matches, with how long
  ago each started. A match under 20 minutes old that has not finished reads
  "Ongoing". Clicking the players-online chip at the top right opens it.
  It refreshes every minute while open, or with the refresh button.
- **Server:** the server's address, and **Use official server** to go back to
  `https://play.tc-stormrunners.xyz`
- **About:** version and update, links to GitHub, Discord and the website, and
  buttons for the **Launcher logs** and **Game logs** folders

Linux only (the **Proton** section), hidden on Windows where the game runs natively:

- **Proton version**, auto-detected installs plus a manual path
- **Wine prefix**, default `~/.tclauncher/prefix`
- **umu-run path**, to override the detected one
- **GameMode / MangoHud** launch wrappers
- **Gamescope**, with its own arguments. The game runs as
  `gamescope <args> -- gamemoderun mangohud umu-run …`. A working start on a
  desktop: `-f -w 2560 -h 1440 --force-grab-cursor` (set `-w`/`-h` to your
  resolution).
  - Leave out `-e`: it expects Steam to run inside Gamescope and pick the
    window, so on a desktop you get an empty window.
  - Keep `--force-grab-cursor`: without it Gamescope doesn't capture the
    mouse, so the camera stops at the screen edge and the cursor wanders onto
    other monitors.
  - Inside Gamescope, its `--mangoapp` argument usually works better than the
    MangoHud toggle.

## Play time and your Steam profile

**Play time** and **Last played** in the bottom bar are counted on this computer
from the moment the game starts until it closes, and kept in
`~/.tclauncher/playtime.json`. They start at zero: play from before this
version, or on another machine, isn't known.

Once the community server uses its new sign-in, the bottom bar shows your Steam
**name and avatar** (from Steam's own cache on your computer, else your public
Steam profile). With the old sign-in the launcher is never told who signed in,
so it shows a plain icon and "Signed in".

## Discord Rich Presence

While you play, the launcher shows your status on Discord: In Station, the
pre-match lobby, In Match with the map, Deathmatch, your squad size, and a
match timer. It reads this from the game's own log and never publishes a
server address or anyone else's identity. Turn it off in Settings. If Discord
is not running, nothing happens.

## Files and logs

Everything the launcher writes lives in `~/.tclauncher/`, which on Windows is
`C:\Users\<you>\.tclauncher\`. Settings → About → Launcher logs opens it.

| Path | Purpose |
| --- | --- |
| `config.json` | Settings and your saved session |
| `playtime.json` | Your local play time |
| `avatars/` | Your downloaded Steam avatar |
| `launcher.log` | The launcher's own log |
| `game.log` | Game output, plus a diagnostics block describing your setup |
| `mods/` | Downloaded mod archives (only the current version of each mod is kept) |
| `prefix/` | Wine/Proton prefix (Linux only) |

The game's own log is at `%LOCALAPPDATA%\Prospect\Saved\Logs\Prospect.log` on
Windows, and inside the prefix under
`~/.tclauncher/prefix/drive_c/users/steamuser/AppData/Local/` on Linux.

## Troubleshooting

Start with `~/.tclauncher/game.log`. The `=== launch diagnostics ===` block at
the top records your launcher version, your Steam install, whether Steam was
running and signed in, and on Linux your Proton and prefix state. It contains no
account names, so it is safe to share.

**Login error, `SteamUnavailable`, or "conditions not met"**

Steam is not running, or no account is signed in. Start Steam, sign in, then
press Play. Check the `Steam running:` and `Steam signed in:` lines in the
diagnostics block. On Linux, if this persists on a new Steam install, see the
note at the end of the Linux section.

**`SteamAuthorizationFailed` or "Active session is expired"**

This one is not about Steam. Your launcher login has expired. Press Log in,
sign in again, then Play.

**"Not signed in" after the server's update**

Expected once. When the community server moves to its new sign-in, sessions
saved before the switch are not carried over. Log in with Steam again; your
browser may finish without showing Steam's page.

**"Couldn't reach the sign-in server" or "Couldn't confirm your mods with the server"**

The launcher checks your session and reports your installed mods to the server
right before the game starts, because the server refuses matchmaking without
that report. Either message means that check did not get through. Your login
is kept; wait a moment and press Play again.

**The game closes right away**

Read `~/.tclauncher/game.log` and look for `Client API initialized 1`, which
means Steam was fine, versus `conditions not met`, which means it was not.

**The game download stops, or says "Not enough free space"**

The launcher needs room for the finished game (about 22 GB) plus a little
for the file being unpacked; the dialog and the error name how much more you
need. Free the space or pick another folder, then press Resume. For "Couldn't
reach the download server" or "Couldn't download ...", the launcher could not reach
`dl.tc-stormrunners.xyz`: check your connection, and that a firewall, VPN, DNS
filter or school/work network is not blocking that address. While the status
reads "Connection lost, retrying" it keeps trying by itself for at least five
minutes. It keeps what it already downloaded, so pressing Resume later costs
nothing. Details are in `launcher.log`.

**"Game files changed" when pressing Play**

The launcher won't start the game while the game's pak folders hold a pak it
doesn't know (one that is neither part of the game nor installed by a mod), or
while a game file is changed or missing. The dialog lists each file. Remove the
unknown ones; for a changed or missing game file, use Settings, Game, Verify and repair
game files (or restore it from your copy of the game). Paks under `Prospect/Saved/Paks` in your local app data are always
listed: nothing legitimate goes there. A `Couldn't read:` line means the
launcher was not allowed to open that file or folder; check its permissions,
or whether another program (an antivirus scan) has it open, then try again.

**"The game's exe is missing"**

The folder you picked is the game, but `Prospect-Win64-Shipping.exe` is gone
from `Prospect/Binaries/Win64`. On launcher 1.2.2 and older this happens when a
mod that brings its own exe is removed, for example after switching to a
server that does not offer it; an antivirus can also remove an edited exe.
Press **Repair game** on the launcher's card, or use Settings, Game,
**Verify and repair game files**; it downloads the exe again (or reinstalls the
mod that owns it, when a server is chosen), then press Play. If
the repair cannot reach the download server, reinstall the game files or copy
the exe back from another copy of the game instead. Newer launchers keep the original exe when a mod replaces it
and put it back when the mod is removed.

**A controller does nothing, or acts twice**

Turn off Steam Input for the game. It runs as Spacewar (app 480), so in Steam
find Spacewar's controller settings and disable Steam Input there, then
restart the game. On Linux, when the game's mod brings its own controller
support, the launcher loads it in place of Proton's built-in one by itself;
the `WINEDLLOVERRIDES` line in the diagnostics block shows `xinput1_3=n,b`.
If you set `WINEDLLOVERRIDES` yourself and it names `xinput1_3`, your setting
is used instead.

**Nothing happens on the first Play (Linux)**

Expected while the runtime downloads and the prefix builds. Watch
`~/.tclauncher/game.log`.

Windows may show a SmartScreen warning the first time, because the download is
not code-signed.

## Resetting

- **Switch account:** press Log out.
- **Rebuild the Proton prefix (Linux):** delete `~/.tclauncher/prefix/`. The next
  launch rebuilds it, which is slow.
- **Start over:** delete the `.tclauncher` folder in your home directory.

## Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                  # offline and headless
.venv/bin/python -m tclauncher    # run the GUI
```

Builds, both of which run the tests first and refuse to build if they fail:

```sh
scripts/build-appimage.sh                                            # Linux
powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1   # Windows
```

The Windows artifact has to stay named exactly `launcher.exe`, because the
self-updater matches the release asset by that name.
