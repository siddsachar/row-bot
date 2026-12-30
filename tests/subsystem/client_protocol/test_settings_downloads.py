"""Settings' Install buttons say how big a download is and how far it is (N19)."""
from __future__ import annotations

import os
import sys
import threading
from types import SimpleNamespace

import pytest

from row_bot.application import settings_commands, settings_downloads
from row_bot.data_paths import get_row_bot_data_dir
from tests.subsystem.client_protocol.test_settings_snapshot_api import BASE, _execute, _review, api  # noqa: F401

pytestmark = pytest.mark.platform
DOWNLOADS = "/api/v1/settings/downloads"


def _row(field: str) -> dict:
    return next(row for row in settings_downloads.snapshot()["downloads"] if row["field"] == field)


def _seen(monkeypatch, field: str) -> list[int]:
    """Every figure Settings could have read for *field*, in order."""
    seen: list[int] = []
    received = settings_downloads.received

    def record(which: str, done: int) -> None:
        received(which, done)
        assert which == field
        seen.append(_row(field)["done_bytes"])

    monkeypatch.setattr(settings_downloads, "received", record)
    return seen


def test_settings_reads_how_far_kokoro_is_while_it_downloads(api, monkeypatch):  # noqa: F811
    import requests

    import row_bot.tts as tts

    client, headers, _data, _ = api
    half, go_on = threading.Event(), threading.Event()

    class Response:
        headers: dict[str, str] = {}

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            yield b"a" * 600
            half.set()
            assert go_on.wait(30)
            yield b"b" * 400

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response())
    monkeypatch.setattr(tts, "_MODEL_BYTES", 1000)
    monkeypatch.setattr(tts, "_VOICES_BYTES", 1000)
    monkeypatch.setattr(tts, "VOICE_DOWNLOAD_BYTES", 2000)
    monkeypatch.setattr(tts, "_MODEL_SHA256", None)
    monkeypatch.setattr(tts, "_VOICES_SHA256", None)

    def kokoro() -> dict:
        answer = client.get(DOWNLOADS, headers=headers)
        assert answer.status_code == 200, answer.text
        return next(row for row in answer.json()["downloads"] if row["field"] == "tts.install")

    assert kokoro() == {"field": "tts.install", "total_bytes": 2000, "done_bytes": 0, "running": False}
    request = {"settings_revision": client.get(BASE, headers=headers).json()["revision"], "page": "voice",
               "field": "tts.install", "value": True}
    review = _review(client, headers, request)
    results: list = []
    install = threading.Thread(target=lambda: results.append(_execute(client, headers, request, review)))
    install.start()
    try:
        assert half.wait(30)
        assert kokoro() == {"field": "tts.install", "total_bytes": 2000, "done_bytes": 600, "running": True}
    finally:
        go_on.set()
        install.join(30)
    assert results[0].json()["status"] == "completed"
    assert kokoro()["running"] is False


def test_the_voices_count_on_from_the_model(tmp_path, monkeypatch):
    import row_bot.tts as tts

    def download(_url, _dest, progress, *, size, sha256):
        progress(size)

    monkeypatch.setattr(tts, "_download_file", download)
    seen: list[int] = []
    tts.TTSService().download_model(seen.append)
    assert seen[-1] == tts.VOICE_DOWNLOAD_BYTES and seen == sorted(seen)


def _hugging_face(monkeypatch, snapshot_download) -> None:
    """Hugging Face's library as these downloads call it: one function, so a bare install runs them too."""
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))


def test_whisper_says_how_far_it_is_and_is_installed_only_once_the_model_is_there(tmp_path, monkeypatch):
    import row_bot.voice as voice

    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # A download must not load the recogniser and torch.
    monkeypatch.setenv("ROW_BOT_WHISPER_CACHE_DIR", str(tmp_path))
    service = voice.VoiceService()
    service._whisper_size = "base"
    monkeypatch.setattr(voice, "get_voice_service", lambda: service)
    monkeypatch.setattr(voice, "_load_voice_settings", lambda: {"whisper_model": "base"})
    monkeypatch.setattr("row_bot.disk_space.require", lambda *a, **k: None)
    monkeypatch.setattr(service, "_ensure_whisper", lambda allow_download=True: None)
    seen = _seen(monkeypatch, "whisper.install")

    def snapshot_download(*, repo_id, cache_dir, allow_patterns, tqdm_class):
        assert repo_id == "Systran/faster-whisper-base" and "model.bin" in allow_patterns
        # As Hugging Face does it: a bar of received bytes, one of written bytes and one that counts files.
        received, written = tqdm_class(total=0, unit="B"), tqdm_class(total=0, unit="B")
        files = tqdm_class(total=4)
        blobs = tmp_path / "models--Systran--faster-whisper-base" / "blobs"
        blobs.mkdir(parents=True)
        (blobs / "abc.incomplete").write_bytes(b"part")
        received.update(50_000_000)
        assert not service.whisper_model_available(), "half a model isn't one"
        written.update(40_000_000)
        files.update(1)
        received.update(97_882_941)
        written.update(107_882_941)
        model = blobs.parent / "snapshots" / "rev" / "model.bin"
        model.parent.mkdir(parents=True)
        model.write_bytes(b"model")

    _hugging_face(monkeypatch, snapshot_download)
    with settings_downloads.running("whisper.install"):
        settings_commands._run_voice_action("whisper.install")
        assert _row("whisper.install")["total_bytes"] == 147_882_941
    assert seen == [50_000_000, 147_882_941]
    assert service.whisper_model_available()


