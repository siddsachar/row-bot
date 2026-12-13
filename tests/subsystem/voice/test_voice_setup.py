"""Set up voice (5.5.1): what the saved Talk, Dictate and spoken-reply choices still need downloaded.

Reading it downloads nothing and changes no choice; running it downloads only what is missing.
"""
from __future__ import annotations

import pytest

from row_bot.voice import setup as voice_setup
from row_bot.voice.runtime import VoiceRuntimeSettings

pytestmark = pytest.mark.subsystem


@pytest.fixture
def voice(tmp_path, monkeypatch):
    """A computer with nothing downloaded, the default choices, and installers that only record."""
    import row_bot.tts
    import row_bot.voice
    import row_bot.voice.runtime

    state = {"settings": VoiceRuntimeSettings(), "kokoro": False, "installed": [], "keys": set()}
    cache = tmp_path / "whisper"
    monkeypatch.setattr(row_bot.voice, "whisper_cache_dir", lambda: cache)
    monkeypatch.setattr(row_bot.voice, "_load_voice_settings", lambda: {"whisper_model": "small"})
    monkeypatch.setattr(row_bot.voice.runtime, "load_voice_runtime_settings", lambda: state["settings"])
    monkeypatch.setattr(row_bot.tts.TTSService, "is_installed", lambda self: state["kokoro"])
    monkeypatch.setattr(row_bot.tts.TTSService, "download_model", lambda self: state["installed"].append("kokoro"))
    monkeypatch.setattr(voice_setup, "install_whisper", lambda: state["installed"].append("whisper"))
    monkeypatch.setattr("row_bot.voice.cloud_speech.key_saved", lambda option: option.id in state["keys"])

    def whisper_there() -> None:
        folder = cache / "models--Systran--faster-whisper-small"
        folder.mkdir(parents=True)
        (folder / "model.bin").write_bytes(b"x")

    state["whisper_there"] = whisper_there
    return state


def test_a_fresh_computer_needs_whisper_for_talk_and_dictate_and_kokoro_for_replies(voice):
    parts = voice_setup.missing()

    assert [(part.id, part.used_for) for part in parts] == [
        ("whisper", "Talk and Dictate"), ("kokoro", "spoken replies and Read aloud")]
    assert parts[0].words == "Whisper small speech model (about 244 MB, from Hugging Face)"
    assert voice["installed"] == []


def test_run_downloads_only_what_is_missing(voice):
    voice["whisper_there"]()

    done = voice_setup.run()

    assert voice["installed"] == ["kokoro"]
    assert done == ["Kokoro voice downloaded."]


def test_nothing_is_missing_once_both_are_there(voice):
    voice["whisper_there"]()
    voice["kokoro"] = True

    assert voice_setup.missing() == []
    assert voice_setup.run() == []
    assert voice["installed"] == []


def test_a_cloud_service_with_its_key_needs_no_local_download(voice):
    from row_bot.voice import cloud_speech

    listen = next(option for option in cloud_speech.OPTIONS if option.part == "listen")
    speak = next(option for option in cloud_speech.OPTIONS if option.part == "speak")
    voice["settings"] = VoiceRuntimeSettings(talk_provider=listen.id, speech_output_provider=speak.id)
    voice["keys"] = {listen.id, speak.id}

    assert [(part.id, part.used_for) for part in voice_setup.missing()] == [("whisper", "Dictate")]


def test_a_cloud_service_without_its_key_falls_back_to_the_local_models(voice):
    from row_bot.voice import cloud_speech

    speak = next(option for option in cloud_speech.OPTIONS if option.part == "speak")
    voice["settings"] = VoiceRuntimeSettings(speech_output_provider=speak.id)

    assert [part.id for part in voice_setup.missing()] == ["whisper", "kokoro"]
