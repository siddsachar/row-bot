from __future__ import annotations

import importlib.util
import platform
import re
import tempfile
import uuid
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from row_bot.voice.provider_base import Heard, VoiceProviderStatus


DEFAULT_FUNASR_MODEL = "iic/SenseVoiceSmall"
FUNASR_MODEL_LABEL = "SenseVoice Small"
FUNASR_MODEL_URL = "https://modelscope.cn/models/iic/SenseVoiceSmall"
FUNASR_MODEL_APPROX_SIZE = "~940 MB"
FUNASR_REQUIRED_MODULES = ("funasr", "modelscope", "torch", "torchaudio")
_SENSEVOICE_REQUIRED_FILES = ("config.yaml", "model.pt")


class SenseVoiceUnavailableError(RuntimeError):
    """Raised when the optional local SenseVoice runtime is not ready."""


@dataclass(frozen=True)
class SenseVoiceRuntimeStatus:
    state: Literal[
        "unsupported",
        "packages_missing",
        "model_missing",
        "model_invalid",
        "ready",
    ]
    ready: bool
    reason: str
    model_path: Path | None = None
    missing_packages: tuple[str, ...] = ()


# Every file of the model on ModelScope (18 Dec 2026).
SENSEVOICE_DOWNLOAD_BYTES = 940_020_899


def sensevoice_cache_dir() -> Path:
    from row_bot.data_paths import downloads_dir

    return downloads_dir() / "cache" / "sensevoice"


def sensevoice_platform_support() -> tuple[bool, str]:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Darwin" and machine in {"amd64", "x86_64"}:
        return (
            False,
            "SenseVoice is unavailable on Intel macOS because matching CPU-only "
            "PyTorch and Torchaudio wheels are not published for this runtime.",
        )
    return True, ""


def missing_funasr_packages() -> tuple[str, ...]:
    missing = []
    for module in FUNASR_REQUIRED_MODULES:
        try:
            available = importlib.util.find_spec(module) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            available = False
        if not available:
            missing.append(module)
    return tuple(missing)


def is_funasr_available() -> bool:
    supported, _reason = sensevoice_platform_support()
    return supported and not missing_funasr_packages()


def verified_sensevoice_snapshot(
    model_path: str | Path | None,
    *,
    cache_dir: str | Path | None = None,
) -> Path | None:
    if not model_path:
        return None
    try:
        root = Path(cache_dir or sensevoice_cache_dir()).resolve()
        candidate = Path(model_path).expanduser().resolve(strict=True)
        if not candidate.is_dir() or not candidate.is_relative_to(root):
            return None
        for filename in _SENSEVOICE_REQUIRED_FILES:
            required = candidate / filename
            if not required.is_file() or required.stat().st_size <= 0:
                return None
    except (OSError, RuntimeError, ValueError):
        return None
    return candidate


def sensevoice_runtime_status(
    model_path: str | Path | None,
    *,
    cache_dir: str | Path | None = None,
) -> SenseVoiceRuntimeStatus:
    supported, reason = sensevoice_platform_support()
    if not supported:
        return SenseVoiceRuntimeStatus("unsupported", False, reason)

    missing = missing_funasr_packages()
    if missing:
        return SenseVoiceRuntimeStatus(
            "packages_missing",
            False,
            "Install the voice extra to use SenseVoice "
            f"(missing: {', '.join(missing)}).",
            missing_packages=missing,
        )
    if not model_path:
        return SenseVoiceRuntimeStatus(
            "model_missing",
            False,
            "SenseVoice model data is not installed. Install it explicitly in Voice settings.",
        )

    verified_path = verified_sensevoice_snapshot(model_path, cache_dir=cache_dir)
    if verified_path is None:
        return SenseVoiceRuntimeStatus(
            "model_invalid",
            False,
            "SenseVoice local model data is missing or incomplete. Reinstall it in Voice settings.",
        )
    return SenseVoiceRuntimeStatus(
        "ready",
        True,
        "SenseVoice is installed locally and normal transcription stays offline.",
        model_path=verified_path,
    )


def _no_lasting_modelscope_id() -> None:
    """ModelScope's library names this computer by an ID it makes once, keeps in ``~/.modelscope`` and sends with each
    request, and it has no switch for that. Row-Bot gives it a new one each time it asks, kept nowhere."""
    from modelscope_hub.config import HubConfig

    HubConfig.get_session_id = lambda self: uuid.uuid4().hex


