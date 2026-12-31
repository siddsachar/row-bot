"""Voice presentation callbacks through normal conversation command admission."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from row_bot.runtime.executions import ExecutionHandle

from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
import json
import logging
from typing import Any
from uuid import UUID, uuid5

from row_bot.application.client_platform import _COMMAND_LOCK
from row_bot.log_redaction import what_failed
from row_bot.runtime import admissions
from row_bot.voice.client_transport import DictationError, DictationOwner, TalkSpeechSource

logger = logging.getLogger(__name__)


class ClientVoiceAdmission:
    def __init__(self, service: Any) -> None:
        self.service = service

    def _policy(self, owner: DictationOwner, context: dict) -> dict:
        from row_bot.application.profile_controls import freeze_profile
        from row_bot.application.reasoning_controls import freeze_reasoning
        from row_bot.approval_policy import normalize_approval_mode
        from row_bot.providers.selection import model_choice_value, parse_model_ref
        row = self.service._metadata(owner.conversation_id)
        selection = context["model_selection"]
        parsed = parse_model_ref(selection["model_ref"])
        if parsed and parsed[0] != selection["provider_id"]:
            raise DictationError("model_selection_mismatch")
        policy = {"model_override": model_choice_value(selection["model_ref"], provider_id=selection["provider_id"]),
            "runtime_surface": "normal_chat", "runtime_mode": row.get("client_runtime_mode") or "agent",
            "approval_mode": normalize_approval_mode(row.get("approval_mode")),
            "agent_profile_id": row.get("agent_profile_id") or ""}
        freeze_profile(policy)
        freeze_reasoning(policy, owner.conversation_id)
        return policy

    def prepare_context(self, owner: DictationOwner, context: dict, validate: Callable[[], None]) -> dict:
        """Capture private policy once; wire input cannot supply frozen controls."""
        with _COMMAND_LOCK:
            result = {key: deepcopy(context[key]) for key in ("conversation_revision", "model_selection", "write_targets")}
            # A hand edit just saved can be newer than what the page read: Talk starts with the design as it is.
            # A code folder's version moves with where and how it runs, so that one has to be as it was shown.
            self.validate_context(owner, result, validate, refresh_designs=True)
            policy = self._policy(owner, result)
            result["_policy"] = policy
            result["_policy_digest"] = admissions.keyed_digest(policy)
            self.validate_context(owner, result, validate)
            return result

    def validate_context(self, owner: DictationOwner, context: dict, validate: Callable[[], None], *,
                         refresh_resources: bool = False, refresh_designs: bool = False) -> None:
        validate()
        if owner.server_epoch != self.service.server_epoch:
            raise DictationError("voice_session_expired")
        row = self.service._metadata(owner.conversation_id)
        if admissions.deletion_state(owner.conversation_id) != "active":
            raise DictationError("conversation_deleting")
        if str(row["client_revision"]) != context.get("conversation_revision"):
            raise DictationError("revision_conflict")
        from row_bot.conversation_resources import list_bindings, describe
        bindings = list_bindings(owner.conversation_id).bindings
        seen = set()
        for target in context.get("write_targets", []):
            binding = next((item for item in bindings if item.binding_id == target["binding_id"]), None)
            if (binding is None or binding.kind in seen or binding.kind != target["kind"] or
                    binding.resource_id != target["resource_id"] or binding.revision != target["binding_revision"]):
                raise DictationError("resource_binding_revoked")
            descriptor = describe(binding)
            if not descriptor.available:
                raise DictationError("resource_unavailable")
            refresh = refresh_resources or (refresh_designs and binding.kind == "artifact")
            if not refresh and descriptor.resource_revision != target["resource_revision"]:
                raise DictationError("resource_revision_conflict")
            if refresh:
                target["resource_revision"] = descriptor.resource_revision
            seen.add(binding.kind)
        if context.get("_policy_digest") is not None:
            if (admissions.keyed_digest(context.get("_policy")) != context["_policy_digest"]
                    or admissions.keyed_digest(self._policy(owner, context)) != context["_policy_digest"]):
                raise DictationError("voice_policy_changed")
        validate()

    def _context(self, owner: DictationOwner) -> dict:
        transport = self.service.dictation
        with transport.coordinator._dictation_lock:
            lease = transport.coordinator._dictation_lease
            if lease is None or lease.owner != owner or lease.revoked or lease.chat_context is None:
                raise DictationError("voice_session_expired")
            return deepcopy(lease.chat_context)

    def active(self, owner: DictationOwner) -> ExecutionHandle | None:
        return next((handle for handle in self.service.registry.active(owner.conversation_id)
                     if handle.domain == "conversation"), None)

    def _command(self, owner: DictationOwner, event_id: str, kind: str, payload: dict,
                 revision: str, validate: Callable[[], None], *, frozen_context: dict | None = None) -> dict:
        identity = str(uuid5(UUID(event_id), owner.client_session_id + ":" + owner.conversation_id + ":" + kind))
        return self.service.execute(owner_id=self.service.instance_id, idempotency_key=identity,
            command={"command_id": identity, "client_session_id": owner.client_session_id,
                     "type": kind, "expected_revision": revision, "payload": payload},
            target=owner.conversation_id, validate=validate,
            **({"frozen_context": frozen_context} if frozen_context is not None else {}))

    def sees_images(self, owner: DictationOwner) -> bool:
        """False when the voice session's model is known not to see images (unknown counts as yes, as
        the composer's note does)."""
        from row_bot.application.workspace_setup import sees_images
        return sees_images(str(self._context(owner)["model_selection"]["model_ref"])) is not False

    def submit(self, owner: DictationOwner, text: str, event_id: str, validate: Callable[[], None],
               *, still: Any = None) -> str:
        """A spoken turn; *still* (what the person shares on camera or screen) goes with it as an image
        attachment, saved and shown like one they attached."""
        with _COMMAND_LOCK:
            context = self._context(owner)
            self.validate_context(owner, context, validate, refresh_resources=True)
            if "_policy" not in context:
                raise DictationError("voice_policy_changed")
            from row_bot.conversation_resources import list_bindings
            from row_bot.application.client_queue import freeze_context
            ids = {target["binding_id"] for target in context["write_targets"]}
            bindings = tuple(binding for binding in list_bindings(owner.conversation_id).bindings if binding.binding_id in ids)
            # A spoken turn: the agent answers for listening (voice_mode; the turn context's "voice" line).
            # A turn carrying a live still is marked on its saved message (``voice_still``: camera or screen),
            # never shown to the model; Learning leaves such stills out of what it keeps.
            marked = {"voice_still": still.source} if still is not None else {}
            frozen = freeze_context({"configurable": {**context["_policy"], "voice_mode": True, **marked}}, bindings,
                                    context["write_targets"])
            def authority() -> None:
                self.validate_context(owner, context, validate)
            authority()
            refs = []
            if still is not None:
                identity = str(uuid5(UUID(event_id), owner.client_session_id + ":" + owner.conversation_id + ":still"))
                saved = self.service.register_attachment(
                    owner_id=self.service.instance_id, idempotency_key=identity, command_id=identity,
                    client_session_id=owner.client_session_id, conversation_id=owner.conversation_id,
                    name=still.name, data=still.data, mime_type=still.mime_type, validate=authority)
                refs.append(saved["attachment_ref"])
            result = self._command(owner, event_id, "conversation.submit", {
                "submission_id": event_id, "text": text, "attachment_refs": refs,
                "model_selection": context["model_selection"], "write_targets": context["write_targets"]},
                context["conversation_revision"], authority, frozen_context=frozen)
            generation = str(result.get("generation_id") or "")
            handle = self.service.registry.conversation_generation(owner.conversation_id, generation)
            if handle is None:
                raise DictationError("voice_run_changed")
            with self.service.dictation.coordinator._dictation_lock:
                lease = self.service.dictation.coordinator._dictation_lease
                if lease is not None and lease.owner == owner and not lease.revoked:
                    lease.admitted_run = handle
            return generation

    def control(self, owner: DictationOwner, expected: Any, action: str, text: str,
                event_id: str, validate: Callable[[], None]) -> dict:
        with _COMMAND_LOCK:
            validate()
            context = self._context(owner)
            if owner.server_epoch != self.service.server_epoch or admissions.deletion_state(owner.conversation_id) != "active":
                raise DictationError("voice_session_expired")
            if self.active(owner) is not expected:
                raise DictationError("voice_run_changed")
            self.service._metadata(owner.conversation_id)
            if expected is None:
                return {"status": "idle", "speakable": "No conversation run is active."}
            if action == "input":
                from row_bot.voice.actions import classify_active_run_control
                classified = classify_active_run_control(text)
                if classified in {"status", "cancel"}:
                    action = classified
            if action == "status":
                return {"status": expected.status, "control": "status", "speakable": "I'm still working on it."}
            revision = str(self.service._metadata(owner.conversation_id)["client_revision"])
            def authority() -> None:
                validate()
                if self.active(owner) is not expected:
                    raise DictationError("voice_run_changed")
                if action == "input":
                    self.validate_context(owner, context, validate)
            if action == "cancel":
                self._command(owner, event_id, "conversation.stop", {}, revision, authority)
                return {"status": "cancel_requested", "control": "cancel", "speakable": "Okay, stopping."}
            if action != "input" or not text.strip():
                raise DictationError("invalid_voice_event")
            self.validate_context(owner, context, validate, refresh_resources=True)
            if expected.model_ref != context["_policy"]["model_override"]:
                raise DictationError("voice_policy_changed")
            self._command(owner, event_id, "conversation.steer", {"text": text, "steering_id": event_id}, revision, authority)
            return {"status": "queued", "control": "follow_up", "speakable": "Got it, I'll do that next."}

    def answer_approval(self, owner: DictationOwner, approval_id: str, approved: bool, event_id: str,
                        validate: Callable[[], None], *, conversation_id: str = "") -> str:
        """A spoken yes or no to the conversation's one waiting approval (VD4).

        It goes through the very command a tap on the card sends (``approval.resolve``, answered once, with
        the same records), and only for an action voice may answer (``voice.approvals``). "answered", "tap"
        when only the card may answer it, "gone" when it no longer waits. *conversation_id*: the chat of a
        workflow run a Say to run phrase started in this voice session, whose card Talk asked about.
        """
        from row_bot.tasks import _get_conn
        from row_bot.voice.approvals import voice_may_answer
        source = conversation_id or owner.conversation_id
        with _COMMAND_LOCK:
            validate()
            self._context(owner)
            if owner.server_epoch != self.service.server_epoch or admissions.deletion_state(owner.conversation_id) != "active" \
                    or admissions.deletion_state(source) != "active":
                raise DictationError("voice_session_expired")
            with closing(_get_conn()) as conn:
                waiting = conn.execute("SELECT id, resume_kind, approval_payload_json FROM approval_requests "
                                       "WHERE source_thread_id=? AND status='pending'",
                                       (source,)).fetchall()
            if not any(str(row["id"]) == approval_id for row in waiting):
                return "gone"
            # Two waiting at once: which one a "yes" means is not certain, so the cards answer them.
            if len(waiting) != 1 or waiting[0]["resume_kind"] != "conversation":
                return "tap"
            try:
                context = json.loads(str(waiting[0]["approval_payload_json"] or "{}"))
            except ValueError:
                return "tap"
            if not isinstance(context, dict) or not voice_may_answer(context.get("interrupt")):
                return "tap"
            identity = str(uuid5(UUID(event_id), owner.client_session_id + ":" + approval_id + ":approval.resolve"))
            self.service.execute(owner_id=self.service.instance_id, idempotency_key=identity,
                command={"command_id": identity, "client_session_id": owner.client_session_id,
                         "type": "approval.resolve", "expected_revision": "0",
                         "payload": {"decision": "approve" if approved else "reject", "scope": "once"}},
                target=approval_id, validate=validate)
            return "answered"

    def start_workflow(self, owner: DictationOwner, task_id: str, validate: Callable[[], None],
                       starting: Callable[[str], None] = lambda _conversation: None) -> dict:
        """A Say to run phrase starts its workflow exactly as Run now does: in the workflow's own chat, at the
        workflow's own approval level. Not when a run of it is still going (it is not stacked). *starting*
        hears the run's chat just before its turn starts."""
        from row_bot import tasks
        from row_bot.tools import registry as tool_registry
        validate()
        self._context(owner)
        task = tasks.get_task(task_id)
        if task is None:
            raise DictationError("voice_phrase_gone")
        running = tasks.active_run_for_conversation(str(task.get("persistent_thread_id") or ""))
        if running is not None and running["status"] != "waiting":
            return {"started": False, "conversation_id": running["thread_id"], "run_id": running["id"]}
        thread_id = tasks._prepare_task_thread(task)
        validate()
        starting(thread_id)
        tasks.run_task_background(task_id, thread_id, [tool.name for tool in tool_registry.get_enabled_tools()],
                                  trigger="Said in Talk")
        run = tasks.active_run_for_conversation(thread_id)
        logger.info("Row-Bot Voice started workflow %s from its Say to run phrase", task_id)
        return {"started": True, "conversation_id": thread_id, "run_id": run["id"] if run else ""}

    def submit_skill(self, owner: DictationOwner, skill_name: str, text: str, event_id: str,
                     validate: Callable[[], None], *, still: Any = None) -> bool:
        """A Say to run phrase of a skill: the said words as this chat's turn with that skill on for the turn,
        exactly as typing ``/skill words``. False when the skill has no command now (switched off)."""
        from row_bot import slash_commands
        spec = next((spec for spec in slash_commands.get_command_specs()
                     if spec.handler_key == "activate_skill" and spec.skill_name == skill_name), None)
        if spec is None:
            return False
        self.submit(owner, f"{spec.slash} {text}", event_id, validate, still=still)
        logger.info("Row-Bot Voice used skill %s from its Say to run phrase", skill_name)
        return True

    def output(self, owner: DictationOwner, run_id: str, output_id: str, validate: Callable[[], None]) -> TalkSpeechSource:
        validate()
        self._context(owner)
        if owner.server_epoch != self.service.server_epoch or admissions.deletion_state(owner.conversation_id) != "active":
            raise DictationError("voice_session_expired")
        handle = self.service.registry.conversation_generation(owner.conversation_id, run_id)
        if (handle is None or handle.server_epoch != owner.server_epoch or not handle.producer_done.is_set()
                or handle.status != "completed" or not handle.segment_committed or handle.output_message_id != output_id):
            raise DictationError("voice_output_unavailable")
        self.service._metadata(owner.conversation_id)
        from row_bot.runtime.checkpoint_reader import open_checkpoint
        with open_checkpoint(owner.conversation_id, handle.output_checkpoint_revision) as reader:
            if reader is None:
                raise DictationError("voice_output_unavailable")
            matches = []
            for _, record in reader.records():
                if record["message_id"] == output_id:
                    matches.append(record)
                    if len(matches) > 1:
                        break
            # The run's final answer, also when the turn used tools or Agents: only its text is spoken, never
            # a tool's call or result, nor what the turn wrote before its last step.
            if len(matches) != 1 or matches[0]["role"] != "assistant":
                raise DictationError("voice_output_unavailable")
            encoded = bytearray()
            for chunk in reader.content_chunks(matches[0]):
                if len(encoded) + len(chunk) > 256000:
                    raise DictationError("voice_output_too_large")
                encoded.extend(chunk)
        value = json.loads(encoded)
        if isinstance(value, list):
            value = "\n".join(item["text"] for item in value if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str))
        if not isinstance(value, str) or not value.strip():
            raise DictationError("voice_output_unavailable")
        validate()
        self._context(owner)
        if admissions.deletion_state(owner.conversation_id) != "active":
            raise DictationError("conversation_deleting")
        self.service._metadata(owner.conversation_id)
        return TalkSpeechSource(value)

    def run_view(self, owner: DictationOwner, handle: Any, validate: Callable[[], None]) -> dict:
        """Read exact lease run and final speakable output without synthesis."""
        transport = self.service.dictation
        def admitted() -> None:
            validate()
            with transport.coordinator._dictation_lock:
                transport._lease(owner, handle)
        admitted()
        with transport.coordinator._dictation_lock:
            lease = transport._lease(owner, handle)
            run_id = lease.run_id
        if not run_id:
            return {"run_id": None, "state": "idle", "output_id": None, "text": None}
        run = self.service.registry.conversation_generation(owner.conversation_id, run_id)
        if run is None or run.server_epoch != owner.server_epoch:
            raise DictationError("voice_run_changed")
        result = {"run_id": run_id, "state": run.status, "output_id": None, "text": None,
                  "call_id": None, "function_output": None, "cues": []}
        if run.producer_done.is_set() and run.status == "completed" and run.segment_committed and run.output_message_id:
            from row_bot.voice.speech_policy import spoken_text
            source = self.output(owner, run_id, run.output_message_id, admitted)
            text = spoken_text(source.text)
            if len(text) > 4000:
                raise DictationError("voice_output_too_large")
            result.update(output_id=run.output_message_id, text=text)
        admitted()
        with transport.coordinator._dictation_lock:
            lease = transport._lease(owner, handle)
            if lease.run_id != run_id:
                raise DictationError("voice_run_changed")
            call_id = lease.realtime.run_calls.get(run_id, "") if lease.realtime is not None else ""
        if call_id:
            result.update(call_id=call_id, **_consult_progress(run, result["text"]))
            if result["function_output"]:
                transport.coordinator.mark_realtime_latency("consult_answered")
        return result

    def front_context(self, owner: DictationOwner) -> str:
        """The Live voice front's context: the profile's name, the chat's recent turns and a few memories."""
        from row_bot import threads
        from row_bot.turn_context import is_hidden_message
        from row_bot.voice.live_front import HISTORY_MESSAGES, context_block
        policy = self._context(owner).get("_policy") or {}
        snapshot = policy.get("agent_profile_snapshot") or {}
        profile = str(snapshot.get("display_name") or "") if snapshot.get("slug") != "row_bot_default" else ""
        history: list[tuple[str, str]] = []
        for message in threads.get_latest_checkpoint_messages(owner.conversation_id):
            kind = getattr(message, "type", "")
            extra = getattr(message, "additional_kwargs", None) or {}
            if kind not in {"human", "ai"} or getattr(message, "tool_calls", None) or extra.get("ephemeral") \
                    or is_hidden_message(message):
                continue
            text = _message_text(getattr(message, "content", ""))
            if text:
                history.append(("person" if kind == "human" else "assistant", text))
        history = history[-HISTORY_MESSAGES:]
        memories: list[str] = []
        if not threads.incognito_state(owner.conversation_id).incognito:
            memories = _recalled([text for role, text in reversed(history) if role == "person"][:3],
                                 owner.conversation_id)
        return context_block(profile_name=profile, history=history, memories=memories)

    def save_front(self, owner: DictationOwner, turns: list[tuple[str, str]], validate: Callable[[], None]) -> None:
        """Save the front's own turns: the person's words, then its reply marked ``voice_front``. A key said or
        repeated in them is kept out of the saved chat as a typed one is (V17b, ``pasted_keys.scrub``)."""
        from langchain_core.messages import AIMessage, HumanMessage
        from row_bot import threads
        from row_bot.pasted_keys import scrub
        messages: list = []
        for person, reply in turns:
            if person.strip():
                messages.append(HumanMessage(content=scrub(person.strip()).text))
            messages.append(AIMessage(content=scrub(reply.strip()).text, additional_kwargs={"voice_front": True}))
        with _COMMAND_LOCK:
            validate()
            if admissions.deletion_state(owner.conversation_id) != "active":
                raise DictationError("conversation_deleting")
            if self.active(owner) is not None:
                raise DictationError("voice_run_changed")
            if not threads.append_checkpoint_messages(owner.conversation_id, messages):
                raise DictationError("voice_operation_failed")
        self.service.conversation_changed(owner.conversation_id)


