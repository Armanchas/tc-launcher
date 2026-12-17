#!/usr/bin/env python3
"""Turn a clean game folder into the contents of the download bucket.

    .venv/bin/python scripts/build-game-upload.py <game dir> <out dir> --build ID

Writes <out>/<build>/<path>.zst (one zstd object per file) and
<out>/manifest.json. Refuses a folder that is not vanilla (mods.json present,
an unknown pak, a modded exe): the bucket must hold the pristine game.
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import xxhash  # noqa: E402
import zstandard  # noqa: E402

from tclauncher.config import GAME_EXE_RELPATH  # noqa: E402
from tclauncher.gamedownload import MANIFEST_FORMAT, parse_manifest  # noqa: E402
from tclauncher.vanilla import VANILLA_EXE_XXH128, VANILLA_PAKS  # noqa: E402
from tclauncher.verify import get_file_xxh128  # noqa: E402

EXE_REL = GAME_EXE_RELPATH.replace(os.sep, "/")
PAKS_REL = "Prospect/Content/Paks/"
SKIP_DIRS = ("mod-originals", ".tcdownload", "saved")
BUILD_RE = re.compile(r"[A-Za-z0-9._-]+")
SKIP_NAMES = ("launcher.log", "mods.json")


def _abs(src: str, rel: str) -> str:
    return os.path.join(src, *rel.split("/"))


def collect(src: str) -> list[str]:
    rels = []
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
        for name in files:
            if name.lower().endswith(".log") or name.lower() in SKIP_NAMES:
                continue
            rel = os.path.relpath(os.path.join(root, name), src).replace(os.sep, "/")
            rels.append(rel)
    return sorted(rels)


def check_vanilla(src: str, rels: list[str], paks: dict[str, int] = VANILLA_PAKS,
                  exe_hash: str = VANILLA_EXE_XXH128) -> list[str]:
    problems = []
    present = set(rels)
    for rel, size in sorted(paks.items()):
        if rel not in present:
            problems.append(f"missing pak: {rel}")
        elif os.path.getsize(_abs(src, rel)) != size:
            problems.append(f"pak has the wrong size: {rel}")
    for rel in rels:
        if (rel.lower().startswith(PAKS_REL.lower()) and rel.lower().endswith(".pak")
                and rel not in paks):
            problems.append(f"unknown pak: {rel}")
    if EXE_REL not in present:
        problems.append(f"missing exe: {EXE_REL}")
    elif get_file_xxh128(_abs(src, EXE_REL)) != exe_hash:
        problems.append(f"exe is not the vanilla one: {EXE_REL}")
    return problems


def _compress(path: str, dest: str, level: int) -> tuple[int, str, int]:
    """Compress path to dest, hashing the source in the same pass.

    Written under a temp name and renamed, so a killed run never leaves a
    truncated object that looks complete."""
    h = xxhash.xxh128()
    size = 0

    class _Tee:
        def __init__(self, f):
            self._f = f

        def read(self, n=-1):
            data = self._f.read(n)
            h.update(data)
            nonlocal size
            size += len(data)
            return data

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".tmp"
    try:
        with open(path, "rb") as fin, open(tmp, "wb") as fout:
            zstandard.ZstdCompressor(level=level, threads=-1).copy_stream(_Tee(fin), fout)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return size, h.hexdigest(), os.path.getsize(dest)


def build(src: str, out: str, build_id: str, level: int = 19) -> dict:
    rels = collect(src)
    os.makedirs(out, exist_ok=True)
    entries = []
    for i, rel in enumerate(rels, 1):
        dest = os.path.join(out, build_id, *rel.split("/")) + ".zst"
        size, digest, zsize = _compress(_abs(src, rel), dest, level)
        entries.append({"path": rel, "size": size, "xxh128": digest, "zsize": zsize})
        print(f"[{i}/{len(rels)}] {rel} ({size} -> {zsize})")
    manifest = {"format": MANIFEST_FORMAT, "build": build_id, "base": build_id + "/",
                "files": sorted(entries, key=lambda e: e["path"])}
    parse_manifest(manifest, "https://example.invalid/game/manifest.json")  # self-check
    tmp = os.path.join(out, "manifest.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    os.replace(tmp, os.path.join(out, "manifest.json"))
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("src")
    parser.add_argument("out")
    parser.add_argument("--build", required=True)
    parser.add_argument("--level", type=int, default=19)
    parser.add_argument("--bucket", default="tc-game")
    args = parser.parse_args(argv)

    if not BUILD_RE.fullmatch(args.build) or args.build in (".", ".."):
        print(f"refusing: bad --build {args.build!r} (use letters, digits, . _ -)",
              file=sys.stderr)
        return 2
    for name in ("mods.json", "mod-originals"):
        if os.path.exists(os.path.join(args.src, name)):
            print(f"refusing: {name} exists, this folder has mods installed", file=sys.stderr)
            return 2
    problems = check_vanilla(args.src, collect(args.src))
    if problems:
        print("refusing: the folder is not the vanilla game:", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 2

    manifest = build(args.src, args.out, args.build, args.level)
    out = os.path.normpath(args.out)
    print(f"\n{len(manifest['files'])} files. Upload (the manifest goes LAST, so the "
          "bucket never points at objects that are not there yet):")
    print(f'  rclone copy "{out}/{args.build}" r2:{args.bucket}/game/{args.build}')
    print(f'  rclone copyto "{out}/manifest.json" r2:{args.bucket}/game/manifest.json')
    return 0


if __name__ == "__main__":
    sys.exit(main())
