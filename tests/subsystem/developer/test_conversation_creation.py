"""Draft code folders and designs in a conversation, without Git or a provider."""

from __future__ import annotations

from pathlib import Path
from threading import Event, current_thread
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from tests.subsystem.client_protocol.test_protocol_application import service  # noqa: F401

pytestmark = pytest.mark.subsystem


@pytest.fixture
def creation(service, tmp_path, monkeypatch):
    from row_bot import threads
    from row_bot.developer import storage as workspaces
    from row_bot.designer import storage as designs
    from row_bot.tools import registry

    monkeypatch.setattr(workspaces, "DEVELOPER_DIR", tmp_path / "developer")
    monkeypatch.setattr(workspaces, "WORKSPACES_PATH", tmp_path / "developer" / "workspaces.json")
    monkeypatch.setattr(designs, "DESIGNER_DIR", tmp_path / "designer")
    monkeypatch.setattr(designs, "PROJECTS_DIR", tmp_path / "designer" / "projects")
    monkeypatch.setattr(designs, "ASSETS_DIR", tmp_path / "designer" / "assets")
    monkeypatch.setattr(designs, "REFERENCES_DIR", tmp_path / "designer" / "references")
    monkeypatch.setattr(registry, "is_enabled", lambda name: name in {"developer", "designer"})
    root = tmp_path / "configured-workspace"
    root.mkdir()
    settings = registry.get_tool_config
    monkeypatch.setattr(registry, "get_tool_config", lambda tool, key, default=None: str(root)
                        if (tool, key) == ("filesystem", "workspace_root") else settings(tool, key, default))
    conversation = threads.create_thread("New conversation")
    return service, conversation, root


def _draft(service, conversation):
    identity = str(uuid4())
    result = service.execute(owner_id="fixture", idempotency_key=identity, command={
        "type": "resource.setup", "command_id": identity,
        "expected_revision": str(service._metadata(conversation)["client_revision"]),
        "payload": {"kind": "workspace", "intent": "create", "draft_workspace": True},
    }, target=conversation)
    assert result["status"] == "completed"
    return result


def test_media_requests_expose_only_one_generation_family():
    from row_bot.application.conversation_creation import media_tool_selection

    enabled = ["designer", "image_gen", "video_gen", "developer"]
    assert media_tool_selection("Generate an image of a cat", enabled, has_design=True) == [
        "image_gen", "developer",
    ]
    assert media_tool_selection("Generate a video for this deck", enabled, has_design=True) == [
        "designer", "developer",
    ]
    assert media_tool_selection("Create images for the slides", enabled, has_design=True) == [
        "designer", "developer",
    ]
    assert media_tool_selection("Edit the cover page", enabled, has_design=True) == enabled


def test_a_media_request_names_only_the_media_family_it_leaves_out():
    """WP A5: the groups a media request leaves out of its turn (still bound; refused when called)."""
    from row_bot.application.conversation_creation import media_left_out
    from row_bot.integrations.scope import with_tools_left_out

    enabled = ["designer", "image_gen", "video_gen", "filesystem"]
    # With no design here there are no Designer tools to leave out: saying so kept it from starting one (N14).
    assert media_left_out("Design a poster with a picture of a cat", enabled, has_design=False) == ["video_gen"]
    assert media_left_out("Make a short video clip", enabled, has_design=False) == []
    assert media_left_out("Generate an image of a cat", enabled, has_design=True) == ["designer", "video_gen"]
    assert media_left_out("Edit the cover page", enabled, has_design=True) == []
    narrowed = with_tools_left_out({"exclude_servers": ["Notion"], "exclude_tools": ["gmail"], "focus": [],
                                    "skills": []}, ["video_gen"])
    assert narrowed["exclude_tools"] == ["gmail", "video_gen"] and narrowed["exclude_servers"] == ["Notion"]
    assert with_tools_left_out(None, []) is None  # nothing to narrow


