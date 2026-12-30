"""Shared conversation/resource composition, with durable confirmed stages.

Domain creation, origin association and binding remain separate owners. This
coordinator never launches generation; an explicit later submit owns that act.
"""
from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict
from typing import Any

from row_bot.application.client_platform import ClientPlatformError
from row_bot.runtime import admissions

# How long a read (the model pill on open and /workspace) reuses a model's readiness. Checking an Ollama model
# connects to Ollama, a second or more each time when it isn't running; a send always checks afresh.
_READINESS_TTL_SECONDS = 10.0
_READINESS_LOCK = threading.Lock()
_READINESS: dict[str, tuple[float, int, Any]] = {}


def _empty_workspace(command: dict, target: str, *, owner_id: str, key: str,
                     authorized_folder: Any, previous: dict | None = None,
                     validate: Any = None) -> tuple[dict, Any | None]:
    """Keep directory recovery evidence inside the existing server admission receipt."""
    from row_bot.developer.client_workspace import (
        EmptyWorkspaceCreationError, EmptyWorkspaceRecovery, create_empty_workspace,
    )
    if authorized_folder is None:
        raise ClientPlatformError("capability_revoked")
    saved = (previous or {}).get("_empty_workspace")
    draft = bool(command["payload"].get("draft_workspace") or (previous or {}).get("draft_workspace"))
    recovery = EmptyWorkspaceRecovery(**saved) if saved else None
    original = str((previous or {}).get("setup_command_id") or command["command_id"])
    name = recovery.folder_name if recovery else command["payload"]["empty_workspace"]["folder_name"]
    result = {**(previous or {}), "command_id": command["command_id"], "setup_command_id": original,
              "status": "admitting", "resource_kind": "workspace", "setup_intent": "create",
              "draft_workspace": draft,
              "_named_by_person": bool((previous or {}).get("_named_by_person") or _named_by_person(command["payload"])),
              "association_required": True, "confirmed_stages": (previous or {}).get("confirmed_stages", []),
              **({"conversation_id": target} if target != "resources" else {})}
    result.pop("code", None)
    admissions.command_progress(owner_id, key, result)

    def confirmed(value: EmptyWorkspaceRecovery) -> None:
        result.update(resource_id=value.resource_id, _empty_workspace=asdict(value),
                      folder_reselection_required=not draft)
        admissions.command_progress(owner_id, key, result)

    try:
        registration = create_empty_workspace(authorized_folder, name, command_id=original,
                                               persist_created=confirmed, recovery=recovery, validate=validate)
    except EmptyWorkspaceCreationError as exc:
        if exc.recovery is None and exc.code != "workspace_creation_unconfirmed":
            raise ClientPlatformError(exc.code) from exc
        result.update(status="partial", code=exc.code,
                      folder_reselection_required=bool(result.get("_empty_workspace")) and not draft)
        admissions.command_progress(owner_id, key, result)
        return result, None
    result.update(resource_id=registration.workspace.resource_id,
                  resource_revision=registration.workspace.revision)
    if "created" not in result["confirmed_stages"]:
        result["confirmed_stages"].append("created")
    return result, registration


def _clone_workspace(command: dict, target: str, *, owner_id: str, key: str,
                     authorized_folder: Any, previous: dict | None = None,
                     validate: Any = None) -> tuple[dict, Any | None]:
    """Persist each clone stage; continuation never repeats uncertain network work."""
    from row_bot.developer.client_clone import (
        CloneCreationError, CloneRecovery, clone_selected_repository, source_name,
    )
    if authorized_folder is None:
        raise ClientPlatformError('capability_revoked')
    saved = (previous or {}).get('_clone_workspace')
    recovery = CloneRecovery(**saved) if saved else None
    original = str((previous or {}).get('setup_command_id') or command['command_id'])
    source = recovery.source if recovery else command['payload']['clone_workspace']['repo_url']
    try:
        source_name(source)
    except CloneCreationError as exc:
        raise ClientPlatformError(exc.code) from exc
    result = {**(previous or {}), 'command_id': command['command_id'],
              'setup_command_id': original, 'status': 'admitting',
              'resource_kind': 'workspace', 'setup_intent': 'create',
              'association_required': True,
              'confirmed_stages': list((previous or {}).get('confirmed_stages', [])),
              **({'conversation_id': target} if target != 'resources' else {})}
    result.pop('code', None)
    admissions.command_progress(owner_id, key, result)

    def persist(value: CloneRecovery) -> None:
        result.update(resource_id=value.empty['resource_id'], _clone_workspace=asdict(value),
                      folder_reselection_required=True)
        if 'created' not in result['confirmed_stages']:
            result['confirmed_stages'].append('created')
        if value.stage == 'cloned' and 'cloned' not in result['confirmed_stages']:
            result['confirmed_stages'].append('cloned')
        admissions.command_progress(owner_id, key, result)

    try:
        registration = clone_selected_repository(
            authorized_folder, source, command_id=original, persist=persist,
            recovery=recovery, validate=validate or (lambda: None))
    except CloneCreationError as exc:
        result.update(status='partial', code=exc.code,
                      folder_reselection_required=bool(result.get('_clone_workspace')))
        admissions.command_progress(owner_id, key, result)
        return result, None
    result.update(resource_id=registration.workspace.resource_id,
                  resource_revision=registration.workspace.revision)
    return result, registration


