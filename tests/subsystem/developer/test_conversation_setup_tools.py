"""The assistant creates designs and code folders with tools (decision 12, B113).

Real resource, designer, developer and admission owners on ``tmp_path``; the
model is a scripted stream, so nothing calls a provider.
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from langchain_core.messages import AIMessage
import pytest

from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401
from tests.subsystem.developer.test_conversation_creation import creation  # noqa: F401

pytestmark = pytest.mark.subsystem


def _in(conversation):
    from row_bot.conversation_resources import execution_context

    return execution_context(conversation)


def _command(service, conversation, kind, payload):  # noqa: F811
    identity = str(uuid4())
    return service.execute(owner_id="fixture", idempotency_key=identity, command={
        "type": kind, "command_id": identity,
        "expected_revision": str(service._metadata(conversation)["client_revision"]),
        "payload": payload,
    }, target=conversation)


def test_code_folder_is_named_from_the_request_bound_and_not_git(creation):  # noqa: F811
    from row_bot.conversation_resources import list_bindings
    from row_bot.developer.storage import get_workspace
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, root = creation
    with _in(conversation):
        result = json.loads(create_code_folder("Tiny date app"))
    assert result["ok"] is True and result["kind"] == "resource_created"
    assert result["resource_kind"] == "code" and result["name"] == "Tiny date app"
    bindings = list_bindings(conversation).bindings
    assert [(item.kind, item.binding_id) for item in bindings] == [("workspace", result["binding_id"])]
    workspace = get_workspace(bindings[0].resource_id)
    assert Path(workspace.path) == root / "Drafts" / "Tiny date app"
    assert workspace.origin_conversation_id == conversation
    assert not (Path(workspace.path) / ".git").exists()


def test_a_taken_name_gets_a_number_and_a_bound_folder_is_reused(creation):  # noqa: F811
    from row_bot import threads
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, root = creation
    other = threads.create_thread("Other conversation")
    with _in(conversation):
        assert json.loads(create_code_folder("Tiny date app"))["ok"]
        again = json.loads(create_code_folder("Something else"))
    assert again["ok"] is False and again["kind"] == "existing"
    with _in(other):
        second = json.loads(create_code_folder("Tiny date app"))
    assert second["name"] == "Tiny date app 2"
    assert sorted(path.name for path in (root / "Drafts").iterdir()) == ["Tiny date app", "Tiny date app 2"]


def test_developer_off_asks_to_turn_it_on_instead_of_writing_loose_files(creation, monkeypatch):  # noqa: F811
    import langgraph.types
    from row_bot.conversation_resources import list_bindings
    from row_bot.tools import registry
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, root = creation
    enabled = {"designer"}
    monkeypatch.setattr(registry, "is_enabled", lambda name: name in enabled)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: enabled.add(name) if on else enabled.discard(name))
    requests = []
    answers = [False, True]
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: (requests.append(payload), answers.pop(0))[1])
    with _in(conversation):
        declined = json.loads(create_code_folder("Tiny date app"))
    assert declined["ok"] is False and declined["kind"] == "setup_declined"
    assert "do not write files" in declined["error"]
    # Not now is an answer: no second card by another route (B161).
    assert "chose Not now" in declined["error"] and "Don't ask again" in declined["error"]
    assert "another way" in declined["error"]
    assert not (root / "Drafts").exists() or not any((root / "Drafts").iterdir())
    assert requests[0]["setup"] == {"kind": "tool", "label": "Developer tools"}
    assert requests[0]["args"] == {"setting": "tool_toggle", "value": "developer:on"}
    with _in(conversation):
        created = json.loads(create_code_folder("Tiny date app"))
    assert created["ok"] is True and "developer" in enabled
    assert len(list_bindings(conversation).bindings) == 1


def test_design_is_created_with_its_name_type_and_owner(creation):  # noqa: F811
    from row_bot.conversation_resources import list_bindings
    from row_bot.designer.storage import load_project
    from row_bot.tools.conversation_setup_tool import create_design

    service, conversation, _ = creation
    with _in(conversation):
        result = json.loads(create_design("deck", "Harbour cleanup deck", "Three slides about the harbour"))
    assert result["ok"] is True and result["resource_kind"] == "design"
    binding = list_bindings(conversation).bindings[0]
    project = load_project(binding.resource_id)
    assert project.name == "Harbour cleanup deck" and project.mode == "deck"
    assert project.thread_id == conversation and project.thread_ownership == "resume"


def test_undo_removes_what_the_conversation_created_and_keeps_the_conversation(creation):  # noqa: F811
    from row_bot.conversation_resources import list_bindings
    from row_bot.designer.storage import load_project
    from row_bot.developer.storage import get_workspace
    from row_bot.tools.conversation_setup_tool import create_code_folder, create_design

    service, conversation, root = creation
    with _in(conversation):
        folder = json.loads(create_code_folder("Tiny date app"))
        design = json.loads(create_design("deck", "Harbour cleanup deck"))
    for created in (folder, design):
        receipt = _command(service, conversation, "resource.discard", {"binding_id": created["binding_id"]})
        assert receipt["status"] == "completed"
    assert list_bindings(conversation).bindings == ()
    assert get_workspace(folder["resource_id"]) is None
    assert not (root / "Drafts" / "Tiny date app").exists()
    assert load_project(design["resource_id"]) is None
    assert service._metadata(conversation)["thread_id"] == conversation, "the conversation stays"


@pytest.mark.parametrize("added", ["two.py", "src/app/main.py"])
def test_undo_never_deletes_files_added_to_the_code_folder_after_it_was_created(creation, added):  # noqa: F811
    from row_bot.application.client_platform import ClientPlatformError
    from row_bot.conversation_resources import list_bindings
    from row_bot.developer.storage import get_workspace
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, root = creation
    with _in(conversation):
        folder = json.loads(create_code_folder("tour-test-math"))
    work = root / "Drafts" / "tour-test-math" / added
    work.parent.mkdir(parents=True, exist_ok=True)
    work.write_text("print(1 + 1)\n", encoding="utf-8")
    with pytest.raises(ClientPlatformError, match="resource_not_empty"):
        _command(service, conversation, "resource.discard", {"binding_id": folder["binding_id"]})
    assert work.read_text(encoding="utf-8") == "print(1 + 1)\n"
    # Nothing changed: still in this conversation and still a saved code folder.
    assert [item.binding_id for item in list_bindings(conversation).bindings] == [folder["binding_id"]]
    assert get_workspace(folder["resource_id"]) is not None


def test_undo_keeps_a_file_that_arrives_while_the_empty_folder_is_being_removed(creation, monkeypatch):  # noqa: F811
    from row_bot import conversation_resources
    from row_bot.conversation_resources import list_bindings
    from row_bot.developer.storage import get_workspace
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, root = creation
    with _in(conversation):
        folder = json.loads(create_code_folder("tour-test-math"))
    late = root / "Drafts" / "tour-test-math" / "two.py"
    unbind = conversation_resources.unbind

    def unbind_then_a_late_write(*args, **kwargs):
        snapshot = unbind(*args, **kwargs)
        late.write_text("print(2)\n", encoding="utf-8")
        return snapshot

    monkeypatch.setattr(conversation_resources, "unbind", unbind_then_a_late_write)
    _command(service, conversation, "resource.discard", {"binding_id": folder["binding_id"]})
    assert late.read_text(encoding="utf-8") == "print(2)\n"
    assert list_bindings(conversation).bindings == ()
    # The folder is still on disk, so it stays a saved code folder to reopen.
    assert get_workspace(folder["resource_id"]) is not None


def test_undo_never_touches_a_folder_or_design_it_did_not_create(creation, tmp_path):  # noqa: F811
    from row_bot import threads
    from row_bot.application.client_platform import ClientPlatformError
    from row_bot.conversation_resources import bind, list_bindings
    from row_bot.developer.state import DeveloperWorkspace
    from row_bot.developer.storage import save_workspace
    from row_bot.tools.conversation_setup_tool import create_design

    service, conversation, _ = creation
    existing = tmp_path / "my-project"
    existing.mkdir()
    (existing / "keep.txt").write_text("mine", encoding="utf-8")
    save_workspace(DeveloperWorkspace(id="existing-project", name="My project", path=str(existing)))
    bind(conversation, "workspace", "existing-project",
         expected_revision=int(service._metadata(conversation)["client_revision"]))
    binding = list_bindings(conversation).bindings[0]
    with pytest.raises(ClientPlatformError, match="resource_not_discardable"):
        _command(service, conversation, "resource.discard", {"binding_id": binding.binding_id})
    assert (existing / "keep.txt").read_text(encoding="utf-8") == "mine"
    # A design this conversation created but another conversation also uses stays.
    with _in(conversation):
        design = json.loads(create_design("deck", "Shared deck"))
    other = threads.create_thread("Other conversation")
    bind(other, "artifact", design["resource_id"], expected_revision=int(service._metadata(other)["client_revision"]))
    with pytest.raises(ClientPlatformError, match="resource_not_discardable"):
        _command(service, conversation, "resource.discard", {"binding_id": design["binding_id"]})


def test_rename_changes_the_design_and_folder_names(creation):  # noqa: F811
    from row_bot.designer.storage import load_project
    from row_bot.developer.storage import get_workspace
    from row_bot.tools.conversation_setup_tool import create_code_folder, create_design

    service, conversation, root = creation
    with _in(conversation):
        folder = json.loads(create_code_folder("Tiny date app"))
        design = json.loads(create_design("deck", "Harbour cleanup deck"))
    _command(service, conversation, "resource.rename", {"binding_id": folder["binding_id"], "name": "Date picker"})
    _command(service, conversation, "resource.rename", {"binding_id": design["binding_id"], "name": "Tides deck"})
    assert get_workspace(folder["resource_id"]).name == "Date picker"
    assert (root / "Drafts" / "Tiny date app").is_dir(), "the folder on disk keeps its name"
    assert load_project(design["resource_id"]).name == "Tides deck"


def test_the_follow_up_turn_works_in_the_folder_the_reply_created(creation, monkeypatch):  # noqa: F811
    from row_bot import threads
    from row_bot.application import workspace_setup
    from row_bot.conversation_resources import current_execution_context, list_bindings
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, _ = creation
    monkeypatch.setattr(workspace_setup, "generation_readiness", lambda *_: True)
    seen: list = []

    def commit(text: str):
        identity = str(uuid4())
        threads.append_checkpoint_messages(conversation, [AIMessage(id=identity, content=text)])
        return ("output_binding", {"native_message_id": identity,
                                   "checkpoint_revision": threads.get_latest_checkpoint_revision(conversation)})

    def stream(text, _enabled, config, *, stop_event):
        if text.startswith("[Continue in the new code folder]"):
            context = current_execution_context()
            seen.append(("follow-up", context.resolve("workspace").resource_id,
                         config["configurable"].get("internal_goal_continuation"),
                         config["configurable"].get("followup_kind")))
            yield commit("Built it.")
            yield "done", "Built it."
            return
        seen.append(("reply", json.loads(create_code_folder("Tiny date app"))))
        yield commit("Setting up a code folder.")
        yield "done", "Setting up a code folder."

    service.stream_factory = stream
    receipt = service._start(conversation, {
        "submission_id": str(uuid4()), "text": "Build a tiny date app", "attachment_refs": [],
        "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"},
    }, resume=False, command_id=str(uuid4()))
    first = service.registry.get(receipt["execution_id"])
    assert first.producer_done.wait(10)
    for _ in range(100):
        if len(seen) == 2 and not service.registry.active(conversation):
            break
        __import__("time").sleep(0.05)
    created = seen[0][1]
    binding = list_bindings(conversation).bindings[0]
    assert created["binding_id"] == binding.binding_id
    assert seen[1] == ("follow-up", binding.resource_id, True, "resource")
    notes = [row for row in service.snapshot(conversation)["rows"] if row.get("note") == "continuation"]
    assert [row["blocks"][0]["text"] for row in notes] == ["Continuing in Tiny date app"]


@pytest.mark.parametrize("prompt", [
    "Build me a landing page",
    "Make a 3-slide deck about tides",
    "Create a workflow that summarises my inbox and deliver results in the app only",
])
def test_wording_alone_never_creates_or_binds_anything(creation, monkeypatch, prompt):  # noqa: F811
    from row_bot.application import workspace_setup
    from row_bot.conversation_resources import list_bindings

    service, conversation, root = creation
    monkeypatch.setattr(workspace_setup, "generation_readiness", lambda *_: True)

    def stream(_text, _enabled, _config, *, stop_event):
        yield "done", "An answer without tools."

    service.stream_factory = stream
    receipt = service._start(conversation, {
        "submission_id": str(uuid4()), "text": prompt, "attachment_refs": [],
        "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"},
    }, resume=False, command_id=str(uuid4()))
    assert service.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert list_bindings(conversation).bindings == ()
    assert not (root / "Drafts").exists()


def test_the_model_is_told_when_to_create_and_when_not_to(monkeypatch):
    from row_bot import agent

    token = agent._current_enabled_tool_names_var.set(("conversation_setup", "row_bot_status"))
    try:
        context = agent._agent_runtime_guidance(agent._current_tool_group_names())
    finally:
        agent._current_enabled_tool_names_var.reset(token)
    assert "build, make or write an app" in context
    assert "deck, slides, a presentation" in context
    assert "in the chat or the app only" in context
    assert "Never write a project's files loosely" in context
    assert "suggest_apps" in context
    assert "If they choose Not now, it stays off" in context


def test_cards_and_setup_approvals_are_specialised():
    from row_bot.application.approval_projection import project_approval_context
    from row_bot.application.conversation_traces import specialize_tool_result

    created = specialize_tool_result({"name": "create_code_folder", "content": json.dumps({
        "ok": True, "kind": "resource_created", "resource_kind": "code", "resource_id": "workspace-1",
        "binding_id": "binding-1", "name": "Tiny date app", "display_summary": "Created code folder"})})
    assert (created.kind, created.resource_kind, created.binding_id, created.display_name) == (
        "resource_created", "code", "binding-1", "Tiny date app")
    # A Connect card from a chat before apps joined it still shows (and now opens the app's page).
    connect = specialize_tool_result({"name": "request_connection", "content": json.dumps({
        "ok": True, "kind": "setup_needed", "target": "google", "label": "Google"})})
    assert (connect.kind, connect.setup_target, connect.settings_page) == ("setup_needed", "google", "accounts")
    # Connect a model provider: the card opens its sheet in Settings › Models, under the provider's own name.
    provider = specialize_tool_result({"name": "row_bot_update_setting", "content": json.dumps({
        "ok": True, "kind": "connect_provider", "provider": "codex", "label": "anything"})})
    assert (provider.kind, provider.setup_target, provider.settings_page, provider.display_name) == (
        "setup_needed", "codex", "models", "ChatGPT / Codex")
    assert specialize_tool_result({"name": "row_bot_update_setting", "content": json.dumps({
        "ok": True, "kind": "connect_provider", "provider": "acme", "label": "Acme"})}) is None
    approval = project_approval_context({"tool": "row_bot_update_setting", "label": "Turn on Web Search",
                                         "description": "Row-Bot needs Web Search for this.",
                                         "args": {"setting": "tool_toggle", "value": "web_search:on"},
                                         "setup": {"kind": "tool", "label": "Web Search"}})
    assert approval["setup"] == {"kind": "tool", "label": "Web Search"}
    assert "setup" not in project_approval_context({"tool": "workspace_file_delete", "args": {}})


def test_not_now_on_a_tool_toggle_is_final_for_the_turn(monkeypatch):
    """The model asked again by another route after Not now (B161)."""
    import langgraph.types
    from row_bot.tools import registry
    from row_bot import self_settings
    from row_bot.tools.row_bot_status_tool import _update_setting

    monkeypatch.setattr(self_settings, "resolve_tool_name", lambda name: ("developer", "Developer", []))
    monkeypatch.setattr(registry, "is_enabled", lambda name: False)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: pytest.fail("a declined tool was turned on"))
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: False)
    answer = _update_setting("tool_toggle", "developer:on")
    assert "chose Not now" in answer and "Don't ask again" in answer


@pytest.mark.parametrize(
    ("tool", "page"), [("image_gen", "Settings › Models"), ("web_search", "Settings › Tools")]
)
def test_the_turn_on_card_names_the_page_where_the_tool_is_switched_off(monkeypatch, tool, page):
    import langgraph.types
    from row_bot.tools import registry
    from row_bot import self_settings
    from row_bot.tools.row_bot_status_tool import _update_setting

    requests = []
    monkeypatch.setattr(self_settings, "resolve_tool_name", lambda name: (tool, "The tool", []))
    monkeypatch.setattr(registry, "is_enabled", lambda name: False)
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: requests.append(payload) or False)
    _update_setting("tool_toggle", f"{tool}:on")
    assert requests[0]["description"].endswith(f"turn it off again in {page}.")


@pytest.fixture
def switches(monkeypatch):
    """The tools that are on, changed in memory; the person approves every card."""
    from types import SimpleNamespace

    import langgraph.types
    from row_bot.tools import registry

    on = {"developer", "designer"}
    monkeypatch.setattr(registry, "get_enabled_tools", lambda: [SimpleNamespace(name=name) for name in sorted(on)])
    monkeypatch.setattr(registry, "is_enabled", lambda name: name in on)
    monkeypatch.setattr(registry, "set_enabled", lambda name, value: (on.add if value else on.discard)(name))
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: True)
    return on


NEXT_TURN = "It's ready in your next turn, which Row-Bot starts by itself: end this turn now"
NOT_HERE = "keeps the tools it began with to its end, without Web Search: don't look for that here, and no later message"


def _turn_on_mid_turn(service, conversation, monkeypatch, tool):  # noqa: F811
    """A chat's turn turns *tool* on: every turn's message and tools, what the model heard, and whether a next turn
    was set to start."""
    from row_bot import threads
    from row_bot.application import conversation_followups, workspace_setup
    from row_bot.tools.row_bot_status_tool import _update_setting

    monkeypatch.setattr(workspace_setup, "generation_readiness", lambda *_: True)
    turns: list[tuple[str, list[str]]] = []
    heard: list = []
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: conversation)

    def stream(text, enabled, _config, *, stop_event):
        turns.append((text, list(enabled)))
        if len(turns) == 1:
            heard.append(_update_setting("tool_toggle", f"{tool}:on"))
            heard.append(conversation_followups.pending(conversation) is not None)
        identity = str(uuid4())
        threads.append_checkpoint_messages(conversation, [AIMessage(id=identity, content="Done.")])
        yield "output_binding", {"native_message_id": identity,
                                 "checkpoint_revision": threads.get_latest_checkpoint_revision(conversation)}
        yield "done", "Done."

    service.stream_factory = stream
    receipt = service._start(conversation, {
        "submission_id": str(uuid4()), "text": "What is new today?", "attachment_refs": [],
        "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"},
    }, resume=False, command_id=str(uuid4()))
    assert service.registry.get(receipt["execution_id"]).producer_done.wait(10)
    for _ in range(100):
        if len(turns) == 1 + heard[1] and not service.registry.active(conversation):
            break
        __import__("time").sleep(0.05)
    return turns, *heard


def test_a_tool_turned_on_mid_turn_is_there_in_the_next_turn_which_starts_by_itself(
        creation, switches, monkeypatch):  # noqa: F811
    """The turn's tools were fixed when it began; the person shouldn't have to say "Create it now" (T7)."""
    service, conversation, _ = creation

    turns, heard, continues = _turn_on_mid_turn(service, conversation, monkeypatch, "web_search")

    assert NEXT_TURN in heard and continues
    [(_, before), (prompt, after)] = turns
    assert "web_search" not in before and "web_search" in after
    assert "is now on and ready" in prompt


def test_the_shell_turned_on_in_a_code_chat_isnt_promised_there(creation, switches, monkeypatch):  # noqa: F811
    from row_bot.tools.conversation_setup_tool import create_code_folder

    service, conversation, _ = creation
    with _in(conversation):
        create_code_folder("Tiny date app")

    turns, heard, continues = _turn_on_mid_turn(service, conversation, monkeypatch, "shell")

    assert "for chats without a code folder" in heard and "with the Developer tools instead" in heard
    assert "next turn" not in heard and not continues and len(turns) == 1


@pytest.mark.parametrize("turn", [None, ("chat", True), ("helper", False)],
                         ids=["chat app or background check", "helper started by a chat", "no next turn"])
def test_where_row_bot_starts_no_next_turn_the_tool_isnt_promised_here(switches, monkeypatch, turn):
    from types import SimpleNamespace

    from row_bot.application import conversation_followups
    from row_bot.runtime import executions
    from row_bot.tools.row_bot_status_tool import _update_setting

    running = turn and SimpleNamespace(conversation_id=turn[0], followups=turn[1])
    monkeypatch.setattr(executions, "current_execution", lambda: running)
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: "helper")

    heard = _update_setting("tool_toggle", "web_search:on")

    assert "web_search" in switches
    assert NOT_HERE in heard and "next turn" not in heard
    assert conversation_followups.pending("helper") is None  # Nothing left for a later turn to pick up.


def test_in_a_chat_app_any_message_goes_on_with_the_tool_just_turned_on(switches, monkeypatch):
    """The person has already asked: they needn't ask again."""
    from row_bot import agent
    from row_bot.tools.row_bot_status_tool import _update_setting

    monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"runtime_surface": "channel"})

    heard = _update_setting("tool_toggle", "web_search:on")

    assert "any message from them goes on with this; they needn't ask again" in heard
    assert "without Web Search: don't look for that now" in heard