def test_second_workspace_is_rejected_before_creating_an_orphan(creation):
    from row_bot.application.conversation_creation import _draft_parent
    from row_bot.application.client_platform import ClientPlatformError

    service, conversation, root = creation
    _draft(service, conversation)
    before = tuple((root / "Drafts").iterdir())
    command_id = str(uuid4())
    with pytest.raises(ClientPlatformError, match="resource_ambiguous"):
        service.execute(owner_id="fixture", idempotency_key=command_id,
                        command={"type": "resource.setup", "command_id": command_id,
                                 "expected_revision": str(service._metadata(conversation)["client_revision"]),
                                 "payload": {"kind": "workspace", "intent": "create",
                                             "empty_workspace": {"folder_name": "extra"}}},
                        target=conversation, authorized_folder=_draft_parent())
    assert tuple((root / "Drafts").iterdir()) == before


def test_context_fallback_creates_default_draft_without_native_folder_grant(creation):
    from row_bot.api.v1.schemas import ResourceSetupPayload
    from row_bot.conversation_resources import list_bindings
    from row_bot.developer.storage import get_workspace

    service, conversation, root = creation
    identity = str(uuid4())
    payload = ResourceSetupPayload.model_validate_json('''{"kind":"workspace","intent":"create","draft_workspace":true}''')
    command = {
        "type": "resource.setup", "command_id": identity,
        "expected_revision": str(service._metadata(conversation)["client_revision"]),
        "payload": payload.model_dump(mode="json"),
    }
    result = service.execute(owner_id="fixture", idempotency_key=identity,
                             command=command, target=conversation)
    assert result["status"] == "completed"
    workspace = get_workspace(list_bindings(conversation).bindings[0].resource_id)
    assert workspace is not None and Path(workspace.path).parent == root / "Drafts"


def _named_draft(service, conversation, name=None, *, identity=None):
    identity = identity or str(uuid4())
    payload = {"kind": "workspace", "intent": "create", "draft_workspace": True}
    if name is not None:
        payload["draft_name"] = name
    return service.execute(owner_id="fixture", idempotency_key=identity, command={
        "type": "resource.setup", "command_id": identity,
        "expected_revision": str(service._metadata(conversation)["client_revision"]),
        "payload": payload,
    }, target=conversation)


def _bound_workspace(conversation):
    from row_bot.conversation_resources import list_bindings
    from row_bot.developer.storage import get_workspace

    return get_workspace(list_bindings(conversation).bindings[0].resource_id)


def test_a_draft_is_named_from_the_request_and_a_taken_name_gets_a_number(creation):
    from row_bot import threads

    service, conversation, root = creation
    assert _named_draft(service, conversation, "Tiny date app")["status"] == "completed"
    workspace = _bound_workspace(conversation)
    assert Path(workspace.path) == root / "Drafts" / "Tiny date app"
    assert workspace.name == "Tiny date app"
    other = threads.create_thread("Other conversation")
    assert _named_draft(service, other, "Tiny date app")["status"] == "completed"
    assert _bound_workspace(other).name == "Tiny date app 2"
    assert sorted(path.name for path in (root / "Drafts").iterdir()) == ["Tiny date app", "Tiny date app 2"]


def test_a_draft_without_a_name_is_a_readable_code_folder(creation):
    from row_bot import threads

    service, conversation, root = creation
    _named_draft(service, conversation)
    _named_draft(service, threads.create_thread("Second"))
    _named_draft(service, threads.create_thread("Third"), "  CON  ")
    assert sorted(path.name for path in (root / "Drafts").iterdir()) == [
        "Code folder", "Code folder 2", "Code folder 3"]


def test_a_draft_name_becomes_a_portable_folder_name(creation):
    service, conversation, root = creation
    _named_draft(service, conversation, '  Tiny/date:\tapp?  ')
    assert [path.name for path in (root / "Drafts").iterdir()] == ["Tiny date app"]


def test_a_saved_but_missing_folder_name_is_not_reused(creation):
    from row_bot import threads
    import shutil

    service, conversation, root = creation
    _named_draft(service, conversation, "Tiny date app")
    # The folder was removed by hand but is still saved: a new draft must not
    # collide with that saved identity.
    shutil.rmtree(root / "Drafts" / "Tiny date app")
    other = threads.create_thread("Other conversation")
    assert _named_draft(service, other, "Tiny date app")["status"] == "completed"
    assert _bound_workspace(other).name == "Tiny date app 2"


