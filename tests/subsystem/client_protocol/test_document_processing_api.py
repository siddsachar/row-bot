"""Actual conversation-scoped processing admission and fake canonical workers."""
# ruff: noqa: F811 -- shared isolated application/job fixtures.
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.runtime import admissions
from tests.subsystem.client_protocol.test_document_queue_api import isolated_queue_environment, queue  # noqa: F401
from tests.subsystem.client_protocol.test_document_upload_api import fake_disk_capacity, reviewed as upload_review, send as upload_send  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def providers(monkeypatch, tmp_path, queue):
    from langchain_core.embeddings import Embeddings
    from row_bot import embedding_config, embedding_providers, documents, document_index, document_jobs, wiki_vault
    from row_bot.providers import runtime, auth_store, saved_model_settings
    state = {"secret": "synthetic-processing-credential", "embed": [], "chat": [], "factory": [], "start": [], "usage": []}
    config = {**embedding_config.DEFAULT_CONFIG, "provider": "cloud",
        "cloud_model": "openai:text-embedding-3-small", "dimension": 1536}
    state["config"] = config
    # Every reader of the settings, each through monkeypatch: a module first imported under the patch keeps the
    # cloud reader for the rest of the worker otherwise (document_index did, and later document searches went cloud).
    for module in (embedding_config, embedding_providers, document_index):
        monkeypatch.setattr(module, "get_embedding_config", lambda: dict(config))
    monkeypatch.setattr(runtime, "get_provider_secret", lambda _provider: state["secret"])
    monkeypatch.setattr(auth_store, "get_provider_secret", lambda _provider: state["secret"])
    monkeypatch.setattr(saved_model_settings, "SETTINGS_PATH", tmp_path / "data" / "model_settings.json")
    monkeypatch.setattr(documents, "DOCUMENT_INDEX_DIR", tmp_path / "document-index")
    monkeypatch.setattr(wiki_vault, "is_enabled", lambda: False)
    monkeypatch.setattr(document_jobs, "_notify_batch_complete", lambda *_args: None)
    monkeypatch.setattr(document_jobs, "ensure_document_supervisor", lambda owner: state["start"].append(owner))
    class Fake(Embeddings):
        def embed_documents(self, texts):
            state["embed"].append(list(texts))
            return [[1.0] + [0.0] * 1535 for _ in texts]
        def embed_query(self, text):
            return [1.0] + [0.0] * 1535
    @contextmanager
    def embedding(capture, *, validate):
        state["factory"].append(("embedding", capture.provider))
        validate()
        yield embedding_providers._CapturedEmbeddings(Fake(), validate)
    @contextmanager
    def chat(capture, *, validate, usage_purpose="", usage_thread_id=""):
        state["factory"].append(("chat", capture.resolved.selection_ref))
        state["usage"].append((usage_purpose, usage_thread_id))
        validate()
        def invoke(messages):
            validate()
            state["chat"].append(messages[0].content)
            text = "[]" if len(state["chat"]) % 3 == 0 else "A detailed synthetic article about the retained reviewed source information."
            return SimpleNamespace(content=text)
        yield SimpleNamespace(invoke=invoke)
    monkeypatch.setattr(embedding_providers, "captured_embedding_provider", embedding)
    monkeypatch.setattr(runtime, "captured_chat_model", chat)
    monkeypatch.setattr(runtime, "create_chat_model", lambda *a, **kw: pytest.fail("Legacy provider construction"))
    return state


def conversation(*, model="model:openai:gpt-4o", approval="approve", profile=""):
    from row_bot import threads
    return threads.create_thread("Synthetic document processing", model_override=model,
        approval_mode=approval, agent_profile_id=profile, seed_default_skills=False)


def uploaded(client, headers):
    _, command = upload_review(client, headers, [{"name": "source.txt", "size_bytes": 21}])
    result = upload_send(client, headers, command, (b"reviewed source bytes",))
    assert result.status_code == 200 and result.json()["status"] == "completed", result.text
    return result.json()["batch_id"], command


def base(identifier):
    return f"/api/v1/conversations/{identifier}/documents/processing"


def review_response(client, headers, identifier, batch):
    rows = client.get("/api/v1/documents/queue", headers=headers).json()["items"]
    row = next(row for row in rows if row["id"] == batch)
    return client.post(base(identifier) + "/review", headers=headers, json={"batch_id": batch, "revision": row["revision"]})


