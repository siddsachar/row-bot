"""The workspace folder saved in Settings isn't on this computer: after a restore from another one, or with its disk
not connected (U119). Every chat failed before its first word, because the file tools tried to make that folder.

The turns here are real chat turns (``agent.stream_agent`` and its resume) with a scripted model and the real file
tools, built anew for each run as ``get_agent_graph`` builds them.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import string
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import approval_rules, data_paths
from row_bot.application import client_monitor, workspace_notice
from row_bot.application.conversation_creation import configured_workspace_root
from row_bot.tools import registry
from tests.helpers.learning_turns import AgentTurns, ScriptedModel, asks, call, says

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def here(tmp_path, monkeypatch):
    """This computer: its default workspace, the folder Row-Bot was started in, and the notices it shows."""
    default = tmp_path / "Documents" / "Row-Bot"
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(default))
    started_in = tmp_path / "started-in"
    started_in.mkdir()
    monkeypatch.chdir(started_in)
    saved = {"workspace_root": ""}
    real = registry.get_tool_config
    monkeypatch.setattr(registry, "get_tool_config", lambda tool, key, default=None: saved.get(key, default)
                        if tool == "filesystem" else real(tool, key, default))
    monkeypatch.setattr(registry, "set_tool_config", lambda *args: pytest.fail(f"the settings were changed: {args}"))
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(workspace_notice, "_post", lambda title, message: shown.append((title, message)))
    monkeypatch.setattr(workspace_notice, "_said_missing", "")
    monkeypatch.setattr(workspace_notice, "_said_tools", {})
    monkeypatch.setattr(workspace_notice, "app_root", lambda: started_in)
    # "/data" is on the current drive on Windows: here that drive is a scratch folder.
    led_to = workspace_notice._led_to
    monkeypatch.setattr(workspace_notice, "_led_to", lambda place, saved: tmp_path / "drive" / saved.lstrip("/")
                        if saved.startswith("/") else led_to(place, saved))
    # No folder may be made outside the tests' temporary ones: stopped before it is, wherever the saved path would lead.
    mkdir, allowed = os.mkdir, [Path(folder).resolve() for folder in (tmp_path.parent, data_paths.get_row_bot_data_dir())]
    strays: list[str] = []

    def guarded(path, *args, **kwargs):
        place = Path(os.path.abspath(os.fsdecode(path))).resolve()
        if "dir_fd" not in kwargs and not any(folder == place or folder in place.parents for folder in allowed):
            strays.append(str(place))
            raise PermissionError(f"outside the test's folder: {place}")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", guarded)
    yield SimpleNamespace(default=default, started_in=started_in, saved=saved, shown=shown, root=tmp_path)
    data_paths.let_go_of_workspace()
    assert not strays, "a folder was made outside the test's own"


def _no_such_drive() -> str:
    free = next(letter for letter in reversed(string.ascii_uppercase) if not os.path.exists(f"{letter}:\\"))
    return f"{free}:\\Row-Bot"


GONE = {
    "another person's Mac": lambda root: "/Users/previousowner/Documents/Row-Bot",
    "a hosted Row-Bot": lambda root: "/data/workspace",
    "another person's Windows": lambda root: r"C:\Users\previousowner\Documents\Row-Bot",
    "a drive that isn't connected": lambda root: _no_such_drive(),
    "a deleted folder": lambda root: str(root / "Work"),
    "a file by that name": lambda root: str(root / "a-file"),
    "a name no system can have": lambda root: "Work\x00",
    "another person's ~": lambda root: "~previousowner/Documents/Row-Bot",
}


def _turns(monkeypatch, *replies, approval: str = "allow_all") -> tuple[AgentTurns, ScriptedModel]:
    from row_bot.tools.filesystem_tool import FileSystemTool

    model = ScriptedModel(responses=list(replies), seen=[])
    turns = AgentTurns(monkeypatch, model, [], approval_mode=approval)

    def graph_for_this_run(*_args, **_kwargs):
        from langgraph.prebuilt import ToolNode

        from row_bot import threads
        from row_bot.agent_budget import RowBotAgentState

        agent = turns.agent
        node = ToolNode(FileSystemTool().as_langchain_tools(), wrap_tool_call=agent._wrap_platform_tool_call)
        return agent.create_react_agent(
            model=agent._AgentModelCall(model, list(node.tools_by_name.values())), tools=node, prompt=None,
            pre_model_hook=agent._pre_model_trim, post_model_hook=agent._post_model_hook,
            checkpointer=threads.checkpointer, name="row_bot_agent", state_schema=RowBotAgentState, version="v2")

    monkeypatch.setattr(turns.agent, "get_agent_graph", graph_for_this_run)
    return turns, model


def _write(name: str, text: str = "Kept.\n"):
    return asks(call("workspace_write_file", f"w-{name}", file_path=name, text=text))


@pytest.mark.parametrize("kind", GONE)
def test_a_chat_works_in_the_default_folder_while_the_saved_one_is_not_here(here, monkeypatch, kind):
    (here.root / "a-file").write_text("not a folder", encoding="utf-8")
    gone = here.saved["workspace_root"] = GONE[kind](here.root)
    turns, model = _turns(monkeypatch, _write("notes.txt"), says("Saved."), says("Hello again."))

    events = turns.send("Save my notes.")
    turns.send("Hello?")

    assert not [payload for name, payload in events if name == "error"]
    assert (here.default / "notes.txt").read_text(encoding="utf-8") == "Kept.\n"
    # The same folder for the file tools, the approval rules, backups and exports, and what the model is told.
    assert Path(approval_rules.workspace_root()) == Path(approval_rules._folder(str(here.default)))
    assert configured_workspace_root() == here.default.resolve()
    told = "\n".join(str(message.content) for message in model.seen[0])
    assert f"Workspace folder: {data_paths.display_path(here.default)}" in told and gone in told
    # The person is told once, with both folders, and the choice stays theirs.
    [(title, message)] = here.shown
    assert title == "Your workspace folder isn’t here" and gone in message and "Documents › Row-Bot" in message
    [problem] = client_monitor._workspace_problems()
    assert gone.strip("\x00") in problem["detail"] and problem["fix"]["href"] == "/settings/system#workspace-folder"
    assert here.saved["workspace_root"] == gone
    assert not list(here.started_in.iterdir()), "nothing is made where Row-Bot was started"
    assert not (here.root / "Work").exists()


def test_the_saved_folder_counts_again_once_it_is_back(here, monkeypatch):
    work = here.root / "disk" / "Work"
    here.saved["workspace_root"] = str(work)
    turns, _model = _turns(monkeypatch, _write("one.txt"), says("1"), _write("two.txt"), says("2"), says("3"))

    turns.send("One.")
    work.mkdir(parents=True)
    turns.send("Two.")

    assert (here.default / "one.txt").is_file()
    assert (work / "two.txt").is_file() and not (here.default / "two.txt").exists()
    assert client_monitor._workspace_problems() == []
    assert len(here.shown) == 1
    shutil.rmtree(work)
    turns.send("Three.")
    assert len(here.shown) == 2, "gone again after it was back: said again"


def test_a_turn_that_waited_for_a_card_goes_on_in_the_folder_it_began_in(here, monkeypatch):
    """The disk comes back while the card is open: the card, the rules and the file are about the same folder."""
    work = here.root / "Work"
    here.saved["workspace_root"] = str(work)
    write_over = asks(call("workspace_write_file", "w1", file_path="list.txt", text="new", allow_shorter=True))
    turns, model = _turns(monkeypatch, write_over, says("Done."), says("Hi."), approval="approve")
    here.default.mkdir(parents=True)
    (here.default / "list.txt").write_text("the old list", encoding="utf-8")
    events = turns.send("Start the list again.")
    work.mkdir()
    (work / "list.txt").write_text("another list", encoding="utf-8")

    turns.answer(True, events)

    assert (work / "list.txt").read_text(encoding="utf-8") == "another list", "the one in the folder that came back"
    assert (here.default / "list.txt").read_text(encoding="utf-8") == "new"
    turns.send("Hello.")
    assert data_paths.display_path(work) in str(model.seen[-1][-1].content), "the next turn works in it and says so"


def test_a_folder_that_goes_away_during_the_turn_is_not_made_anew(here, monkeypatch):
    work = here.root / "Work"
    work.mkdir()
    here.saved["workspace_root"] = str(work)

    def unplugged_first():
        shutil.rmtree(work)
        return _write("notes.txt")

    replies = [unplugged_first, lambda: says("It's gone.")]
    results: list[str] = []
    monkeypatch.setattr(ScriptedModel, "_generate", _made_by(replies, results))
    turns, _model = _turns(monkeypatch, says("unused"))
    turns.send("Save my notes.")

    result = results[-1]
    assert "isn't there any more" in result and str(here.default.name) in result
    assert not work.exists() and not (here.default / "notes.txt").exists()


def _made_by(replies: list, results: list[str]):
    """Each reply made when it is asked for; the tools' results so far go into *results*."""
    from langchain_core.outputs import ChatGeneration, ChatResult

    def generate(self, messages, stop=None, run_manager=None, **kwargs):
        results.extend(str(message.content) for message in messages[-2:] if message.type == "tool")
        return ChatResult(generations=[ChatGeneration(message=replies.pop(0)())])

    return generate


