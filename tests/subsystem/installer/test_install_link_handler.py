"""Windows' row-bot:// handler, kept by the installed app (F14): written when missing or stale, never taken from
another program or another installed Row-Bot. The registry is a fake: nothing here touches the real one."""

from __future__ import annotations

from pathlib import Path

import pytest

from row_bot import link_handler

pytestmark = pytest.mark.platform


class FakeRegistry:
    def __init__(self, command: str | None = None) -> None:
        self.found = command
        self.values: dict[tuple[str, str], str] = {}

    def command(self) -> str | None:
        return self.found

    def write(self, subkey: str, name: str, value: str) -> None:
        self.values[(subkey, name)] = value


def _exe(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "Row-Bot.exe"
    exe.write_bytes(b"MZ")
    return exe


SETUP_KEYS = {
    (r"Software\Classes\row-bot", ""): "URL:Row-Bot",
    (r"Software\Classes\row-bot", "URL Protocol"): "",
}


def test_an_install_without_a_handler_registers_setups_own_keys_for_its_row_bot_exe(tmp_path):
    exe = _exe(tmp_path / "Row-Bot")
    registry = FakeRegistry()

    assert link_handler.keep(exe, registry) == "written"

    assert registry.values == {
        **SETUP_KEYS,
        (r"Software\Classes\row-bot\DefaultIcon", ""): f'"{exe}",0',
        # The link alone, quoted: the launcher refuses anything beside it (EC-M1).
        (r"Software\Classes\row-bot\shell\open\command", ""): f'"{exe}" --open-link "%1"',
    }


def test_a_handler_that_already_runs_this_install_is_left_as_it_is(tmp_path):
    exe = _exe(tmp_path / "Row-Bot")
    registry = FakeRegistry(f'"{exe}" --open-link "%1"')

    assert link_handler.keep(exe, registry) == "current"
    assert registry.values == {}


def test_row_bots_own_handler_for_a_row_bot_exe_that_is_gone_is_moved_to_this_install(tmp_path):
    exe = _exe(tmp_path / "new" / "Row-Bot")
    registry = FakeRegistry(f'"{tmp_path / "old" / "Row-Bot" / "Row-Bot.exe"}" --open-link "%1"')

    assert link_handler.keep(exe, registry) == "written"
    assert registry.values[(r"Software\Classes\row-bot\shell\open\command", "")] == f'"{exe}" --open-link "%1"'


@pytest.mark.parametrize("command", [
    '"C:\\Program Files\\Other\\other.exe" "%1"',  # another program
    '"C:\\Tools\\Row-Bot.exe" --open-link "%1" --reset-db',  # not Setup's command
    'cmd /c start "%1"',
])
def test_another_programs_handler_is_never_replaced(tmp_path, command):
    exe = _exe(tmp_path / "Row-Bot")
    registry = FakeRegistry(command)

    assert link_handler.keep(exe, registry) == "another"
    assert registry.values == {}


def test_another_row_bot_that_is_still_installed_keeps_its_handler(tmp_path):
    exe = _exe(tmp_path / "mine" / "Row-Bot")
    theirs = _exe(tmp_path / "theirs" / "Row-Bot")
    registry = FakeRegistry(f'"{theirs}" --open-link "%1"')

    assert link_handler.keep(exe, registry) == "another"
    assert registry.values == {}


def test_nothing_is_written_without_a_row_bot_exe(tmp_path):
    registry = FakeRegistry()

    assert link_handler.keep(tmp_path / "Row-Bot" / "Row-Bot.exe", registry) == "absent"
    assert registry.values == {}


def test_the_launcher_keeps_the_handler_only_for_an_installed_windows_version(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import row_bot.launcher as launcher
    from row_bot.install_layout import InstallKind, InstallLayout

    kept: list[Path] = []
    monkeypatch.setattr(link_handler, "keep", lambda exe: kept.append(exe) or "current")
    monkeypatch.setattr(launcher.install_layout, "verify_when_ready", lambda *_args, **_kwargs: None)
    for kind, root in ((InstallKind.DEV, None), (InstallKind.MACOS, tmp_path / "mac"), (InstallKind.LINUX, tmp_path / "linux"),
                       (InstallKind.WINDOWS, tmp_path / "Row-Bot")):
        found = InstallLayout(kind, root, "5.6.0" if root else None)
        monkeypatch.setattr(launcher.install_layout, "detect", lambda found=found: found)
        thread = launcher._verify_install_when_ready(8090, SimpleNamespace(is_alive=False))
        if thread is not None:
            thread.join(5)

    assert kept == [tmp_path / "Row-Bot" / "Row-Bot.exe"]
