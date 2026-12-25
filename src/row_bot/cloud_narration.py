"""A cloud voice for voice files and videos (5.6): what the person agreed to in each chat, what was sent, and the lines
already paid for, so an unchanged line never costs credits twice.

It is one small file beside the chat's video projects, deleted with the chat. It holds counts, and for each line a
fingerprint of its words, voice, model and speed with the voice file it became: never the words, never a key.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid

from row_bot import file_replace, sound

logger = logging.getLogger(__name__)

# One yes covers twice what its card said, and at least this much, before the chat asks again.
LEAST_COVERED = 2_000
_MAX_LINES = 4_000
_LOCK = threading.RLock()
_SAYING: dict[str, threading.Lock] = {}  # A chat's lines are said one at a time, so none is sent twice at once.
_SENT: dict[tuple[str, str], int] = {}  # What each chat sent since Row-Bot started: true whatever becomes of a file.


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
    """The chat's record. While it can't be read it counts as empty: the person is asked again, never fewer times."""
    try:
        return _load(chat)
    except OSError:
        return _shaped({})


def _load(chat: str) -> dict[str, Any]:
    """The chat's record, empty when there is none; OSError when there is one and it can't be read just now."""
    with _LOCK:  # The lock saves take: on Windows a file open for reading refuses the save's replace.
        for pause in (0.05, 0.15, 0.3, None):
            try:
                return _shaped(json.loads(_path(chat).read_text(encoding="utf-8")))
            except (FileNotFoundError, ValueError):
                return _shaped({})
            except OSError:  # A virus scanner has it for a moment.
                if pause is None:
                    raise
                time.sleep(pause)
    raise AssertionError("unreachable")


def _shaped(data: Any) -> dict[str, Any]:
    data = data if isinstance(data, dict) else {}
    return {name: data[name] if isinstance(data.get(name), dict) else {} for name in ("sent", "covered", "lines")}


def _change(chat: str, change: Callable[[dict[str, Any]], None]) -> None:
    """*change* the chat's record and save it. One that can't be read is left as it is, never written over: it holds
    the lines already paid for. A record that can't be saved never costs the person the voice file they paid for, and
    a chat deleted meanwhile isn't put back."""
    from row_bot.application.attachments import conversation_open

    path = _path(chat)
    with _LOCK:
        if not conversation_open(chat):
            return
        partial = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.part")
        try:
            data = _load(chat)
            change(data)
            path.parent.mkdir(parents=True, exist_ok=True)
            partial.write_text(json.dumps(data), encoding="utf-8")
            file_replace.replace(partial, path)
        except OSError as error:
            logger.warning("What a chat sent to its cloud voice couldn't be saved (%s)", type(error).__name__)
            try:
                partial.unlink(missing_ok=True)
            except OSError:
                pass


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
    """The characters this chat has sent to *voice*'s company since Row-Bot started. A result takes it before and
    after, so what it says went is what went, also when the record couldn't be saved."""
    return _SENT.get((_chat(conversation_id), voice.provider_id), 0)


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
    def change(data: dict[str, Any]) -> None:
        data["covered"][voice.provider_id] = _number(data["sent"].get(voice.provider_id)) + covers(characters)

    _change(_chat(conversation_id), change)


def take_back(conversation_id: str, voice: sound.CloudVoice) -> None:
    """The person stopped lines being said: what is still to send is asked about again."""
    def change(data: dict[str, Any]) -> None:
        data["covered"].pop(voice.provider_id, None)

    _change(_chat(conversation_id), change)


def _still_asked(chat: str) -> None:
    """Refuse a line whose turn was stopped, or whose chat was deleted, before it was sent."""
    from row_bot.application.attachments import conversation_open
    from row_bot.cancellation import current_cancellation_scope

    scope = current_cancellation_scope()
    if (scope is not None and scope.is_cancelled()) or not conversation_open(chat):
        raise sound.SoundError("It was stopped. Nothing was sent.")


def say(conversation_id: str, name: str, text: str, *, voice: sound.CloudVoice, speed: float = 0.0,
        pronunciations: dict[str, str] | None = None, agreed_to: bool = False,
        go_on: Callable[[], None] | None = None) -> tuple[dict[str, Any], sound.Speech]:
    """*text* in *voice* as one of the chat's files: (the file, its sound). A line already paid for in this chat is
    that same file; otherwise it is said, saved at once as *name*, and remembered. Nothing is sent unless the person
    agreed (*agreed_to*), nor once it isn't wanted any more: a line may have waited here for another to be said, so
    that is asked last of all. *go_on* raises when the video it's for was stopped."""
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
        if go_on is not None:
            go_on()
        _still_asked(chat)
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
    def change(data: dict[str, Any]) -> None:
        data["sent"][voice.provider_id] = _number(data["sent"].get(voice.provider_id)) + characters
        if key:
            data["lines"].pop(key, None)
            data["lines"][key] = reference
            data["lines"] = dict(list(data["lines"].items())[-_MAX_LINES:])

    with _LOCK:
        _SENT[chat, voice.provider_id] = _SENT.get((chat, voice.provider_id), 0) + characters
    _change(chat, change)
