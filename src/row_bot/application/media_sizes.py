"""How wide and high a chat's pictures and videos are, so the chat can keep their space before they arrive.

A size is read once, from the file's first bytes (a video's from its index), and kept in the chat's cache folder:
a chat opened again opens none of its files for it.
"""
from __future__ import annotations

import logging
import os
import re
import struct
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

from row_bot.application.attachments import (
    CACHE_FOLDER, AttachmentError, _keep, _open, _reference_parts, _safe_path,
)

logger = logging.getLogger(__name__)
SIZED_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "video/mp4"})
# The files opened, at most, for one page of messages; the others get theirs the next time it is read.
READ_AT_ONCE = 64
# No picture or video a browser shows is larger; a header that says more is wrong.
MAX_MEDIA_PIXELS = 65_535
_FILE = "sizes.txt"
# Only a whole line counts: the app may have stopped while it wrote the last one.
_LINE = re.compile(rb"^([0-9a-f-]{36}) (\d{1,9}) (\d{1,9})\n", re.MULTILINE)
_LOCK = threading.Lock()
_KNOWN: dict[str, dict[str, tuple[int, int]]] = {}
_KNOWN_CHATS = 256


def media_size(reference: str, mime_type: str) -> dict[str, int]:
    """``width`` and ``height`` of a chat's picture or video, as shown; empty when they can't be told."""
    media = {"media_ref": reference, "mime_type": mime_type}
    _add(reference.rsplit(":", 1)[0], [media])
    return {key: media[key] for key in ("width", "height") if key in media}


def add_media_sizes(conversation_id: str, rows: list[dict[str, Any]]) -> None:
    """Give each picture and video of these rows its ``width`` and ``height``, where they're known."""
    _add(conversation_id, [media for row in rows for media in _shown(row)])