def test_a_draft_retry_keeps_the_first_name(creation, monkeypatch):
    from row_bot import conversation_resources
    from row_bot.application import workspace_setup  # noqa: F401

    service, conversation, root = creation
    identity = str(uuid4())
    command = {"type": "resource.setup", "command_id": identity,
               "expected_revision": str(service._metadata(conversation)["client_revision"]),
               "payload": {"kind": "workspace", "intent": "create", "draft_workspace": True,
                           "draft_name": "Tiny date app"}}
    first = service.execute(owner_id="fixture", idempotency_key=identity, command=command, target=conversation)
    assert first["status"] == "completed"
    # The same request again replays its receipt: no second folder.
    assert service.execute(owner_id="fixture", idempotency_key=identity, command=command,
                           target=conversation) == first
    assert [path.name for path in (root / "Drafts").iterdir()] == ["Tiny date app"]

    from row_bot import threads
    other = threads.create_thread("Other conversation")
    real_bind = conversation_resources.bind
    calls = []

    def fail_once(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise conversation_resources.ResourceError("resource_limit")
        return real_bind(*args, **kwargs)

    monkeypatch.setattr(conversation_resources, "bind", fail_once)
    partial = _named_draft(service, other, "Tiny date app", identity=str(uuid4()))
    assert partial["status"] == "partial" and partial["resource_id"]
    assert (root / "Drafts" / "Tiny date app 2").is_dir()
    # Continuing names nothing again, even though "Tiny date app 2" is now
    # taken on disk by this very request.
    continuation = str(uuid4())
    result = service.execute(owner_id="fixture", idempotency_key=continuation, command={
        "type": "resource.continue", "command_id": continuation,
        "expected_revision": str(service._metadata(other)["client_revision"]),
        "payload": {"setup_command_id": partial["setup_command_id"],
                    "expected_resource_revision": partial["resource_revision"]},
    }, target=other)
    assert result["status"] == "completed"
    assert _bound_workspace(other).name == "Tiny date app 2"
    assert sorted(path.name for path in (root / "Drafts").iterdir()) == ["Tiny date app", "Tiny date app 2"]


@pytest.mark.parametrize("payload", [
    {"kind": "workspace", "intent": "create", "draft_name": "Tiny date app"},
    {"kind": "workspace", "intent": "create", "draft_workspace": True, "draft_name": "x" * 121},
    {"kind": "workspace", "intent": "create", "draft_workspace": True, "draft_name": ""},
    {"kind": "workspace", "intent": "create", "folder_grant": "grant", "draft_name": "Tiny date app",
     "empty_workspace": {"folder_name": "Tiny date app"}},
])
def test_a_draft_name_is_only_for_a_new_draft(payload):
    from pydantic import ValidationError
    from row_bot.api.v1.schemas import Command

    with pytest.raises(ValidationError):
        Command.model_validate({"command_id": uuid4(), "client_session_id": uuid4(),
                                "type": "resource.setup", "expected_revision": "0", "payload": payload})


def test_a_command_without_a_draft_name_keeps_its_stored_shape():
    from row_bot.api.v1.schemas import Command

    command = Command.model_validate({
        "command_id": uuid4(), "client_session_id": uuid4(), "type": "resource.setup",
        "expected_revision": "0", "payload": {"kind": "workspace", "intent": "create", "draft_workspace": True}})
    assert "draft_name" not in command.payload
    named = Command.model_validate({
        "command_id": uuid4(), "client_session_id": uuid4(), "type": "resource.setup",
        "expected_revision": "0", "payload": {"kind": "workspace", "intent": "create", "draft_workspace": True,
                                              "draft_name": "Tiny date app"}})
    assert named.payload["draft_name"] == "Tiny date app"


def test_two_chat_writers_queue_and_cancel_without_releasing_owner(creation):
    from row_bot.application.conversation_writer import hold_folder, writer_run
    from row_bot.agent_runs import get_agent_write_lock

    _, conversation, _ = creation
    owner_entered, owner_release, waiter_started, waiter_entered = (Event() for _ in range(4))
    workspace_id = "synthetic-shared-checkout"

    def owner():
        with writer_run(conversation, workspace_id, str(uuid4()), Event()) as run_id:
            assert hold_folder(run_id)
            owner_entered.set()
            assert owner_release.wait(5)
            assert get_agent_write_lock(f"developer:{workspace_id}")["run_id"] == run_id

    def waiter(cancel: Event):
        waiter_started.set()
        with writer_run(conversation, workspace_id, str(uuid4()), cancel) as run_id:
            hold_folder(run_id)
            waiter_entered.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(owner)
        assert owner_entered.wait(5)
        cancel = Event()
        second = pool.submit(waiter, cancel)
        assert waiter_started.wait(5)
        assert not waiter_entered.is_set()
        cancel.set()
        with pytest.raises(RuntimeError, match="checkout_writer_cancelled"):
            second.result(timeout=5)
        assert get_agent_write_lock(f"developer:{workspace_id}") is not None
        owner_release.set()
        first.result(timeout=5)
    assert get_agent_write_lock(f"developer:{workspace_id}") is None


def test_a_turn_takes_the_folder_when_a_tool_first_uses_it_and_keeps_it_to_its_end(creation, monkeypatch):
    from row_bot import agent
    from row_bot.agent_runs import get_agent_write_lock
    from row_bot.application.conversation_writer import require_execution_writer, waiting_for_folder, writer_run

    _, conversation, _ = creation
    folder, key = "synthetic-shared-checkout", "developer:synthetic-shared-checkout"
    said, waits, entered = [], Event(), Event()
    using = {}
    monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"agent_run_id": using[current_thread().name]})

    def heard(status, _run):
        said.append(status)
        if status == "queued":
            waits.set()

    def other():
        with writer_run("other-chat", folder, str(uuid4()), Event(), heard) as run_id:
            using[current_thread().name] = run_id
            entered.set()  # It runs beside the first chat until it needs the folder itself.
            require_execution_writer(folder)
            return get_agent_write_lock(key)["run_id"] == run_id

    with ThreadPoolExecutor(max_workers=1) as pool:
        with writer_run(conversation, folder, str(uuid4()), Event()) as first:
            using[current_thread().name] = first
            assert get_agent_write_lock(key) is None
            require_execution_writer(folder, write=False)  # What it read stays as it was: a read takes it too.
            assert get_agent_write_lock(key)["run_id"] == first
            second = pool.submit(other)
            assert entered.wait(5) and waits.wait(5)
            assert waiting_for_folder() == {"other-chat"} and not second.done()
        assert second.result(timeout=5)
    assert said == ["running", "queued", "running", "completed"]
    assert get_agent_write_lock(key) is None and not waiting_for_folder()


