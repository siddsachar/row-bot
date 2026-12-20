"""A file's own address, for what can't send the session's headers: a PDF's frame, a video or sound player.

The client page refuses to be framed (``frame-ancestors 'none'``). A ``blob:`` frame inherits
that policy, and Safari applies it to the blob, so a PDF preview framed from a blob URL is
blank there. The preview is framed from this address instead. Its own policy lets only
Row-Bot's own pages frame it, and it serves only a conversation's PDF, read again and
checked on every load. An address is a 128-bit secret for the signed-in device and browser
session that asked for it, for FRAME_SECONDS. Loads may repeat within that time, because a
browser's PDF viewer asks again to save or print.

A player reads a video or a sound from such an address too, in the parts it plays, so showing
one never waits for all of it. Its address lasts while it is used: a paused video asks for its
next part hours later.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, replace

from row_bot.application.attachments import AttachmentError, StoredFile, attachment_webm, stored_file

FRAME_SECONDS = 600
MEDIA_SECONDS = 12 * 3600  # Since it was last read.
MAX_FRAMES = 1024
TOKEN = re.compile(r"[0-9a-f]{32}")
PREFIX = "/api/v1/attachment-frames/"
FRAME_HEADERS = {
    "Content-Disposition": "inline",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}
# A player ignores a file's policy; opened as a page of its own, the file can do and show nothing.
MEDIA_HEADERS = {**FRAME_HEADERS, "Content-Security-Policy": "default-src 'none'; sandbox; frame-ancestors 'none'"}

Owner = tuple[str | None, str | None]


class FrameError(ValueError):
    """Nothing to show at an address, or the address is unknown, expired or another device's."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class _Frame:
    until: float
    owner: Owner
    reference: str
    webm: bool


_LOCK = threading.Lock()
_FRAMES: dict[str, _Frame] = {}


def _file(reference: str, webm: bool) -> StoredFile:
    try:
        file = attachment_webm(reference) if webm else stored_file(reference)
        mime = file.metadata["mime_type"]
        shown = file.read(0, 5) == b"%PDF-" if mime == "application/pdf" else is_media(file)
    except AttachmentError as error:
        if error.code == "attachment_storage_full":  # No room for the WebM copy: said, never "not found".
            raise
        raise FrameError("resource_unavailable", 404) from None
    if not shown:
        raise FrameError("media_type_conflict", 422)
    return file


def is_media(file: StoredFile) -> bool:
    return file.metadata["mime_type"].startswith(("video/", "audio/"))


def issue(reference: str, owner: Owner, *, webm: bool = False, now: float | None = None) -> str:
    """The address of a conversation's PDF, video or sound, for OWNER (signed-in device, browser session).

    ``webm``: a video's WebM copy, for a player that can't play the video's own format (made once, then kept).
    """
    file = _file(reference, webm)
    now = time.monotonic() if now is None else now
    token = secrets.token_hex(16)
    with _LOCK:
        for old in [key for key, frame in _FRAMES.items() if now > frame.until]:
            _FRAMES.pop(old, None)
        while len(_FRAMES) >= MAX_FRAMES:
            _FRAMES.pop(next(iter(_FRAMES)))
        _FRAMES[token] = _Frame(now + (MEDIA_SECONDS if is_media(file) else FRAME_SECONDS), owner, reference, webm)
    return PREFIX + token


def read(token: str, owner: Owner, *, now: float | None = None) -> StoredFile:
    """The file behind an address: nothing for an unknown, late or other device's address."""
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise FrameError("resource_unavailable", 404)
    now = time.monotonic() if now is None else now
    with _LOCK:
        frame = _FRAMES.get(token)
        if frame is not None and now > frame.until:
            _FRAMES.pop(token, None)
            frame = None
    if frame is None or frame.owner != owner:
        raise FrameError("resource_unavailable", 404)
    file = _file(frame.reference, frame.webm)
    if is_media(file):
        with _LOCK:  # Used: it lasts on, and the ones left longest are the first to go.
            if _FRAMES.pop(token, None):
                _FRAMES[token] = replace(frame, until=now + MEDIA_SECONDS)
    return file