def install_sensevoice_model(
    *,
    cache_dir: str | Path | None = None,
    snapshot_downloader: Callable[..., str] | None = None,
) -> Path:
    """Download and verify SenseVoice after an explicit user action."""
    supported, reason = sensevoice_platform_support()
    if not supported:
        raise SenseVoiceUnavailableError(reason)

    missing = missing_funasr_packages()
    if missing:
        raise SenseVoiceUnavailableError(
            "Install the voice extra before downloading SenseVoice "
            f"(missing: {', '.join(missing)})."
        )

    if snapshot_downloader is None:
        from modelscope import snapshot_download

        _no_lasting_modelscope_id()
        snapshot_downloader = snapshot_download

    destination = Path(cache_dir or sensevoice_cache_dir())
    from row_bot import disk_space

    disk_space.require(destination, SENSEVOICE_DOWNLOAD_BYTES)
    destination.mkdir(parents=True, exist_ok=True)
    downloaded_path = snapshot_downloader(
        DEFAULT_FUNASR_MODEL,
        cache_dir=str(destination),
    )
    verified_path = verified_sensevoice_snapshot(
        downloaded_path,
        cache_dir=destination,
    )
    if verified_path is None:
        raise SenseVoiceUnavailableError(
            "The SenseVoice download completed without a valid local snapshot. "
            "Retry the installation from Voice settings."
        )
    return verified_path


class LocalFunASRProvider:
    provider_id = "local_funasr"
    display_name = "Local FunASR / SenseVoice"

    def __init__(
        self,
        model_id: str = DEFAULT_FUNASR_MODEL,
        *,
        model_path: str | Path | None = None,
        cache_dir: str | Path | None = None,
        sample_rate: int = 16_000,
        model_factory: Callable[..., Any] | None = None,
        postprocessor: Callable[[str], str] | None = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        self.cache_dir = cache_dir
        self.sample_rate = sample_rate
        self._model_factory = model_factory
        self._postprocessor = postprocessor
        self._model = None
        # The saved language for whole recordings (None detects it).
        self.language: str | None = None

    def runtime_status(self) -> SenseVoiceRuntimeStatus:
        return sensevoice_runtime_status(self.model_path, cache_dir=self.cache_dir)

    def status(self) -> VoiceProviderStatus:
        status = self.runtime_status()
        return VoiceProviderStatus(
            provider_id=self.provider_id,
            display_name=self.display_name,
            ready=status.ready,
            reason=status.reason,
            local=True,
            unavailable_code="sensevoice_unavailable",
        )

    def ensure_model(self):
        if self._model is not None:
            return self._model
        status = self.runtime_status()
        if not status.ready or status.model_path is None:
            raise SenseVoiceUnavailableError(status.reason)
        if self._model_factory is None:
            from row_bot import torch_threads

            torch_threads.start()
            from funasr import AutoModel

            self._model_factory = AutoModel
        self._model = self._model_factory(
            model=str(status.model_path),
            device="cpu",
            disable_update=True,
        )
        return self._model

    def transcribe_bytes(self, audio_bytes: bytes) -> str:
        return self.transcribe_heard(audio_bytes, language=self.language).text

    def transcribe_heard(self, audio_bytes: bytes, *, language: str | None) -> Heard:
        """SenseVoice in *language* when it knows it, else detecting it; with the language it heard."""
        from row_bot.voice import languages

        if not audio_bytes:
            return Heard("", language)
        # Too short to tell (SenseVoice gives no confidence): the last language heard clearly, if it knows it.
        detecting = language is None and not languages.too_short(audio_bytes)
        if language is None and not detecting:
            language = languages.kept_language()
        asked = language if language in languages.SENSEVOICE_LANGUAGES else "auto"
        model = self.ensure_model()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
            audio_path = Path(handle.name)
        try:
            with wave.open(str(audio_path), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(self.sample_rate)
                wav.writeframes(audio_bytes)
            result = model.generate(
                input=str(audio_path), language=asked, use_itn=True
            )
            if self._postprocessor is None:
                from funasr.utils.postprocess_utils import rich_transcription_postprocess

                self._postprocessor = rich_transcription_postprocess
            raw = _extract_funasr_text(result)
            text = self._postprocessor(raw)
            # SenseVoice tags what it heard: "<|fr|><|NEUTRAL|><|Speech|>…".
            tag = _LANGUAGE_TAG.match(raw)
            heard = language if asked != "auto" else (tag.group(1) if tag else None)
            if detecting and text:
                languages.note_heard(heard)
            return Heard(text, heard)
        finally:
            try:
                audio_path.unlink()
            except FileNotFoundError:
                pass


_LANGUAGE_TAG = re.compile(r"<\|([a-z]{2,3})\|>")


def _extract_funasr_text(result: Any) -> str:
    if isinstance(result, str):
        return result.strip()
    if isinstance(result, dict):
        return str(result.get("text") or "").strip()
    if isinstance(result, list):
        parts = [_extract_funasr_text(item) for item in result]
        return " ".join(part for part in parts if part).strip()
    return ""
