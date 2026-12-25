"""A cloud voice for voice files and videos (5.6): what the person agreed to in each chat, what was sent, and the lines
already paid for, so an unchanged line never costs credits twice.

It is one small file beside the chat's video projects, deleted with the chat. It holds counts, and for each line a
fingerprint of its words, voice, model and speed with the voice file it became: never the words, never a key.
"""

from __future__ import annotations

from collections.abc import Iterable
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any
import uuid

from row_bot import sound

logger = logging.getLogger(__name__)

# One yes covers twice what its card said, and at least this much, before the chat asks again.
LEAST_COVERED = 2_000
_MAX_LINES = 4_000
_LOCK = threading.RLock()
_SAYING: dict[str, threading.Lock] = {}  # A chat's lines are said one at a time, so none is sent twice at once.


def _chat(conversation_id: str) -> str:
    """The chat itself, also for a helper agent's own conversation: the person agreed there, for all of it."""
    from row_bot.agent_runs import get_agent_run_for_thread

    found = conversation_id
    for _ in range(4):
        parent = str((get_agent_run_for_thread(found) or {}).get("parent_thread_id") or "")
        if not parent:
            break
        found = parent
    return found


def _path(chat: str) -> Path:
    from row_bot.tool_outputs import thread_folder_name
    from row_bot.video_projects import projects_root

    return projects_root() / thread_folder_name(chat) / "cloud-voice.json"


def _read(chat: str) -> dict[str, Any]:
    try:
        data = json.loads(_path(chat).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {name: data[name] if isinstance(data.get(name), dict) else {} for name in ("sent", "covered", "lines")}


def _write(chat: str, data: dict[str, Any]) -> None:
    path = _path(chat)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.part")
    partial.write_text(json.dumps(data), encoding="utf-8")
    os.replace(partial, path)


def _number(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _line(voice: sound.CloudVoice, words: str, speed: float) -> str:
    return hashlib.sha256(f"{voice.said_as(speed)}\n{words}".encode("utf-8", "replace")).hexdigest()


def _paid_file(data: dict[str, Any], key: str) -> str:
    """The voice file a line became, by reference, while the chat still has it ("" none)."""
    from row_bot.application.attachments import AttachmentError, inspect_attachment

    reference = str(data["lines"].get(key) or "")
    if not reference:
        return ""
    try:
        inspect_attachment(reference)
    except AttachmentError:
        return ""  # Deleted since: saying it again costs credits again.
    return reference


def sent(conversation_id: str, voice: sound.CloudVoice) -> int:
    """The characters this chat has sent to *voice*'s company to be said."""
    return _number(_read(_chat(conversation_id))["sent"].get(voice.provider_id))


def to_send(conversation_id: str, voice: sound.CloudVoice, lines: Iterable[tuple[str, float]],
            pronunciations: dict[str, str] | None = None) -> int:
    """The characters *lines* (words and their speed) would send now: none for a line already paid for in this chat,
    and one said twice is sent once."""
    data = _read(_chat(conversation_id))
    unpaid: dict[str, int] = {}
    for text, speed in lines:
        words = sound.words_sent(text, pronunciations)
        key = _line(voice, words, speed)
        if words and key not in unpaid and not _paid_file(data, key):
            unpaid[key] = len(words)
    return sum(unpaid.values())


def covers(characters: int) -> int:
    """How far one yes for *characters* goes."""
    return max(2 * characters, LEAST_COVERED)


def agreed(conversation_id: str, voice: sound.CloudVoice, characters: int) -> bool:
    """Whether the person's earlier yes in this chat still covers *characters* more."""
    data = _read(_chat(conversation_id))
    return (_number(data["sent"].get(voice.provider_id)) + characters
            <= _number(data["covered"].get(voice.provider_id)))


def agree(conversation_id: str, voice: sound.CloudVoice, characters: int) -> None:
    """The person said yes to sending *characters* (their own answer: never a level's or a reviewer's)."""
    chat = _chat(conversation_id)
    with _LOCK:
        data = _read(chat)
        data["covered"][voice.provider_id] = _number(data["sent"].get(voice.provider_id)) + covers(characters)
        _write(chat, data)


def say(conversation_id: str, name: str, text: str, *, voice: sound.CloudVoice, speed: float = 0.0,
        pronunciations: dict[str, str] | None = None, agreed_to: bool = False) -> tuple[dict[str, Any], sound.Speech]:
    """*text* in *voice* as one of the chat's files: (the file, its sound). A line already paid for in this chat is
    that same file; otherwise it is said, saved at once as *name*, and remembered. Nothing is sent unless the person
    agreed (*agreed_to*)."""
    from row_bot.application.attachments import AttachmentError, read_attachment, register_attachment

    words = sound.words_sent(text, pronunciations)
    chat = _chat(conversation_id)
    key = _line(voice, words, speed)
    with _LOCK:
        saying = _SAYING.setdefault(chat, threading.Lock())
    with saying:
        paid = _paid_file(_read(chat), key)
        if paid:
            try:
                kept, wav = read_attachment(paid)
                if paid.rsplit(":", 1)[0] != conversation_id:  # Another helper's conversation: a copy here.
                    kept = register_attachment(conversation_id, name, wav, role="working")
                return kept, sound.Speech(wav, sound.wav_seconds(wav), voice.label)
            except AttachmentError:
                logger.info("A paid voice line can't be read any more; saying it again")
        try:
            speech = sound.speak(text, speed=speed, pronunciations=pronunciations, cloud=voice, cloud_agreed=agreed_to)
        except sound.CloudVoiceError as error:
            if error.used:
                _note(chat, voice, len(words))
            raise
        _note(chat, voice, len(words))
        try:
            saved = register_attachment(conversation_id, name, speech.wav, role="working")
        except AttachmentError:
            raise sound.SoundError("The voice file couldn't be saved in the chat.") from None
        _note(chat, voice, 0, key, str(saved["attachment_ref"]))
        return saved, speech


def _note(chat: str, voice: sound.CloudVoice, characters: int, key: str = "", reference: str = "") -> None:
    with _LOCK:
        data = _read(chat)
        data["sent"][voice.provider_id] = _number(data["sent"].get(voice.provider_id)) + characters
        if key:
            data["lines"].pop(key, None)
            data["lines"][key] = reference
            data["lines"] = dict(list(data["lines"].items())[-_MAX_LINES:])
        _write(chat, data)
