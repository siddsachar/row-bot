"""cut_release.py moves every version file to the new release in one step.

The release gate refuses a build whose requested version differs from
version.py or the Inno Setup script, and the installers, the macOS bundle, the
bug report form and the docs screenshots all carry the version too.
"""
from __future__ import annotations

import plistlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import scripts.build_update_parts as parts
import scripts.cut_release as cut_release
import scripts.release_gate as gate


pytestmark = [pytest.mark.subsystem, pytest.mark.installer]

REPO = Path(__file__).resolve().parents[3]
HEADER = "# Row-Bot - Release Notes\n\n---\n\n"
EARLIER = "## v1.2.3 - Earlier\n\nEarlier notes.\n"


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    for relative in cut_release.VERSION_FILES:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / relative, target)
    return tmp_path


def test_every_version_file_follows_the_new_release(checkout: Path) -> None:
    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs", "--no-catalog"])

    assert gate._source_versions(checkout) == ("9.8.7", "9.8.7")
    iss = (checkout / "installer/row_bot_setup.iss").read_text(encoding="utf-8")
    assert "; Row-Bot v9.8.7 - Inno Setup Script" in iss

    release = (checkout / ".github/workflows/release.yml").read_text(encoding="utf-8")
    workflow = yaml.load(release, Loader=yaml.BaseLoader)
    assert workflow["on"]["workflow_dispatch"]["inputs"]["version"]["default"] == "9.8.7"
    assert workflow["env"]["ROW_BOT_VERSION"] == "${{ inputs.version || '9.8.7' }}"
    gate_step = next(step for step in workflow["jobs"]["release-gate"]["steps"] if step.get("id") == "gate")
    assert gate_step["env"]["RELEASE_VERSION"] == "${{ inputs.version || '9.8.7' }}"

    plist = plistlib.loads((checkout / "installer/Row-Bot.app/Contents/Info.plist").read_bytes())
    assert (plist["CFBundleVersion"], plist["CFBundleShortVersionString"]) == ("9.8.7", "9.8.7")

    command = (checkout / "Start Row-Bot.command").read_text(encoding="utf-8")
    assert '    ROW_BOT_VERSION="9.8.7"' in command.splitlines()

    form = yaml.load((checkout / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text(encoding="utf-8"),
                     Loader=yaml.BaseLoader)
    placeholders = [item.get("attributes", {}).get("placeholder") for item in form["body"]]
    assert "v9.8.7" in placeholders

    screenshot = (checkout / "docs-site/src/components/Screenshot.tsx").read_text(encoding="utf-8")
    assert "const SCREENSHOT_REVISION = '9.8.7';" in screenshot

    docs_home = (checkout / "docs-site/docs/index.mdx").read_text(encoding="utf-8")
    assert "These pages describe Row-Bot 9.8.7." in docs_home.splitlines()


def _steps(monkeypatch, *, fail: str = "", signed: bool = False) -> list[tuple[list[str], str]]:
    """The programs a cut would start, with the token each could read; none runs. ``signed``: what the
    catalog's own check, which comes first, finds."""
    started: list[tuple[list[str], str]] = []

    def run(command, **options):
        if command[2:3] == ["verify"]:
            assert command[3:] == ["--version", "9.8.7"] and not started
            return subprocess.CompletedProcess(command, 0 if signed else 1)
        environment = options.get("env")
        started.append(([Path(command[1]).name, *command[2:]],
                        "" if environment is None else environment.get("GITHUB_TOKEN", "")))
        if fail and Path(command[1]).name == fail:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(cut_release.subprocess, "run", run)
    return started


def test_a_cut_refreshes_the_registry_then_its_signals_then_checks_the_catalog(checkout: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    started = _steps(monkeypatch)
    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs"])
    # The signals are read for the new snapshot's records, and only that step is handed the token.
    assert started == [(["build_mcp_registry_snapshot.py", "--sync", "--no-capture"], ""),
                       (["build_catalog_signals.py"], "fixture-token"), (["trim_catalog.py"], ""),
                       (["catalog_pack.py", "develop"], ""), (["catalog_pack.py", "check"], "")]
    assert "catalog_pack.py sign --key" in capsys.readouterr().out  # The owner's step: a cut never signs.


def test_a_cut_keeps_a_catalog_already_signed_for_its_version(checkout: Path, monkeypatch, capsys) -> None:
    """The owner signs once for a version: its next candidate must not refresh what was signed."""
    monkeypatch.setattr(cut_release, "github_token", lambda: pytest.fail("no signals are read, so no token is needed"))
    started = _steps(monkeypatch, signed=True)
    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs"])
    assert started == []
    said = capsys.readouterr().out
    assert "already signed for this version" in said and "sign --key" not in said


def test_a_cut_stops_when_the_registry_cannot_be_read(checkout: Path, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    started = _steps(monkeypatch, fail="build_mcp_registry_snapshot.py")
    with pytest.raises(subprocess.CalledProcessError):
        cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs"])
    assert len(started) == 1


def test_a_cut_without_a_token_for_the_signals_changes_nothing(checkout: Path, monkeypatch) -> None:
    before = {relative: (checkout / relative).read_bytes() for relative in cut_release.VERSION_FILES}
    monkeypatch.setattr(cut_release, "github_token", lambda: "")
    with pytest.raises(SystemExit, match="--no-catalog"):
        cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs"])
    assert {relative: (checkout / relative).read_bytes() for relative in cut_release.VERSION_FILES} == before


def test_line_endings_survive_the_bump(checkout: Path) -> None:
    version_py = checkout / "src/row_bot/version.py"
    version_py.write_bytes(version_py.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    command = checkout / "Start Row-Bot.command"
    command.write_bytes(command.read_bytes().replace(b"\r\n", b"\n"))

    cut_release.main(["9.8.7-rc.1", "--root", str(checkout), "--no-docs", "--no-catalog"])

    assert b'__version__ = "9.8.7-rc.1"\r\n' in version_py.read_bytes()
    assert b"\r\n" not in command.read_bytes()
    assert gate._source_versions(checkout) == ("9.8.7-rc.1", "9.8.7-rc.1")


def _written(text: str) -> str:
    """The notes once the person releasing has written what the placeholder asks for."""
    return re.sub(r"TODO:.*", "No changes for hosts.", text)


def test_a_new_release_drafts_notes_with_a_for_hosts_section(checkout: Path) -> None:
    notes = checkout / "RELEASE_NOTES.md"
    notes.write_text(HEADER + EARLIER, encoding="utf-8", newline="\n")

    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs", "--no-catalog"])

    text = notes.read_text(encoding="utf-8")
    title, body = parts.release_notes("9.8.7", _written(text))
    assert title == "v9.8.7"
    assert body.endswith("### For Hosts\n\nNo changes for hosts.\n")
    assert text.startswith(HEADER) and text.index("## v9.8.7") < text.index("## v1.2.3")
    assert parts.release_notes("1.2.3", text) == parts.release_notes("1.2.3", HEADER + EARLIER)


def test_the_release_refuses_notes_until_their_placeholder_is_written(checkout: Path, capsys) -> None:
    notes = checkout / "RELEASE_NOTES.md"
    notes.write_text(HEADER + EARLIER, encoding="utf-8", newline="\n")
    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs", "--no-catalog"])
    command = ["release-notes", "--version", "9.8.7", "--notes", str(notes),
               "--title-out", str(checkout / "title.txt"), "--body-out", str(checkout / "notes.md")]

    assert parts.main(command) == 1
    assert "still says TODO:" in capsys.readouterr().out
    assert not (checkout / "notes.md").exists()

    notes.write_text(_written(notes.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    assert parts.main(command) == 0
    assert (checkout / "notes.md").read_text(encoding="utf-8").endswith("No changes for hosts.\n")


def test_written_notes_gain_one_for_hosts_section_and_keep_their_words(checkout: Path) -> None:
    notes = checkout / "RELEASE_NOTES.md"
    written = "## v9.8.7 - Smaller Pods\n\nRow-Bot 9.8.7 needs less memory.\n\n---\n\n"
    notes.write_text(HEADER + written + EARLIER, encoding="utf-8", newline="\n")

    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs", "--no-catalog"])
    cut_release.main(["9.8.7", "--root", str(checkout), "--no-docs", "--no-catalog"])

    text = notes.read_text(encoding="utf-8")
    title, body = parts.release_notes("9.8.7", _written(text))
    assert title == "v9.8.7 - Smaller Pods"
    assert body.count("### For Hosts") == 1
    assert body.index("Row-Bot 9.8.7 needs less memory.") < body.index("### For Hosts")
    assert parts.release_notes("1.2.3", text) == parts.release_notes("1.2.3", HEADER + EARLIER)


def test_a_malformed_version_changes_nothing(checkout: Path) -> None:
    before = {relative: (checkout / relative).read_bytes() for relative in cut_release.VERSION_FILES}

    with pytest.raises(SystemExit):
        cut_release.main(["5.0", "--root", str(checkout), "--no-docs", "--no-catalog"])

    assert {relative: (checkout / relative).read_bytes() for relative in cut_release.VERSION_FILES} == before