def test_outside_the_apps_chats_a_new_design_goes_on_in_the_same_turn(creation, monkeypatch):  # noqa: F811
    """It said "Continue in your next reply", but no turn starts by itself there: a run ended with nothing made."""
    from row_bot import agent
    from row_bot.designer.tool import _require_project
    from row_bot.tools.conversation_setup_tool import create_design

    _, conversation, _ = creation
    monkeypatch.setattr(agent, "get_current_thread_id", lambda: conversation)

    result = json.loads(create_design("deck", "Tides deck"))

    assert result["next"] == "It is open now: carry on in it in this turn, with the designer tools."
    assert _require_project().name == "Tides deck"


def test_outside_the_apps_chats_a_new_code_folder_goes_on_with_the_file_tools(creation, monkeypatch):  # noqa: F811
    """The Developer tools come with a chat's code folder only from its next turn."""
    from row_bot import agent
    from row_bot.developer.storage import get_workspace
    from row_bot.tools import conversation_setup_tool, filesystem_tool

    _, conversation, root = creation
    monkeypatch.setattr(agent, "get_current_thread_id", lambda: conversation)
    monkeypatch.setattr(agent, "tool_offered", lambda name, *, parent: parent == "filesystem")

    made = json.loads(conversation_setup_tool.create_code_folder("Tiny date app"))
    again = json.loads(conversation_setup_tool.use_code_folder("Tiny date app"))

    assert made["next"] == ("It is ready now: carry on in this turn with the workspace file tools, only inside "
                            "“Drafts/Tiny date app”.")
    assert again["next"].endswith(made["next"])
    tools = filesystem_tool.FileSystemTool()
    monkeypatch.setattr(tools, "_get_workspace_root", lambda: str(root))
    # Auto, a new chat's level: a new file in the workspace is saved without asking (#1822).
    monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode", lambda: "auto")
    write = next(item for item in tools.as_langchain_tools() if item.name == "workspace_write_file")
    write.invoke({"file_path": "Drafts/Tiny date app/app.py", "text": "print(1)\n"})
    assert (Path(get_workspace(made["resource_id"]).path) / "app.py").read_text(encoding="utf-8") == "print(1)\n"


