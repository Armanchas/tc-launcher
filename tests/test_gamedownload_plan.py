import json
import os
import shutil
import threading
from collections import namedtuple

import pytest
import xxhash

from tclauncher import config, gamedownload as gd, mods, platforms
from tclauncher.gamedownload import FileEntry, Manifest

EXE = config.GAME_EXE_RELPATH.replace(os.sep, "/")  # manifest paths are posix everywhere


def h(data: bytes) -> str:
    return xxhash.xxh128(data).hexdigest()


def entry(path, data, zsize=1):
    return FileEntry(path, len(data), h(data), zsize)


def write(root, rel, data):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def manifest(*entries):
    return Manifest("b1", "https://x/", tuple(entries))


def test_partial_install_is_not_a_game_dir(tmp_path):
    root = str(tmp_path)
    write(root, EXE, b"x")
    assert config.is_game_dir(root)
    write(root, config.DOWNLOAD_STAGING_DIR + "/" + config.INSTALL_MARKER, b"")
    assert config.is_partial_install(root)
    assert not config.is_game_dir(root)
    os.remove(os.path.join(root, config.DOWNLOAD_STAGING_DIR, config.INSTALL_MARKER))
    assert config.is_game_dir(root)


def test_plan_install_skips_correct_sizes(tmp_path):
    root = str(tmp_path)
    write(root, "a/b.pak", b"1234")
    assert gd.plan_install(manifest(entry("a/b.pak", b"1234")), root) == []


def test_plan_install_includes_missing_and_wrong_size(tmp_path):
    root = str(tmp_path)
    write(root, "a/b.pak", b"12")
    m = manifest(entry("a/b.pak", b"1234"), entry("c.pak", b"z"))
    jobs = gd.plan_install(m, root)
    assert [j.entry.path for j in jobs] == ["a/b.pak", "c.pak"]
    assert jobs[0].dest == os.path.join(root, "a", "b.pak")


def test_plan_repair_finds_wrong_hash_same_size(tmp_path):
    root = str(tmp_path)
    write(root, "a.pak", b"AAAA")
    write(root, "b.pak", b"BBBB")
    m = manifest(entry("a.pak", b"AAAA"), entry("b.pak", b"CCCC"))
    assert [j.entry.path for j in gd.plan_repair(m, root)] == ["b.pak"]


def _mod_owns_exe(root):
    write(root, "mods.json", json.dumps(
        {"m": {"files": [EXE]}}).encode())


def test_mod_owned_file_targets_original(tmp_path):
    root = str(tmp_path)
    data = b"vanilla exe"
    e = entry(EXE, data)
    m = manifest(e)
    write(root, EXE, b"modded exe!")
    _mod_owns_exe(root)
    assert EXE.lower() in mods.mod_file_paths(root)
    orig = os.path.join(root, mods.ORIGINALS_DIR, *EXE.split("/"))
    # no kept original
    jobs = gd.plan_repair(m, root)
    assert [j.dest for j in jobs] == [orig]
    # kept original with a wrong hash
    write(root, mods.ORIGINALS_DIR + "/" + EXE, b"vanilla EXE")
    assert [j.dest for j in gd.plan_repair(m, root)] == [orig]
    assert [j.dest for j in gd.plan_install(m, root)] == []
    # right hash
    write(root, mods.ORIGINALS_DIR + "/" + EXE, data)
    assert gd.plan_repair(m, root) == []
    assert gd.target_path(root, e) == orig


def test_repair_ignores_unknown_files(tmp_path):
    root = str(tmp_path)
    p = write(root, "ReShade.ini", b"keep")
    write(root, "a.pak", b"A")
    assert gd.plan_repair(manifest(entry("a.pak", b"A")), root) == []
    assert open(p, "rb").read() == b"keep"


def test_repair_reports_checking_progress_and_cancels(tmp_path, monkeypatch):
    root = str(tmp_path)
    monkeypatch.setattr(gd, "HASH_CHUNK", 2)
    write(root, "a.pak", b"AAAAAA")
    m = manifest(entry("a.pak", b"AAAAAA"))
    seen = []
    gd.plan_repair(m, root, on_progress=seen.append)
    assert seen and all(p.phase == "checking" and p.total == m.total_size for p in seen)
    assert seen[-1].done == 6
    ev = threading.Event()
    with pytest.raises(gd.Cancelled):
        gd.plan_repair(m, root, on_progress=lambda p: ev.set(), cancel=ev)


def test_free_space_needed(tmp_path):
    jobs = [gd.FileJob(FileEntry("a", 10, "0" * 32, 5), "a"),
            gd.FileJob(FileEntry("b", 20, "0" * 32, 7), "b")]
    assert gd.free_space_needed(jobs) == 30 + 12
    assert gd.free_space_needed(jobs, concurrency=1) == 30 + 7


def test_free_space_shortfall(tmp_path, monkeypatch):
    seen = []
    Usage = namedtuple("Usage", "total used free")

    def fake(path):
        seen.append(path)
        return Usage(100, 0, 40)

    monkeypatch.setattr(shutil, "disk_usage", fake)
    jobs = [gd.FileJob(FileEntry("a", 10, "0" * 32, 5), "a"),
            gd.FileJob(FileEntry("b", 20, "0" * 32, 7), "b")]
    target = str(tmp_path / "no" / "such")
    assert gd.free_space_shortfall(target, jobs) == 2
    assert seen == [str(tmp_path)]
    assert gd.free_space_shortfall(str(tmp_path), []) == 0


def test_resolve_install_dir(tmp_path):
    assert gd.resolve_install_dir(str(tmp_path / "new")) == str(tmp_path / "new")
    empty = tmp_path / "empty"
    empty.mkdir()
    assert gd.resolve_install_dir(str(empty)) == str(empty)
    partial = tmp_path / "partial"
    write(str(partial), config.DOWNLOAD_STAGING_DIR + "/" + config.INSTALL_MARKER, b"")
    assert gd.resolve_install_dir(str(partial)) == str(partial)
    game = tmp_path / "game"
    write(str(game), EXE, b"x")
    assert gd.resolve_install_dir(str(game)) == str(game)
    busy = tmp_path / "busy"
    write(str(busy), "notes.txt", b"x")
    assert gd.resolve_install_dir(str(busy)) == os.path.join(str(busy), "The Cycle")


@pytest.mark.parametrize("win", [True, False])
def test_default_install_dir_per_platform(monkeypatch, tmp_path, win):
    monkeypatch.setattr(platforms, "IS_WINDOWS", win)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    got = platforms.default_install_dir()
    assert got == os.path.join(str(tmp_path), "Games", "The Cycle")


def test_repair_progress_reaches_total_on_damaged_install(tmp_path):
    root = str(tmp_path)
    write(root, "wrong.pak", b"12")
    write(root, "good.pak", b"GOOD")
    m = manifest(entry("missing.pak", b"MMMMM"), entry("wrong.pak", b"123456"),
                 entry("good.pak", b"GOOD"))
    seen = []
    jobs = gd.plan_repair(m, root, on_progress=seen.append)
    assert [j.entry.path for j in jobs] == ["missing.pak", "wrong.pak"]
    assert seen[-1].done == seen[-1].total == m.total_size