def clone_gate(target: str, payload: dict) -> None:
    """A clone downloads a repository: a network action, by the conversation's approval level.

    The person asked for it (Add resource, the folder browser, or a clone card the agent showed),
    so Auto and Hands-off let it go ahead; Ask needs the person's confirmation of the download
    (``confirm_network``); Block refuses. Add resource without a conversation starts one at the
    level new conversations start at.
    """
    from row_bot.developer.client_clone import CloneCreationError, source_name
    from row_bot.full_autonomy import new_level
    from row_bot.developer.sandbox import decide_action

    try:  # An address Row-Bot never clones is refused first, at every level.
        source_name(str((payload.get("clone_workspace") or {}).get("repo_url") or ""))
    except CloneCreationError as exc:
        raise ClientPlatformError(exc.code) from exc
    level = new_level()
    if target != "resources":
        from row_bot.threads import _get_thread_approval_mode

        level = _get_thread_approval_mode(target)
    decision = decide_action(level, "run_network", by_person=True)
    if decision.decision == "block":
        raise ClientPlatformError("clone_blocked")
    if decision.requires_approval and payload.get("confirm_network") is not True:
        raise ClientPlatformError("clone_confirmation_required")


def forget_saved_resource(command: dict, target: str, *, validate: Any = None) -> dict:
    """Remove a saved code folder from Open saved, or put it back (``restore``).

    Only the saved-list entry changes (see ``set_workspace_listed``); the
    folder, its files and every conversation using it are untouched.
    Removing an entry already gone, or restoring one already listed, is a
    harmless repeat.
    """
    from row_bot.developer.client_workspace import set_workspace_listed
    payload = command["payload"]
    if target != "resources" or payload.get("kind") != "workspace":
        raise ClientPlatformError("invalid_command")
    try:
        choice = set_workspace_listed(str(payload["resource_id"]), str(payload["expected_resource_revision"]),
                                      listed=payload.get("restore") is True, validate=validate)
    except ClientPlatformError:
        raise
    except ValueError as exc:
        code = str(exc)
        raise ClientPlatformError(code if code in {"resource_revision_conflict", "resource_unavailable",
                                                   "action_denied"} else "invalid_resource") from None
    return {"status": "completed", "resource_id": choice.resource_id, "resource_kind": "workspace",
            "resource_revision": choice.revision}


def resource_choice(kind: str, identity: str, revision: str | None = None) -> dict:
    from row_bot import threads
    if kind == "artifact":
        from row_bot.designer.client_service import read_artifact
        value = read_artifact(identity)
        if value.mode not in {"deck", "document", "landing", "app_mockup", "storyboard"}:
            raise ClientPlatformError("capability_unavailable")
        origin = value.thread_id or value.missing_origin_thread_id
        current_revision = value.updated_at
        available = True
        name = value.name
    else:
        from row_bot.developer.client_workspace import resolve_workspace_open
        from row_bot.developer.storage import get_workspace
        raw = get_workspace(identity)
        if raw is None:
            raise ClientPlatformError("resource_unavailable")
        value = resolve_workspace_open(identity, revision or raw.updated_at)
        origin = value.association.conversation_id
        current_revision, available, name = value.revision, value.available, value.name
    if revision is not None and current_revision != revision:
        raise ClientPlatformError("resource_revision_conflict")
    status = "unassociated" if not origin else "available" if (
        threads._thread_exists(origin) and not threads._thread_write_blocked(origin)) else "repair_required"
    return {"resource_id": identity, "kind": kind, "name": name,
            "revision": current_revision, "available": available,
            "origin_conversation_id": origin or None, "origin_status": status}


def _associate(kind: str, identity: str, conversation: str, revision: str,
               expected_origin: str | None, repair: bool) -> dict:
    from row_bot import threads
    if not threads._thread_exists(conversation) or threads._thread_write_blocked(conversation):
        raise ClientPlatformError("conversation_deleting")
    if kind == "artifact":
        from row_bot.designer.client_service import associate_origin
        associate_origin(identity, conversation, expected_revision=revision,
                         expected_origin=expected_origin, repair=repair)
    else:
        from row_bot.developer.client_workspace import associate_workspace
        associate_workspace(identity, conversation, revision, expected_origin, repair=repair)
    return resource_choice(kind, identity)