def _message_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "\n".join(str(item.get("text") or "") for item in content
                         if isinstance(item, dict) and item.get("type") == "text").strip()
    return ""


def _recalled(person_texts: list[str], conversation_id: str) -> list[str]:
    """A few memories the agent's own recall picks for the chat's latest words (none on failure)."""
    if not person_texts:
        return []
    from row_bot.memory_policy import build_auto_recall
    from row_bot.voice.live_front import MEMORY_ITEMS
    try:
        decision = build_auto_recall(person_texts[0], person_texts[1:], thread_id=conversation_id,
                                     runtime_surface="live_voice")
    except Exception as error:
        logger.warning("Live voice started without memories: recall failed (%s)", what_failed(error))
        return []
    if not decision.allowed:
        return []
    return [f"{memory.get('subject') or ''}: {memory.get('description') or ''}".strip(": ")
            for memory in decision.selected[:MEMORY_ITEMS]]


def _consult_progress(run: Any, answer: str | None) -> dict:
    """The consult call's result once the run ends, and a cue per tool the run started meanwhile."""
    from row_bot.application.conversation_traces import canonical_group
    from row_bot.voice.live_front import consult_output, progress_cue
    if run.producer_done.is_set() or run.status == "waiting_approval":
        if run.status == "completed" and not answer:
            return {"function_output": None, "cues": []}
        return {"function_output": consult_output(run.status, answer or ""), "cues": []}
    labels: list[str] = []
    for name in list(run.__dict__.get("tool_names", {}).values()):
        label = canonical_group(name)[0].replace("_", " ")
        if label not in labels:
            labels.append(label)
    return {"function_output": None,
            "cues": [{"id": f"cue-{index}", "text": progress_cue(label)} for index, label in enumerate(labels[:8])]}


def realtime_provider(option_id: str = "openai") -> Any:
    from row_bot.voice.live_voice import live_voice_provider
    return live_voice_provider(option_id)
