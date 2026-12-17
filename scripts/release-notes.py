"""Write one version's section of CHANGELOG.md to a file, for release.yml.

    python scripts/release-notes.py v1.3.0 release-notes.md
"""

from __future__ import annotations

import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def section(text: str, version: str) -> str:
    """The text under `## <version>` (a date may follow), up to the next `## `."""
    lines: list[str] = []
    found = False
    for line in text.splitlines():
        if line.startswith("## "):
            if found:
                break
            found = line[3:].split()[:1] == [version]
        elif found:
            lines.append(line)
    notes = "\n".join(lines).strip()
    if not notes:
        raise ValueError(f"CHANGELOG.md has no notes for {version}")
    return notes


def main(argv: list[str]) -> int:
    tag, out = argv
    try:
        notes = section(CHANGELOG.read_text(encoding="utf-8"), tag.removeprefix("v"))
    except ValueError as e:
        print(f"::error::{e}")
        return 1
    Path(out).write_text(notes + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