def _named_by_person(payload: dict) -> bool:
    """Whether the person typed a name for what they are creating (a design, a new or a draft folder)."""
    typed = [(payload.get("artifact") or payload.get("deck") or {}).get("name"), payload.get("draft_name"),
             (payload.get("empty_workspace") or {}).get("folder_name")]
    return any(str(name or "").strip() for name in typed)


def setup(service: Any, command: dict, target: str, *, owner_id: str, key: str,
          authorized_folder: Any = None, validate: Any = None) -> dict:
    from row_bot import threads
    from row_bot.conversation_resources import bind, list_bindings
    payload = command["payload"]
    continuing = command["type"] == "resource.continue"
    empty_result = None
    if continuing:
        previous = service.receipt(owner_id, str(payload["setup_command_id"]))
        if previous.get("status") not in {"partial", "admitting"} or not previous.get("resource_id"):
            raise ClientPlatformError("invalid_command")
        if (previous.get("conversation_id") or "resources") != target:
            raise ClientPlatformError("action_denied")
        if target != "resources":
            current = service._metadata(target)
            if str(current["client_revision"]) != command["expected_revision"]:
                raise ClientPlatformError("revision_conflict", str(current["client_revision"]))
        if validate:
            validate()
        raw_previous = admissions.receipt(owner_id, str(payload["setup_command_id"])) or {}
        previous["_named_by_person"] = bool(raw_previous.get("_named_by_person"))
        if raw_previous.get('_clone_workspace'):
            previous['_clone_workspace'] = raw_previous['_clone_workspace']
            previous, registration = _clone_workspace(command, target, owner_id=owner_id, key=key,
                authorized_folder=authorized_folder, previous=previous, validate=validate)
            if registration is None:
                return previous
        elif raw_previous.get("_empty_workspace"):
            previous["_empty_workspace"] = raw_previous["_empty_workspace"]
            previous["draft_workspace"] = bool(raw_previous.get("draft_workspace"))
            if previous["draft_workspace"]:
                from row_bot.application.conversation_creation import _draft_parent
                authorized_folder = _draft_parent()
            previous, registration = _empty_workspace(command, target, owner_id=owner_id, key=key,
                authorized_folder=authorized_folder, previous=previous, validate=validate)
            if registration is None:
                return previous
        elif (payload.get("folder_grant") or payload.get("root_folder") is not None
              or not payload.get("expected_resource_revision")):
            raise ClientPlatformError("invalid_command")
        kind, identity = previous["resource_kind"], previous["resource_id"]
        result = {k: v for k, v in previous.items() if k not in {"code", "current_revision"}}
        result.update(command_id=command["command_id"], status="partial")
        intent = previous.get("setup_intent", "create")
        choice = resource_choice(kind, identity, payload.get("expected_resource_revision"))
        conversation = None if target == "resources" else target
        needs_association = bool(previous.get("association_required")) and "associated" not in result.get("confirmed_stages", [])
    else:
        kind, intent = payload["kind"], payload["intent"]
        if kind not in {"artifact", "workspace"}:
            raise ClientPlatformError("invalid_resource")
        if intent == "new_conversation" and (
            kind != "workspace" or target != "resources"
            or not payload.get("resource_id") or not payload.get("expected_resource_revision")
            or any(payload.get(field) is not None for field in ("deck", "artifact", "empty_workspace", "draft_workspace", "clone_workspace", "folder_grant", "expected_origin_id"))
        ):
            raise ClientPlatformError("invalid_command")
        if intent == "add" and target == "resources":
            raise ClientPlatformError("invalid_command")
        if target != "resources":
            current = service._metadata(target)
            if str(current["client_revision"]) != command["expected_revision"]:
                raise ClientPlatformError("revision_conflict", str(current["client_revision"]))
            if kind == "workspace" and intent == "create" and any(
                item.kind == "workspace" for item in list_bindings(target).bindings
            ):
                raise ClientPlatformError("resource_ambiguous")
        identity = payload.get("resource_id")
        created = False
        if intent == "create":
            if identity:
                raise ClientPlatformError("invalid_command")
            if kind == "artifact":
                from row_bot.designer.client_service import ArtifactSetup, DeckSetup, create_artifact, create_deck
                identity = str(uuid.uuid5(uuid.UUID(str(command["command_id"])), "deck"))
                admissions.command_progress(owner_id, key, {
                    "command_id": command["command_id"], "setup_command_id": command["command_id"],
                    "status": "admitting", "resource_id": identity, "resource_kind": kind,
                    "setup_intent": intent, "association_required": True, "confirmed_stages": [],
                    "_named_by_person": _named_by_person(payload),
                    **({"conversation_id": target} if target != "resources" else {}),
                })
                if payload.get("duplicate_of") is not None:
                    from row_bot.designer.client_service import ArtifactError, duplicate_artifact
                    try:
                        duplicate_artifact(identity, payload["duplicate_of"],
                                           expected_revision=payload.get("expected_resource_revision") or "")
                    except ArtifactError as exc:
                        raise ClientPlatformError(exc.code, exc.current_revision) from exc
                elif payload.get("artifact") is not None:
                    if payload.get("deck") is not None or payload.get("folder_grant") is not None:
                        raise ClientPlatformError("invalid_command")
                    create_artifact(identity, ArtifactSetup(**payload["artifact"]))
                else:
                    create_deck(identity, DeckSetup(**(payload.get("deck") or {})))
                created = True
            elif payload.get('clone_workspace') is not None:
                clone_gate(target, payload)
                if validate:
                    validate()
                empty_result, registration = _clone_workspace(command, target, owner_id=owner_id, key=key,
                                                               authorized_folder=authorized_folder, validate=validate)
                if registration is None:
                    return empty_result
                identity, created = registration.workspace.resource_id, registration.created
            elif payload.get("draft_workspace") is True:
                from row_bot.application.conversation_creation import (
                    _draft_parent, code_folder_name, free_folder_name,
                )
                authorized_folder = _draft_parent()
                # Named once, from the request ("Tiny date app", then "Tiny
                # date app 2"); a replay returns this receipt and continuing
                # uses the name saved with the created folder.
                command = {**command, "payload": {**payload, "empty_workspace": {
                    "folder_name": free_folder_name(
                        authorized_folder.path, code_folder_name(payload.get("draft_name") or "")),
                }}}
                empty_result, registration = _empty_workspace(command, target, owner_id=owner_id, key=key,
                                                               authorized_folder=authorized_folder, validate=validate)
                if registration is None:
                    return empty_result
                identity, created = registration.workspace.resource_id, registration.created
            elif payload.get("empty_workspace") is not None:
                if validate:
                    validate()
                empty_result, registration = _empty_workspace(command, target, owner_id=owner_id, key=key,
                                                               authorized_folder=authorized_folder, validate=validate)
                if registration is None:
                    return empty_result
                identity, created = registration.workspace.resource_id, registration.created
            else:
                from row_bot.developer.client_workspace import register_existing_folder
                if authorized_folder is None:
                    raise ClientPlatformError("capability_revoked")
                from row_bot.developer.storage import _workspace_id_for_path, get_workspace
                identity = _workspace_id_for_path(authorized_folder.path)
                is_new = get_workspace(identity) is None
                admissions.command_progress(owner_id, key, {
                    "command_id": command["command_id"], "setup_command_id": command["command_id"],
                    "status": "admitting", "resource_id": identity, "resource_kind": kind,
                    "setup_intent": intent, "association_required": is_new, "confirmed_stages": [],
                    **({"conversation_id": target} if target != "resources" else {}),
                })
                registration = register_existing_folder(authorized_folder)
                identity, created = registration.workspace.resource_id, registration.created
        if not identity:
            raise ClientPlatformError("invalid_command")
        choice = resource_choice(kind, identity, None if intent == "create" else payload.get("expected_resource_revision"))
        result = {"command_id": command["command_id"], "setup_command_id": command["command_id"],
                  "status": "partial", "resource_id": identity, "resource_kind": kind,
                  "resource_revision": choice["revision"], "confirmed_stages": ["created"] if created else [],
                  "_named_by_person": intent == "create" and _named_by_person(payload)}
        if empty_result:
            if '_clone_workspace' in empty_result:
                result.update(_clone_workspace=empty_result['_clone_workspace'],
                              folder_reselection_required=True)
                result['confirmed_stages'] = empty_result['confirmed_stages']
            else:
                result.update(_empty_workspace=empty_result["_empty_workspace"],
                              draft_workspace=bool(empty_result.get("draft_workspace")),
                              folder_reselection_required=not bool(empty_result.get("draft_workspace")))
        conversation = target if target != "resources" else choice["origin_conversation_id"]
        if intent == "new_conversation":
            # An explicit separate history never changes a saved origin, even
            # when that origin is missing or has not yet been associated.
            conversation = None
        needs_association = created or (intent in {"open", "repair", "create"} and choice["origin_status"] == "unassociated") or intent == "repair"
        # Bind-to-current never changes a saved resource's canonical history.
        if intent in {"add", "new_conversation"}:
            needs_association = False
        if choice["origin_status"] == "repair_required" and target == "resources" and intent not in {"repair", "new_conversation"}:
            raise ClientPlatformError("origin_repair_required")
        if intent == "repair":
            if payload.get("expected_origin_id") != choice["origin_conversation_id"]:
                raise ClientPlatformError("resource_revision_conflict")
            if target == "resources":
                conversation = None
        if not choice["available"]:
            raise ClientPlatformError("resource_unavailable")
        result["setup_intent"] = intent
        result["association_required"] = needs_association
    def persist() -> None:
        admissions.command_progress(owner_id, key, result)
    persist()
    try:
        if validate:
            validate()
        if not conversation:
            conversation = str(uuid.uuid5(uuid.UUID(str(result["setup_command_id"])), "conversation"))
            if threads._thread_write_blocked(conversation):
                raise ClientPlatformError("conversation_deleting")
            if not threads._thread_exists(conversation):
                # A name the person typed stays; any other is automatic, so the first message names the chat (U28).
                threads.create_thread(choice["name"], thread_id=conversation, name_source=(
                    threads.THREAD_NAME_SOURCE_MANUAL if result.get("_named_by_person")
                    else threads.THREAD_NAME_SOURCE_AUTO))
        service._metadata(conversation)
        result["conversation_id"] = conversation
        if "conversation" not in result["confirmed_stages"]:
            result["confirmed_stages"].append("conversation")
        persist()
        if needs_association:
            if validate:
                validate()
            choice = _associate(kind, identity, conversation, choice["revision"],
                                payload.get("expected_origin_id"), intent == "repair")
            result["resource_revision"] = choice["revision"]
            if "associated" not in result["confirmed_stages"]:
                result["confirmed_stages"].append("associated")
            persist()
        if validate:
            validate()
        current = list_bindings(conversation)
        if conversation == target and current.revision != command["expected_revision"]:
            raise ClientPlatformError("revision_conflict", current.revision)
        binding_identity, binding_revision = identity, choice["revision"]
        if kind == "workspace" and intent in {"open", "create"} and choice["origin_conversation_id"] == conversation:
            # A legacy project's conversation can execute in its own worktree.
            # Opening its saved history must preserve that accepted relationship.
            metadata = service._metadata(conversation)
            execution_id = metadata.get("developer_workspace_id")
            if metadata.get("project_workspace_id") == identity and execution_id and execution_id != identity:
                existing = next((item for item in current.bindings
                                 if item.kind == "workspace" and item.resource_id == execution_id), None)
                if existing is None:
                    raise ClientPlatformError("resource_binding_revoked")
                from row_bot.conversation_resources import describe
                descriptor = describe(existing)
                if not descriptor.available:
                    raise ClientPlatformError("resource_unavailable")
                binding_identity, binding_revision = execution_id, descriptor.resource_revision
        resources = bind(conversation, kind, binding_identity, expected_revision=current.revision,
                         expected_resource_revision=binding_revision)
        binding = next(item for item in resources.bindings if item.kind == kind and item.resource_id == binding_identity)
        result.update(binding_id=binding.binding_id, revision=resources.revision, status="completed")
        result["folder_reselection_required"] = False
        if "bound" not in result["confirmed_stages"]:
            result["confirmed_stages"].append("bound")
        persist()
        service.projection.publish(conversation, "resource.changed", {"revision": resources.revision})
        return result
    except Exception as exc:
        # A confirmed resource is retained and named in the receipt. No guessed
        # rollback or duplicate creation follows an uncertain later stage.
        result["status"] = "partial"
        code = getattr(exc, "code", str(exc))
        result["code"] = code if code in {"revision_conflict", "resource_revision_conflict", "origin_repair_required",
            "conversation_deleting", "resource_binding_revoked", "capability_revoked", "resource_unavailable",
            "resource_limit", "resource_ambiguous", "action_denied"} else "setup_stage_failed"
        persist()
        return result


