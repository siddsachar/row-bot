"""A path typed after ``row-bot`` counts from the folder the person is in.

Row-Bot.exe, the Linux wrapper and the Mac app start Python in the version's ``app`` folder: ``--output-dir out``
wrote inside the installed app, and ``--task-file task.txt`` wasn't found.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from row_bot import launcher, start_folder

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]


@pytest.fixture
def shell(tmp_path, monkeypatch) -> Path:
    """The folder the person is in; Python itself runs in the app folder, as its host starts it."""
    folder = (tmp_path / "projects" / "garden").resolve()
    app = tmp_path / "Row-Bot" / "versions" / "5.5.2" / "app"
    folder.mkdir(parents=True)
    app.mkdir(parents=True)
    monkeypatch.chdir(app)
    monkeypatch.setattr(start_folder, "_folder", "")
    monkeypatch.setenv("ROW_BOT_START_DIR", str(folder))
    for name in ("ROW_BOT_DATA_DIR", "ROW_BOT_WORKSPACE", "ROW_BOT_DOWNLOADS_DIR"):
        monkeypatch.setenv(name, str(tmp_path / name))
    return folder


@pytest.fixture
def started(monkeypatch) -> dict:
    """What ``row-bot run`` is given, read as the launcher hands it over; nothing runs."""
    from row_bot.headless import cli

    seen: dict = {}

    def dispatch(args):
        seen.update(options=cli.options_from_args(args), environment=dict(os.environ))
        return 0

    monkeypatch.setattr(cli, "dispatch_run_command", dispatch)
    return seen


def _main(*argv: str) -> None:
    with pytest.raises(SystemExit) as stop:
        launcher.main(list(argv))
    assert not stop.value.code


def test_the_paths_of_a_run_count_from_the_persons_folder(shell, started):
    (shell / "sub").mkdir()
    (shell / "task.txt").write_text("Water the plants.", encoding="utf-8")

    _main("run", "--model", "m", "--task-file", "task.txt", "--workspace", "sub", "--output-dir", "out",
          "--data-dir", "../profile")

    options = started["options"]
    assert options.task == "Water the plants."
    assert (options.workspace, options.output_dir, options.data_dir) == (
        shell / "sub", shell / "out", shell.parent / "profile")


def test_folders_named_in_the_environment_count_from_there_too(shell, started, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", "profile")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "profile/playwright-browsers")
    monkeypatch.setenv("ROW_BOT_RUN_OUTPUT_DIR", "out")

    _main("run", "--model", "m", "--task", "Hi")

    assert started["options"].output_dir == shell / "out"
    assert started["environment"]["ROW_BOT_DATA_DIR"] == str(shell / "profile")
    assert started["environment"]["PLAYWRIGHT_BROWSERS_PATH"] == str(shell / "profile" / "playwright-browsers")


def test_what_a_run_starts_never_sees_the_folder_it_was_started_from(shell, started, tmp_path, monkeypatch):
    """`row-bot run` typed in Row-Bot's own terminal took the folder of the first start for its own."""
    _main("run", "--model", "m", "--task", "Hi")
    assert "ROW_BOT_START_DIR" not in started["environment"]

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    _main("run", "--model", "m", "--task", "Hi")
    assert started["options"].workspace == elsewhere.resolve()


@pytest.mark.parametrize("argv, name", [
    (["serve", "--data-dir", "here"], "data_dir"),
    (["access", "--data-dir", "here", "list"], "data_dir"),
    (["access", "doctor", "--data-dir", "here"], "data_dir"),
    (["plugins", "validate", "here"], "path"),
    (["plugins", "link", "here"], "path"),
], ids=" ".join)
def test_the_other_commands_count_from_there_too(shell, argv, name):
    start_folder.adopt()

    assert getattr(launcher._build_arg_parser().parse_args(argv), name) == str(shell / "here")


def test_a_plugin_to_check_is_found_by_its_path(shell):
    from row_bot.plugins.devtools import find_plugin_dir

    (shell / "my-plugin").mkdir()
    start_folder.adopt()

    assert find_plugin_dir("my-plugin") == shell / "my-plugin"


def test_a_backup_is_restored_by_its_path_or_by_its_name(shell, tmp_path, monkeypatch):
    data = tmp_path / "ROW_BOT_DATA_DIR"
    for folder, text in ((shell / "backup", "by path"), (data / "recovery" / "older", "by name")):
        folder.mkdir(parents=True)
        (folder / "usage.db").write_text(text, encoding="utf-8")
    start_folder.adopt()

    assert launcher._restore_data("backup") == 0
    assert (data / "usage.db").read_text(encoding="utf-8") == "by path"
    monkeypatch.setattr(launcher, "_timestamp", lambda: "20261218-120000")
    assert launcher._restore_data("older") == 0
    assert (data / "usage.db").read_text(encoding="utf-8") == "by name"