def test_writer_run_records_real_completion_state(creation):
    from row_bot.application.conversation_writer import writer_run, writer_status
    from row_bot.agent_runs import get_agent_run

    _, conversation, _ = creation
    with writer_run(conversation, "synthetic-workspace", str(uuid4()), Event(),
                    final_status=lambda: "waiting_approval") as run_id:
        assert writer_status(conversation) == "running"
    assert get_agent_run(run_id)["status"] == "waiting_approval"
    assert writer_status(conversation) == "waiting_approval"


def test_child_mutation_requires_its_own_writer_lease(creation, monkeypatch):
    from row_bot.application.conversation_writer import require_execution_writer
    from row_bot import agent

    monkeypatch.setattr(agent, "get_active_runtime_context",
                        lambda: {"agent_run_id": "synthetic-child"})
    require_execution_writer("synthetic-workspace", write=False)
    with pytest.raises(ValueError, match="checkout_writer_unavailable"):
        require_execution_writer("synthetic-workspace")


def test_full_replacement_requires_current_file_hash_inside_captured_run(creation, monkeypatch):
    from row_bot.application.conversation_writer import writer_run
    from row_bot.conversation_resources import execution_context, list_bindings
    from row_bot.developer.edits import write_file_to_workspace
    from row_bot.developer.storage import get_workspace
    from row_bot import agent
    import hashlib

    service, conversation, _ = creation
    _draft(service, conversation)
    workspace_id = list_bindings(conversation).bindings[0].resource_id
    path = Path(get_workspace(workspace_id).path) / "index.html"
    with writer_run(conversation, workspace_id, str(uuid4()), Event()) as run_id:
        monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"agent_run_id": run_id})
        with execution_context(conversation):
            write_file_to_workspace(workspace_id=workspace_id, thread_id=conversation,
                                    path="index.html", content="one", approval_mode="auto")
            with pytest.raises(ValueError, match="file_revision_conflict"):
                write_file_to_workspace(workspace_id=workspace_id, thread_id=conversation,
                                        path="index.html", content="two", approval_mode="auto")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            write_file_to_workspace(workspace_id=workspace_id, thread_id=conversation,
                                    path="index.html", content="two", approval_mode="auto",
                                    expected_sha256=digest)
    assert path.read_text(encoding="utf-8") == "two"