def reconcile_setup_receipt(result: dict) -> dict:
    """Recover confirmed resource identity after a process/response boundary.

    Reading a receipt never creates, binds, associates or invokes a provider.
    Missing reserved IDs stay uncertain; only a saved domain record confirms a
    resource survived. Explicit continuation performs remaining stages.
    """
    if result.get("status") not in {"admitting", "partial"} or not result.get("setup_command_id") or not result.get("resource_id"):
        return result
    try:
        choice = resource_choice(result["resource_kind"], result["resource_id"])
    except (ValueError, OSError):
        return result
    stages = list(result.get("confirmed_stages") or [])
    if result.get("status") == "admitting" and result.get("association_required") and "created" not in stages:
        stages.append("created")
    if (result.get("association_required") and result.get("conversation_id")
            and choice["origin_status"] == "available"
            and choice["origin_conversation_id"] == result["conversation_id"] and "associated" not in stages):
        # Domain association may have committed just before progress was saved.
        # The exact durable origin confirms this stage without repeating a write.
        stages.append("associated")
    return {**result, "status": "partial", "resource_revision": choice["revision"],
            "confirmed_stages": stages, "code": result.get("code") or "setup_stage_failed"}


def conversation_controls(identity: str, row: dict) -> dict:
    """The chat's model, mode, agent and approval level, as its turns use them."""
    from row_bot import full_autonomy
    from row_bot.approval_policy import normalize_approval_mode
    from row_bot.models import get_current_model
    from row_bot.providers.selection import model_choice_value, parse_model_ref
    from row_bot.turn_approval import capped_by_agent
    model = model_choice_value(row.get("model_override") or get_current_model())
    level = full_autonomy.cap_for_conversation(identity, normalize_approval_mode(row.get("approval_mode")))
    parsed = parse_model_ref(model)
    return {"model_selection": {"provider_id": parsed[0], "model_ref": model} if parsed else None,
            "runtime_mode": row.get("client_runtime_mode") or "agent", "profile_id": row.get("agent_profile_id") or "",
            # The level its turns run at: Hands-off is Auto where others share it or an editor reached it, and its
            # agent's own level counts when that is stricter.
            "approval_mode": capped_by_agent(level, _agent(row))}


