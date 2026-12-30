"""The search model's files: all here, some (a download that stopped) or none, and a Download that says why it
stopped and carries on from the files it has, also where Windows doesn't let Row-Bot make links."""
from __future__ import annotations

import errno
import os
import sys
import threading
from pathlib import Path

import httpx
import pytest

from tests.helpers.fake_hugging_face import COMMIT, SNAPSHOT_FILES, fake_hub, write_snapshot

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

REPO = "mixedbread-ai/mxbai-embed-large-v1"


@pytest.fixture
def caches(tmp_path, monkeypatch):
    """Row-Bot's models folder and the shared Hugging Face cache, both in the test's folder, and a hub that reads
    nothing of this computer's own: its home, its offline switch and its list of agents are the test's."""
    from huggingface_hub import constants
    from huggingface_hub.utils import _detect_agent

    monkeypatch.setenv("ROW_BOT_DOWNLOADS_DIR", str(tmp_path / "models"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf-home"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "shared-cache"))
    monkeypatch.setenv("HF_XET_CACHE", str(tmp_path / "xet"))
    for name in ("HF_HUB_OFFLINE", "HF_HUB_DISABLE_TELEMETRY", "DO_NOT_TRACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", False)
    monkeypatch.setattr(constants, "HF_HUB_DISABLE_TELEMETRY", False)
    monkeypatch.setattr(constants, "AGENT_HARNESSES_PATH", str(tmp_path / "hf-home" / ".agent_harnesses.json"))
    monkeypatch.setattr(_detect_agent, "_registry", None)
    return tmp_path / "models" / "cache" / "embeddings", tmp_path / "shared-cache"


def _windows_error(code: int, message: str) -> OSError:
    """The OSError Windows raises with *code*: only Windows reads ``OSError``'s fourth argument as ``winerror``."""
    error = OSError(None, message)
    error.winerror = code
    return error


@pytest.mark.parametrize(("leave_out", "state"), [
    ((), "complete"),
    (("model.safetensors",), "partial"),
    (("tokenizer.json",), "partial"),
    (("1_Pooling/config.json",), "partial"),
])
def test_a_download_that_stopped_is_partly_downloaded_not_missing(caches, leave_out, state):
    from row_bot.search_model_files import files_state

    own, _shared = caches
    assert files_state(REPO) == "missing"
    write_snapshot(own, REPO, leave_out=leave_out)
    assert files_state(REPO) == state


def test_a_download_that_stopped_before_any_snapshot_is_partly_downloaded(caches):
    from row_bot.search_model_files import files_state

    own, _shared = caches
    blobs = own / ("models--" + REPO.replace("/", "--")) / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "abc.incomplete").write_bytes(b"half")
    assert files_state(REPO) == "partial"


def test_one_downloaded_before_5_5_into_the_shared_cache_counts(caches):
    from row_bot.search_model_files import files_state

    own, shared = caches
    write_snapshot(own, REPO, leave_out=("model.safetensors",))
    write_snapshot(shared, REPO)
    assert files_state(REPO) == "complete"


def test_the_shared_cache_is_found_in_the_home_folder_on_every_system(monkeypatch, tmp_path):
    """macOS and Linux have no USERPROFILE: a model downloaded there before 5.5 was called missing."""
    from row_bot.search_model_files import cache_roots

    for name in ("HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda path: path.replace("~", str(tmp_path / "home"), 1))
    monkeypatch.delenv("USERPROFILE", raising=False)
    assert cache_roots()[1:] == [tmp_path / "home" / ".cache" / "huggingface" / "hub"]


@pytest.fixture
def loads(caches, monkeypatch):
    """The search model's real load, up to reading its files, with nothing remembered from before."""
    from row_bot import embedding_providers

    embedding_providers.release_embedding_resources("test", collect=False)
    monkeypatch.setattr(embedding_providers, "ensure_embedding_runtime_available", lambda _config: None)
    monkeypatch.setattr(embedding_providers, "_build_provider",
                        lambda config: str(embedding_providers._require_cached_snapshot(config["local_model"])))
    yield embedding_providers
    embedding_providers.release_embedding_resources("test", collect=False)


LOCAL = {"provider": "local", "local_model": "mxbai-large-v1"}


def test_files_that_appear_another_way_are_noticed_without_a_restart(caches, loads):
    """A restored folder, or another Row-Bot's download: "missing" was remembered until a restart."""
    from row_bot.application.settings_snapshot import _local_embedding_status

    own, _shared = caches
    with pytest.raises(loads.LocalEmbeddingUnavailable):
        loads.get_embedding_provider_for_recall(LOCAL)
    assert _local_embedding_status(LOCAL)["state"] == "missing"
    snapshot = write_snapshot(own, REPO)
    assert _local_embedding_status(LOCAL)["state"] == "cached"
    assert loads.get_embedding_provider_for_recall(LOCAL) == str(snapshot)  # And search uses it.
    assert _local_embedding_status(LOCAL)["state"] == "ready"


def test_files_that_are_here_but_cannot_be_loaded_are_not_called_missing_or_ready(caches, loads):
    """The files are all here, but the Hub's own record of them isn't: Repair helps, a Download would do nothing."""
    from row_bot.application.settings_snapshot import _local_embedding_status

    own, _shared = caches
    snapshot = write_snapshot(own, REPO)
    (snapshot.parent.parent / "refs" / "main").unlink()
    for load in (loads.get_embedding_provider_for_recall, loads.get_embedding_provider,
                 loads.get_embedding_provider_for_recall):
        with pytest.raises(loads.LocalEmbeddingUnavailable) as stopped:
            load(LOCAL)
        assert stopped.value.code == "local_model_failed"
        assert _local_embedding_status(LOCAL)["state"] == "failed"


def test_settings_says_partly_downloaded_and_download_finishes_it(caches, monkeypatch):
    from row_bot import embedding_providers
    from row_bot.application import settings_snapshot

    own, _shared = caches
    write_snapshot(own, REPO, leave_out=("model.safetensors",))
    config = {"provider": "local", "local_model": "mxbai-large-v1"}

    # Before the search model's code is loaded, and after.
    monkeypatch.setitem(sys.modules, "row_bot.embedding_providers", None)
    assert settings_snapshot._local_embedding_status(config)["state"] == "partial"
    monkeypatch.setitem(sys.modules, "row_bot.embedding_providers", embedding_providers)
    status = embedding_providers.get_local_embedding_status(config=config)
    assert status["state"] == "partial"
    assert status["detail"].startswith("Partly downloaded: Download finishes it")

    # Download doesn't take the partial snapshot for a finished one: it carries on downloading.
    asked = []
    monkeypatch.setattr("row_bot.hugging_face.download", lambda **request: asked.append(request) or str(own))
    monkeypatch.setattr(embedding_providers, "get_embedding_config", lambda: {"provider": "cloud"})
    embedding_providers.download_local_embedding_model("mxbai-large-v1")
    assert len(asked) == 1 and asked[0]["repo_id"] == REPO and not asked[0]["force_download"]


def test_without_permission_to_make_links_several_workers_still_download_every_file(caches, monkeypatch):
    """WinError 1314: making a link needs Developer Mode or an administrator on Windows. Hub 2.8 checks first, then
    copies, also when four files finish at once (an earlier hub used links it hadn't checked)."""
    from huggingface_hub import file_download

    from row_bot import hugging_face
    from row_bot.search_model_files import snapshot_complete

    _own, _shared = caches
    # Short paths: past Windows' 260 characters the hub copies without trying a link at all.
    repo, cache = "fake/m", caches[0].parent.parent.parent / "m"
    links = []
    another = threading.Event()

    def no_privilege(src, dst, *args, **kwargs):
        links.append(dst)
        if len(links) == 1:
            # The first worker's check of the folder waits for another worker to reach a link too: an earlier hub
            # let that one link before the check had finished, and Windows' refusal stopped the download.
            another.wait(2)
        else:
            another.set()
        raise _windows_error(1314, "A required privilege is not held by the client")

    monkeypatch.setattr(os, "symlink", no_privilege)
    monkeypatch.setattr(file_download, "_are_symlinks_supported_in_dir", {})
    with fake_hub(files=SNAPSHOT_FILES, repo_id=repo) as hub:
        path = hugging_face.download(repo_id=repo, endpoint=hub.url, cache_dir=str(cache), max_workers=4,
                                     local_files_only=False)
    assert links  # it tried a link, and Windows refused
    for name, body in SNAPSHOT_FILES.items():
        copied = os.path.join(path, name)
        assert not os.path.islink(copied)
        with open(copied, "rb") as saved:
            assert saved.read() == body
    assert snapshot_complete(Path(path))


def test_download_again_carries_on_from_the_files_it_has(caches):
    from row_bot import hugging_face
    from row_bot.search_model_files import download_failure, files_state

    own, _shared = caches
    with fake_hub(files=SNAPSHOT_FILES, repo_id=REPO, fail={"model.safetensors": 20}) as hub:
        with pytest.raises(Exception) as stopped:
            hugging_face.download(repo_id=REPO, endpoint=hub.url, cache_dir=str(own), max_workers=4,
                                  local_files_only=False)
        message, remediation = download_failure(stopped.value)
        assert message == ("The search model couldn't be downloaded: Row-Bot couldn't reach Hugging Face, "
                           "where the search model comes from.")
        assert "what's already downloaded is kept" in remediation
        assert files_state(REPO) == "partial"
        fetched = dict(hub.gets)

        # Which other files finished before the download stopped depends on the four workers.
        snapshot = own / ("models--" + REPO.replace("/", "--")) / "snapshots" / COMMIT
        kept = {name for name in SNAPSHOT_FILES if (snapshot / name).is_file()}
        assert kept and "model.safetensors" not in kept

        hub.fail.clear()
        hugging_face.download(repo_id=REPO, endpoint=hub.url, cache_dir=str(own), max_workers=4,
                              local_files_only=False)
    assert files_state(REPO) == "complete"
    for name, body in SNAPSHOT_FILES.items():
        assert (snapshot / name).read_bytes() == body
    # The files it had are kept: only the ones it didn't have were fetched, each once.
    again = {name: hub.gets[name] - fetched.get(name, 0) for name in SNAPSHOT_FILES}
    assert again == {name: 0 if name in kept else 1 for name in SNAPSHOT_FILES}


def test_a_download_asks_hugging_face_for_the_model_and_nothing_else(caches, monkeypatch, tmp_path):
    """Hub 2.x would add the torch version and a detected AI agent to its User-Agent and fetch its list of agents
    from huggingface.co (the network guard fails a test that looks that name up), whatever the endpoint."""
    from huggingface_hub import constants

    from row_bot import hugging_face

    own, _shared = caches
    monkeypatch.setenv("AI_AGENT", "some-agent")
    with fake_hub(files=SNAPSHOT_FILES, repo_id=REPO) as hub:
        hugging_face.download(repo_id=REPO, endpoint=hub.url, cache_dir=str(own), max_workers=4,
                              local_files_only=False)
    assert hub.agents and not [agent for agent in hub.agents if "agent/" in agent or "torch/" in agent]
    assert not (tmp_path / "hf-home" / ".agent_harnesses.json").exists()
    assert constants.HF_HUB_DISABLE_TELEMETRY is True


@pytest.mark.parametrize(("error", "says", "then"), [
    (OSError(errno.ENOSPC, "No space left on device"), "the disk is full.", "Free some space"),
    (_windows_error(112, "Not enough space on the disk"), "the disk is full.", "Free some space"),
    (_windows_error(1314, "A required privilege is not held by the client"),
     "Windows didn't let Row-Bot make links in its models folder.", "Developer Mode"),
    (PermissionError(errno.EACCES, "Access is denied"), "Row-Bot wasn't allowed to write to its models folder.",
     "Settings › Storage"),
    (httpx.ConnectError("no route"), "Row-Bot couldn't reach Hugging Face, where the search model comes from.",
     "Check your connection"),
])
def test_a_download_that_stopped_names_why_and_that_download_again_keeps_the_files(error, says, then):
    from row_bot.search_model_files import download_failure

    wrapped = RuntimeError("snapshot_download failed")
    wrapped.__cause__ = error
    message, remediation = download_failure(wrapped)
    assert message == f"The search model couldn't be downloaded: {says}"
    assert then in remediation and remediation.endswith("what's already downloaded is kept.")
    assert "Press Download again" in remediation or "press Download again" in remediation


def test_a_download_that_stopped_for_a_reason_nobody_named_still_says_download_again_carries_on():
    from row_bot.search_model_files import download_failure

    assert download_failure(ValueError("odd")) == (
        "The search model couldn't be downloaded.",
        "Press Download again to carry on: what's already downloaded is kept. Settings › System › Logs says why.")
    assert download_failure(ValueError("odd"), repair=True) == (
        "The search model couldn't be repaired.", "Press Repair to try again. Settings › System › Logs says why.")


def test_the_words_name_the_search_models_page_as_settings_shows_it():
    """One place says where the search model is, so a move changes it once."""
    from row_bot.application.client_self import SETTINGS_PAGES
    from row_bot.search_model_files import SEARCH_MODEL_PAGE, SEARCH_MODEL_PLACE

    route, name = SEARCH_MODEL_PAGE
    assert SETTINGS_PAGES[route] == name and SEARCH_MODEL_PLACE == f"Settings › {name}"


@pytest.mark.parametrize("code", [
    "local_model_missing", "local_model_failed", "memory_index_pending", "memory_index_missing", "memory_index_stale",
    "document_index_stale", "document_index_unreadable", "search_key_missing", "search_model_missing",
])
def test_every_fix_for_search_names_the_search_models_page(code):
    from row_bot.memory_policy import fallback_next_action
    from row_bot.search_model_files import SEARCH_MODEL_PLACE

    said = fallback_next_action(code)
    assert SEARCH_MODEL_PLACE in said
    assert "Settings ›" not in said.replace(SEARCH_MODEL_PLACE, "")  # And no other page.


@pytest.mark.parametrize(("vectors", "missing_sources", "rebuild"), [
    ({"stale": True}, 0, True),
    ({"partial_documents": 2}, 0, True),
    ({"partial_documents": 2}, 1, False),  # A lost file is seen to in the library.
    ({}, 1, False),
])
def test_a_check_links_to_the_page_its_words_name(tmp_path, monkeypatch, vectors, missing_sources, rebuild):
    """After the search model moved, an index to rebuild still sent people to the documents, which have no Rebuild."""
    from row_bot import document_jobs, documents, status_checks
    from row_bot.application.client_diagnosis import fix_for_check, settings_href
    from row_bot.search_model_files import SEARCH_MODEL_PAGE

    class Queue:
        def list_document_records(self):
            return [{"original_name": "notes.md"}]

        def health(self):
            return {"db_ok": True, "missing_sources": missing_sources}

        def active_summary(self):
            return {}

    monkeypatch.setattr(document_jobs, "DocumentJobService", Queue)
    monkeypatch.setattr(documents, "load_processed_files", set)
    monkeypatch.setattr(documents, "document_vector_status", lambda: {"exists": True, **vectors})
    check = status_checks.check_document_store()
    assert check.status == "warn"
    fix = fix_for_check("documents", {"status": check.status, "name": check.name, "detail": check.detail,
                                      "settings_tab": check.settings_tab})
    if rebuild:
        route, name = SEARCH_MODEL_PAGE
        assert check.settings_tab == fix["name"] == name
        assert fix["href"].partition("#")[0] == f"/settings/{route}"
        assert settings_href("documents", check.settings_tab) == fix["href"]
    else:  # The library is in Knowledge; its settings are on Memory & documents.
        assert (fix["name"], fix["href"]) == ("Documents", "/?tab=knowledge&view=documents")
        assert settings_href("documents", check.settings_tab) == "/settings/knowledge"
    memory = fix_for_check("memory-index", {"status": "warn", "name": "Memory Index", "detail": "",
                                            "settings_tab": SEARCH_MODEL_PAGE[1]})
    assert rebuild == (fix["href"] == memory["href"])  # The memory index's Rebuild is there too.
