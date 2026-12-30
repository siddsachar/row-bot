"""Vision service — camera capture, screenshot, and provider-backed image analysis.

Provides ``VisionService`` which:
* captures a single frame from the default (or user-selected) webcam,
* captures a screenshot of the primary monitor,
* sends the image with a question to the selected Vision model,
* returns the model's text description / OCR / analysis.

The vision model runs as a lightweight one-shot call — the main agent
stays text-only and calls the ``analyze_image`` tool when it needs to
interpret something visual.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import sys
import threading
from types import ModuleType
from typing import Any, Optional

from row_bot.data_paths import get_row_bot_data_dir

try:
    import ollama as _ollama_mod
except ImportError:
    _ollama_mod = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

# ── Platform-specific camera backend ─────────────────────────────────────────
if sys.platform == "win32":
    _CV_BACKEND = 700                     # cv2.CAP_DSHOW / DirectShow (Windows)
elif sys.platform == "darwin":
    _CV_BACKEND = 1200                    # cv2.CAP_AVFOUNDATION / AVFoundation (macOS)
else:
    _CV_BACKEND = 200                     # cv2.CAP_V4L2 / Video4Linux (Linux)

_cv2_mod: ModuleType | None = None
_cv2_error: BaseException | None = None
_mss_mod: ModuleType | None = None
_mss_error: BaseException | None = None


def _load_cv2() -> ModuleType | None:
    """Return OpenCV if importable; keep startup alive if native libs are missing."""
    global _cv2_mod, _cv2_error
    if _cv2_mod is not None:
        return _cv2_mod
    if _cv2_error is not None:
        return None
    try:
        import cv2 as loaded_cv2
    except BaseException as exc:  # OpenCV can raise OSError for missing native libs.
        _cv2_error = exc
        logger.warning("OpenCV unavailable; camera/screenshot capture disabled: %s", exc)
        return None
    _cv2_mod = loaded_cv2
    return _cv2_mod


def _load_mss() -> ModuleType | None:
    """Return mss if importable; keep startup alive if screen capture deps are missing."""
    global _mss_mod, _mss_error
    if _mss_mod is not None:
        return _mss_mod
    if _mss_error is not None:
        return None
    try:
        import mss as loaded_mss
    except BaseException as exc:
        _mss_error = exc
        logger.warning("MSS unavailable; screenshot capture disabled: %s", exc)
        return None
    _mss_mod = loaded_mss
    return _mss_mod


def native_backend_status() -> dict[str, str | bool]:
    """Return display-safe status for optional native capture backends."""
    cv2_available = _load_cv2() is not None
    mss_available = _load_mss() is not None
    return {
        "opencv_available": cv2_available,
        "opencv_error": "" if cv2_available else str(_cv2_error or "OpenCV is not available."),
        "mss_available": mss_available,
        "mss_error": "" if mss_available else str(_mss_error or "MSS is not available."),
    }

# ── Defaults ─────────────────────────────────────────────────────────────────
# No preset Vision model (decision 11): an empty choice means "Same as chat
# model", resolved at the moment an image is analysed.

POPULAR_VISION_MODELS = [
    "moondream:latest",
    "gemma3:4b",
    "gemma3:12b",
    "llava:7b",
    "llava:13b",
    "llava-llama3:8b",
    "llava-phi3:3.8b",
]


def _encoded_image_mime(image_bytes: bytes) -> str:
    """Return the data-URL MIME for supported encoded image bytes.

    Camera frames are normally JPEG while Computer Use captures are PNG.
    Provider requests must describe the bytes truthfully or the model can
    silently receive an undecodable image and hallucinate visual geometry.
    Unknown legacy inputs retain the historical JPEG default.
    """

    if image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if image_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if (
        len(image_bytes) >= 12
        and image_bytes.startswith(b"RIFF")
        and image_bytes[8:12] == b"WEBP"
    ):
        return "image/webp"
    if _is_heic(image_bytes):
        return "image/heic"
    return "image/jpeg"


def _is_heic(data: bytes) -> bool:
    return data[4:8] == b"ftyp" and data[8:12] in {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}


# What Pillow turns into PNG for a model; formats that run a program to be read (EPS) stay out.
_CONVERTED = ("AVIF", "BMP", "DIB", "ICNS", "ICO", "JPEG2000", "PCX", "PPM", "PSD", "QOI", "SGI", "TGA", "TIFF")
READABLE = "Row-Bot can look at PNG, JPEG, WebP, GIF, BMP, TIFF and AVIF pictures"


def as_picture(data: bytes, name: str) -> bytes:
    """A picture file's bytes as a model can take them, judged by what is in the file, not by its name: PNG, JPEG,
    GIF, WebP and HEIC as they are, others as PNG. ValueError, in plain words, for what isn't a picture."""
    import io

    from PIL import Image, ImageOps

    from row_bot.contact_sheet import MAX_SOURCE_PIXELS

    if _encoded_image_mime(data) != "image/jpeg" or data.startswith(b"\xff\xd8\xff"):
        return data
    Image.init()
    try:
        with Image.open(io.BytesIO(data), formats=[name for name in _CONVERTED if name in Image.OPEN]) as source:
            if source.width * source.height > MAX_SOURCE_PIXELS:
                raise ValueError(f"{name} is too large to look at (more than 64 megapixels).")
            picture = ImageOps.exif_transpose(source)
            if picture.mode.startswith("I;16"):  # A scan's 16 bits a pixel: made 8, not cut off at white.
                picture = picture.point(lambda value: value / 256).convert("L")
            see_through = "A" in picture.getbands() or "transparency" in picture.info
            output = io.BytesIO()
            picture.convert("RGBA" if see_through else "RGB").save(output, format="PNG")
    except (OSError, SyntaxError, Image.DecompressionBombError):
        text = " It's text: read it with workspace_read_file." if name.casefold().endswith(".svg") else ""
        raise ValueError(f"{name} isn't a picture that can be looked at. {READABLE}.{text}") from None
    return output.getvalue()

