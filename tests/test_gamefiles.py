"""The pre-Play check of the pak folders and the exe (tclauncher/gamefiles.py).

A deterrent against loading your own paks: anything in a pak folder must be a
vanilla pak of the right size or a file mods.json lists; a non-mod exe must be
the vanilla one. Mod files are the existing mod check's business. Tests use a
small fake vanilla list, never the real 21 GB.
"""

import json
import os

import pytest

from xxhash import xxh128

from tclauncher.gamefiles import GameFileProblem, check_game_files, describe

PAKS = "Prospect/Content/Paks"
VANILLA_PAK = f"{PAKS}/pakchunk0-WindowsNoEditor.pak"
EXE = "Prospect/Binaries/Win64/Prospect-Win64-Shipping.exe"
MOD_PAK = f"{PAKS}/ProspectPak_P.pak"


def _write(root, rel, data=b"data"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


@pytest.fixture
def game(tmp_path):
    root = str(tmp_path / "game")
    _write(root, VANILLA_PAK, b"pak!")
    _write(root, EXE, b"vanilla exe")
    _write(root, MOD_PAK, b"mod pak")
    _mods(root, MOD_PAK)
    return root


def _mods(root, *files):
    with open(os.path.join(root, "mods.json"), "w") as f:
        json.dump({"antykoko/tc_update": {"version": "1.5.0", "files": list(files)}}, f)


@pytest.fixture
def saved(tmp_path):
    return str(tmp_path / "local" / "Prospect" / "Saved" / "Paks")


#: What the fake vanilla exe (b"vanilla exe") hashes to, the way verify reads files.
VANILLA_EXE = xxh128(b"vanilla exe").hexdigest()


def _check(game, saved):
    return check_game_files(game, saved, vanilla_paks={VANILLA_PAK: 4},
                            vanilla_exe=VANILLA_EXE)


def test_a_clean_install_has_no_problems(game, saved):
    assert _check(game, saved) == []


def test_an_extra_pak_is_unknown(game, saved):
    _write(game, f"{PAKS}/melee_P.pak")
    assert _check(game, saved) == [GameFileProblem("unknown", f"{PAKS}/melee_P.pak")]


def test_hidden_or_uppercase_paks_are_found(game, saved):
    _write(game, f"{PAKS}/~mods/x.PAK")
    _write(game, "Engine/Content/Paks/y.pak")
    assert _check(game, saved) == [
        GameFileProblem("unknown", "Engine/Content/Paks/y.pak"),
        GameFileProblem("unknown", f"{PAKS}/~mods/x.PAK"),
    ]


def test_any_pak_in_saved_paks_is_unknown(game, saved):
    path = _write(saved, "cheat.pak")
    assert _check(game, saved) == [GameFileProblem("unknown", path)]


def test_a_vanilla_pak_of_the_wrong_size_is_modified(game, saved):
    _write(game, VANILLA_PAK, b"edited pak")
    assert _check(game, saved) == [GameFileProblem("modified", VANILLA_PAK)]


def test_a_missing_vanilla_pak_is_missing(game, saved):
    os.remove(os.path.join(game, *VANILLA_PAK.split("/")))
    assert _check(game, saved) == [GameFileProblem("missing", VANILLA_PAK)]


def test_a_changed_vanilla_exe_is_modified(game, saved):
    _write(game, EXE, b"patched exe")
    assert _check(game, saved) == [GameFileProblem("modified", EXE)]


def test_a_missing_exe_is_missing(game, saved):
    os.remove(os.path.join(game, *EXE.split("/")))
    assert _check(game, saved) == [GameFileProblem("missing", EXE)]


def test_a_mods_exe_and_pak_are_left_to_the_mod_check(game, saved):
    _mods(game, MOD_PAK, EXE, VANILLA_PAK)
    _write(game, EXE, b"tc_update exe")
    _write(game, VANILLA_PAK, b"tc_update replacement pak")
    _write(game, f"mod-originals/{EXE}", b"vanilla exe")
    _write(game, f"mod-originals/{VANILLA_PAK}", b"pak!")
    _write(game, "mod-originals/x.pak")
    assert _check(game, saved) == []


def test_mod_paths_match_case_insensitively(game, saved):
    _write(game, f"{PAKS}/mod_p.pak")
    _mods(game, MOD_PAK, "prospect/content/paks/MOD_P.pak")
    assert _check(game, saved) == []


def test_absent_folders_are_fine(game, saved):
    assert not os.path.exists(os.path.join(game, "Engine"))
    assert not os.path.exists(saved)
    assert _check(game, saved) == []


def test_unreadable_mods_json_counts_as_no_mods(game, saved):
    with open(os.path.join(game, "mods.json"), "w") as f:
        f.write("{not json")
    assert _check(game, saved) == [GameFileProblem("unknown", MOD_PAK)]


def test_non_pak_files_and_dlls_are_ignored(game, saved):
    _write(game, f"{PAKS}/readme.txt")
    os.makedirs(os.path.join(game, *PAKS.split("/"), "x.pak"))
    _write(game, "Prospect/Binaries/Win64/dxgi.dll")
    assert _check(game, saved) == []


def test_describe_lists_each_problem_and_the_instruction():
    text = describe([
        GameFileProblem("unknown", f"{PAKS}/melee_P.pak"),
        GameFileProblem("modified", EXE),
        GameFileProblem("missing", VANILLA_PAK),
    ])
    assert text == (
        f"Unknown pak: {PAKS}/melee_P.pak\n"
        f"Modified game file: {EXE}\n"
        f"Missing game file: {VANILLA_PAK}\n"
        "\n"
        "Remove or restore these files, then press Play."
    )


def test_describe_caps_long_lists():
    problems = [GameFileProblem("unknown", f"{PAKS}/c{i:02}.pak") for i in range(25)]
    lines = describe(problems).splitlines()
    assert lines[:10] == [f"Unknown pak: {PAKS}/c{i:02}.pak" for i in range(10)]
    assert lines[10] == "…and 15 more"
    assert lines[-1] == "Remove or restore these files, then press Play."


# --- what the scan can't read, and folders that are links ---

def test_a_pak_that_cant_be_read_is_reported_not_raised(game, saved, monkeypatch):
    import tclauncher.gamefiles as gamefiles
    real = gamefiles.os.path.getsize

    def getsize(path):
        if path.endswith("pakchunk0-WindowsNoEditor.pak"):
            raise PermissionError(13, "denied")
        return real(path)

    monkeypatch.setattr(gamefiles.os.path, "getsize", getsize)
    assert _check(game, saved) == [GameFileProblem("unreadable", VANILLA_PAK)]


def test_an_exe_that_cant_be_read_is_reported_not_raised(game, saved, monkeypatch):
    import tclauncher.gamefiles as gamefiles

    def locked(path):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(gamefiles, "get_file_xxh128", locked)
    assert _check(game, saved) == [GameFileProblem("unreadable", EXE)]


def test_a_folder_that_cant_be_listed_is_reported(game, saved, monkeypatch):
    import tclauncher.gamefiles as gamefiles
    _write(game, f"{PAKS}/~mods/hidden.pak")
    real = gamefiles.os.scandir

    def scandir(path):
        if os.path.basename(path) == "~mods":
            raise PermissionError(13, "denied")
        return real(path)

    monkeypatch.setattr(gamefiles.os, "scandir", scandir)
    assert _check(game, saved) == [GameFileProblem("unreadable", f"{PAKS}/~mods")]


def _link_dir(target, link):
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this account cannot create folder links")


def test_a_pak_in_a_linked_folder_is_found(game, saved, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    _write(str(elsewhere), "cheat.pak")
    _link_dir(str(elsewhere), os.path.join(game, *PAKS.split("/"), "linked"))
    assert _check(game, saved) == [GameFileProblem("unknown", f"{PAKS}/linked/cheat.pak")]


def test_a_folder_link_loop_ends(game, saved):
    paks = os.path.join(game, *PAKS.split("/"))
    _link_dir(paks, os.path.join(paks, "again"))
    assert _check(game, saved) == []


def test_describe_names_what_couldnt_be_read():
    assert describe([GameFileProblem("unreadable", EXE)]).splitlines()[0] == f"Couldn't read: {EXE}"
