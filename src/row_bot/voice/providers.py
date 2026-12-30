"""Resolve the speech providers that browser Talk and Dictation use.

Resolution happens for each request at the admitted worker boundary, so a
changed Voice setting applies to the next utterance or reply. Every provider
here works on bytes: none opens a host microphone or speaker, and none
downloads a model (installation is an explicit Settings action). A cloud
speech part (``cloud_speech``) is used only when the person chose it and its
key is saved; without the key the local part runs instead, never another
company's.
"""
from __future__ import annotations

import logging
import sqlite3
from typing import TYPE_CHECKING, Literal

from row_bot.voice import cloud_speech
from row_bot.voice.provider_base import (
    Heard,
    SpeechOutputProvider,
    SpeechToTextProvider,
    SynthesizedSpeech,
    VoiceProviderError,
    VoiceProviderStatus,
)
from row_bot.voice import languages
from row_bot.voice.runtime import VoiceRuntimeSettings, load_voice_runtime_settings

if TYPE_CHECKING:
    from row_bot.tts import TTSService
    from row_bot.voice import VoiceService

_LOG = logging.getLogger(__name__)

LOCAL_PROVIDER = "local"
SENSEVOICE_MODEL = "local-funasr-sensevoice"

# "voice_note": a voice note sent on a chat app. It uses Dictate's engine.
SpeechMode = Literal["dictate", "talk", "voice_note"]


class LocalWhisperProvider:
    provider_id = "local_whisper"
    display_name = "Local Whisper"

    def __init__(self, voice_service: VoiceService, *, language: str | None, prompt: str = "") -> None:
        self._voice = voice_service
        # The saved language (None detects it), for whole recordings.
        self.language = language
        # Talk's Say to run phrases, so Whisper writes them down right ("" passes nothing).
        self._hint = {"prompt": prompt} if prompt else {}

    def status(self) -> VoiceProviderStatus:
        ready = self._voice.whisper_model_available()
        return VoiceProviderStatus(
            provider_id=self.provider_id,
            display_name=self.display_name,
            ready=ready,
            reason="" if ready else "The selected Whisper model is not installed.",
            local=True,
            unavailable_code="whisper_model_missing",
        )

    def transcribe_bytes(self, audio_bytes: bytes) -> str:
        return self._voice.transcribe_pcm16(audio_bytes, allow_download=False, language=self.language,
                                            **self._hint)

    def transcribe_heard(self, audio_bytes: bytes, *, language: str | None) -> Heard:
        text, heard = self._voice.transcribe_pcm16_heard(audio_bytes, allow_download=False, language=language,
                                                         **self._hint)
        return Heard(text, heard)


class LocalKokoroOutput:
    provider_id = "local_kokoro"
    display_name = "Kokoro"

    def __init__(self, tts_service: TTSService) -> None:
        self._tts = tts_service

    def status(self) -> VoiceProviderStatus:
        ready = self._tts.is_installed()
        return VoiceProviderStatus(
            provider_id=self.provider_id,
            display_name=self.display_name,
            ready=ready,
            reason="" if ready else "Kokoro is not installed.",
            local=True,
            unavailable_code="kokoro_model_missing",
        )

    def synthesize(self, text: str, *, language: str | None = None) -> SynthesizedSpeech:
        from row_bot.sound import respelled

        self._tts.reload_settings()
        # The voice for the text's language: the person's own, the one they picked for it, or its preset.
        spoken, voice = self._tts.voice_for(text, hint=language)
        if voice is None:
            return SynthesizedSpeech(b"", "audio/wav", unspoken=spoken)
        # Only the voice hears the person's pronunciations; captions and the chat keep the written words.
        return SynthesizedSpeech(self._tts.synthesize_wav_bytes(respelled(text), voice=voice), "audio/wav")


def speech_to_text_provider(
    mode: SpeechMode,
    *,
    voice_service: VoiceService,
    settings: VoiceRuntimeSettings | None = None,
) -> SpeechToTextProvider:
    """The speech-to-text provider selected for Dictate or Talk, or for chat-app voice notes, in the saved
    language (Settings › Voice › Language; detected when it is automatic)."""
    settings = settings or load_voice_runtime_settings()
    language = languages.requested(settings.speech_language)
    if mode in ("dictate", "voice_note"):
        provider_id, model = settings.dictation_provider, settings.dictation_model
    else:
        provider_id, model = settings.talk_provider, settings.talk_model
        cloud = cloud_speech.option(provider_id, "listen")
        if cloud is not None:
            if cloud_speech.key_saved(cloud):
                return cloud_speech.listen_provider(cloud, language=language)
            # Its key is missing: Talk listens locally, and says so (``cloud_speech.fallbacks``).
            provider_id = LOCAL_PROVIDER
    if provider_id != LOCAL_PROVIDER:
        raise VoiceProviderError("voice_provider_unavailable")
    from row_bot.voice import speech_models

    streaming = speech_models.by_engine(model)
    if streaming is not None:
        from row_bot.voice.engine.sherpa_speech import LocalStreamingSpeechProvider

        return LocalStreamingSpeechProvider(streaming)
    voice_service.sync_saved_models()
    if model == SENSEVOICE_MODEL:
        return voice_service.sensevoice_provider(language=language)
    return LocalWhisperProvider(voice_service, language=language, prompt=_talk_vocabulary() if mode == "talk" else "")


def _talk_vocabulary() -> str:
    """The Say to run phrases for Whisper's prompt in Talk; "" when they can't be read (Talk still listens)."""
    from row_bot.voice import phrases

    try:
        return phrases.vocabulary()
    except (sqlite3.Error, OSError, ValueError):
        _LOG.warning("Talk could not read the Say to run phrases for its speech hint", exc_info=True)
        return ""


def speech_output_provider(
    *,
    tts_service: TTSService,
    settings: VoiceRuntimeSettings | None = None,
) -> SpeechOutputProvider:
    """The speech output provider selected for spoken replies."""
    settings = settings or load_voice_runtime_settings()
    cloud = cloud_speech.option(settings.speech_output_provider, "speak")
    if cloud is not None and cloud_speech.key_saved(cloud):
        return cloud_speech.speak_provider(cloud, settings)
    # A cloud voice whose key is missing speaks with Kokoro, and says so (``cloud_speech.fallbacks``).
    if cloud is None and settings.speech_output_provider != LOCAL_PROVIDER:
        raise VoiceProviderError("voice_provider_unavailable")
    return LocalKokoroOutput(tts_service)