# Images in one look (F5, decision D6); more go on a contact sheet. Each is sent at most this
# many pixels on its longer side (what vision models read anyway), as JPEG.
MAX_IMAGES = 8
MAX_IMAGE_SIDE = 1568


def _prepared_image(data: bytes) -> bytes:
    """One picture as a vision model reads it: upright, at most MAX_IMAGE_SIDE, JPEG."""
    import io

    from row_bot.contact_sheet import SheetError, open_picture

    try:
        picture = open_picture(data, max_side=MAX_IMAGE_SIDE)
    except SheetError as exc:
        raise ValueError(str(exc)) from None
    output = io.BytesIO()
    picture.save(output, format="JPEG", quality=88)
    return output.getvalue()


# ── Persistent settings ─────────────────────────────────────────────────────
_DATA_DIR = get_row_bot_data_dir()
_SETTINGS_PATH = _DATA_DIR / "vision_settings.json"


def _load_settings() -> dict:
    try:
        if _SETTINGS_PATH.exists():
            return json.loads(_SETTINGS_PATH.read_text())
    except Exception:
        pass
    return {}


def _save_settings(settings: dict):
    from row_bot.docs_capture import is_docs_real_data_capture

    if is_docs_real_data_capture():
        logger.warning("Suppressed Vision-settings write during authorized real-data docs capture")
        return
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    _SETTINGS_PATH.write_text(json.dumps(settings, indent=2))


