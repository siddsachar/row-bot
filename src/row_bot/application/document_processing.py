"""Reviewed document worker policy over canonical configuration and admissions.

Only keyed policy identities are durable. Runtime credentials remain private,
and an absent authenticated resolver never grants legacy processing authority.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from row_bot.document_jobs import DocumentJobService

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import logging
from types import SimpleNamespace
from typing import Any

from row_bot import memory_switch
from row_bot.application import knowledge_commands as common
from row_bot.runtime import admissions

# The processing scope Knowledge › Documents uses instead of a conversation.
# Conversation ids are generated hex, so this name never belongs to one.
SETTINGS_PROCESSING_SCOPE = "settings_documents"
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, repr=False)
class _Capture:
    context: dict
    chat: Any
    embedding: Any
    digest: str


@dataclass(frozen=True)
class DocumentWorkerPolicy:
    embedding_config: dict
    embedding: Any
    invoke: Callable[[str], str]
    validate: Callable[[], None]
    add_source_guard: Callable[[Callable[[], None]], None]
    # How much input the captured model takes: it sizes the map windows (WP C3).
    usable_input_tokens: int | None = None
    # The model that reads, for the document's page: "Read with <model> on this computer" (C2).
    read_with: dict | None = None
    # "search": its documents are only made searchable, and no model reads them (H2).
    depth: str = "read"


def _read_with(chat: Any) -> dict | None:
    """Which model reads and where, in words a review and the document's page show: never a key, a URL or a path."""
    resolved = getattr(chat, "resolved", None)
    model_ref, provider = getattr(resolved, "selection_ref", None), getattr(resolved, "provider_id", None)
    if not (isinstance(model_ref, str) and isinstance(provider, str) and model_ref and provider):
        return None
    from row_bot.providers.resolution import server_it_runs_on

    try:
        location, server = server_it_runs_on(resolved, address=False)
    except Exception:
        location, server = "unknown", ""
    found = {"model_ref": model_ref[:512], "provider_id": provider[:128], "execution_location": location}
    if location == "remote":
        found["connection"] = server
    return found


def _usable_input_tokens(chat: Any) -> int | None:
    """The captured model's usable input in tokens, read from cached catalog data only."""
    try:
        from row_bot.models import get_context_policy

        return get_context_policy(chat.resolved.selection_ref, allow_probe=False).usable_input_tokens
    except Exception:
        return None


def search_model_missing(captured: _Capture) -> bool:
    """Searchable documents need the search model on this computer: said before processing starts, rather than
    every document failing at "parse" with no reason."""
    from row_bot import embedding_providers as embedding_owner
    return (captured.embedding.provider == "local"
            and embedding_owner._cached_snapshot(str(captured.embedding.config.get("local_model") or "")) is None)


def reading_models(captured: _Capture) -> dict:
    """Which models would read and index, and where they run: what a review shows before anything starts."""
    return {"chat":_read_with(captured.chat),
            "embedding":{"provider":captured.embedding.provider,
                         "execution_location":"local" if captured.embedding.provider == "local" else "remote"}}


def _library_model() -> str:
    """The model that reads documents outside a chat: the one picked for them, or the default model."""
    from row_bot.application.provider_default_model import read_default_model
    from row_bot.application.settings_snapshot import read_document_processing_model

    return read_document_processing_model() or read_default_model().selection_ref or ""


def sent_to(captured: _Capture, depth: str = "read") -> dict[str, str]:
    """Who gets a document's text and isn't on this computer: a key of the model and its address, for the one that
    reads it ("read") and the one that makes it searchable ("search"). Empty when it stays here."""
    from row_bot.providers.resolution import where_it_runs

    found = {}
    resolved = captured.chat.resolved
    if depth == "read" and where_it_runs(resolved) != "local":
        found["read"] = common._digest(["read", resolved.provider_id, resolved.selection_ref, resolved.base_url])
    embedding = captured.embedding
    if embedding.provider != "local":
        found["search"] = common._digest(["search", embedding.provider, str(embedding.config.get("cloud_model") or ""),
                                          embedding.base_url])
    return found