def _agent(row: dict) -> dict | None:
    """The chat's agent (its saved profile), or None when it has none."""
    from row_bot.agent_profiles import get_agent_profile
    chosen = str(row.get("agent_profile_id") or row.get("agent_profile_slug") or "")
    return get_agent_profile(chosen, enabled_only=False) if chosen else None


def conversation_workspace(service: Any, identity: str) -> dict:
    from row_bot import threads
    from row_bot.agent_profiles import list_agent_profiles
    from row_bot.conversation_resources import list_bindings, describe, write_scope
    from row_bot.providers.selection import model_choice_value
    from row_bot.models import get_current_model
    from row_bot.application.conversation_composer import read_conversation_composer
    row = service._metadata(identity)
    from row_bot import full_autonomy
    from row_bot.turn_approval import agents_own
    hands_off_available = full_autonomy.hands_off_available(identity)
    controls = conversation_controls(identity, row)
    model = model_choice_value(row.get("model_override") or get_current_model())
    resources = []
    for binding in list_bindings(identity).bindings:
        if binding.kind not in {"artifact", "workspace"}:
            continue
        descriptor = describe(binding)
        resources.append({"resource_ref": identity + ":" + binding.binding_id, "conversation_revision": str(row["client_revision"]),
                          "binding": asdict(binding), "title": descriptor.title, "resource_revision": descriptor.resource_revision,
                          "available": descriptor.available, "write_scope": write_scope(binding)})
    status = model_status(service, controls, identity)
    # The backup model answers while the chat's own model can't (#140); one being checked answers after it.
    ready = status["state"] in {"ready", "checking"} or bool(status["backup_name"])
    from row_bot.application.context_status import read_usage
    from row_bot.application.reasoning_controls import reasoning_view
    from row_bot.application.conversation_writer import writer_status
    return {"conversation_id": identity, "revision": str(row["client_revision"]), "controls": controls,
            "model_status": status,
            "writer_status": writer_status(identity),
            "context_usage": read_usage(service, identity, controls),
            "reasoning": reasoning_view(identity, model),
            "composer": read_conversation_composer(
                identity,
                context={
                    "skills_override": row.get("skills_override"),
                    "agent_profile_id": str(row.get("agent_profile_id") or ""),
                    "agent_profile_slug": str(row.get("agent_profile_slug") or ""),
                    "client_revision": int(row["client_revision"]),
                },
            ),
            "profiles": _people_facing_profiles(str(row.get("agent_profile_id") or "")),
            "approval": {"full_autonomy_confirmed": full_autonomy.is_confirmed(),
                         "full_autonomy_available": hands_off_available,
                         "agent_level": agents_own(_agent(row)) or None},
            "resources": resources, "actions": [
                {"action": action, "ready": ready, "code": None if ready else "model_configuration_required"}
                for action in ("send", "generate")] + [
                {"action": action, "ready": not threads._thread_write_blocked(identity), "code": None}
                for action in ("create_deck", "bind", "preview") ]}