def reviewed(client, headers, identifier, batch):
    response = review_response(client, headers, identifier, batch)
    assert response.status_code == 200, response.text
    review = response.json()
    return review, {"command_id": str(uuid4()), "client_session_id": headers["X-Client-Session"],
        "type": "document.batch.process", "expected_revision": "0", "payload": {"conversation_id": identifier,
            "batch_id": batch, "revision": review["revision"], "review_id": review["review_id"]}}


def send(client, headers, identifier, command):
    return client.post(base(identifier) + "/commands", headers={**headers, "Idempotency-Key": command["command_id"]}, json=command)


def test_review_reads_canonical_conversation_selection_and_constructs_no_provider(service, queue, providers):
    identifier = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, _ = reviewed(client, headers, identifier, batch)
        assert review["conversation_id"] == identifier
        assert review["chat"] == {"provider_id": "openai", "model_ref": "model:openai:gpt-4o",
                                  "execution_location": "cloud"}
        assert review["knowledge_projection_scope"] == "saved_knowledge"
        assert review["provider_work"] and review["embedding"]["execution_location"] == "remote"
        assert providers["factory"] == providers["start"] == []
        assert queue.service.get_batch(batch).status == "paused"
        assert "synthetic-processing-credential" not in str(review)


@pytest.fixture
def reader(monkeypatch, tmp_path, providers):
    """A model of the person's own at an address, with search on this computer; nothing may be asked over the network."""
    from row_bot import embedding_providers, models
    from row_bot.providers import config as provider_config, custom
    # The model is saved in this test's own settings: a later test's list of providers never has it.
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    providers["config"].update(provider="local")
    monkeypatch.setattr(embedding_providers, "_cached_snapshot", lambda _model: tmp_path)
    monkeypatch.setattr(models, "_ollama_http_json", lambda *a, **kw: pytest.fail("Ollama was asked"))
    monkeypatch.setattr(models, "list_local_models", lambda *a, **kw: pytest.fail("Ollama was asked"))

    def use(kind, address):
        if kind.startswith("ollama"):
            monkeypatch.setenv("OLLAMA_HOST", address)
            return "model:ollama:qwen3.8:" + ("397b-cloud" if kind == "ollama cloud" else "27b")
        monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1")
        custom.save_custom_endpoint({"id": "rack", "name": "Rack server", "base_url": address,
                                     "execution_location": kind, "auth_required": False,
                                     "manual_models": ["qwen3.8"]})
        return f"model:{custom.custom_provider_id('rack')}:qwen3.8"
    return use


@pytest.mark.parametrize("kind, address, named", [
    ("local", "http://nas.local:8000/v1", "Rack server"),  # Marked private: another computer all the same.
    ("local", "http://192.168.1.20:8000/v1", "Rack server"),
    ("remote", "https://models.example/v1", "Rack server"),
    ("remote", "http://127.0.0.1:8000/v1", "Rack server"),  # Here, but the person says it passes on.
    ("ollama", "192.168.1.30", "Ollama on another computer"),
    ("ollama cloud", "127.0.0.1", None),  # Ollama is here, but it passes this model on to its cloud.
])
def test_nothing_goes_to_another_computer_before_start_reading(service, queue, providers, reader, kind, address, named):
    identifier = conversation(model=reader(kind, address))
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, command = reviewed(client, headers, identifier, batch)
        # "local" is what starts reading by itself after Add and read (KnowledgeDocuments.start.test.tsx).
        where = "cloud" if kind == "ollama cloud" else "remote"
        assert review["chat"]["execution_location"] == where and review["embedding"]["execution_location"] == "local"
        assert named is None or review["chat"]["connection"] == named
        assert address not in str(review)
        # Added and looked at: no worker takes it, and no model is even set up.
        assert queue.service.get_batch(batch).status == "paused"
        assert queue.service.claim_next("worker") is None
        assert providers["factory"] == providers["chat"] == providers["embed"] == providers["start"] == []
        # Start reading.
        assert send(client, headers, identifier, command).json()["processing"] == "admitted"
        assert queue.service.claim_next("worker").batch_id == batch