def no_model_reads() -> bool:
    """Whether nothing can be read yet, since no model is chosen."""
    return not _library_model()


def who_gets_documents(*, reading: bool = True) -> str:
    """Who would be sent the library's waiting documents, by name; '' when they stay on this computer. Read in full
    (*reading* False), only the search model still gets what they taught."""
    from row_bot.embedding_providers import CLOUD_MODELS, get_embedding_config
    from row_bot.providers.resolution import who_reads_it
    from row_bot.providers.selection import provider_display_label

    names = []
    model = _library_model() if reading and memory_switch.memory_on() else ""
    if model:
        reader = who_reads_it(model)
        if reader["execution_location"] != "local":
            names.append(reader["provider"])
    config = get_embedding_config()
    if config.get("provider") == "cloud" and config.get("cloud_model") in CLOUD_MODELS:
        names.append(provider_display_label(CLOUD_MODELS[config["cloud_model"]]["provider"]))
    return " and ".join(dict.fromkeys(name for name in names if name))[:256]


class DocumentProcessingPolicy:
    """Root-injected current session/profile/review authority; no second registry."""

    def __init__(self, *, read_context: Callable[[], dict], validate: Callable[[], None],
                 validate_action: Callable[[str], None], owner_id: str = "", authority_id: str = "",
                 conversation_id: str = "") -> None:
        self.read_context = read_context
        self.validate = validate
        self.validate_action = validate_action
        self.owner_id, self.authority_id = owner_id, authority_id
        self.conversation_id = conversation_id

    def authority_digest(self) -> str:
        if not self.owner_id or not self.authority_id or not self.conversation_id:
            raise common._error("document_processing_authority_unavailable")
        common._id(self.conversation_id)
        return admissions.keyed_digest({"document_processing_owner":self.owner_id,
            "authority":self.authority_id,"conversation_id":self.conversation_id},read_only=True)

    def validate_admission(self, proof: dict) -> None:
        self.validate()
        if (proof.get("processing_owner_id") != self.owner_id or proof.get("conversation_id") != self.conversation_id
                or proof.get("authority_digest") != self.authority_digest()):
            raise common._error("document_processing_authority_changed")
        command_id = common._uuid(proof.get("processing_command_id"))
        metadata = admissions.read_command_metadata(self.owner_id,command_id)
        receipt = admissions.read_command_receipt(self.owner_id,command_id)
        expected = {key:proof.get(key) for key in ("batch_id","owner_id","processing_owner_id","conversation_id",
            "processing_command_id","source_digest","policy_digest","authority_digest")}
        if "depth" in proof:
            expected["depth"] = proof["depth"]
        if (proof.keys() != expected.keys()
                or not metadata or metadata.get("type") != "document.batch.process" or metadata.get("target") != "document-processing"
                or not receipt or receipt.get("_document_processing") != expected):
            raise common._error("document_processing_proof_unavailable")
        if self.capture().digest != proof.get("policy_digest"):
            raise common._error("document_processing_policy_changed")

    def _digest(self, value: dict) -> str:
        return admissions.keyed_digest(value,read_only=True)

    def capture(self) -> _Capture:
        self.validate()
        context = deepcopy(self.read_context())
        if not isinstance(context, dict) or len(json.dumps(context, allow_nan=False).encode()) > 65536:
            raise common._error("document_processing_policy_unavailable")
        from row_bot.approval_policy import decision_for_action
        if decision_for_action(context.get("approval_mode")) == "block":
            raise common._error("document_processing_denied")
        self.validate_action("document.batch.process")
        # Loading this code reads no model and no saved search data, so the first Process after a start
        # waits for it rather than fail until something else has loaded it (N30).
        from row_bot import embedding_providers as embedding_owner
        from row_bot.providers.runtime import capture_chat_runtime
        from row_bot.providers.reasoning import ReasoningCapabilities
        from row_bot.providers.background import background_reasoning
        selection = context.get("model_override")
        if not isinstance(selection, str) or not selection.startswith("model:") or len(selection) > 512:
            raise common._error("document_processing_model_unavailable")
        snapshot = context.get("reasoning_snapshot")
        if not isinstance(snapshot, dict) or snapshot.get("model_ref") != selection:
            raise common._error("document_processing_reasoning_unavailable")
        # The conversation's model at the lowest effort it supports (WP C1): the map,
        # reduce and extract calls are background work, not the person's answer. The
        # plan must not change during a job (it is part of the policy digest), so a
        # refusal is handled per job below, not from the process-wide memory.
        plan = background_reasoning(selection, ReasoningCapabilities.from_json(snapshot.get("capabilities")),
                                    remembered_refusals=False).plan
        chat = capture_chat_runtime(selection, reasoning_plan=plan)
        try:
            embedding = embedding_owner.capture_embedding_runtime(embedding_owner.get_embedding_config())
        except embedding_owner.SearchModelError:
            raise common._error("document_processing_search_key_missing") from None
        common._id(self.conversation_id)
        digest = self._digest({"context":context,"chat":asdict(chat),"embedding":asdict(embedding),
            "processing_owner_id":self.owner_id,"conversation_id":self.conversation_id})
        self.validate()
        return _Capture(context, chat, embedding, digest)

    def review(self, batch_id: str, revision: str, depth: str = "read") -> dict:
        from row_bot.application.document_job_commands import _snapshot, all_agreed
        common._id(batch_id)
        snapshot = _snapshot([batch_id])
        if common._digest(snapshot) != revision or not batch_id.startswith("client_"):
            raise common._error("document_queue_changed")
        if depth not in {"read", "search"}:
            raise common._error("invalid_document_processing")
        captured = self.capture()
        if search_model_missing(captured):
            raise common._error("document_processing_search_model_missing")
        memory_off = not memory_switch.memory_on()
        if memory_off:  # Reading saves a summary and memories: with memory off it is only made searchable.
            depth = "search"
        return {"schema_version":1,"action":"document.batch.process","batch_id":batch_id,
            "revision":revision,"policy_digest":captured.digest,"provider_work":True,"conversation_id":self.conversation_id,
            "knowledge_projection_scope":"saved_knowledge","depth":depth,"memory_off":memory_off,
            "asks":not all_agreed(batch_id,sent_to(captured,depth),depth),**reading_models(captured)}

    @contextmanager
    def worker_scope(self, policy_digest: str, *, validate_work: Callable[[], None],
                     depth: str = "read") -> Iterator[DocumentWorkerPolicy]:
        captured = self.capture()
        if captured.digest != policy_digest:
            raise common._error("document_processing_policy_changed")
        source_guards = []
        def validate() -> None:
            validate_work()
            current = self.capture()
            if current.digest != captured.digest:
                raise common._error("document_processing_policy_changed")
            for guard in source_guards:
                guard()
        from row_bot.embedding_providers import captured_embedding_provider, use_captured_embeddings
        from row_bot.providers.runtime import captured_chat_model
        # Chat construction is lazy: indexing never initializes an LLM. Both
        # resources live only for this invocation and use one captured selection.
        from contextlib import ExitStack
        with ExitStack() as stack:
            embedding = stack.enter_context(captured_embedding_provider(captured.embedding, validate=validate))
            stack.enter_context(use_captured_embeddings(captured.embedding.config, embedding, validate))
            model = None
            chat = captured.chat
            def invoke(prompt: str) -> str:
                nonlocal model, chat
                validate()
                if depth != "read":
                    raise common._error("document_processing_denied")
                if model is None:
                    model = stack.enter_context(captured_chat_model(
                        chat, validate=validate, usage_purpose="document", usage_thread_id=self.conversation_id))
                from langchain_core.messages import HumanMessage
                try:
                    response = model.invoke([HumanMessage(content=prompt)])
                except Exception as exc:
                    from row_bot.providers.transports.reasoning_fallback import should_retry_reasoning_error
                    plan = chat.reasoning_plan
                    if plan is None or plan.is_default or not should_retry_reasoning_error(exc):
                        raise
                    # The provider refused the lowered reasoning: its default, for the rest of the job.
                    from dataclasses import replace
                    chat = replace(chat, reasoning_plan=None)
                    model = stack.enter_context(captured_chat_model(
                        chat, validate=validate, usage_purpose="document", usage_thread_id=self.conversation_id))
                    response = model.invoke([HumanMessage(content=prompt)])
                validate()
                return response.content
            yield DocumentWorkerPolicy(deepcopy(captured.embedding.config), embedding, invoke, validate, source_guards.append,
                                       _usable_input_tokens(captured.chat), _read_with(captured.chat), depth)