@pytest.mark.parametrize("field", ["local_model.download", "local_model.repair"])
def test_the_search_model_says_its_size_and_how_far_it_is(tmp_path, monkeypatch, field):
    from row_bot import embedding_config, embedding_providers

    config = {"provider": "local", "local_model": "mxbai-large-v1"}
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: config)
    monkeypatch.setattr(embedding_providers, "_cached_snapshot", lambda _model: None)
    monkeypatch.setattr(embedding_providers, "retry_local_embedding_load", lambda: {})
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.setenv("HF_XET_CACHE", "")
    assert _row(field) == {"field": field, "total_bytes": 671_401_370, "done_bytes": 0, "running": False}
    seen = _seen(monkeypatch, field)

    def snapshot_download(*, tqdm_class, **_request):
        # Its transfer library's logs and working files go where Row-Bot's data goes (N29).
        assert os.environ["HF_XET_CACHE"] == str(get_row_bot_data_dir() / "cache" / "xet")
        received = tqdm_class(total=0, unit="B")
        received.update(300_000_000)
        received.update(371_401_370)
        return str(tmp_path)

    _hugging_face(monkeypatch, snapshot_download)
    with settings_downloads.running(field):
        settings_commands._run_documents_action(field, tmp_path)
    assert seen == [300_000_000, 671_401_370]


def test_a_hugging_face_folder_the_person_chose_is_kept(monkeypatch):
    from row_bot.hugging_face import keep_logs_in_data_folder

    monkeypatch.setenv("HF_XET_CACHE", "")
    monkeypatch.setenv("HF_HOME", "/data/cache/huggingface")
    keep_logs_in_data_folder()
    assert os.environ["HF_XET_CACHE"] == ""


def test_sensevoice_is_measured_in_its_folder(tmp_path, monkeypatch):
    from row_bot.voice import local_provider

    monkeypatch.setattr(local_provider, "sensevoice_cache_dir", lambda: tmp_path)
    part = tmp_path / "models" / "iic" / "model.pt_0_99"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x" * 5000)
    assert _row("sensevoice.install")["done_bytes"] == 0, "nothing runs"
    with settings_downloads.running("sensevoice.install"):
        assert _row("sensevoice.install") == {"field": "sensevoice.install", "total_bytes": 940_020_899,
                                              "done_bytes": 5000, "running": True}


@pytest.mark.parametrize(("system", "machine", "size"), [
    ("Windows", "AMD64", 32_739_105), ("Windows", "ARM64", 30_478_891), ("Darwin", "arm64", 70_933_892)])
def test_cua_drivers_size_is_known_before_it_is_installed_and_its_download_says_how_far(
        tmp_path, monkeypatch, system, machine, size):
    from row_bot.computer_use import readiness
    from row_bot.integrations import safe
    from row_bot.mcp_client import requirements

    monkeypatch.setattr(readiness, "platform", SimpleNamespace(system=lambda: system, machine=lambda: machine))
    monkeypatch.setattr(requirements, "runtimes_dir", lambda: tmp_path / "runtimes")
    assert _row("computer_use.install") == {"field": "computer_use.install", "total_bytes": size, "done_bytes": 0,
                                            "running": False}
    seen = _seen(monkeypatch, "computer_use.install")

    def fetch(_url, *, progress, **_options):
        progress(1_000_000, size)
        progress(size, size)
        return b"not the reviewed archive"

    monkeypatch.setattr(safe, "fetch", fetch)
    with settings_downloads.running("computer_use.install"), pytest.raises(RuntimeError, match="checksum"):
        settings_commands._run_system_action("computer_use.install")
    assert seen == [1_000_000, size]
    assert _row("computer_use.install")["running"] is False


def test_a_computer_cua_has_no_driver_for_lists_no_driver(monkeypatch):
    from row_bot.computer_use import readiness

    monkeypatch.setattr(readiness, "platform", SimpleNamespace(system=lambda: "Linux", machine=lambda: "x86_64"))
    assert [row["field"] for row in settings_downloads.snapshot()["downloads"]] == [
        "tts.install", "sensevoice.install", "browser.install", "whisper.install", "local_model.download",
        "local_model.repair"]


def test_the_browsers_size_is_the_one_every_offer_reads(monkeypatch):
    """U36: Settings, its confirmation and the chat's card say the same, "about" when it isn't known."""
    from row_bot import self_settings
    from row_bot.browser import runtime

    setting = next(row for row in self_settings.SETTINGS if row.id == "browser_runtime")
    monkeypatch.setattr(runtime, "check_managed_browser_runtime", lambda: SimpleNamespace(ready=False))
    for download, words in ((runtime.BrowserDownload(287_778_506, about=False), "288 MB"),
                            (runtime.BrowserDownload(300_000_000, about=True), "about 300 MB")):
        monkeypatch.setattr(runtime, "browser_download", lambda download=download: download)
        row = _row("browser.install")
        assert (row["total_bytes"], row.get("about", False)) == (download.size_bytes, download.about)
        assert download.words == words
        change = self_settings._prepare_browser_runtime(setting, "now")
        assert f"({words})" in change.question and f"{words} from cdn.playwright.dev" in change.description