def vision_model_compatibility(model: str | None) -> dict[str, Any]:
    """Return a low-cost compatibility view for the configured Vision model.

    This intentionally reads only local, already-persisted metadata. It never
    probes endpoints, refreshes catalogs, or calls providers.
    """
    raw = str(model or "").strip()
    result: dict[str, Any] = {
        "model": raw,
        "provider_id": "",
        "model_id": raw,
        "usable": True,
        "explicit": False,
        "reason": "",
        # The custom endpoint whose server doesn't say if the model reads images, with Vision input on Auto.
        "unstated_endpoint_id": "",
    }
    if not raw:
        return result
    try:
        from row_bot.providers.capabilities import snapshot_supports_surface
        from row_bot.providers.selection import parse_model_ref

        parsed = parse_model_ref(raw)
        if parsed:
            provider_id, model_id = parsed
        else:
            provider_id, model_id = "", raw
        result["provider_id"] = provider_id
        result["model_id"] = model_id

        if provider_id.startswith("custom_openai_"):
            try:
                from row_bot.providers.custom import custom_endpoint_models, get_custom_endpoint

                endpoint = get_custom_endpoint(provider_id) or {}
                manual = endpoint.get("manual_capabilities")
                if isinstance(manual, dict) and manual.get("vision") is False:
                    result.update({
                        "usable": False,
                        "explicit": True,
                        "reason": "manual vision capability disabled",
                    })
                    return result
                for item in custom_endpoint_models(provider_id):
                    if str(item.get("model_id") or item.get("id") or "") != model_id:
                        continue
                    snapshot = item.get("capabilities_snapshot") if isinstance(item.get("capabilities_snapshot"), dict) else {}
                    if snapshot and not snapshot_supports_surface(snapshot, "vision"):
                        unstated = not (item.get("image_input_stated") or endpoint.get("managed"))
                        result.update({
                            "usable": False,
                            "explicit": True,
                            "reason": "its server doesn't say whether this model sees images" if unstated
                            else "capability metadata says this model is not compatible with vision",
                            "unstated_endpoint_id": str(endpoint.get("id") or "") if unstated else "",
                        })
                    return result
            except Exception:
                logger.debug("Could not inspect custom Vision model metadata", exc_info=True)

        if provider_id:
            try:
                from row_bot.providers.capability_resolution import (
                    ollama_vision_snapshot,
                    resolve_capability_snapshot,
                )

                snapshot = (ollama_vision_snapshot(model_id) if provider_id in {"ollama", "local"}
                            else resolve_capability_snapshot(provider_id, model_id))
                if snapshot:
                    if not snapshot_supports_surface(snapshot, "vision"):
                        result.update({
                            "usable": False,
                            "explicit": True,
                            "reason": "capability metadata says this model is not compatible with vision",
                        })
                    return result
            except Exception:
                logger.debug("Could not inspect provider Vision model metadata", exc_info=True)

    except Exception:
        logger.debug("Vision compatibility check failed", exc_info=True)
    return result


def _chat_model_for_vision() -> str:
    """The chat model that "Same as chat model" follows right now."""
    try:
        from row_bot import models

        return str(models._active_model_override.get() or models.get_current_model() or "")
    except Exception:
        return ""


def vision_provider_disclosure(model: str | None = None) -> dict[str, Any]:
    """Return local-only provider disclosure for screenshot-bearing features."""

    selected = str(model or _load_settings().get("model") or _chat_model_for_vision())
    provider_id = _vision_provider_id(selected)
    is_cloud = provider_id not in {"", "local", "ollama"}
    return {
        "model": selected,
        "provider_id": provider_id or "ollama",
        "provider_label": _vision_provider_label(selected),
        "is_cloud": is_cloud,
    }


# ── Camera utilities ─────────────────────────────────────────────────────────

def _suppress_stderr():
    """Context manager that silences C-level stderr (e.g. OpenCV warnings).

    OpenCV prints camera-not-found messages via C++ directly to fd 2;
    Python-level logging cannot suppress them.  We temporarily redirect
    the raw file descriptor to ``/dev/null`` (or ``NUL`` on Windows).
    """
    import contextlib

    @contextlib.contextmanager
    def _redirect():
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            old_stderr = os.dup(2)
            os.dup2(devnull, 2)
            os.close(devnull)
            yield
        except OSError:
            yield  # if redirect fails, just run normally
        else:
            os.dup2(old_stderr, 2)
            os.close(old_stderr)

    return _redirect()


