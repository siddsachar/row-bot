"""Settings › Voice › Voice models: each downloaded model can be removed (S10)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.subsystem


def test_each_voice_model_is_removed_on_its_own_and_the_service_lets_go_of_it(
    tmp_path, monkeypatch, reload_for_data_dir
):
    monkeypatch.delenv("ROW_BOT_WHISPER_CACHE_DIR", raising=False)
    data = tmp_path / "row-bot"
    data.mkdir()
    (voice,) = reload_for_data_dir(data, "row_bot.voice")
    from row_bot.application.settings_commands import _run_voice_action
    from row_bot.data_paths import downloads_dir

    models = downloads_dir()
    kokoro = models / "kokoro"
    whisper = models / "cache" / "whisper" / "models--Systran--faster-whisper-base"
    sensevoice = models / "cache" / "sensevoice" / "iic" / "SenseVoiceSmall"
    other = models / "models" / "speech" / "keep.bin"
    for path in (kokoro / "voices-v1.0.bin", whisper / "model.bin", sensevoice / "model.pt", other):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    settings = data / "voice_settings.json"
    settings.write_text(
        json.dumps({"whisper_model": "base", "sensevoice_model_path": str(sensevoice)}),
        encoding="utf-8",
    )
    service = SimpleNamespace(
        _whisper_model=object(), _funasr_provider=object(), _sensevoice_model_path=str(sensevoice)
    )
    monkeypatch.setattr(voice, "_instance", service)

    _run_voice_action("whisper.remove")
    assert not (models / "cache" / "whisper").exists()
    assert service._whisper_model is None
    assert (kokoro / "voices-v1.0.bin").is_file() and (sensevoice / "model.pt").is_file()

    _run_voice_action("sensevoice.remove")
    assert not (models / "cache" / "sensevoice").exists()
    assert json.loads(settings.read_text(encoding="utf-8")) == {"whisper_model": "base"}
    assert service._funasr_provider is None and service._sensevoice_model_path == ""

    _run_voice_action("tts.remove")
    assert not kokoro.exists()
    assert other.read_bytes() == b"x"

    # Removing again is quiet: there's nothing left to delete.
    assert voice.remove_voice_model("tts") is False
