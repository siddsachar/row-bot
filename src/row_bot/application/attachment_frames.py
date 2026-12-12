"""A PDF attachment's preview frame: its own address (Safari's blank PDF previews, 5.5.1).

The client page refuses to be framed (``frame-ancestors 'none'``). A ``blob:`` frame inherits
that policy, and Safari applies it to the blob, so a PDF preview framed from a blob URL is
blank there. The preview is framed from this address instead. Its own policy lets only
Row-Bot's own pages frame it, and it serves only a conversation's PDF, read again and
checked on every load. An address is a 128-bit secret for the signed-in device and browser
session that asked for it, for FRAME_SECONDS. Loads may repeat within that time, because a
browser's PDF viewer asks again to save or print.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass

from row_bot.application.attachments import AttachmentError, read_attachment

FRAME_SECONDS = 600
MAX_FRAMES = 256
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

Owner = tuple[str | None, str | None]


class FrameError(ValueError):
    """Not a PDF, or the address is unknown, expired or another device's."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class _Frame:
    made: float
    owner: Owner
    reference: str


_LOCK = threading.Lock()
_FRAMES: dict[str, _Frame] = {}


def _pdf(reference: str) -> bytes:
    try:
        _metadata, data = read_attachment(reference)
    except AttachmentError:
        raise FrameError("resource_unavailable", 404) from None
    if data[:5] != b"%PDF-":
        raise FrameError("media_type_conflict", 422)
    return data


def issue(reference: str, owner: Owner, *, now: float | None = None) -> str:
    """The frame address for a conversation's PDF, for OWNER (signed-in device, browser session)."""
    _pdf(reference)
    now = time.monotonic() if now is None else now
    token = secrets.token_hex(16)
    with _LOCK:
        for old in [key for key, frame in _FRAMES.items() if now - frame.made > FRAME_SECONDS]:
            _FRAMES.pop(old, None)
        while len(_FRAMES) >= MAX_FRAMES:
            _FRAMES.pop(next(iter(_FRAMES)))
        _FRAMES[token] = _Frame(now, owner, reference)
    return PREFIX + token


def read(token: str, owner: Owner, *, now: float | None = None) -> bytes:
    """The PDF behind an address: nothing for an unknown, late or other device's address."""
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise FrameError("resource_unavailable", 404)
    now = time.monotonic() if now is None else now
    with _LOCK:
        frame = _FRAMES.get(token)
        if frame is not None and now - frame.made > FRAME_SECONDS:
            _FRAMES.pop(token, None)
            frame = None
    if frame is None or frame.owner != owner:
        raise FrameError("resource_unavailable", 404)
    return _pdf(frame.reference)
