"""Plugin environments in short folders, so Windows can start them from a deep data folder.

Windows refuses a program path over 259 characters (WinError 206) and a working
folder over 258 (WinError 267), with long paths turned on or not. The shipped app gives a plugin a private copy
of Python, and Windows won't load a library beside it whose path is over 250. An environment
made by 5.5 or earlier, in ``<plugin id>/<operation id>``, keeps loading where it is.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4
import venv
import zipfile

import pytest

from row_bot import windows_start_paths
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


def _embeddable_runtime(folder: Path) -> Path:
    """The Python the Windows app ships, made from the one running: program, libraries and standard library in one
    folder, with the ``._pth`` that marks it."""
    base, tag = Path(sys.base_prefix), f"{sys.version_info.major}{sys.version_info.minor}"
    folder.mkdir()
    for source in [*base.iterdir(), *(base / "DLLs").iterdir()]:
        if source.name in {"python.exe", "pythonw.exe"} or source.suffix.lower() in {".dll", ".pyd"}:
            shutil.copy2(source, folder / source.name)
    left_out = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip", "__pycache__"}
    with zipfile.ZipFile(folder / f"python{tag}.zip", "w") as library:
        for source in (base / "Lib").rglob("*.py"):
            name = source.relative_to(base / "Lib")
            if not left_out.intersection(name.parts):
                library.write(source, name.as_posix())
    (folder / f"python{tag}._pth").write_text(f"python{tag}.zip\n.\n", encoding="utf-8")
    return folder


@pytest.fixture
def private_copy(plugin_modules_at, tmp_path, monkeypatch):
    """``at(length)``: the plugin modules on a data folder that long, its plugin prepared as the shipped app does."""
    runtime = _embeddable_runtime(tmp_path / "app")

    def at(length: int):
        data = tmp_path / ("d" * (length - len(str(tmp_path)) - 1))
        modules = plugin_modules_at(data)
        installer = modules["installer"]
        write_plugin(installer.PLUGINS_DIR)
        operation = str(uuid4())
        with monkeypatch.context() as shipped:
            shipped.setattr(sys, "executable", str(runtime / "python.exe"))
            outcome = installer.prepare_plugin_environment(
                "sample-plugin", [], operation_id=operation,
                expected_plugin_revision=installer.get_plugin_source_revision("sample-plugin"))
        assert outcome.ready, outcome.error_code
        modules["state"].set_plugin_enabled("sample-plugin", True)
        return modules

    return at


@pytest.mark.slow
@pytest.mark.skipif(os.name != "nt", reason="Windows' limit on the path of a library a program loads")
def test_the_shipped_apps_plugins_start_or_say_how_short_the_data_folder_must_be(private_copy, tmp_path):
    """U54: from 182 to 195 characters the program's own path fits and its libraries' don't."""
    if len(str(tmp_path)) > 170:
        pytest.skip("the test folder is already deeper than the data folder this test needs")
    _loads_and_runs(private_copy(181))  # The longest that starts.

    for length in (182, 195):
        modules = private_copy(length)
        result = modules["loader"]._load_single_plugin(modules["installer"].PLUGINS_DIR / "sample-plugin")
        assert not result.success
        assert result.error == (
            f"Row-Bot can't start this plugin: the path of a file it needs is {length + 69} characters, longer than "
            "Windows allows (250). Move Row-Bot's data folder to a shorter path of 176 characters or fewer, such as "
            "C:\\RowBot (set ROW_BOT_DATA_DIR to it), then remove this plugin in Apps and add it again.")

    modules = private_copy(176)  # What the message says to do.
    _loads_and_runs(modules)
    # There every library loads, multiprocessing's too.
    from row_bot.plugins import sandbox, worker

    prepared = worker.prepared_worker("sample-plugin", modules["installer"].PLUGINS_DIR / "sample-plugin")
    python = sandbox._interpreter_path(prepared.environment)
    libraries = [path.stem for path in python.parent.glob("_*.pyd") if not path.stem.startswith(("_test", "_tk"))]
    assert max(map(len, libraries)) == len("_multiprocessing")
    subprocess.run([str(python), "-I", "-S", "-B", "-c", "import " + ",".join(libraries)], check=True, timeout=60,
                   creationflags=subprocess.CREATE_NO_WINDOW)


@pytest.mark.skipif(os.name != "nt", reason="Windows' limit on the path of a library a program loads")
def test_the_check_refuses_exactly_the_folders_a_private_copy_cannot_start_from(private_copy, tmp_path):
    if len(str(tmp_path)) > 170:
        pytest.skip("the test folder is already deeper than the data folder this test needs")
    from row_bot.plugins import sandbox, worker

    modules = private_copy(180)
    prepared = worker.prepared_worker("sample-plugin", modules["installer"].PLUGINS_DIR / "sample-plugin")
    scripts = sandbox._interpreter_path(prepared.environment).parent
    for more in range(0, 17):  # Data folders of 180 to 196 characters: the program's own folder grows as much.
        folder = scripts.with_name(scripts.name + "x" * more)
        os.replace(scripts, folder)
        scripts = folder
        python = folder / "python.exe"
        try:
            started = subprocess.run([str(python), "-I", "-S", "-B", "-c", "import asyncio"], capture_output=True,
                                     timeout=60, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0
        except OSError:
            started = False
        with pytest.MonkeyPatch.context() as deeper:
            deeper.setattr(sandbox, "_interpreter_path", lambda _environment, at=python: at)
            length, limit, _ = worker._furthest_over(
                prepared.environment, private=True, library=windows_start_paths.PYTHON_ASYNCIO_LIBRARY)
        assert started is (length <= limit), f"a data folder of {180 + more} characters"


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


@pytest.mark.parametrize("over", [0, 1])
def test_the_libraries_beside_a_private_copy_count_too(unstarted, monkeypatch, over):
    """The program's own path fits either way; the one it loads for asyncio decides."""
    from row_bot.plugins import sandbox

    fixture = unstarted
    operation = str(uuid4())
    environment = fixture.installer._generation_path("sample-plugin", operation, create=True)
    fake_venv(environment)
    config = environment / "pyvenv.cfg"
    config.write_text(config.read_text(encoding="utf-8") + "row-bot-runtime = private-copy\n", encoding="utf-8")
    _publish(fixture.modules, environment, operation)
    library = len(str(sandbox._interpreter_path(environment).with_name("_overlapped.pyd")))
    monkeypatch.setattr(fixture.worker, "_PROGRAM_LIMIT", 100_000)
    monkeypatch.setattr(fixture.worker, "_LIBRARY_LIMIT", library - over)
    source = fixture.installer.PLUGINS_DIR / "sample-plugin"
    prepared = fixture.worker.prepared_worker("sample-plugin", source)

    if not over:
        fixture.worker._check_path_length(prepared)
        return
    with pytest.raises(fixture.worker.WorkerPathTooLong) as refused:
        fixture.worker._check_path_length(prepared)
    # Five letters are for the longest-named library, which a plugin may use.
    assert f"shorter path of {len(str(fixture.data)) - 6} characters or fewer" in str(refused.value)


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