@pytest.mark.parametrize("kind, address", [("local", "http://127.0.0.1:8000/v1"), ("ollama", "127.0.0.1")])
def test_a_model_on_this_computer_may_start_by_itself(service, queue, providers, reader, kind, address):
    identifier = conversation(model=reader(kind, address))
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, _ = reviewed(client, headers, identifier, batch)
        assert review["chat"]["execution_location"] == review["embedding"]["execution_location"] == "local"


def test_saved_default_is_used_only_when_conversation_has_no_override(service, queue, providers):
    from row_bot.providers.saved_model_settings import update_saved_model_settings
    update_saved_model_settings(lambda current: {**current, "model": "model:openai:gpt-4o-mini"})
    identifier = conversation(model="")
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, _ = reviewed(client, headers, identifier, batch)
        assert review["chat"]["model_ref"] == "model:openai:gpt-4o-mini"
        assert providers["factory"] == []


@pytest.mark.parametrize("denial", ["approval", "profile", "missing_conversation"])
def test_current_conversation_policy_refuses_processing_review(service, queue, providers, denial):
    identifier = ("missing-conversation" if denial == "missing_conversation" else
        conversation(approval="block" if denial == "approval" else "approve", profile="research" if denial == "profile" else ""))
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        result = review_response(client, headers, identifier, batch)
        assert result.status_code == (404 if denial == "missing_conversation" else 403), result.text
        assert providers["factory"] == providers["start"] == []
        assert queue.service.get_batch(batch).status == "paused"


@pytest.mark.parametrize("change", ["nonce", "credential", "model", "conversation"])
def test_review_identity_and_current_policy_checked_before_service_admission(service, queue, providers, monkeypatch, change):
    from row_bot import threads, document_jobs
    identifier = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        _, command = reviewed(client, headers, identifier, batch)
        if change == "nonce":
            command["payload"]["review_id"] = "forged"
        elif change == "credential":
            providers["secret"] = "replacement-synthetic-credential"
        elif change == "model":
            threads._set_thread_model_override(identifier, "model:openai:gpt-4o-mini")
        else:
            command["payload"]["conversation_id"] = conversation()
        monkeypatch.setattr(document_jobs, "_supervisor", None)
        monkeypatch.setattr(document_jobs, "get_document_job_service", lambda: pytest.fail("Invalid review initialized service"))
        result = send(client, headers, identifier, command)
        assert result.status_code in {403, 409, 422}, result.text
        assert admissions.read_command_metadata(headers["X-Client-Session"], command["command_id"]) is None
        assert queue.service.get_batch(batch).status == "paused" and providers["factory"] == []


@pytest.mark.slow
def test_actual_admission_runs_canonical_index_extract_finalize_with_captured_fakes(
    service, queue, providers, monkeypatch, reload_for_data_dir,
):
    from row_bot import document_jobs
    (kg,) = reload_for_data_dir(None, "row_bot.knowledge_graph")
    identifier = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, upload = uploaded(client, headers)
        _, command = reviewed(client, headers, identifier, batch)
        result = send(client, headers, identifier, command)
        assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
        assert providers["factory"] == [] and providers["start"] == [queue.service]
        proof = queue.service.processing_admission(batch)
        assert proof["conversation_id"] == identifier and proof["processing_owner_id"] == headers["X-Client-Session"]
        assert proof["owner_id"] == upload["client_session_id"]
        supervisor = document_jobs.DocumentSupervisor(queue.service)
        indexing = queue.service.claim_next("synthetic-worker")
        assert indexing.status == "indexing"
        supervisor._process_job(indexing)
        assert queue.service.get_job(indexing.id).status == "searchable"
        extracting = queue.service.claim_next("synthetic-worker")
        assert extracting.status == "extracting"
        supervisor._process_job(extracting)
        assert queue.service.get_job(indexing.id).status == "completed"
        supervisor._finalize_ready_batches()
        assert queue.service.get_batch(batch).status == "completed"
        assert providers["embed"][0] == ["reviewed source bytes"] and len(providers["chat"]) == 3
        assert ("chat", "model:openai:gpt-4o") in providers["factory"]
        # Document calls are attributed to their conversation in the usage ledger.
        assert providers["usage"] and set(providers["usage"]) == {("document", identifier)}
        assert kg.memory_vector_status()["ready"]
        assert Path(queue.service.get_job(indexing.id).staged_path).read_bytes() == b"reviewed source bytes"
        assert "_document_processing" not in result.text