def test_generated_media_import_is_scoped_logged_and_reversible(creation, monkeypatch, tmp_path):
    from row_bot.application.attachments import register_attachment
    from row_bot.application.conversation_writer import writer_run
    from row_bot.conversation_resources import execution_context, list_bindings
    from row_bot.developer import change_ledger
    from row_bot.developer.edits import import_conversation_media, revert_change_set
    from row_bot.developer.storage import get_workspace
    from row_bot import agent

    service, conversation, _ = creation
    _draft(service, conversation)
    workspace_id = list_bindings(conversation).bindings[0].resource_id
    root = Path(get_workspace(workspace_id).path)
    monkeypatch.setattr(change_ledger, "DEVELOPER_DIR", tmp_path / "ledger")
    monkeypatch.setattr(change_ledger, "LEDGER_PATH", tmp_path / "ledger" / "changes.json")
    media = register_attachment(conversation, "synthetic.png", b"\x89PNG\r\n\x1a\nfixture")
    reference = media["attachment_ref"]
    with writer_run(conversation, workspace_id, str(uuid4()), Event()) as run_id:
        monkeypatch.setattr(agent, "get_active_runtime_context", lambda: {"agent_run_id": run_id})
        with execution_context(conversation):
            with pytest.raises(ValueError, match="media_scope_conflict"):
                import_conversation_media(workspace_id=workspace_id, thread_id=conversation,
                                          media_ref="other:" + reference, path="image.png",
                                          approval_mode="auto")
            change, _ = import_conversation_media(workspace_id=workspace_id,
                                                   thread_id=conversation, media_ref=reference,
                                                   path="image.png", approval_mode="auto")
            assert change and change.files[0].binary
            repeat, _ = import_conversation_media(workspace_id=workspace_id,
                                                   thread_id=conversation, media_ref=reference,
                                                   path="image.png", approval_mode="auto")
            assert repeat is None
            (root / "existing.png").write_bytes(b"different")
            with pytest.raises(ValueError, match="media_destination_conflict"):
                import_conversation_media(workspace_id=workspace_id, thread_id=conversation,
                                          media_ref=reference, path="existing.png", approval_mode="auto")
    assert (root / "image.png").read_bytes().startswith(b"\x89PNG")
    assert change is not None
    assert "Reverted" in revert_change_set(workspace_id, change.id)
    assert not (root / "image.png").exists()


def _pin_workspace(monkeypatch, root: Path) -> None:
    """Make *root* the workspace Save to workspace writes to, the way ``data_paths.workspace_folder`` reads it:
    the folder chosen in Settings, which wins over the default (``ROW_BOT_WORKSPACE``) whenever it exists."""
    from row_bot.tools import registry

    root.mkdir(parents=True, exist_ok=True)
    read = registry.get_tool_config
    monkeypatch.setattr(registry, "get_tool_config", lambda tool, key, default=None: (
        str(root) if (tool, key) == ("filesystem", "workspace_root") else read(tool, key, default)))