def _people_facing_profiles(current: str) -> list[dict]:
    """Profiles a person picks for a chat: not the internal helpers (U20).

    Built-in worker/synthesize/verify helpers are grouped "Advanced/Internal"
    for delegation; they stay available there, and a chat already using one
    still lists it.
    """
    from row_bot.agent_profiles import list_agent_profiles

    profiles = []
    for profile in list_agent_profiles(enabled_only=True):
        ui = profile.get("ui_json") if isinstance(profile.get("ui_json"), dict) else {}
        if str(ui.get("group") or "") == "Advanced/Internal" and profile["id"] != current:
            continue
        # One line under the name in the + menu's Agent list.
        description = " ".join(str(profile.get("description") or "").split())
        profiles.append({"id": profile["id"], "label": profile["display_name"],
                         "description": description[:509] + "…" if len(description) > 512 else description})
    return profiles[:256]


def sees_images(model_ref: str) -> bool | None:
    """False when attached images can't be seen here; None when unknown."""
    try:
        from row_bot.vision import vision_model_compatibility
        from row_bot.vision_runtime import get_vision_service

        vision = get_vision_service()
        if not vision.enabled:
            return False
        compatibility = vision_model_compatibility(vision.effective_model(model_ref))
        if compatibility.get("explicit") and not compatibility.get("usable"):
            return False
    except Exception:
        return None
    return None