def test_the_shell_moves_with_the_workspace_folder(here):
    from row_bot.tools.shell_tool import ShellTool

    work = here.root / "Work"
    here.saved["workspace_root"] = str(work)
    shell = ShellTool()

    def folder() -> Path:
        return Path(shell._session_for({"configurable": {"thread_id": "shell-moves"}})[2].cwd)

    assert folder() == here.default
    work.mkdir()
    assert folder() == work
    shutil.rmtree(work)
    assert folder() == here.default


class _Tool:
    background_allowed_tool_names = frozenset()

    def __init__(self, name: str, error: Exception | None = None, unsure: Exception | None = None) -> None:
        self.name, self.display_name, self.error, self.unsure = name, f"🧰 {name.title()}", error, unsure

    def as_langchain_tools(self) -> list:
        if self.error:
            raise self.error
        return [SimpleNamespace(name=f"{self.name}_run", description="")]

    @property
    def destructive_tool_names(self) -> set[str]:
        if self.unsure:
            raise self.unsure
        return {f"{self.name}_run"}


def test_one_tool_that_cannot_start_is_left_out_and_named(here, monkeypatch):
    from row_bot import agent
    from row_bot.plugins import registry as plugins
    from row_bot.plugins import state

    tools = {tool.name: tool for tool in (
        _Tool("calculator"), _Tool("weather", PermissionError(13, "Permission denied", "/data/weather")),
        _Tool("mail", unsure=RuntimeError("key sk-SYNTHETIC refused")), _Tool("notes"))}
    monkeypatch.setattr(agent.tool_registry, "get_tool", tools.get)
    good, bad = _Tool("maps"), _Tool("broken", ValueError("no"))
    monkeypatch.setattr(plugins, "_plugin_tools", {"broken": bad, "maps": good})
    monkeypatch.setattr(plugins, "_tool_to_plugin", {"broken": "broken-plugin", "maps": "maps-plugin"})
    monkeypatch.setattr(plugins, "_loaded_manifests", {"broken-plugin": SimpleNamespace(name="Broken Plugin")})
    monkeypatch.setattr(plugins, "_guard_tool", lambda tool, *_: tool)
    monkeypatch.setattr(plugins, "get_enabled_plugin_tool_records", lambda: [])
    monkeypatch.setattr(state, "is_plugin_enabled", lambda _plugin: True)

    core, external, destructive = agent._collect_agent_tool_candidates(list(tools), None)

    assert [entry["tool"].name for entry in core] == ["calculator_run", "notes_run"]
    assert "maps_run" in {entry["tool"].name for entry in external}
    assert {"calculator_run", "notes_run", "maps_run"} <= destructive and "mail_run" not in destructive
    told = agent._unbuilt_line()
    assert "Weather (Permission denied: /data/weather)" in told and "Mail" in told and "Broken Plugin" in told
    assert "SYNTHETIC" not in told + str(here.shown)
    assert {title for title, _ in here.shown} == {
        "Weather couldn’t start", "Mail couldn’t start", "Broken Plugin couldn’t start"}
    agent._collect_agent_tool_candidates(list(tools), None)
    assert len(here.shown) == 3, "said once"
    tools["weather"].error = None
    core, _external, _destructive = agent._collect_agent_tool_candidates(list(tools), None)
    assert "weather_run" in {entry["tool"].name for entry in core} and "Weather" not in agent._unbuilt_line()


