"""scripts/build-game-upload.py: a clean game folder -> the bucket's contents."""

import importlib.util
import json
import os
import shutil

import pytest
import zstandard

from tclauncher.config import GAME_EXE_RELPATH
from tclauncher.gamedownload import parse_manifest
from tclauncher.verify import get_file_xxh128

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "build-game-upload.py")
PAK = "Prospect/Content/Paks/p.pak"
EXE = GAME_EXE_RELPATH.replace(os.sep, "/")


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("build_game_upload", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write(root, rel, data):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


@pytest.fixture
def game(tmp_path):
    src = tmp_path / "game"
    _write(src, PAK, b"0123456789")
    exe = _write(src, EXE, b"MZ fake exe " * 100)
    _write(src, "Engine/Binaries/Win64/CrashReporter.log", b"log")
    _write(src, "launcher.log", b"log")
    _write(src, "mod-originals/Prospect/x.dll", b"orig")
    _write(src, ".tcdownload/part", b"part")
    _write(src, "Prospect/Saved/Config/a.ini", b"ini")
    _write(src, "Prospect/Content/Some File.txt", b"spaced")
    return src, get_file_xxh128(exe)


def test_collect_drops_logs_and_mod_state(script, game):
    src, _ = game
    rels = script.collect(str(src))
    assert rels == sorted(rels)
    assert "Prospect/Content/Some File.txt" in rels
    assert PAK in rels and EXE in rels
    assert not any(r.endswith(".log") or "mod-originals" in r or "Saved" in r
                   or ".tcdownload" in r for r in rels)


def test_check_vanilla_ok(script, game):
    src, h = game
    rels = script.collect(str(src))
    assert script.check_vanilla(str(src), rels, {PAK: 10}, h) == []


def test_extra_pak_refused(script, game):
    src, h = game
    _write(src, "Prospect/Content/Paks/extra.pak", b"x")
    rels = script.collect(str(src))
    problems = script.check_vanilla(str(src), rels, {PAK: 10}, h)
    assert any("extra.pak" in p for p in problems)


def test_wrong_pak_size_refused(script, game):
    src, h = game
    rels = script.collect(str(src))
    problems = script.check_vanilla(str(src), rels, {PAK: 11}, h)
    assert any("p.pak" in p for p in problems)


def test_modded_exe_refused(script, game):
    src, _ = game
    rels = script.collect(str(src))
    problems = script.check_vanilla(str(src), rels, {PAK: 10}, "0" * 32)
    assert any("Prospect-Win64-Shipping.exe" in p for p in problems)


def test_build_round_trip(script, game, tmp_path):
    src, _ = game
    out = tmp_path / "out"
    manifest = script.build(str(src), str(out), "b1", level=3)
    on_disk = json.loads((out / "manifest.json").read_text())
    assert on_disk == manifest
    parse_manifest(on_disk, "https://x/game/manifest.json")
    assert [f["path"] for f in manifest["files"]] == sorted(f["path"] for f in manifest["files"])
    for entry in manifest["files"]:
        obj = out / "b1" / (entry["path"] + ".zst")
        raw = zstandard.ZstdDecompressor().stream_reader(obj.open("rb")).read()
        with open(os.path.join(str(src), *entry["path"].split("/")), "rb") as f:
            assert raw == f.read()
        assert entry["size"] == len(raw)
        assert entry["zsize"] == obj.stat().st_size
        assert entry["xxh128"] == get_file_xxh128(os.path.join(str(src), *entry["path"].split("/")))
    assert not [p for p in (out / "b1").rglob("*") if p.name.endswith(".tmp")]


def test_main_refuses_folder_with_mods_json(script, game, tmp_path):
    src, _ = game
    _write(src, "mods.json", b"{}")
    out = tmp_path / "out"
    assert script.main([str(src), str(out), "--build", "b1"]) == 2
    assert not out.exists()


def test_main_refuses_folder_with_mod_originals_but_no_mods_json(script, game, tmp_path):
    src, _ = game  # the fixture already holds mod-originals/ and no mods.json
    out = tmp_path / "out"
    assert script.main([str(src), str(out), "--build", "b1"]) == 2
    assert not out.exists()


@pytest.mark.parametrize("bad", ["", ".", "..", "a/b", "a\\b", "a b", "../x"])
def test_main_refuses_bad_build_id(script, game, tmp_path, bad):
    src, _ = game
    out = tmp_path / "out"
    assert script.main([str(src), str(out), "--build", bad]) == 2
    assert not out.exists()


def test_main_refuses_non_vanilla_folder(script, game, tmp_path, capsys):
    src, _ = game
    shutil.rmtree(str(src / "mod-originals"))
    out = tmp_path / "out"
    # real VANILLA_PAKS: the fake tree has none of them
    assert script.main([str(src), str(out), "--build", "b1"]) == 2
    assert "pakchunk0" in capsys.readouterr().err
    assert not out.exists()


def test_main_success(script, game, tmp_path, capsys, monkeypatch):
    src, h = game
    shutil.rmtree(str(src / "mod-originals"))
    real = script.check_vanilla
    monkeypatch.setattr(script, "check_vanilla",
                        lambda s, r: real(s, r, {PAK: 10}, h))
    out = tmp_path / "new" / "out"
    assert script.main([str(src), str(out), "--build", "b1", "--level", "3"]) == 0
    assert (out / "manifest.json").is_file()
    text = capsys.readouterr().out
    copy = text.index('rclone copy "')
    copyto = text.index('rclone copyto "')
    assert copy < copyto
    assert "r2:tc-game/game/b1" in text[copy:copyto]
    assert "manifest.json" in text[copyto:]
