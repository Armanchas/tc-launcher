"""CHANGELOG.md and the script that turns one of its sections into a release's
text (release.yml). Both release jobs run this suite, so a version bumped
without its changelog section fails here, before anything is published."""

import importlib.util
from pathlib import Path

import pytest

from tclauncher.version import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release-notes.py")
release_notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_notes)

TEXT = """# Changelog

Intro.

## Unreleased

- Soon

## 1.10.0 - 2026-01-02

### New

- Ten

## 1.1.0 - 2026-01-01

- One

## 1.0.0 - 2025-01-01
"""


def test_section_is_the_text_between_headings():
    assert release_notes.section(TEXT, "1.10.0") == "### New\n\n- Ten"
    assert release_notes.section(TEXT, "1.1.0") == "- One"


@pytest.mark.parametrize("version", ["1.1", "1.10", "2.0.0", "1.0.0"])
def test_missing_or_empty_section_is_refused(version):
    with pytest.raises(ValueError):
        release_notes.section(TEXT, version)


def test_main_writes_the_file(tmp_path, monkeypatch):
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(TEXT, encoding="utf-8")
    monkeypatch.setattr(release_notes, "CHANGELOG", changelog)
    out = tmp_path / "notes.md"
    assert release_notes.main(["v1.1.0", str(out)]) == 0
    assert out.read_text(encoding="utf-8") == "- One\n"
    assert release_notes.main(["v9.9.9", str(out)]) == 1


def test_this_version_has_a_changelog_section():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert release_notes.section(changelog, APP_VERSION)


def test_workflow_publishes_the_notes():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'scripts/release-notes.py "$GITHUB_REF_NAME" release-notes.md' in workflow
    assert workflow.count("body_path: release-notes.md") == 1