def _runtime_vision_model(model_name: str) -> str:
    """Return the provider runtime model id for local Vision calls."""
    try:
        from row_bot.providers.selection import model_id_from_choice_value

        return model_id_from_choice_value(model_name) or model_name
    except Exception:
        return model_name


def _vision_provider_id(model_name: str) -> str:
    try:
        from row_bot.providers.selection import parse_model_ref

        parsed = parse_model_ref(model_name)
        if parsed:
            return "ollama" if parsed[0] == "local" else parsed[0]
    except Exception:
        pass
    try:
        from row_bot.models import get_cloud_provider, is_cloud_model

        if is_cloud_model(model_name):
            return str(get_cloud_provider(model_name) or "cloud")
    except Exception:
        pass
    return ""


def _vision_provider_label(model_name: str) -> str:
    provider_id = _vision_provider_id(model_name)
    runtime_model = _runtime_vision_model(model_name)
    if provider_id in {"", "local", "ollama"}:
        return f"Ollama model {runtime_model}"
    try:
        from row_bot.providers.selection import provider_display_label

        provider_label = provider_display_label(provider_id)
    except Exception:
        provider_label = provider_id
    detail = ""
    if provider_id.startswith("custom_openai_"):
        try:
            from row_bot.providers.custom import get_custom_endpoint

            endpoint = get_custom_endpoint(provider_id) or {}
            base_url = str(endpoint.get("base_url") or "")
            if base_url:
                detail = f" at {base_url}"
        except Exception:
            detail = ""
        return f"{provider_label} ({provider_id}) model {runtime_model}{detail}"
    return f"{provider_label} model {runtime_model}{detail}"


def list_cameras(max_check: int = 5) -> list[int]:
    """Return indices of available camera devices (checks 0..max_check-1)."""
    cv2 = _load_cv2()
    if cv2 is None:
        return []
    available = []
    with _suppress_stderr():
        for idx in range(max_check):
            cap = cv2.VideoCapture(idx, _CV_BACKEND)
            if cap.isOpened():
                available.append(idx)
                cap.release()
    return available


def capture_frame(camera_index: int = 0) -> Optional[bytes]:
    """Capture a single JPEG frame from the given camera.

    Returns JPEG bytes or ``None`` if the camera is unavailable.
    """
    cv2 = _load_cv2()
    if cv2 is None:
        logger.warning("Camera capture unavailable because OpenCV could not be imported: %s", _cv2_error)
        return None
    cap = cv2.VideoCapture(camera_index, _CV_BACKEND)
    if not cap.isOpened():
        logger.warning("Camera %d not available", camera_index)
        return None
    try:
        # Grab a few frames to let auto-exposure settle
        for _ in range(5):
            cap.read()
        ret, frame = cap.read()
        if not ret or frame is None:
            logger.warning("Failed to read frame from camera %d", camera_index)
            return None
        # Encode as JPEG
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if not ok:
            return None
        return buf.tobytes()
    finally:
        cap.release()


# ── Screenshot utilities ─────────────────────────────────────────────────────