def vision_endpoint_id(model_ref: str) -> str:
    """The endpoint whose Vision input lets attached images be seen, when Row-Bot can't tell if its model can."""
    try:
        from row_bot.vision_runtime import get_vision_service

        return get_vision_service().unstated_endpoint(model_ref)
    except Exception:
        return ""


def unavailable_reason(model_ref: str, provider_id: str, result: Any, runtime_mode: str) -> tuple[str, str]:
    """A short reason in words and the one fix that helps (decision 10). Monitor's model check and
    /status say the same (W3)."""
    from row_bot.providers.selection import provider_display_label

    chosen = result.chat if runtime_mode == "chat_only" else result.agent
    if chosen.credential_status == "missing":
        if provider_id == "ollama":
            return "Ollama isn't running", "reconnect"
        if provider_id.startswith("custom_openai_"):
            from row_bot.providers.custom import get_custom_endpoint

            if not get_custom_endpoint(provider_id):
                return "Its endpoint was removed", "choose"
        return f"{provider_display_label(provider_id)} isn't connected", "reconnect"
    if runtime_mode != "chat_only" and result.chat.ready:
        return "It can't use tools; switch to Chat only or choose another model", "choose"
    if provider_id.startswith("custom_openai_"):
        from row_bot.providers.custom import custom_probe_for_model
        from row_bot.providers.model_catalog import (
            CUSTOM_ENDPOINT_CHECK_FAILED_REASON,
        )
        from row_bot.providers.selection import parse_model_ref

        model_id = (parse_model_ref(model_ref) or ("", ""))[1]
        probe = custom_probe_for_model(provider_id, model_id)
        # Its chat is ready only once the endpoint's own check answered one. Here the check found no answer in time.
        if not probe:
            return "It took too long to answer Row-Bot's check. Send your message again to try once more", "choose"
        if probe.get("chat_ok") is not True:
            return CUSTOM_ENDPOINT_CHECK_FAILED_REASON.rstrip("."), "choose"
    errors = " ".join(chosen.errors).lower()
    if "context window" in errors:
        return "Its context window is too small", "choose"
    return "It isn't ready right now", "choose"


def waits_for_check(model_ref: str, result: Any) -> bool:
    """A model that isn't ready only because its server's check hasn't run or is running: a message to it is
    taken, and its turn waits for the check (``custom.check_before_first_use``)."""
    from row_bot.providers.custom import awaits_check
    from row_bot.providers.selection import parse_model_ref

    if not awaits_check(*(parse_model_ref(model_ref) or ("", ""))) or result.chat.credential_status == "missing":
        return False
    # A window known to be too small stays so; one not known yet is read by the check.
    return not result.chat.context_window or result.chat.context_window >= result.chat.required_context


def checking_words(model_ref: str) -> str:
    from row_bot.providers.custom import is_being_checked
    from row_bot.providers.model_catalog import CUSTOM_ENDPOINT_NOT_CHECKED_REASON
    from row_bot.providers.selection import parse_model_ref

    if is_being_checked(*(parse_model_ref(model_ref) or ("", ""))):
        return "Row-Bot is checking this model. You can send your message now"
    return CUSTOM_ENDPOINT_NOT_CHECKED_REASON.rstrip(".")


