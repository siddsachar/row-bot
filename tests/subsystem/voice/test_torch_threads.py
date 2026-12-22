"""PyTorch's threads start before PyTorch is imported, so Windows never stops Row-Bot while they do.

A fake PyTorch on the path and a fake library record the order; the last test uses the real ones.
"""

from __future__ import annotations

import subprocess
import sys
import types

import pytest

from row_bot import torch_threads

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


@pytest.fixture
def order(monkeypatch, tmp_path):
    """What happened, in order, on a Windows computer whose PyTorch brings Intel's library."""
    log: list[str] = []
    library = tmp_path / "torch" / "lib" / "libiomp5md.dll"
    library.parent.mkdir(parents=True)
    library.write_bytes(b"")
    (tmp_path / "torch" / "__init__.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    monkeypatch.setattr(torch_threads.sys, "platform", "win32")

    def load(path: str):
        assert path == str(library)
        return types.SimpleNamespace(omp_in_parallel=lambda: log.append("threads"))

    monkeypatch.setattr(torch_threads.ctypes, "CDLL", load)
    return log


def _model_class(log: list[str]) -> type:
    return type("Model", (), {"__init__": lambda self, *args, **kwargs: log.append("model")})


def test_memory_search_starts_the_threads_before_its_model(order, monkeypatch, tmp_path):
    from row_bot import embedding_providers

    fake = types.ModuleType("langchain_huggingface")
    fake.HuggingFaceEmbeddings = _model_class(order)
    monkeypatch.setitem(sys.modules, "langchain_huggingface", fake)
    monkeypatch.setattr(embedding_providers, "ensure_embedding_runtime_available", lambda _cfg=None: None)
    monkeypatch.setattr(embedding_providers, "_require_cached_snapshot", lambda _key: tmp_path)

    embedding_providers._build_local_provider({"provider": "local", "local_model": "mxbai-large-v1"})

    assert order == ["threads", "model"]


def test_dictation_starts_the_threads_before_its_model(order, monkeypatch, tmp_path):
    import row_bot.voice as voice

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = _model_class(order)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(voice, "whisper_cache_dir", lambda: tmp_path / "whisper")

    voice.VoiceService()._ensure_whisper(allow_download=False)

    assert order == ["threads", "model"]


def test_nothing_is_loaded_where_it_does_not_apply(order, monkeypatch, tmp_path):
    (tmp_path / "torch" / "lib" / "libiomp5md.dll").unlink()  # A PyTorch without the library.
    torch_threads.start()
    monkeypatch.setitem(sys.modules, "torch", types.ModuleType("torch"))  # Imported already.
    torch_threads.start()
    monkeypatch.delitem(sys.modules, "torch")
    monkeypatch.setattr(torch_threads.sys, "platform", "darwin")
    torch_threads.start()
    assert order == []


@pytest.mark.slow
def test_the_real_pytorch_still_loads_with_the_same_number_of_threads():
    pytest.importorskip("torch")
    count = "import torch; print(torch.get_num_threads())"
    early = "from row_bot import torch_threads; torch_threads.start(); " + count
    plain, first = (subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
                    for code in (count, early))
    assert first.returncode == 0, first.stderr
    assert first.stdout == plain.stdout
