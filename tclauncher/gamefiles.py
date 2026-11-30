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
           "missing": "Missing game file"}


class GameFileProblem(NamedTuple):
    kind: str   # "unknown", "modified" or "missing"
    path: str   # posix game-relative; absolute for a pak in Saved/Paks


def _paks_under(folder: str):
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name.lower().endswith(".pak"):
                yield os.path.join(root, name)


def check_game_files(game_dir: str, saved_paks_dir: str,
                     vanilla_paks: dict[str, int] = VANILLA_PAKS,
                     vanilla_exe: str = VANILLA_EXE_XXH128) -> list[GameFileProblem]:
    """Every problem found, sorted by path; [] means Play may go on."""
    mods = mod_file_paths(game_dir)
    vanilla = {rel.lower(): (rel, size) for rel, size in vanilla_paks.items()}
    problems: list[GameFileProblem] = []
    seen: set[str] = set()

    for pak_dir in GAME_PAK_DIRS:
        for path in _paks_under(os.path.join(game_dir, *pak_dir.split("/"))):
            rel = os.path.relpath(path, game_dir).replace(os.sep, "/")
            key = rel.lower()
            if key in mods:
                continue
            if key not in vanilla:
                problems.append(GameFileProblem("unknown", rel))
                continue
            seen.add(key)
            if os.path.getsize(path) != vanilla[key][1]:
                problems.append(GameFileProblem("modified", rel))

    for key, (rel, _size) in vanilla.items():
        if key not in seen and key not in mods:
            problems.append(GameFileProblem("missing", rel))

    # Nothing legitimate puts a pak in Saved/Paks, so every one is unknown.
    for path in _paks_under(saved_paks_dir):
        problems.append(GameFileProblem("unknown", path))

    if EXE_RELPATH.lower() not in mods:
        exe = os.path.join(game_dir, *EXE_RELPATH.split("/"))
        if not os.path.isfile(exe):
            problems.append(GameFileProblem("missing", EXE_RELPATH))
        elif get_file_xxh128(exe) != vanilla_exe:
            problems.append(GameFileProblem("modified", EXE_RELPATH))

    return sorted(problems, key=lambda p: p.path)


def describe(problems: list[GameFileProblem]) -> str:
    """The refusal dialog's text: one line per problem, at most SHOWN_MAX."""
    lines = [f"{_LABELS[p.kind]}: {p.path}" for p in problems[:SHOWN_MAX]]
    if len(problems) > SHOWN_MAX:
        lines.append(f"…and {len(problems) - SHOWN_MAX} more")
    return "\n".join([*lines, "", "Remove or restore these files, then press Play."])