@pytest.mark.slow
def test_original_receipt_and_replay_are_passive_after_pause_and_model_change(service, queue, providers, monkeypatch):
    from row_bot import threads
    from row_bot.application.document_processing import DocumentProcessingPolicy
    identifier = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        _, command = reviewed(client, headers, identifier, batch)
        first = send(client, headers, identifier, command)
        assert first.status_code == 200 and first.json()["processing"] == "admitted", first.text
        queue.service.pause_batch(batch)
        threads._set_thread_model_override(identifier, "model:openai:gpt-4o-mini")
        monkeypatch.setattr(DocumentProcessingPolicy, "capture", lambda _self: pytest.fail("Receipt recaptured provider policy"))
        receipt = client.get(base(identifier) + "/commands/" + command["command_id"], headers=headers)
        assert receipt.status_code == 200 and receipt.json() == first.json()
        assert send(client, headers, identifier, command).json() == first.json()
        assert queue.service.get_batch(batch).status == "paused" and len(providers["start"]) == 1


@pytest.mark.slow
def test_restart_requires_new_authenticated_review_and_preserves_upload_owner(service, queue, providers):
    identifier = conversation()
    with _client(service) as client:
        _, first = bootstrap(client)
        batch, upload = uploaded(client, first)
        _, original = reviewed(client, first, identifier, batch)
        assert send(client, first, identifier, original).json()["processing"] == "admitted"
        queue.service.processing_policy_resolver = None
        assert queue.service.claim_next("restarted-worker") is None
        assert queue.service.get_batch(batch).status == "paused"
        _, new = bootstrap(client)
        _, replacement = reviewed(client, new, identifier, batch)
        result = send(client, new, identifier, replacement)
        assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
        proof = queue.service.processing_admission(batch)
        assert proof["owner_id"] == upload["client_session_id"]
        assert proof["processing_owner_id"] == new["X-Client-Session"]
        assert proof["processing_command_id"] == replacement["command_id"]
        assert queue.service.claim_next("restarted-worker").status == "indexing"
        denied = client.get(base(identifier) + "/commands/" + original["command_id"], headers=new)
        assert denied.status_code == 409, denied.text


def test_auth_revocation_after_http_admission_prevents_worker_factory(service, queue, providers):
    from fastapi.testclient import TestClient
    from row_bot.access.config import AccessConfig, DeploymentMode
    from row_bot.access.request_context import SessionIdentity
    from row_bot.api.v1.routes import create_client_platform_app
    active = {"value": True}
    identifier = conversation()
    app = create_client_platform_app(service, access_config=AccessConfig(deployment_mode=DeploymentMode.SERVER),
        session_authenticator=lambda _scope, _provenance: SessionIdentity("synthetic-device", "synthetic-auth") if active["value"] else None,
        choices=lambda: {"models": [], "capabilities": []})
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        _, command = reviewed(client, headers, identifier, batch)
        result = send(client, headers, identifier, command)
        assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
        active["value"] = False
        assert queue.service.claim_next("late-worker") is None
        assert queue.service.get_batch(batch).status == "paused" and providers["factory"] == []
        assert client.get(base(identifier) + "/commands/" + command["command_id"], headers=headers).status_code == 401


@pytest.mark.slow
def test_new_authenticated_admission_waits_for_actual_old_worker_scope_exit(service, queue, providers):
    identifier = conversation()
    with _client(service) as client:
        _, first = bootstrap(client)
        batch, upload = uploaded(client, first)
        _, original = reviewed(client, first, identifier, batch)
        assert send(client, first, identifier, original).json()["processing"] == "admitted"
        proof = queue.service.processing_admission(batch)
        with queue.service.processing_scope(batch):
            queue.service.pause_batch(batch)
            _, new = bootstrap(client)
            _, premature = reviewed(client, new, identifier, batch)
            blocked = send(client, new, identifier, premature)
            assert blocked.status_code == 200 and blocked.json()["status"] == "partial", blocked.text
            assert queue.service.processing_admission(batch) == proof
        # A fresh explicit review is needed after actual old-stage cleanup;
        # the uncertain original command is never replayed as a new effect.
        _, replacement = reviewed(client, new, identifier, batch)
        admitted = send(client, new, identifier, replacement)
        assert admitted.status_code == 200 and admitted.json()["processing"] == "admitted", admitted.text
        current = queue.service.processing_admission(batch)
        assert current["owner_id"] == upload["client_session_id"]
        assert current["processing_owner_id"] == new["X-Client-Session"]
        assert current["processing_command_id"] == replacement["command_id"]
        assert send(client, new, identifier, premature).json() == blocked.json()
        assert queue.service.processing_admission(batch) == current


