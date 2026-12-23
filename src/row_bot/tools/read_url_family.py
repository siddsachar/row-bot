"""read_url reads a YouTube link as the video's transcript, when the person keeps YouTube on (tools audit WP3d).

The merge is made only when this chat has both tools: read_url (URL Reader) and youtube_transcript (YouTube, its
switch on and the profile allowing it). Then read_url takes YouTube links, and youtube_transcript leaves the tool
list; its old name still runs, as read_url. With YouTube switched off, or left out of a turn, nothing reaches the
transcript tool: read_url reads the link as the ordinary page it is, so a merged tool never gets round a switch.
"""
from __future__ import annotations

import re
from typing import Any, Callable
from urllib.parse import urlsplit

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

# The tool read_url takes in.
MERGED = frozenset({"youtube_transcript"})
_YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
_VIDEO_ID = re.compile(r"(?:v=|/v/|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})")
_BARE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def youtube_video_id(url: str) -> str | None:
    """The video id of a YouTube video link, or of a bare id (youtube_transcript took one); else None."""
    text = str(url or "").strip()
    if _BARE_ID.fullmatch(text):
        return text
    host = (urlsplit(text if "//" in text else f"https://{text}").hostname or "").lower()
    if not any(host == name or host.endswith(f".{name}") for name in _YOUTUBE_HOSTS):
        return None
    found = _VIDEO_ID.search(text)
    return found.group(1) if found else None


def build(reader: Any, transcript: Any, transcript_parent: str,
          left_out: Callable[[str], str | None] | None = None) -> StructuredTool:
    """read_url over *reader*, with a YouTube video link read by *transcript* unless its group is left out."""
    fields = {name: (field.annotation, field) for name, field in reader.args_schema.model_fields.items()}
    fields["language"] = (str, Field(default="en", description="A YouTube link's captions."))
    schema = create_model("ReadURLInput", **fields)

    def read(url: str, language: str = "en", **page: Any) -> str:
        video = youtube_video_id(url)
        if video is not None and (left_out is None or left_out(transcript_parent) is None):
            return str(transcript.invoke({"url": video, "language": language or "en"}))
        return str(reader.invoke({"url": url, **page}))

    return StructuredTool.from_function(
        func=read, name=reader.name, args_schema=schema, metadata={"absorbed": (transcript.name,)},
        description=f"{reader.description} A YouTube link gives the video's transcript.")


def merge(entries: list[dict], left_out: Callable[[str], str | None] | None = None) -> list[dict]:
    """*entries* (the agent's own tools, ``{"tool", "source", "parent"}``) with YouTube links read by read_url."""
    by_name = {str(getattr(entry["tool"], "name", "")): entry for entry in entries if entry.get("source") == "core"}
    reader, transcript = by_name.get("read_url"), by_name.get("youtube_transcript")
    if reader is None or transcript is None:
        return entries
    merged = {**reader, "tool": build(reader["tool"], transcript["tool"], str(transcript["parent"]), left_out)}
    return [merged if entry is reader else entry for entry in entries if entry is not transcript]
