"""The pre-Play check of the game's pak folders and exe.

A deterrent against loading your own paks to cheat, not anti-cheat: starting
the game without the launcher gets past it, by the team's agreement. Spec:
docs/superpowers/specs/2026-11-30-pak-folder-check-design.md.

The one rule: a file mods.json lists is the mod check's business (it is hashed
against the mod's integrity before every Play); anything else is held against
the vanilla list. So the exe is hashed only while it is vanilla, and once a mod
ships it, `mod-originals/` holds the vanilla copy, which is never looked at.

Names and sizes only, never the 21 GB of vanilla paks: a renamed cheat pak is
unknown, or fails the mod hash, or replaces a vanilla pak at the wrong size.
"""

import os
from typing import NamedTuple

from .mods import mod_file_paths
from .vanilla import VANILLA_EXE_XXH128, VANILLA_PAKS
from .verify import get_file_xxh128

#: Pak folders in the game (UE4 also mounts Engine/Content/Paks if it exists).
GAME_PAK_DIRS = ("Prospect/Content/Paks", "Engine/Content/Paks")
EXE_RELPATH = "Prospect/Binaries/Win64/Prospect-Win64-Shipping.exe"
SHOWN_MAX = 10

_LABELS = {"unknown": "Unknown pak", "modified": "Modified game file",
           "missing": "Missing game file", "unreadable": "Couldn't read"}


class GameFileProblem(NamedTuple):
    kind: str   # "unknown", "modified", "missing" or "unreadable"
    path: str   # posix game-relative; absolute for a pak in Saved/Paks


def _paks_under(folder: str, unreadable: list[str]):
    """Every *.pak under `folder`, following folder links as UE and Wine do;
    each real folder is listed once, so a link loop ends. A folder that cannot
    be listed goes to `unreadable` (an absent one is simply empty)."""
    listed: set[str] = set()
    pending = [folder]
    while pending:
        current = pending.pop()
        real = os.path.realpath(current)
        if real in listed:
            continue
        listed.add(real)
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(current)
            continue
        for entry in entries:
            try:
                if entry.is_dir():
                    pending.append(entry.path)
                elif entry.is_file() and entry.name.lower().endswith(".pak"):
                    yield entry.path
            except OSError:
                unreadable.append(entry.path)


def check_game_files(game_dir: str, saved_paks_dir: str,
                     vanilla_paks: dict[str, int] = VANILLA_PAKS,
                     vanilla_exe: str = VANILLA_EXE_XXH128) -> list[GameFileProblem]:
    """Every problem found, sorted by path; [] means Play may go on."""
    mods = mod_file_paths(game_dir)
    vanilla = {rel.lower(): (rel, size) for rel, size in vanilla_paks.items()}
    problems: list[GameFileProblem] = []
    seen: set[str] = set()
    unreadable: list[str] = []

    def rel(path: str) -> str:
        return os.path.relpath(path, game_dir).replace(os.sep, "/")

    for pak_dir in GAME_PAK_DIRS:
        for path in _paks_under(os.path.join(game_dir, *pak_dir.split("/")), unreadable):
            key = rel(path).lower()
            if key in mods:
                continue
            if key not in vanilla:
                problems.append(GameFileProblem("unknown", rel(path)))
                continue
            seen.add(key)
            try:
                size = os.path.getsize(path)
            except OSError:
                problems.append(GameFileProblem("unreadable", rel(path)))
                continue
            if size != vanilla[key][1]:
                problems.append(GameFileProblem("modified", rel(path)))
    problems += [GameFileProblem("unreadable", rel(path)) for path in unreadable]
    unreadable.clear()

    for key, (name, _size) in vanilla.items():
        if key not in seen and key not in mods:
            problems.append(GameFileProblem("missing", name))

    # Nothing legitimate puts a pak in Saved/Paks, so every one is unknown.
    for path in _paks_under(saved_paks_dir, unreadable):
        problems.append(GameFileProblem("unknown", path))
    problems += [GameFileProblem("unreadable", path) for path in unreadable]

    if EXE_RELPATH.lower() not in mods:
        exe = os.path.join(game_dir, *EXE_RELPATH.split("/"))
        if not os.path.isfile(exe):
            problems.append(GameFileProblem("missing", EXE_RELPATH))
        else:
            try:
                if get_file_xxh128(exe) != vanilla_exe:
                    problems.append(GameFileProblem("modified", EXE_RELPATH))
            except OSError:
                problems.append(GameFileProblem("unreadable", EXE_RELPATH))

    return sorted(problems, key=lambda p: p.path)


def describe(problems: list[GameFileProblem]) -> str:
    """The refusal dialog's text: one line per problem, at most SHOWN_MAX."""
    lines = [f"{_LABELS[p.kind]}: {p.path}" for p in problems[:SHOWN_MAX]]
    if len(problems) > SHOWN_MAX:
        lines.append(f"…and {len(problems) - SHOWN_MAX} more")
    return "\n".join([*lines, "", "Remove or restore these files, then press Play."])