@pytest.mark.slow
@pytest.mark.parametrize("change", ["model", "credential", "profile"])
def test_in_scope_current_policy_change_denies_embedding_without_legacy_fallback(service, queue, providers, change):
    from row_bot import threads
    identifier = conversation()
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        _, command = reviewed(client, headers, identifier, batch)
        result = send(client, headers, identifier, command)
        assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
        with queue.service.processing_scope(batch) as worker:
            if change == "model":
                threads._set_thread_model_override(identifier, "model:openai:gpt-4o-mini")
            elif change == "credential":
                providers["secret"] = "changed-synthetic-credential"
            else:
                # Canonical metadata setter preserves the same conversation ID.
                threads.create_thread("Synthetic changed policy", thread_id=identifier,
                    model_override="model:openai:gpt-4o", approval_mode="approve", agent_profile_id="research",
                    seed_default_skills=False)
            with pytest.raises(Exception, match="document_processing_policy_changed|document_processing_denied"):
                worker.embedding.embed_documents(["must not reach provider"])
        assert providers["embed"] == providers["chat"] == []


def test_the_model_chosen_for_documents_wins_over_the_conversations(service, queue, providers):
    """U45: processing reads the model picked in the queue, not the open conversation's."""
    import json as _json

    from row_bot.data_paths import get_row_bot_data_dir

    identifier = conversation()
    chosen = get_row_bot_data_dir() / "document_processing.json"
    chosen.write_text(_json.dumps({"model": "model:openai:gpt-4o-mini"}), encoding="utf-8")
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, command = reviewed(client, headers, identifier, batch)
        assert review["chat"]["model_ref"] == "model:openai:gpt-4o-mini"
        # Choosing another model after the review makes it stale.
        chosen.write_text(_json.dumps({"model": "model:openai:gpt-4o"}), encoding="utf-8")
        stale = send(client, headers, identifier, command)
        assert stale.status_code == 409, stale.text
        assert providers["factory"] == []
        chosen.unlink()
        review, _ = reviewed(client, headers, identifier, batch)
        assert review["chat"]["model_ref"] == "model:openai:gpt-4o"


def test_settings_processes_without_a_conversation_with_the_default_model_and_ask(service, queue, providers):
    from row_bot.application.document_processing import SETTINGS_PROCESSING_SCOPE
    from row_bot.providers.saved_model_settings import update_saved_model_settings
    update_saved_model_settings(lambda current: {**current, "model": "model:openai:gpt-4o-mini"})
    # Whichever chat was open last (here a blocked one) plays no part.
    conversation(approval="block")
    with _client(service) as client:
        _, headers = bootstrap(client)
        batch, _ = uploaded(client, headers)
        review, command = reviewed(client, headers, SETTINGS_PROCESSING_SCOPE, batch)
        assert review["conversation_id"] == SETTINGS_PROCESSING_SCOPE
        assert review["chat"]["model_ref"] == "model:openai:gpt-4o-mini"
        assert providers["factory"] == providers["start"] == []
        forged = {**command, "payload": {**command["payload"], "review_id": "forged"}}
        assert send(client, headers, SETTINGS_PROCESSING_SCOPE, forged).status_code in {403, 409}
        result = send(client, headers, SETTINGS_PROCESSING_SCOPE, command)
        assert result.status_code == 200 and result.json()["processing"] == "admitted", result.text
        proof = queue.service.processing_admission(batch)
        assert proof["conversation_id"] == SETTINGS_PROCESSING_SCOPE
        # The worker resolves the same scope again for each stage.
        assert queue.service.claim_next("synthetic-worker").status == "indexing"