def test_a_code_folder_that_is_not_here_is_named_and_not_called_the_workspace(here, monkeypatch):
    from row_bot import agent
    from row_bot.developer import storage, tool_context

    monkeypatch.setattr(tool_context, "get_workspace_id", lambda: "code")
    monkeypatch.setattr(storage, "get_workspace", lambda _id: SimpleNamespace(path="/Users/previousowner/site"))

    line = agent._workspace_line()

    assert "Code folder: /Users/previousowner/site. It isn't on this computer now" in line
    assert "File tools and the shell start here" not in line


def test_a_relative_folder_never_counts_even_when_it_exists_where_row_bot_was_started(here, monkeypatch):
    here.saved["workspace_root"] = "Work"
    (here.started_in / "Work").mkdir()
    turns, _model = _turns(monkeypatch, _write("notes.txt"), says("Saved."))

    turns.send("Save my notes.")

    assert (here.default / "notes.txt").is_file() and not list((here.started_in / "Work").iterdir())


def test_a_folder_inside_row_bots_own_program_folder_never_counts(here, monkeypatch):
    """An update replaces what is there: its files are named, and nothing is moved."""
    from row_bot.application import settings_commands

    program = here.root / "Row-Bot.app"
    work = program / "Contents" / "Resources" / "app" / "Work"
    work.mkdir(parents=True)
    (work / "old.txt").write_text("old", encoding="utf-8")
    monkeypatch.setattr(data_paths, "program_folders", lambda: (program.resolve(),))
    monkeypatch.setattr(workspace_notice, "program_folders", lambda: (program.resolve(),))
    here.saved["workspace_root"] = str(work)
    turns, _model = _turns(monkeypatch, _write("notes.txt"), says("Saved."))

    turns.send("Save my notes.")

    assert (here.default / "notes.txt").is_file() and [item.name for item in work.iterdir()] == ["old.txt"]
    missing, elsewhere = client_monitor._workspace_problems()
    assert "its own program folder" in missing["detail"] and str(work) in elsewhere["detail"]
    assert "an update can remove them" in elsewhere["detail"]
    assert "its own program folder" in here.shown[0][1]
    here.saved["workspace_root"] = ""
    here.default.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings_commands, "read_settings_snapshot", lambda **_kwargs: {"revision": "r"})
    monkeypatch.setattr(settings_commands, "same_revision", lambda *_args, **_kwargs: True)
    with pytest.raises(settings_commands.SettingsCommandError, match="workspace_in_program_folder"):
        settings_commands.review_settings_update("a" * 64, "system", "workspace.folder_grant", "g" * 43,
                                                 validate=lambda: None, resolve_folder_grant=lambda _grant: str(work))


