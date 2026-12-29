"""The version Windows' Apps list shows (U35): the one that runs, after a background update and after going back.
The entry is a fake: nothing here touches the real registry."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import install_layout, launcher
from row_bot.install_layout import InstallKind, InstallLayout, InstallState
from row_bot.updates import apps_entry, switcher


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class FakeEntry:
    def __init__(self, **values: str) -> None:
        self.values = values

    def read(self, name: str) -> str | None:
        return self.values.get(name)

    def write(self, name: str, value: str) -> None:
        self.values[name] = value


ROOT = r"C:\Users\Person\AppData\Local\Programs\Row-Bot"


def test_the_entry_of_this_install_gets_the_version(tmp_path):
    # Setup writes the folder with a backslash at its end.
    entry = FakeEntry(InstallLocation=ROOT.lower() + "\\", DisplayVersion="5.5.2", DisplayName="Row-Bot")

    assert apps_entry.keep(Path(ROOT), "5.6.0", entry) is True
    assert entry.values == {"InstallLocation": ROOT.lower() + "\\", "DisplayVersion": "5.6.0", "DisplayName": "Row-Bot"}
    assert apps_entry.keep(Path(ROOT), "5.6.0", entry) is False


@pytest.mark.parametrize("values", [{}, {"InstallLocation": r"D:\Other\Row-Bot", "DisplayVersion": "5.5.2"}])
def test_no_entry_or_another_installs_is_left_as_it_is(values):
    entry = FakeEntry(**values)

    assert apps_entry.keep(Path(ROOT), "5.6.0", entry) is False
    assert entry.values == values


@pytest.fixture
def install(tmp_path, monkeypatch):
    """5.6.0 after a background update from 5.5.2, and the entry Setup left."""
    for version in ("5.5.2", "5.6.0"):
        (tmp_path / "versions" / version / "python").mkdir(parents=True)
        (tmp_path / "versions" / version / "python" / "python.exe").write_bytes(b"")
        (tmp_path / "versions" / version / "app").mkdir()
        (tmp_path / "versions" / version / "app" / "launcher.py").write_bytes(b"")
    install_layout.write_state(tmp_path, InstallState(active="5.6.0", previous="5.5.2", pending_verification=True))
    entry = FakeEntry(InstallLocation=str(tmp_path) + "\\", DisplayVersion="5.5.2")
    monkeypatch.setattr(apps_entry, "_WindowsEntry", lambda: entry)
    layout = InstallLayout(InstallKind.WINDOWS, tmp_path, "5.6.0", tmp_path / "versions" / "5.6.0")
    return SimpleNamespace(entry=entry, layout=layout)


def test_an_update_shows_once_it_started_well_and_going_back_shows_the_earlier_one(install, monkeypatch):
    ready = install_layout.verify_when_ready
    monkeypatch.setattr(install_layout, "verify_when_ready", lambda layout, port, **more: ready(
        layout, port, probe=lambda _port: True, **more))

    launcher._verify_install(install.layout, 8090, lambda: False)  # it stopped before it was ready
    assert install.entry.values["DisplayVersion"] == "5.5.2"

    launcher._verify_install(install.layout, 8090, lambda: True)
    assert install.entry.values["DisplayVersion"] == "5.6.0"

    assert switcher.rollback(install.layout) == "5.5.2"
    assert install.entry.values["DisplayVersion"] == "5.5.2"