def test_save_to_workspace_keeps_any_files_own_name_is_scoped_idempotent_and_outlives_its_chat(creation,
                                                                                               monkeypatch):
    from row_bot.application.attachments import register_attachment
    from row_bot.application.conversation_media_copy import save_output

    service, conversation, root = creation
    _pin_workspace(monkeypatch, root)
    film = register_attachment(conversation, "Birthday montage.mp4", b"\x00\x00\x00\x18ftypmp42" + b"1" * 32,
                               role="draft", output_id="vid-0001", version=1)
    second = register_attachment(conversation, "Birthday montage.mp4", b"\x00\x00\x00\x18ftypmp42" + b"2" * 32,
                                 role="final", output_id="vid-0001", version=2)
    budget = register_attachment(conversation, "Q3 budget £480 café.pdf", b"%PDF-1.4 budget")
    with pytest.raises(ValueError, match="media_scope_conflict"):
        save_output(conversation, "other:" + film["attachment_ref"])

    # Its own name, never a "vN" pasted in, in the folder the Outputs pane names; £ and accents stay.
    assert save_output(conversation, second["attachment_ref"]) == "Saved outputs/Birthday montage.mp4"
    assert save_output(conversation, budget["attachment_ref"]) == "Saved outputs/Q3 budget £480 café.pdf"
    assert (root / "Saved outputs" / "Q3 budget £480 café.pdf").read_bytes() == b"%PDF-1.4 budget"
    # The same file again is the same copy; another version under the same name is kept beside it.
    assert save_output(conversation, second["attachment_ref"]) == "Saved outputs/Birthday montage.mp4"
    assert save_output(conversation, film["attachment_ref"]) == "Saved outputs/Birthday montage-2.mp4"
    assert (root / "Saved outputs" / "Birthday montage.mp4").read_bytes().endswith(b"2" * 32)
    assert (root / "Saved outputs" / "Birthday montage-2.mp4").read_bytes().endswith(b"1" * 32)
    _draft(service, conversation)
    from row_bot.thread_cleanup import delete_thread
    assert delete_thread(conversation).deleted is True
    assert (root / "Saved outputs" / "Birthday montage.mp4").exists()


def test_explicit_output_save_rejects_code_folder_without_creating_destination(creation, monkeypatch):
    from row_bot.application.attachments import register_attachment
    from row_bot.application.conversation_media_copy import save_output
    from row_bot.developer.state import DeveloperWorkspace
    from row_bot.developer.storage import save_workspace

    _, conversation, root = creation
    _pin_workspace(monkeypatch, root)
    output = register_attachment(conversation, "generated-image.png", b"\x89PNG\r\n\x1a\nfixture")
    save_workspace(DeveloperWorkspace(id="root", name="root", path=str(root)))
    with pytest.raises(ValueError, match="media_destination_is_code_folder"):
        save_output(conversation, output["attachment_ref"])
    assert not (root / "Saved outputs").exists()


def test_media_save_command_returns_a_replayable_receipt(creation, monkeypatch):
    from row_bot.api.v1.schemas import MediaSavePayload
    from row_bot.application.attachments import register_attachment

    service, conversation, root = creation
    _pin_workspace(monkeypatch, root)
    output = register_attachment(conversation, "generated-image.png", b"\x89PNG\r\n\x1a\nfixture")
    payload = MediaSavePayload.model_validate({"media_ref": output["attachment_ref"]})
    identity = str(uuid4())
    command = {"type": "media.save", "command_id": identity,
               "expected_revision": str(service._metadata(conversation)["client_revision"]),
               "payload": payload.model_dump(mode="json")}
    result = service.execute(owner_id="fixture", idempotency_key=identity,
                             command=command, target=conversation)
    assert result["status"] == "completed"
    assert result["saved_name"] == "Saved outputs/generated-image.png"
    assert (root / result["saved_name"]).is_file()
    assert service.execute(owner_id="fixture", idempotency_key=identity,
                           command=command, target=conversation) == result