def capture_screenshot() -> Optional[bytes]:
    """Capture the primary monitor as JPEG bytes."""
    try:
        cv2 = _load_cv2()
        mss = _load_mss()
        if cv2 is None or mss is None:
            logger.warning("Screenshot capture unavailable: OpenCV=%s MSS=%s", cv2 is not None, mss is not None)
            return None
        with mss.mss() as sct:
            # monitor 1 = primary display (0 = all monitors combined)
            shot = sct.grab(sct.monitors[1])
            # mss returns BGRA; convert to RGB via numpy then encode as JPEG
            import numpy as np
            img = np.frombuffer(shot.rgb, dtype=np.uint8).reshape(
                shot.height, shot.width, 3
            )
            # cv2 expects BGR
            img_bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            ok, buf = cv2.imencode(".jpg", img_bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if not ok:
                return None
            return buf.tobytes()
    except Exception as exc:
        logger.error("Screenshot capture failed: %s", exc)
        return None


# ═════════════════════════════════════════════════════════════════════════════
# VisionService
# ═════════════════════════════════════════════════════════════════════════════


def _backup_look(content: list[dict[str, Any]], model: str, exc: BaseException) -> str | None:
    """The backup model's look when the vision model can't answer (its limit, an outage), as a chat's reply
    would switch (R10: a video's checks were skipped when the Claude plan's limit was reached); None when
    there's no backup, it's the same model, or it can't answer either."""
    from langchain_core.messages import HumanMessage

    from row_bot.models import get_llm_for
    from row_bot.providers import backup

    why, ref = backup.reason(exc), backup.backup_model()
    if not why or not ref or ref == model:
        return None
    try:
        answer = getattr(get_llm_for(ref).invoke([HumanMessage(content=content)]), "content", "")
    except Exception as error:
        logger.info("The backup model couldn't look either: %s", error)
        return None
    if isinstance(answer, list):
        answer = "\n".join(item if isinstance(item, str) else str(item.get("text") or "")
                           for item in answer if isinstance(item, (str, dict)))
    if not str(answer or "").strip():
        return None
    return f"{backup.note(backup.model_name(model), backup.model_name(ref), why)}\n{answer}"

class VisionService:
    """Manages vision model settings and provides image analysis."""

    def __init__(self):
        saved = _load_settings()
        # "" follows the chat model; a saved choice is kept exactly.
        self._model: str = str(saved.get("model") or "")
        self._camera_index: int = saved.get("camera_index", 0)
        self._enabled: bool = saved.get("enabled", True)
        # How watch_video watches (5.6 W4): "frames" (Row-Bot's, on this computer) or a native route's id.
        self._watch_route: str = str(saved.get("watch_route") or "frames")
        # Set by a ``row-bot run`` whose pictures go to its own endpoint only: the saved choices above don't apply.
        self.only_chat_model = False
        self._lock = threading.Lock()
        from row_bot.tool_outputs import ConversationSlots

        # The newest frame each conversation's tool looked at, for that conversation's chat-app reply (R17).
        self.captures = ConversationSlots()

    # ── Properties ───────────────────────────────────────────────────────
    @property
    def model(self) -> str:
        return "" if self.only_chat_model else self._model

    @model.setter
    def model(self, value: str):
        self._model = str(value or "")
        self._persist()

    def effective_model(self, chat_model: str | None = None) -> str:
        """The model that sees images: the chosen Vision model, else the chat model."""
        return self.model or str(chat_model or "").strip() or _chat_model_for_vision()

    @property
    def camera_index(self) -> int:
        return self._camera_index

    @camera_index.setter
    def camera_index(self, value: int):
        self._camera_index = value
        self._persist()

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool):
        self._enabled = value
        self._persist()

    @property
    def watch_route(self) -> str:
        return "frames" if self.only_chat_model else self._watch_route

    @watch_route.setter
    def watch_route(self, value: str):
        self._watch_route = str(value or "frames")
        self._persist()

    def _persist(self):
        _save_settings({
            "model": self._model,
            "camera_index": self._camera_index,
            "enabled": self._enabled,
            "watch_route": self._watch_route,
        })

    # ── Core methods ─────────────────────────────────────────────────────

    def capture(self) -> Optional[bytes]:
        """Capture a JPEG frame from the configured camera."""
        frame = capture_frame(self._camera_index)
        if frame is not None:
            self.captures.put(frame)
        return frame

    def screenshot(self) -> Optional[bytes]:
        """Capture a screenshot of the primary monitor."""
        shot = capture_screenshot()
        if shot is not None:
            self.captures.put(shot)
        return shot

    def unstated_endpoint(self, chat_model: str | None = None) -> str:
        """The custom endpoint to turn Vision input on for, when Row-Bot can't tell if its chat model sees images and
        no Vision model is chosen; empty otherwise."""
        if not self._enabled or self.model:
            return ""
        return str(vision_model_compatibility(self.effective_model(chat_model)).get("unstated_endpoint_id") or "")

    def cannot_see(self, chat_model: str | None = None) -> str:
        """Why the model can't look at images now, in plain words; empty when it can.

        Reads only what Row-Bot already knows about the model (never calls a provider), so a
        tool can say so before it gathers any pictures.
        """
        if not self._enabled:
            return "Vision is disabled. Enable it in Settings › Models."
        model = self.effective_model(chat_model)
        if not model:
            return "No model is chosen yet, so Row-Bot can't look at images. Choose a model, then try again."
        compatibility = vision_model_compatibility(model)
        if compatibility.get("explicit") and not compatibility.get("usable"):
            if not self.model:
                from row_bot.prompts import in_a_command_line_run

                if in_a_command_line_run():  # Nobody there can open Settings.
                    return ("Row-Bot can't tell if the chat model sees images, so it wasn't shown any. If it does, "
                            "start the run with --sees-images."
                            if compatibility.get("unstated_endpoint_id") else
                            "The chat model can't see images. Start the run with a model that can (--model).")
                if compatibility.get("unstated_endpoint_id"):
                    return (
                        "Row-Bot can't tell if the chat model sees images, so it wasn't shown any. If it does, turn "
                        "on Vision input for its endpoint (Settings › Models, its Edit, Advanced), then ask again. "
                        "Or choose a model that sees images for Vision there."
                    )
                return (
                    "The chat model can't see images. Choose a model that can for Vision in Settings › Models "
                    "(or switch this chat to one), then ask again."
                )
            reason = str(compatibility.get("reason") or "not marked as image-capable")
            return (
                "The selected Vision model is no longer marked as image-capable. "
                f"Choose a Vision-capable model in Settings › Models. ({reason})"
            )
        return ""

    def analyze_many(
        self, images: list[tuple[bytes, str]], question: str, *, chat_model: str | None = None,
    ) -> str:
        """Send up to ``MAX_IMAGES`` labelled images with one question in one call (F5)."""
        if not images:
            return "There are no images to look at."
        if len(images) > MAX_IMAGES:
            return (f"At most {MAX_IMAGES} images go in one look (this was {len(images)}). Look at them in "
                    "smaller groups, or tile them onto one contact sheet.")
        problem = self.cannot_see(chat_model)
        if problem:
            return problem
        model = self.effective_model(chat_model)
        try:
            prepared = [(_prepared_image(data), label) for data, label in images]
        except ValueError as exc:
            return f"Vision analysis failed: {exc}"
        order = "\n".join(f"Image {index}: {label}" for index, (_data, label) in enumerate(prepared, start=1))
        preface = f"You are looking at {len(prepared)} images, in this order:\n{order}\n\n{question}"
        with self._lock:
            try:
                provider_id = _vision_provider_id(model)
                if provider_id in {"", "local", "ollama"}:
                    return self._analyze_ollama_local(
                        [base64.b64encode(data).decode("ascii") for data, _label in prepared], preface, model=model)
                content: list[dict[str, Any]] = [{"type": "text", "text": preface}]
                for index, (data, label) in enumerate(prepared, start=1):
                    content.append({"type": "text", "text": f"Image {index}: {label}"})
                    content.append({"type": "image_url", "image_url": {
                        "url": f"data:image/jpeg;base64,{base64.b64encode(data).decode('ascii')}"}})
                return self._invoke_provider(content, model)
            except Exception as exc:
                logger.error("Vision model error: %s", exc)
                return f"Vision analysis failed: {exc}"

    def analyze(self, image_bytes: bytes, question: str, *, chat_model: str | None = None) -> str:
        """Send an image + question to the vision model and return the
        text response.

        Parameters
        ----------
        image_bytes : bytes
            JPEG (or PNG) encoded image.
        question : str
            The user's question about the image.

        Returns
        -------
        str
            The vision model's response text.
        """
        problem = self.cannot_see(chat_model)
        if problem:
            return problem
        model = self.effective_model(chat_model)

        with self._lock:
            try:
                b64 = base64.b64encode(image_bytes).decode("ascii")
                provider_id = _vision_provider_id(model)
                if provider_id in {"", "local", "ollama"}:
                    return self._analyze_ollama_local(b64, question, model=model)
                return self._analyze_provider(
                    b64,
                    question,
                    mime_type=_encoded_image_mime(image_bytes),
                    model=model,
                )
            except Exception as exc:
                logger.error("Vision model error: %s", exc)
                return f"Vision analysis failed: {exc}"

    def _analyze_provider(
        self,
        b64: str,
        question: str,
        *,
        mime_type: str = "image/jpeg",
        model: str | None = None,
    ) -> str:
        """Send image to the selected provider-backed vision model."""
        model = model or self.effective_model()
        return self._invoke_provider([
            {"type": "text", "text": question},
            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64}"}},
        ], model)

    def _invoke_provider(self, content: list[dict[str, Any]], model: str) -> str:
        """One provider call with text and images; the answer's text."""
        from row_bot.models import get_llm_for
        from langchain_core.messages import HumanMessage

        label = _vision_provider_label(model)
        try:
            msg = HumanMessage(content=content)
            llm = get_llm_for(model)
            response = llm.invoke([msg])
            answer = getattr(response, "content", "")
            if isinstance(answer, list):
                text_parts = []
                for item in answer:
                    if isinstance(item, str):
                        text_parts.append(item)
                    elif isinstance(item, dict) and isinstance(item.get("text"), str):
                        text_parts.append(item["text"])
                answer = "\n".join(text_parts)
            return str(answer or "")
        except Exception as exc:
            logger.error("Vision provider model error for %s: %s", label, exc)
            answered = _backup_look(content, model, exc)
            return answered if answered is not None else f"Vision analysis failed for {label}: {exc}"

    def _analyze_ollama_local(self, b64: str | list[str], question: str, model: str | None = None) -> str:
        """Send an image (or several, in order) to a local Ollama vision model."""
        if _ollama_mod is None:
            return "Ollama is not installed. Install it or switch to a provider-backed Vision model."
        from row_bot.models import _ollama_client, ollama_chat_request_settings
        client = _ollama_client()
        if client is None:
            return "Ollama is not installed. Install it or switch to a provider-backed Vision model."
        runtime_model = _runtime_vision_model(model or self.effective_model())
        # On the chat model itself, keep its context size and lifetime so the
        # loaded runner (and its prompt cache) is reused, not reloaded.
        request = ollama_chat_request_settings(runtime_model) or {"keep_alive": "5m"}
        from row_bot import local_release
        with local_release.answering(local_release.OLLAMA, runtime_model):
            response = client.chat(
                model=runtime_model,
                messages=[{
                    "role": "user",
                    "content": question,
                    "images": list(b64) if isinstance(b64, list) else [b64],
                }],
                **request,
            )
        return response["message"]["content"]

    def _analyze_cloud(self, b64: str, question: str) -> str:
        """Compatibility wrapper for provider-backed vision models."""
        return self._analyze_provider(b64, question)

    def _analyze_local(self, b64: str, question: str) -> str:
        """Compatibility wrapper for the local Ollama vision path."""
        return self._analyze_ollama_local(b64, question)

    def capture_and_analyze(
        self,
        question: str,
        source: str = "camera",
    ) -> str:
        """Capture from the given source and analyze in one call.

        Parameters
        ----------
        question : str
            The user's visual question.
        source : str
            ``"camera"`` for webcam or ``"screen"`` for screenshot.
        """
        if source == "screen":
            frame = self.screenshot()
            if frame is None:
                return "Failed to capture screenshot."
            question = f"This is a screenshot of the user's computer screen. {question}"
        else:
            frame = self.capture()
            if frame is None:
                return (
                    "Could not access the camera. Make sure a webcam is connected "
                    "and not in use by another application."
                )
            question = f"This is a live photo from the user's webcam. {question}"
        return self.analyze(frame, question)

    def look_at(self, data: bytes, question: str) -> str:
        """Analyze a picture's bytes, and keep it as the chat's latest picture looked at."""
        self.captures.put(data)
        return self.analyze(data, question)