@contextmanager
def finishing_scope(validate_work: Callable[[], None]) -> Iterator[SimpleNamespace]:
    """The last step of documents that were all read: no model reads anything any more, and search over what they
    taught is brought up to date only by a search model on this computer, for as long as it is the chosen one."""
    from row_bot import embedding_providers as embedding_owner

    captured = embedding_owner.capture_embedding_runtime(embedding_owner.get_embedding_config())
    if captured.provider != "local":
        raise common._error("document_reading_asks")

    def validate() -> None:
        validate_work()
        if embedding_owner.get_embedding_config() != captured.config:
            raise common._error("document_processing_policy_changed")

    with (embedding_owner.captured_embedding_provider(captured, validate=validate) as embedding,
          embedding_owner.use_captured_embeddings(captured.config, embedding, validate)):
        yield SimpleNamespace(validate=validate)


class EarlierDocumentsPolicy(DocumentProcessingPolicy):
    """For documents an earlier Row-Bot queued, when nobody was asked who may read them: they go on by themselves
    only while every model that gets their text runs on this computer. Otherwise the person is asked first."""

    def __init__(self) -> None:
        def context() -> dict:
            from row_bot.application.reasoning_controls import freeze_reasoning

            value = {"thread_id": SETTINGS_PROCESSING_SCOPE, "model_override": _library_model(), "approval_mode": "ask"}
            freeze_reasoning(value, "")
            return value

        super().__init__(read_context=context, validate=lambda: None, validate_action=lambda kind: None,
                         conversation_id=SETTINGS_PROCESSING_SCOPE)

    def _digest(self, value: dict) -> str:
        return common._digest(json.loads(json.dumps(value, default=str)))  # Never saved: only this run compares it.

    def capture(self) -> _Capture:
        captured = super().capture()
        if sent_to(captured):
            raise common._error("document_reading_asks")
        return captured