FIRST_MESSAGE = "Sketch four beds and a shed"


def _set_up(service, payload, *, kind="resource.setup", target="resources", revision="0", **options):
    """What New design and New code folder send: without a chat, setting up makes one."""
    identity = str(uuid4())
    return service.execute(owner_id="fixture", idempotency_key=identity, command={
        "type": kind, "command_id": identity, "expected_revision": revision, "payload": payload,
    }, target=target, **options)


def _name_after_first_message(service, conversation):
    from row_bot.application.conversation_naming import name_first_message

    name_first_message(conversation, FIRST_MESSAGE)
    return service._metadata(conversation)["name"]


@pytest.mark.parametrize("payload, name", [
    ({"kind": "artifact", "artifact": {"mode": "document", "name": "Allotment plan"}}, "Allotment plan"),
    ({"kind": "artifact", "deck": {"name": "Allotment plan"}}, "Allotment plan"),
    ({"kind": "workspace", "draft_workspace": True, "draft_name": "Tiny date app"}, "Tiny date app"),
    ({"kind": "workspace", "empty_workspace": {"folder_name": "tiny-date-app"}}, "tiny-date-app"),
    # Nothing typed: the chat is named automatically, as before.
    ({"kind": "artifact", "artifact": {"mode": "document", "name": "  "}}, FIRST_MESSAGE),
    ({"kind": "artifact", "deck": {}}, FIRST_MESSAGE),
    ({"kind": "workspace", "draft_workspace": True}, FIRST_MESSAGE),
], ids=["design", "deck", "draft folder", "new folder", "blank design", "unnamed deck", "unnamed draft"])
def test_a_name_the_person_typed_for_a_new_thing_stays_its_chats_name(creation, payload, name):
    """U28: a design named "Allotment plan" named its chat, and the first message renamed the chat."""
    from row_bot.application.conversation_creation import _draft_parent

    service, _, _ = creation
    result = _set_up(service, {**payload, "intent": "create"},
                     authorized_folder=_draft_parent() if "empty_workspace" in payload else None)
    assert result["status"] == "completed"
    assert not [key for key in result if key.startswith("_")]
    assert _name_after_first_message(service, result["conversation_id"]) == name


def test_a_saved_design_opened_in_a_new_chat_is_named_automatically(creation):
    from row_bot.designer.client_service import ArtifactSetup, create_artifact

    service, _, _ = creation
    design = create_artifact(str(uuid4()), ArtifactSetup(mode="document", name="Allotment plan"))
    result = _set_up(service, {"kind": "artifact", "intent": "open", "resource_id": design.id,
                               "expected_resource_revision": design.updated_at})
    assert result["status"] == "completed"
    assert _name_after_first_message(service, result["conversation_id"]) == FIRST_MESSAGE


@pytest.mark.parametrize("payload, name", [
    ({"kind": "artifact", "artifact": {"mode": "document", "name": "Allotment plan"}}, "Allotment plan"),
    ({"kind": "workspace", "draft_workspace": True, "draft_name": "Tiny date app"}, "Tiny date app"),
    ({"kind": "artifact", "artifact": {"mode": "document"}}, FIRST_MESSAGE),
], ids=["design", "draft folder", "blank design"])
def test_a_typed_name_stays_when_setting_up_stopped_before_the_chat_and_continues(creation, monkeypatch, payload, name):
    from row_bot import threads

    service, _, _ = creation
    with monkeypatch.context() as patch:
        patch.setattr(threads, "create_thread", lambda *_args, **_options: 1 / 0)
        partial = _set_up(service, {**payload, "intent": "create"})
    assert partial["status"] == "partial" and "conversation_id" not in partial
    result = _set_up(service, {"setup_command_id": partial["setup_command_id"],
                               "expected_resource_revision": partial["resource_revision"]}, kind="resource.continue")
    assert result["status"] == "completed"
    assert not [key for key in result if key.startswith("_")]
    assert _name_after_first_message(service, result["conversation_id"]) == name
