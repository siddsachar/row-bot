"""Set up voice: what Talk, Dictate and spoken replies still need downloaded, and downloading it (5.5.1).

One step for the Settings page's "Set up voice" and for Row-Bot in a chat (``row_bot_update_setting
voice_setup``). It follows the person's saved choices and never changes them: the speech model Talk and
Dictate listen with (Whisper at its saved size, SenseVoice, or a streaming model) and Kokoro for spoken
replies. A cloud service with its key saved needs nothing here.

Reading what is missing reads files only. :func:`run` downloads, and only after the person agreed: Settings'
reviewed action, or Row-Bot's card in a chat, which only the person answers.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class Part:
    """One download voice still needs."""

    id: str  # "whisper", "sensevoice", "kokoro" or a streaming model's id
    name: str  # "Whisper small speech model"
    size: str  # "about 486 MB"
    source: str  # Where it comes from
    used_for: str  # "Talk and Dictate", "spoken replies"

    @property
    def words(self) -> str:
        return f"{self.name} ({self.size}, from {self.source})"


def _mb(size: int) -> str:
    return f"about {size / 1e9:.1f} GB" if size >= 1e9 else f"about {round(size / 1e6)} MB"


def whisper_size() -> str:
    from row_bot.voice import _load_voice_settings, get_voice_service

    return str(_load_voice_settings().get("whisper_model") or get_voice_service().whisper_size)


def whisper_size_words(size: str) -> str:
    from row_bot.voice import WHISPER_DOWNLOAD_BYTES

    return _mb(WHISPER_DOWNLOAD_BYTES[size]) if size in WHISPER_DOWNLOAD_BYTES else "a few hundred MB"


def _listening(provider: str, model: str) -> str:
    """The local engine a Talk or Dictate choice listens with: '' (a cloud service with its key), a streaming
    model's id, 'sensevoice' or 'whisper' (a cloud service without its key falls back to Whisper)."""
    from row_bot.voice import cloud_speech, speech_models
    from row_bot.voice.providers import LOCAL_PROVIDER, SENSEVOICE_MODEL

    if provider != LOCAL_PROVIDER:
        option = cloud_speech.option(provider, "listen")
        if option is not None and cloud_speech.key_saved(option):
            return ""
        return "whisper"
    streaming = speech_models.by_engine(model)
    if streaming is not None:
        return streaming.id
    return "sensevoice" if model == SENSEVOICE_MODEL else "whisper"


def _speaking(provider: str) -> bool:
    """Whether spoken replies use Kokoro (local, or a cloud voice whose key is missing)."""
    from row_bot.voice import cloud_speech
    from row_bot.voice.providers import LOCAL_PROVIDER

    option = cloud_speech.option(provider, "speak")
    if option is not None:
        return not cloud_speech.key_saved(option)
    return provider == LOCAL_PROVIDER


def _part(engine: str, used_for: str) -> Part | None:
    """The download for one engine, or None when it is there."""
    from row_bot.voice import get_voice_service, speech_models

    if engine == "whisper":
        from row_bot.voice import whisper_installed

        size = whisper_size()
        if whisper_installed(size):
            return None
        return Part("whisper", f"Whisper {size} speech model", whisper_size_words(size),
                    "Hugging Face", used_for)
    if engine == "sensevoice":
        from row_bot.voice.local_provider import SENSEVOICE_DOWNLOAD_BYTES

        if get_voice_service().sensevoice_status().ready:
            return None
        return Part("sensevoice", "SenseVoice Small speech model", _mb(SENSEVOICE_DOWNLOAD_BYTES), "ModelScope",
                    used_for)
    if engine == "kokoro":
        from row_bot import tts

        if tts.TTSService().is_installed():
            return None
        return Part("kokoro", "Kokoro voice", _mb(tts.VOICE_DOWNLOAD_BYTES), "GitHub", used_for)
    model = speech_models.get(engine)
    if model is None or speech_models.installed(model):
        return None
    return Part(model.id, f"{model.name} speech model", _mb(speech_models.remaining_bytes(model)), "GitHub",
                used_for)


def missing() -> list[Part]:
    """What the saved voice choices still need downloaded, in the order :func:`run` downloads it."""
    from row_bot.voice.runtime import load_voice_runtime_settings

    settings = load_voice_runtime_settings()
    uses: dict[str, list[str]] = {}
    for engine, use in ((_listening(settings.talk_provider, settings.talk_model), "Talk"),
                        (_listening(settings.dictation_provider, settings.dictation_model), "Dictate")):
        if engine:
            uses.setdefault(engine, []).append(use)
    if _speaking(settings.speech_output_provider):
        uses.setdefault("kokoro", []).append("spoken replies and Read aloud")
    parts = [_part(engine, " and ".join(used)) for engine, used in uses.items()]
    return [part for part in parts if part is not None]


def talk_speaks_with_kokoro() -> bool:
    """Talk is set up (what it listens with is downloaded) and Kokoro, downloaded, speaks its replies."""
    from row_bot.voice.runtime import load_voice_runtime_settings

    settings = load_voice_runtime_settings()
    if not _speaking(settings.speech_output_provider) or _part("kokoro", "") is not None:
        return False
    listening = _listening(settings.talk_provider, settings.talk_model)
    return not listening or _part(listening, "Talk") is None


def describe(parts: list[Part]) -> str:
    """The downloads in one line, as the cards say them."""
    return "; ".join(f"{part.words} for {part.used_for}" for part in parts)


def install_whisper(progress: Callable[[int], None] | None = None) -> None:
    """Download Whisper at the size saved in Voice settings; the running service loads that size, so Dictate
    and Talk can use it at once (B140). *progress* is told the bytes so far."""
    from row_bot.voice import get_voice_service

    service = get_voice_service()
    size = whisper_size()
    if size != service.whisper_size:
        service.whisper_size = size
    service.install_whisper_model(progress)


def _install(part: Part) -> str:
    from row_bot.voice import VoiceService, speech_models

    if part.id == "whisper":
        install_whisper()
        return f"{part.name} downloaded."
    if part.id == "sensevoice":
        VoiceService().install_sensevoice_model()
        return f"{part.name} downloaded."
    if part.id == "kokoro":
        from row_bot.tts import TTSService

        TTSService().download_model()
        return f"{part.name} downloaded."
    from row_bot.application import client_speech_models

    model = speech_models.get(part.id)
    if model is None:
        raise ValueError(f"Unknown speech model {part.id}")
    found = client_speech_models.install(model.id, speech_models.remaining_bytes(model))
    if found.get("failure"):
        raise RuntimeError(f"{part.name} couldn't start downloading ({found['failure'].get('reason', 'failed')}).")
    return f"{part.name} is downloading in the background; Settings › Voice shows its progress."


def run() -> list[str]:
    """Download what voice still needs, one part after another; what was done, in words.

    Raises on the first failure (``disk_space.NotEnoughSpace``, a network or fingerprint problem); what was
    downloaded before it is kept.
    """
    done = []
    for part in missing():
        logger.info("Setting up voice: downloading %s", part.id)
        done.append(_install(part))
    return done
