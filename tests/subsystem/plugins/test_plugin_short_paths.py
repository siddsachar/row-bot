"""Plugin environments in short folders, so Windows can start them from a deep data folder.

Windows refuses a program path over 259 characters (WinError 206) and a working
folder over 258 (WinError 267), with long paths turned on or not. An environment
made by 5.5 or earlier, in ``<plugin id>/<operation id>``, keeps loading where it is.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import venv

import pytest

from tests.subsystem.plugins.conftest import write_plugin
from tests.subsystem.plugins.test_plugin_environment import fake_venv

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PROGRAM_LIMIT = 259


def _publish(modules, environment: Path, operation: str) -> None:
    installer, state = modules["installer"], modules["state"]
    old = state.get_plugin_environment_state("sample-plugin")
    state.set_plugin_environment_state("sample-plugin", {"active_operation_id": operation, "operations": {
        operation: {"stage": "ready", "plugin_revision": installer.get_plugin_source_revision("sample-plugin"),
                    "environment_revision": installer._tree_revision(environment, source=False)}}}, expected=old)
    state.set_plugin_enabled("sample-plugin", True)


def _real_environment(environment: Path) -> None:
    """A disposable stdlib interpreter only: no pip, no dependencies, no network."""
    from row_bot.plugins.sandbox import _normalise_created_environment

    venv.EnvBuilder(with_pip=False, symlinks=False).create(environment)
    _normalise_created_environment(environment)


def _legacy_environment(modules, operation: str) -> Path:
    """Where 5.5 and earlier made an environment."""
    environment = modules["installer"].DATA_DIR / "plugin_environments" / "sample-plugin" / operation / "environment"
    environment.parent.mkdir(parents=True)
    return environment


def _loads_and_runs(modules) -> None:
    source = modules["installer"].PLUGINS_DIR / "sample-plugin"
    result = modules["loader"]._load_single_plugin(source)
    assert result.success, result.error
    tool = modules["registry"].get_langchain_tools(refresh_mcp=False)[0]
    assert tool.invoke({"query": "deep"}) == "sample:deep"
    modules["loader"]._cleanup_plugin_runtime("sample-plugin")


@pytest.mark.skipif(os.name != "nt", reason="Windows' limit on the path of a program it starts")
def test_a_plugin_starts_from_a_deep_data_folder(plugin_modules_at, tmp_path):
    """A data folder of 190 characters: the 5.5 folders put the program at 292 and Windows refused it."""
    target = PROGRAM_LIMIT - 69
    if len(str(tmp_path)) > target - 8:
        pytest.skip("the test folder is already deeper than the data folder this test needs")
    data = tmp_path / ("d" * (target - len(str(tmp_path)) - 1))
    assert len(str(data)) == target
    modules = plugin_modules_at(data)
    installer = modules["installer"]
    write_plugin(installer.PLUGINS_DIR)
    operation = str(uuid4())
    environment = installer._generation_path("sample-plugin", operation, create=True)
    _real_environment(environment)
    _publish(modules, environment, operation)

    _loads_and_runs(modules)
    from row_bot.plugins import sandbox
    assert len(str(sandbox._interpreter_path(environment))) <= PROGRAM_LIMIT


def test_an_environment_made_before_5_6_still_loads_where_it_is(plugin_modules_at, tmp_path_factory):
    """No rebuild and no move: the old folder is read, and nothing is made in the new layout."""
    data = tmp_path_factory.getbasetemp() / uuid4().hex[:8]  # Short enough for the old, longer layout.
    modules = plugin_modules_at(data)
    installer = modules["installer"]
    write_plugin(installer.PLUGINS_DIR)
    operation = str(uuid4())
    environment = _legacy_environment(modules, operation)
    from row_bot.plugins import sandbox
    if os.name == "nt" and len(str(sandbox._interpreter_path(environment))) > PROGRAM_LIMIT:
        pytest.skip("the old layout can't start from a test folder this deep: the fault this change fixes")
    _real_environment(environment)
    _publish(modules, environment, operation)

    from row_bot.plugins.worker import prepared_worker
    assert prepared_worker("sample-plugin", installer.PLUGINS_DIR / "sample-plugin").environment == environment
    _loads_and_runs(modules)
    assert [path.name for path in (data / "plugin_environments").iterdir()] == ["sample-plugin"]


@pytest.fixture
def unstarted(plugin_modules, monkeypatch):
    """A ready synthetic environment; starting a process fails the test."""
    from row_bot.plugins import worker

    installer = plugin_modules["installer"]
    write_plugin(installer.PLUGINS_DIR)
    monkeypatch.setattr(worker, "_WINDOWS", True)
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: pytest.fail("a worker started"))
    data = installer.DATA_DIR.absolute()
    folder = len(str(data / "plugin_worker_runs" / ("0" * 12)))
    monkeypatch.setattr(worker, "_FOLDER_LIMIT", folder)  # The run folder fits exactly.

    def load():
        return plugin_modules["loader"]._load_single_plugin(installer.PLUGINS_DIR / "sample-plugin")

    return SimpleNamespace(modules=plugin_modules, installer=installer, worker=worker, data=data, load=load)


def test_a_path_still_too_long_gives_a_plain_reason_before_starting(unstarted, monkeypatch):
    from row_bot.plugins import sandbox

    fixture = unstarted
    operation = str(uuid4())
    environment = fixture.installer._generation_path("sample-plugin", operation, create=True)
    fake_venv(environment)
    _publish(fixture.modules, environment, operation)
    program = len(str(sandbox._interpreter_path(environment)))
    monkeypatch.setattr(fixture.worker, "_PROGRAM_LIMIT", program - 5)

    result = fixture.load()

    assert not result.success
    assert result.error == (
        f"Row-Bot can't start this plugin: its folder path is {program} characters, longer than Windows allows "
        f"({program - 5}). Move Row-Bot's data folder to a shorter path of {len(str(fixture.data)) - 5} characters "
        "or fewer, such as C:\\RowBot (set ROW_BOT_DATA_DIR to it), then remove this plugin in Apps and add it again.")
    assert not (fixture.data / "plugin_worker_runs").exists()
    assert not fixture.modules["registry"].get_plugin_tools("sample-plugin")


def test_an_old_environment_too_long_for_windows_says_how_to_get_a_short_one(unstarted, monkeypatch):
    from row_bot.plugins import sandbox

    fixture = unstarted
    operation = str(uuid4())
    environment = _legacy_environment(fixture.modules, operation)
    fake_venv(environment)
    _publish(fixture.modules, environment, operation)
    program = len(str(sandbox._interpreter_path(environment)))
    short, _ = fixture.installer._generation_folders("sample-plugin", operation)
    fresh = len(str(sandbox._interpreter_path(short / "environment")))
    assert fresh < program
    monkeypatch.setattr(fixture.worker, "_PROGRAM_LIMIT", fresh)  # A new environment would just fit.

    result = fixture.load()

    assert not result.success
    assert result.error == (
        f"Row-Bot can't start this plugin: its folder path is {program} characters, longer than Windows allows "
        f"({fresh}). An older Row-Bot set it up in a longer folder: remove it in Apps and add it again "
        "(its settings and saved data are kept) to give it a shorter one.")
    assert not (fixture.data / "plugin_worker_runs").exists()


def test_a_run_folder_too_long_for_windows_is_named_too(unstarted, monkeypatch):
    fixture = unstarted
    operation = str(uuid4())
    environment = fixture.installer._generation_path("sample-plugin", operation, create=True)
    fake_venv(environment)
    _publish(fixture.modules, environment, operation)
    folder = fixture.worker._FOLDER_LIMIT
    monkeypatch.setattr(fixture.worker, "_PROGRAM_LIMIT", 100_000)
    monkeypatch.setattr(fixture.worker, "_FOLDER_LIMIT", folder - 2)

    result = fixture.load()

    assert not result.success
    assert result.error.startswith(
        f"Row-Bot can't start this plugin: its folder path is {folder} characters, longer than Windows allows "
        f"({folder - 2}). Move Row-Bot's data folder to a shorter path of {len(str(fixture.data)) - 2} characters")
