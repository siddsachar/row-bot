"""A file sent in pieces from where it is kept, whole or the part asked for (HTTP Range)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from row_bot.api.v1.security import ProtocolError
from row_bot.application.attachments import AttachmentError

# One piece is all that is held in memory, and all that can still leave once access is withdrawn.
PIECE_BYTES = 256 * 1024
# What a player gets of "from here on": it asks again for what follows. Sent all the rest, a playing video keeps one
# of the few connections a browser has for Row-Bot, and a few of them stop everything else in the window. This much
# fits in what a browser reads ahead, so its connection is soon free; smaller parts make a seek slower.
PLAYED_BYTES = 3 * 1024 * 1024
_RANGE = re.compile(r"bytes=(\d*)-(\d*)", re.IGNORECASE)
logger = logging.getLogger(__name__)


class Source(Protocol):
    size: int

    def read(self, offset: int, length: int) -> bytes: ...


class Held:
    """Bytes already in memory (an export offered to save, read once), sent the same way."""

    def __init__(self, data: bytes) -> None:
        self.size, self._data = len(data), data

    def read(self, offset: int, length: int) -> bytes:
        return self._data[offset : offset + length]


def asked(value: str | None, size: int, rest: int = 0) -> tuple[int, int] | None:
    """The part a Range header asks for, as [start, end); None for the whole file (no header, one that isn't a
    single byte range). ``ValueError`` when the file holds none of it. *rest*: the most to send of "the rest of it"."""
    found = _RANGE.fullmatch((value or "").strip())
    if found is None or not any(found.groups()):
        return None
    first, last = found.groups()
    if not first:  # The last so many bytes.
        start, end = max(0, size - int(last)), size
    else:
        start = int(first)
        end = min(size, int(last) + 1 if last else start + rest if rest else size)
        if last and int(last) < int(first):
            return None
    if start >= end:
        raise ValueError("unsatisfiable")
    return start, end


async def send_file(request: Request, source: Source, *, media_type: str, headers: dict[str, str],
                    check: Callable[[], Awaitable[object]], tag: str = "", rest: int = 0) -> Response:
    """*source* as a response. *check* refuses (``ProtocolError``) once the reader may not read it any more; it's
    asked before each piece, so it must be cheap when asked again at once.

    With a *tag* (the content's), parts can be asked for: a player reads a video's start and the place it's moved
    to, never the whole of it. *rest* is the most it gets at a time of a part it gave no end.
    """
    await check()
    start, end, status = 0, source.size, 200
    if tag:
        headers |= {"Accept-Ranges": "bytes", "ETag": f'"{tag}"'}
        if request.headers.get("if-range", f'"{tag}"') == f'"{tag}"':
            try:
                part = asked(request.headers.get("range"), source.size, rest)
            except ValueError:
                return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{source.size}"})
            if part is not None:
                (start, end), status = part, 206
                headers["Content-Range"] = f"bytes {start}-{end - 1}/{source.size}"

    async def pieces() -> AsyncIterator[bytes]:
        at = start
        try:
            while at < end:
                await check()
                data = await asyncio.to_thread(source.read, at, min(PIECE_BYTES, end - at))
                if not data:
                    raise AttachmentError("revision_conflict")
                yield data
                at += len(data)
        except (ProtocolError, AttachmentError) as error:
            # Short of the length promised, the reader sees a failed download, never a file cut short.
            logger.info("A file stopped being sent at %d of %d bytes: %s", at, end, error)

    return StreamingResponse(pieces(), status_code=status, media_type=media_type,
                             headers={**headers, "Content-Length": str(end - start)})
