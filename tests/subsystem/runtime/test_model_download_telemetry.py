"""A model download asks for the model's files and nothing else, from the moment a Row-Bot process starts.

Hugging Face's libraries read their switch once, when they are imported, so each test starts a process of its own, with
none of the switches in its environment and an AI coding agent's variable for the library to find. The Hub is a fake on
loopback, and a lookup of any other name fails the process.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.helpers.fake_hugging_face import SNAPSHOT_FILES, fake_hub

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

SEARCH_MODEL = "mixedbread-ai/mxbai-embed-large-v1"
WHISPER = "Systran/faster-whisper-tiny"
WHISPER_FILES = {"config.json": b"{}", "model.bin": b"weights", "tokenizer.json": b'{"version": "1.0"}',
                 "vocabulary.txt": b"tea"}
SWITCHES = ("HF_HUB_DISABLE_TELEMETRY", "DISABLE_TELEMETRY", "DO_NOT_TRACK", "HF_XET_TELEMETRY_ENABLED",
            "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_TOKEN", "HF_HUB_CACHE", "HF_XET_CACHE")
LOOPBACK_ONLY = """
    import socket
    _look_up = socket.getaddrinfo

    def look_up(host, *args, **kwargs):
        if str(host) not in ("127.0.0.1", "localhost"):
            import os
            print("looked up", host, flush=True)
            os._exit(3)
        return _look_up(host, *args, **kwargs)

    socket.getaddrinfo = look_up
"""


def _row_bot(tmp_path: Path, script: str, *, timeout: float = 120, **environment: str) -> str:
    """Run *script* as a new Row-Bot process and return what it printed."""
    root = Path(__file__).parents[3]
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {name: value for name, value in os.environ.items() if name.upper() not in SWITCHES}
    env.update(ROW_BOT_DATA_DIR=str(tmp_path / "data"), ROW_BOT_DOWNLOADS_DIR=str(tmp_path / "models"),
               ROW_BOT_INSTALL_COUNT="0", HOME=str(home), USERPROFILE=str(home), HF_HOME=str(tmp_path / "hf"),
               AI_AGENT="some-agent", NO_PROXY="*", PYTHONPATH=os.pathsep.join([str(root / "src"), str(root)]))
    env.update(environment)
    done = subprocess.run([sys.executable, "-c", textwrap.dedent(LOOPBACK_ONLY) + textwrap.dedent(script)], env=env,
                          cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    assert done.returncode == 0, done.stdout[-500:] + done.stderr[-3000:]
    return done.stdout


def _asked_only_for(hub, repo: str) -> None:
    assert hub.gets, "nothing was downloaded"
    assert [path for path in hub.paths if repo not in path] == []
    assert [agent for agent in hub.agents if "agent/" in agent or "torch/" in agent] == []


def test_a_whisper_download_asks_only_for_its_files_and_the_programs_row_bot_starts_inherit_the_switch(tmp_path):
    script = """
        import os, subprocess, sys
        from row_bot import voice
        from row_bot.api_keys import child_environment

        # From the start, before anything is downloaded.
        child = [sys.executable, "-c", "import os; print(os.environ.get('HF_HUB_DISABLE_TELEMETRY'))"]
        print(subprocess.run(child, env=child_environment(), capture_output=True, text=True).stdout)
        # The part that moves the files reports each transfer on its own, unless the same switch is on.
        from hf_xet import XetConfig
        assert XetConfig().get("telemetry.enabled") is False

        voice._download_whisper("tiny", None)
        assert voice.whisper_installed("tiny")
    """
    with fake_hub(files=WHISPER_FILES, repo_id=WHISPER) as hub:
        assert _row_bot(tmp_path, script, HF_ENDPOINT=hub.url).split() == ["1"]
    _asked_only_for(hub, WHISPER)
    assert not (tmp_path / "hf" / ".agent_harnesses.json").exists()


def test_a_search_model_download_asks_only_for_its_files_and_loading_it_asks_for_nothing(tmp_path):
    """Hugging Face's library was loaded by the lookup first, as in Row-Bot's server, so it has read its switch."""
    script = """
        import os, sys, types
        from row_bot import embedding_providers

        # The model itself is not loaded here (the slow test below does): what it would be loaded from is. Set up before
        # the download, which ends by loading the model in the background.
        loaded = []
        stand_in = types.ModuleType("langchain_huggingface")
        stand_in.HuggingFaceEmbeddings = lambda **options: loaded.append(options) or stand_in
        sys.modules["langchain_huggingface"] = stand_in
        embedding_providers.ensure_embedding_runtime_available = lambda cfg=None: None
        embedding_providers.torch_threads.start = lambda: None

        assert embedding_providers._cached_snapshot("mxbai-large-v1") is None
        embedding_providers.download_local_embedding_model("mxbai-large-v1")
        print("downloaded", flush=True)
        embedding_providers._build_local_provider({"provider": "local", "local_model": "mxbai-large-v1"})
        assert loaded  # once here, and perhaps once in the background
        for options in loaded:
            assert os.path.isdir(options["model_name"]) and options["model_kwargs"]["local_files_only"] is True
    """
    with fake_hub(files=SNAPSHOT_FILES, repo_id=SEARCH_MODEL) as hub:
        _row_bot(tmp_path, script, HF_ENDPOINT=hub.url)
    _asked_only_for(hub, SEARCH_MODEL)
    assert all(count == 1 for count in hub.gets.values())
    assert not (tmp_path / "hf" / ".agent_harnesses.json").exists()


def test_learnings_calls_report_nothing_even_when_the_library_was_loaded_first(tmp_path):
    """As its results are read from the person's private repository, with their own sign-in and no other token."""
    script = """
        import os
        import huggingface_hub.constants

        from row_bot.learning.remote import hub
        hub.ENDPOINT = os.environ["HF_ENDPOINT"]
        print(hub.HfHub(lambda: "sign-in").read_text("me/results", "model", "manifest.json"))
    """
    with fake_hub(files={"manifest.json": b"whole"}, repo_id="me/results") as hub:
        assert _row_bot(tmp_path, script, HF_ENDPOINT=hub.url, HF_TOKEN="found-on-the-computer").split() == ["whole"]
    _asked_only_for(hub, "me/results")
    assert set(hub.tokens) == {"Bearer sign-in"}