def read_document_processing_command(*, command_id: str, policy: DocumentProcessingPolicy) -> dict:
    policy.validate()
    command_id = common._uuid(command_id)
    metadata = admissions.read_command_metadata(policy.owner_id,command_id)
    receipt = admissions.read_command_receipt(policy.owner_id,command_id)
    proof = receipt.get("_document_processing") if receipt else None
    if (not metadata or metadata.get("type") != "document.batch.process" or metadata.get("target") != "document-processing"
            or not isinstance(proof,dict) or proof.get("authority_digest") != policy.authority_digest()
            or proof.get("processing_owner_id") != policy.owner_id or proof.get("conversation_id") != policy.conversation_id
            or proof.get("processing_command_id") != command_id):
        raise common._error("document_processing_unavailable")
    policy.validate()
    if receipt.get("status") == "completed" and receipt.get("batch_id") == proof.get("batch_id"):
        return {"command_id":command_id,"status":"completed","batch_id":common._id(proof["batch_id"]),"processing":"admitted"}
    return {"command_id":command_id,"status":"partial","code":"document_processing_uncertain"}


def execute_document_processing(command: dict, *, service: DocumentJobService | None, key: str, policy: DocumentProcessingPolicy,
                                validate_review: Callable[[dict,dict],None]) -> dict:
    from row_bot.application.document_job_commands import _snapshot
    from row_bot.data_paths import get_row_bot_data_dir
    import contextlib
    policy.validate()
    command = deepcopy(command)
    command_id = common._uuid(command.get("command_id"))
    payload = command.get("payload")
    if (command.get("type") != "document.batch.process" or not isinstance(payload,dict)
            or payload.keys() - {"depth"} != {"batch_id","revision","review_id","conversation_id"}
            or payload.get("depth","read") not in {"read","search"}
            or payload["conversation_id"] != policy.conversation_id):
        raise common._error("invalid_document_processing")
    def receipt() -> dict:
        return read_document_processing_command(command_id=command_id,policy=policy)
    if admissions.read_command_metadata(policy.owner_id,command_id) is not None:
        try:
            admissions.claim_command(policy.owner_id,key,command,"document-processing")
        except admissions.AdmissionError as error:
            if str(error) != "operation_uncertain":
                raise common._error(str(error)) from error
        return receipt()
    depth = payload.get("depth","read")
    review = policy.review(payload["batch_id"],payload["revision"],depth)
    depth = review["depth"]
    snapshot = _snapshot([payload["batch_id"]])
    if common._digest(snapshot) != review["revision"]:
        raise common._error("document_queue_changed")
    validate_review(command,review)
    expected = get_row_bot_data_dir(create=False) / "document_ingestion/jobs.db"
    if service.db_path.absolute() != expected.absolute():
        raise common._error("document_processing_unavailable")
    with contextlib.closing(service._connect()) as conn:
        source_digest = service._processing_sources(conn,payload["batch_id"])
        upload = conn.execute("SELECT owner_id,source_conversation_id FROM document_batch_admissions WHERE batch_id=?",(payload["batch_id"],)).fetchone()
        if upload is None:
            raise common._error("document_processing_unavailable")
        from row_bot.document_jobs import may_process_batch
        if not may_process_batch(upload["source_conversation_id"],policy.conversation_id):
            raise common._error("document_processing_denied")
        upload_owner = upload["owner_id"]
    proof = {"batch_id":payload["batch_id"],"owner_id":upload_owner,"processing_owner_id":policy.owner_id,
        "conversation_id":policy.conversation_id,"processing_command_id":command_id,
        "source_digest":source_digest,"policy_digest":review["policy_digest"],"authority_digest":policy.authority_digest()}
    if depth == "search":  # Bound into the durable proof: nothing after this can turn it into a read.
        proof["depth"] = depth
    authority_error = None
    agreed: dict[str, str] = {}  # What this press said yes to: these documents, to these models.
    def validate() -> None:
        nonlocal authority_error, agreed
        try:
            policy.validate()
            policy.validate_action("document.batch.process")
            validate_review(command,review)
            captured = policy.capture()
            if captured.digest != review["policy_digest"]:
                raise common._error("document_processing_policy_changed")
            agreed = sent_to(captured,depth)
        except Exception as error:
            authority_error = error
            raise
    validate()
    try:
        prior = admissions.claim_command(policy.owner_id,key,command,"document-processing",
            initial_result={"command_id":command_id,"status":"effect_started","_document_processing":proof})
    except admissions.AdmissionError as error:
        if str(error) != "operation_uncertain":
            raise common._error(str(error)) from error
        return receipt()
    if prior is not None:
        return receipt()
    try:
        service.authorize_processing(payload["batch_id"],expected_snapshot=snapshot,proof=proof,validate=validate,
                                     agreed=lambda: agreed)
    except Exception:
        if authority_error is not None:
            raise authority_error
        _LOG.warning("Document processing could not start", exc_info=True)
        return receipt()
    admissions.complete_command(policy.owner_id,key,{"command_id":command_id,"status":"completed",
        "batch_id":payload["batch_id"],"_document_processing":proof})
    return receipt()