def _shown(row: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for block in row.get("blocks") or []:
        if block.get("type") == "attachment":
            yield block
    for group in row.get("traces") or []:
        for item in group.get("items") or []:
            yield from (item.get("specialization") or {}).get("media") or []


def _add(conversation_id: str, media: list[dict[str, Any]]) -> None:
    from row_bot import threads
    wanted: dict[str, list[dict[str, Any]]] = {}
    types: dict[str, str] = {}
    for item in reversed(media):  # The newest first: they're what a chat opens on.
        try:
            owner, attachment_id = _reference_parts(str(item.get("media_ref") or item.get("attachment_ref") or ""))
        except AttachmentError:
            continue
        if owner == conversation_id and item.get("mime_type") in SIZED_TYPES:
            wanted.setdefault(attachment_id, []).append(item)
            types[attachment_id] = str(item["mime_type"])
    if not wanted:
        return
    root = threads._MEDIA_DIR
    folder = root / conversation_id
    known = _known(root, folder)
    read = {}
    for attachment_id in [name for name in wanted if name not in known][:READ_AT_ONCE]:
        size = _read(root, folder / f"attachment_{attachment_id}.bin", types[attachment_id])
        if size is not None:
            read[attachment_id] = size
    if read:
        _keep_sizes(root, folder, read)
        known.update(read)
    for attachment_id, items in wanted.items():
        width, height = known.get(attachment_id, (0, 0))
        if 0 < width <= MAX_MEDIA_PIXELS and 0 < height <= MAX_MEDIA_PIXELS:
            for item in items:
                item["width"], item["height"] = width, height


def forget(root: Path, folder: Path, attachment_id: str) -> None:
    """Drop a deleted file's size."""
    with _LOCK:
        _KNOWN.pop(str(folder), None)
        kept = _kept(root, folder)
        if kept.pop(attachment_id, None):
            _keep(root, folder, _FILE, _lines(kept))


def _known(root: Path, folder: Path) -> dict[str, tuple[int, int]]:
    """The sizes kept for this chat; 0 by 0 for a file that can't tell its size, so it isn't opened again."""
    with _LOCK:
        known = _KNOWN.get(str(folder))
        if known is None:
            known = _kept(root, folder)
            while len(_KNOWN) >= _KNOWN_CHATS:
                _KNOWN.pop(next(iter(_KNOWN)))
            _KNOWN[str(folder)] = known
        return known


def _kept(root: Path, folder: Path) -> dict[str, tuple[int, int]]:
    try:
        with _open(root, folder / CACHE_FOLDER / _FILE) as source:
            return {name.decode(): (int(width), int(height)) for name, width, height in _LINE.findall(source.read())}
    except (OSError, AttachmentError):
        return {}


def _lines(sizes: dict[str, tuple[int, int]]) -> bytes:
    return "".join(f"{name} {width} {height}\n" for name, (width, height) in sizes.items()).encode()


def _keep_sizes(root: Path, folder: Path, sizes: dict[str, tuple[int, int]]) -> None:
    """Add these to the chat's kept sizes. Not kept (a full disk, a chat deleted meanwhile), they're read again."""
    path = folder / CACHE_FOLDER / _FILE
    try:
        _safe_path(root, path.parent)
        path.parent.mkdir(exist_ok=True)
        with _LOCK:
            descriptor = os.open(_safe_path(root, path), os.O_WRONLY | os.O_APPEND | os.O_CREAT
                                 | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                os.write(descriptor, _lines(sizes))
            finally:
                os.close(descriptor)
    except (OSError, AttachmentError):
        logger.debug("A chat's picture sizes weren't kept", exc_info=True)


def _read(root: Path, path: Path, mime_type: str) -> tuple[int, int] | None:
    """The size in the file's header, (0, 0) when there's none to find; None when the file can't be opened."""
    try:
        source = _open(root, path)
    except (OSError, AttachmentError):
        return None
    with source:
        try:
            return _video_size(source) if mime_type.startswith("video/") else _picture_size(source)
        except Exception:  # Any file can be in a chat, and a broken one never stops the chat from opening.
            logger.debug("A chat's media file doesn't tell its size", exc_info=True)
            return 0, 0


def _picture_size(source: BinaryIO) -> tuple[int, int]:
    from PIL import Image

    with Image.open(source) as picture:
        turned = Image.Exif()
        if picture.info.get("exif"):
            turned.load(picture.info["exif"])
        width, height = picture.size
        return (height, width) if turned.get(0x0112) in {5, 6, 7, 8} else (width, height)


def _video_size(source: BinaryIO) -> tuple[int, int]:
    """The shown size in the header of an MP4's first track that has one (its sound has none)."""
    end = source.seek(0, os.SEEK_END)
    for kind, start, stop in _boxes(source, 0, end):
        if kind != b"moov":
            continue
        for kind, start, stop in _boxes(source, start, stop):
            if kind != b"trak":
                continue
            for kind, start, stop in _boxes(source, start, stop):
                if kind != b"tkhd":
                    continue
                source.seek(start)
                header = source.read(min(stop - start, 96))
                # Version 1 has 64-bit times, so all that follows them is 12 bytes further on.
                matrix = 52 if header[0] == 1 else 40
                across, down = struct.unpack_from(">i12xi", header, matrix)
                width, height = (value >> 16 for value in struct.unpack_from(">II", header, matrix + 36))
                if width and height:
                    return (height, width) if not across and not down else (width, height)
        break
    return 0, 0


def _boxes(source: BinaryIO, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """The boxes between two places of an MP4: each one's kind, and where its content starts and ends."""
    for _ in range(4096):
        if end - start < 8:
            return
        source.seek(start)
        header = source.read(16)
        length, kind, content = int.from_bytes(header[:4], "big"), header[4:8], start + 8
        if length == 1:
            length, content = int.from_bytes(header[8:16], "big"), start + 16
        stop = end if length == 0 else start + length
        if stop < content or stop > end:
            return
        yield kind, content, stop
        start = stop
