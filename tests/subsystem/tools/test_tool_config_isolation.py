from __future__ import annotations

import importlib
import json
from pathlib import Path
import sys

import pytest


pytestmark = pytest.mark.platform


@pytest.fixture(autouse=True)
def restore_existing_module_owners():
    """Reload probes must not leave other consumers bound to orphaned modules."""
    def selected(name):
        return name in {"row_bot.threads", "row_bot.developer.storage", "row_bot.tools"} or name.startswith("row_bot.tools.")
    modules = {name: module for name, module in sys.modules.copy().items() if selected(name) and module is not None}
    namespaces = {name: vars(module).copy() for name, module in modules.items()}
    parents = []
    for name in modules:
        parent_name, _, attribute = name.rpartition(".")
        parent = sys.modules.get(parent_name)
        if parent is not None:
            parents.append((parent, attribute, vars(parent).get(attribute), attribute in vars(parent)))
    registry = modules.get("row_bot.tools.registry")
    maps = []
    if registry is not None:
        for name in ("_tools", "_enabled", "_tool_configs", "_global_config"):
            value = vars(registry).get(name)
            if type(value) is dict:
                maps.append((value, value.copy()))
    yield
    for value, snapshot in maps:
        value.clear()
        value.update(snapshot)
    for name, module in modules.items():
        vars(module).clear()
        vars(module).update(namespaces[name])
        sys.modules[name] = module
    for parent, attribute, value, existed in parents:
        if existed:
            setattr(parent, attribute, value)
        else:
            vars(parent).pop(attribute, None)


def test_registry_follows_row_bot_data_dir_after_import(tmp_path, monkeypatch):
    first = tmp_path / "first"
    second = tmp_path / "second"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(first))

    from row_bot.tools import registry

    registry = importlib.reload(registry)
    registry.set_tool_config("filesystem", "workspace_root", "alpha")
    assert (first / "tools_config.json").is_file()

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(second))
    registry.set_tool_config("filesystem", "workspace_root", "beta")

    first_payload = json.loads((first / "tools_config.json").read_text(encoding="utf-8"))
    second_payload = json.loads((second / "tools_config.json").read_text(encoding="utf-8"))
    assert first_payload["tool_configs"]["filesystem"]["workspace_root"] == "alpha"
    assert second_payload["tool_configs"]["filesystem"]["workspace_root"] == "beta"


def test_registry_persists_unicode_config_with_utf8(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))

    from row_bot.tools import registry

    registry = importlib.reload(registry)
    registry.set_tool_config("filesystem", "workspace_root", str(tmp_path / "Row-Bot ⚡"))

    raw = (tmp_path / "tools_config.json").read_bytes()
    assert "Row-Bot ⚡".encode("utf-8") in raw
    payload = json.loads(raw.decode("utf-8"))
    assert payload["tool_configs"]["filesystem"]["workspace_root"].endswith("Row-Bot ⚡")


def test_filesystem_empty_workspace_defaults_to_row_bot_documents(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("ROW_BOT_WORKSPACE", raising=False)  # the home folder's default workspace

    import row_bot.tools.filesystem_tool as filesystem_tool

    filesystem_tool = importlib.reload(filesystem_tool)
    root = filesystem_tool.FileSystemTool()._get_workspace_root()

    assert root == str(home / "Documents" / "Row-Bot")
    assert (home / "Documents" / "Row-Bot").is_dir()


def test_shell_workspace_root_falls_back_to_developer_thread(tmp_path, monkeypatch):
    import sys

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    for name in [
        "row_bot.threads",
        "row_bot.developer.storage",
    ]:
        sys.modules.pop(name, None)

    import row_bot.threads as threads
    import row_bot.developer.storage as storage
    import row_bot.tools.shell_tool as shell_tool

    threads = importlib.reload(threads)
    storage = importlib.reload(storage)
    monkeypatch.setattr(shell_tool.registry, "get_tool", lambda name: None)
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "workspace"))

    repo = tmp_path / "repo"
    repo.mkdir()
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Developer",
        thread_type="code",
        developer_workspace_id=workspace.id,
    )

    tool = shell_tool.ShellTool()
    assert tool._get_workspace_root(thread_id) == str(repo.resolve())
    # Any other conversation starts in the workspace (the default one here: nothing chosen), never home.
    assert tool._get_workspace_root("") == str(tmp_path / "workspace")
    assert (tmp_path / "workspace").is_dir()