def model_status(service: Any, controls: dict, conversation_id: str = "") -> dict:
    """What the composer's model pill shows: never "Ready" for an unavailable model."""
    selection = controls.get("model_selection")
    if not selection:
        return {"state": "missing", "reason": "No model chosen yet", "fix": "choose",
                "local": False, "execution_location": "unknown", "server_name": "", "sees_images": None,
                "vision_endpoint_id": "", "backup_name": ""}
    model_ref = str(selection.get("model_ref") or "")
    provider_id = str(selection.get("provider_id") or "")
    from row_bot.providers.catalog import is_own_model_server
    from row_bot.providers.resolution import where_a_model_runs

    where, server_name = where_a_model_runs(model_ref)
    base = {"local": is_own_model_server(provider_id), "execution_location": where,
            "server_name": server_name, "sees_images": sees_images(model_ref),
            "vision_endpoint_id": vision_endpoint_id(model_ref), "backup_name": ""}
    if service.readiness_factory is not None:
        ready = bool(service.readiness_factory(controls))
        status = {**base, "state": "ready" if ready else "unavailable",
                  "reason": "" if ready else "It isn't ready right now", "fix": None if ready else "choose"}
    else:
        try:
            result = model_readiness(model_ref)
        except (ValueError, RuntimeError):
            result = None
        runtime_mode = str(controls.get("runtime_mode") or "agent")
        if result is None:
            status = {**base, "state": "unavailable", "reason": "This model can't be used right now", "fix": "choose"}
        elif (result.chat if runtime_mode == "chat_only" else result.agent).ready:
            return {**base, "state": "ready", "reason": "", "fix": None}
        elif waits_for_check(model_ref, result):
            return {**base, "state": "checking", "reason": checking_words(model_ref), "fix": None}
        else:
            reason, fix = unavailable_reason(model_ref, provider_id, result, runtime_mode)
            status = {**base, "state": "unavailable", "reason": reason, "fix": fix}
    if status["state"] == "unavailable":
        backup_ref = answering_backup(service, model_ref, conversation_id)
        if backup_ref:
            from row_bot.providers import backup
            status["backup_name"] = backup.model_name(backup_ref)[:256]
    return status


def answering_backup(service: Any, model_ref: str, conversation_id: str = "", *, fresh: bool = False) -> str:
    """The backup model that answers this chat's turns while ``model_ref`` can't (#140), or "".

    The turn's own rule (``backup.plan``: switched on and chosen, another model, never a cloud backup for
    an incognito chat), and the backup itself ready.
    """
    from row_bot.providers import backup
    from row_bot.providers.selection import parse_model_ref

    chosen = backup.plan({"configurable": {"thread_id": conversation_id, "model_override": model_ref}})
    parsed = parse_model_ref(chosen.backup_ref) if chosen is not None else None
    if not parsed:
        return ""
    controls = {"model_selection": {"provider_id": parsed[0], "model_ref": chosen.backup_ref}, "runtime_mode": "agent"}
    return chosen.backup_ref if _model_ready(service, controls, fresh=fresh) else ""


def generation_readiness(service: Any, controls: dict, conversation_id: str = "") -> bool:
    """Whether a turn can start: its model is ready, or the backup model answers for it (#140). Checked afresh."""
    if _model_ready(service, controls, fresh=True):
        return True
    selection = controls.get("model_selection") or {}
    return bool(selection) and bool(answering_backup(service, str(selection.get("model_ref") or ""), conversation_id,
                                                     fresh=True))


def model_readiness(model_ref: str, *, fresh: bool = False) -> Any:
    """A model's runtime readiness, without refreshing provider tokens or probing its tools.

    A read reuses the answer from the last few seconds, while the saved model catalog is unchanged, so opening
    chats never waits on Ollama again and again; *fresh* (a send) checks again, and reads then reuse its answer.
    """
    from row_bot.application.live_updates import live_updates
    from row_bot.providers.readiness import evaluate_runtime_readiness

    catalog = live_updates.frame()["topics"]["models"]
    if not fresh:
        with _READINESS_LOCK:
            saved = _READINESS.get(model_ref)
        if saved is not None and saved[1] == catalog and time.monotonic() - saved[0] < _READINESS_TTL_SECONDS:
            return saved[2]
    result = evaluate_runtime_readiness(model_ref, refresh_provider_status=False, probe_ollama_tools=False)
    with _READINESS_LOCK:
        if len(_READINESS) >= 64:
            _READINESS.clear()
        _READINESS[model_ref] = (time.monotonic(), catalog, result)
    return result


def forget_model_readiness() -> None:
    """Drop the readiness reads reuse, so the next read checks every model again."""
    with _READINESS_LOCK:
        _READINESS.clear()


def _model_ready(service: Any, controls: dict, *, fresh: bool = False) -> bool:
    if service.readiness_factory is not None:
        return bool(service.readiness_factory(controls))
    if not controls.get("model_selection"):
        return False
    try:
        model_ref = controls["model_selection"]["model_ref"]
        result = model_readiness(model_ref, fresh=fresh)
        return (bool(result.chat.ready if controls["runtime_mode"] == "chat_only" else result.agent.ready)
                or waits_for_check(model_ref, result))
    except (ValueError, RuntimeError):
        return False