@pytest.mark.slow
def test_the_real_libraries_ask_only_for_the_models_files_when_they_load_them(tmp_path):
    """faster-whisper's own download, and a tiny real search model downloaded, loaded and asked for a vector."""
    build = """
        import sys
        from pathlib import Path
        from transformers import BertConfig, BertModel, BertTokenizerFast

        out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__import__("os").environ["TINY_MODEL"])
        out.mkdir()
        words = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "tea", "milk"]
        (out / "vocab.txt").write_text("\\n".join(words), encoding="utf-8")
        BertModel(BertConfig(vocab_size=7, hidden_size=8, num_hidden_layers=1, num_attention_heads=1,
                             intermediate_size=8, max_position_embeddings=16)).save_pretrained(out)
        BertTokenizerFast(vocab_file=str(out / "vocab.txt")).save_pretrained(out)
    """
    tiny = tmp_path / "tiny"
    _row_bot(tmp_path, build, timeout=300, TINY_MODEL=str(tiny))
    files = {path.name: path.read_bytes() for path in tiny.iterdir()}

    search = """
        from row_bot import embedding_providers

        embedding_providers.download_local_embedding_model("mxbai-large-v1")
        model = embedding_providers._build_local_provider({"provider": "local", "local_model": "mxbai-large-v1"})
        assert len(model.embed_query("tea milk")) == 8
    """
    with fake_hub(files=files, repo_id=SEARCH_MODEL) as hub:
        _row_bot(tmp_path, search, timeout=300, HF_ENDPOINT=hub.url)
    _asked_only_for(hub, SEARCH_MODEL)

    whisper = """
        from row_bot import voice

        voice._save_voice_settings({"whisper_model": "tiny"})
        try:
            voice.VoiceService()._ensure_whisper(allow_download=True)
        except RuntimeError as error:  # the fake weights aren't a model: it got as far as opening them
            print(error)
    """
    with fake_hub(files=WHISPER_FILES, repo_id=WHISPER) as hub:
        _row_bot(tmp_path, whisper, timeout=300, HF_ENDPOINT=hub.url)
    _asked_only_for(hub, WHISPER)


def test_a_sensevoice_download_carries_no_id_that_lasts(tmp_path):
    """ModelScope's library would make one ID, keep it in the person's home and send it every time."""
    agents: list[str] = []

    class NotHere(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            agents.append(self.headers.get("User-Agent", ""))
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_HEAD = do_POST = do_GET

        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), NotHere)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    script = """
        from row_bot import disk_space
        from row_bot.voice import local_provider

        disk_space.require = lambda *args, **kwargs: None
        local_provider.sensevoice_platform_support = lambda: (True, "")
        local_provider.missing_funasr_packages = lambda: []
        for _ in range(2):
            try:
                local_provider.install_sensevoice_model()
            except Exception as error:
                print(type(error).__name__)
    """
    try:
        _row_bot(tmp_path, script, MODELSCOPE_ENDPOINT=f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
    ids = {part.removeprefix("session_id/") for agent in agents for part in agent.split("; ")
           if part.startswith("session_id/")}
    assert len(ids) >= 2, agents
    assert not list((tmp_path / "home").rglob("session"))