def test_shell_run_command_uses_runnable_config_developer_workspace(tmp_path, monkeypatch):
    import sys

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    for name in [
        "row_bot.threads",
        "row_bot.developer.storage",
        "row_bot.tools.shell_tool",
    ]:
        sys.modules.pop(name, None)

    import row_bot.threads as threads
    import row_bot.developer.storage as storage
    import row_bot.tools.shell_tool as shell_tool

    threads = importlib.reload(threads)
    storage = importlib.reload(storage)
    shell_tool = importlib.reload(shell_tool)

    repo = tmp_path / "repo"
    repo.mkdir()
    global_root = tmp_path / "global-root"
    global_root.mkdir()
    workspace = storage.add_or_update_local_workspace(str(repo))
    thread_id = threads.create_thread(
        "Developer",
        thread_type="code",
        developer_workspace_id=workspace.id,
    )

    class FakeFilesystemTool:
        def get_config(self, key: str, default: str = "") -> str:
            if key == "workspace_root":
                return str(global_root)
            return default

    monkeypatch.setattr(
        shell_tool.registry,
        "get_tool",
        lambda name: FakeFilesystemTool() if name == "filesystem" else None,
    )

    tool = shell_tool.ShellTool()
    run_command = next(
        item for item in tool.as_langchain_tools() if item.name == "run_command"
    )
    output = run_command.invoke(
        {"command": "pwd"},
        config={
            "configurable": {
                "thread_id": thread_id,
                "developer_workspace_id": workspace.id,
            },
        },
    )

    assert f"cwd: {repo.resolve()}" in output
    assert str(global_root.resolve()) not in output
    history = shell_tool.get_shell_history(thread_id)
    assert Path(history[-1]["cwd"]).resolve() == repo.resolve()


def test_pytest_default_data_dir_is_workspace_local():
    data_dir = Path(__import__("os").environ["ROW_BOT_DATA_DIR"]).resolve()
    assert ".tmp" in data_dir.parts
    assert Path.cwd().resolve() in data_dir.parents
    assert data_dir.parent.name == "pytest_row_bot"  # A folder of this run's own, inside it.


def test_an_interrupted_tool_settings_save_holds_later_saves(tmp_path, reload_for_data_dir):
    # The test moves to a data folder of its own, as the media and vision tests that save tool settings do.
    from row_bot import tasks  # noqa: F401 -- already bound, as on a worker that ran other tests
    reload_for_data_dir(tmp_path)
    from row_bot import tool_configuration
    from row_bot.runtime import admissions
    from row_bot.tools import registry

    admissions.claim_command("tools:legacy-settings", "interrupted", {"command_id": "interrupted",
        "type": "tool.configuration.legacy_save"}, "settings:tools")  # A save that stopped part-way.

    with pytest.raises(tool_configuration.ToolConfigurationError, match="tool_configuration_recovery_required"):
        registry.set_tool_config("filesystem", "workspace_root", "after")
    assert not (tmp_path / "tools_config.json").exists()


def test_tool_settings_save_whatever_an_earlier_test_left_unfinished(tmp_path, reload_for_data_dir):
    # Runs after the test above, on the same worker: its unfinished save stays in that test's tasks database.
    from row_bot import tasks  # noqa: F401
    reload_for_data_dir(tmp_path)
    from row_bot.tools import registry

    registry.set_tool_config("filesystem", "workspace_root", "saved")

    assert json.loads((tmp_path / "tools_config.json").read_text(encoding="utf-8"))["tool_configs"] == {
        "filesystem": {"workspace_root": "saved"}}