def test_files_an_earlier_row_bot_kept_under_another_systems_path_are_named(here):
    """5.5 made that folder: on the current drive on Windows, inside the folder it was started in on a Mac or Linux,
    where it is named also after another folder was chosen."""
    windows = os.name == "nt"
    saved = here.saved["workspace_root"] = "/data/workspace" if windows else r"D:\Work\Row-Bot"
    left = here.root / "drive" / "data" / "workspace" if windows else here.started_in / saved
    left.mkdir(parents=True)
    assert workspace_notice.files_elsewhere() is None, "an empty folder isn't worth a word"
    (left / "kept.txt").write_text("kept", encoding="utf-8")

    found = workspace_notice.files_elsewhere()

    assert found and str(left) in found["detail"] and "Documents › Row-Bot" in found["detail"]
    here.saved["workspace_root"] = ""
    assert bool(workspace_notice.files_elsewhere()) is not windows


def test_the_installed_row_bot_knows_its_own_program_folder(tmp_path, monkeypatch):
    system = platform.system()
    program = tmp_path / "Row-Bot"
    version = program / ("releases" if system == "Linux" else "versions") / "5.6.0"
    (version / "app").mkdir(parents=True)
    (version / "python").mkdir()
    monkeypatch.setenv("ROW_BOT_APP_ROOT", str(version / "app"))
    monkeypatch.delenv("ROW_BOT_CONTAINERIZED", raising=False)
    data_paths.program_folders.cache_clear()
    try:
        assert data_paths.in_program_folder(version / "app" / "Work") and data_paths.in_program_folder(program)
        assert not data_paths.in_program_folder(tmp_path / "Row-Bot files")
    finally:
        data_paths.program_folders.cache_clear()


def test_a_models_folder_saved_on_another_system_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    foreign = "/Volumes/Models" if os.name == "nt" else r"D:\Models"
    (tmp_path / data_paths.DOWNLOADS_LOCATION_FILE).write_text(json.dumps({"path": foreign}), encoding="utf-8")

    assert data_paths.chosen_downloads_dir() is None