def test_the_standing_instruction_says_the_same_as_the_new_folders_answer(
        creation, switches, monkeypatch):  # noqa: F811
    """A run read "the work continues by itself in the next step" there, made the folder and stopped (19 Dec)."""
    from row_bot import agent
    from row_bot.tools import row_bot_status_tool

    service, conversation, _ = creation
    read = lambda *_args: agent._agent_runtime_guidance(["conversation_setup"])  # noqa: E731
    outside = read()
    monkeypatch.setattr(row_bot_status_tool, "_update_setting", read)

    _, in_the_app, _ = _turn_on_mid_turn(service, conversation, monkeypatch, "web_search")

    assert "carry on with the work in this same turn" in outside and "continues by itself" not in outside
    assert "the work continues by itself in the next step" in in_the_app and "this same turn" not in in_the_app


def test_a_folder_this_turn_has_no_tools_for_isnt_promised_in_it(creation, monkeypatch):  # noqa: F811
    from row_bot import agent
    from row_bot.tools.conversation_setup_tool import create_code_folder, create_design

    _, conversation, _ = creation
    monkeypatch.setattr(agent, "get_current_thread_id", lambda: conversation)
    monkeypatch.setattr(agent, "tool_offered", lambda name, *, parent: False)

    folder, design = json.loads(create_code_folder("Tiny date app")), json.loads(create_design("deck", "Tides deck"))

    assert "without the Developer tools: don't look for that here" in folder["next"]
    assert "without Designer: don't look for that here" in design["next"]
