"""Library › Media for the agent (5.3.1 B3): ``media_find``, ``media_tag``, ``media_bring`` and ``media_delete``.

Every picture, video and sound in Row-Bot's chats (recordings, edits, voice lines, music, pictures), found
by name, tag or kind. ``media_bring`` copies one into this chat's files, which is how a workflow hands a
clip or a screenshot to another chat. Nothing here leaves Row-Bot, so only a delete asks: ``media_delete``
takes what one tile in the chat's Files shows, and the person can undo it for ten minutes (``chat_file_delete``).
"""

from __future__ import annotations

from typing import Literal

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from row_bot.tools import registry
from row_bot.tools.base import BaseTool


def _conversation() -> str:
    from row_bot.tool_outputs import current_thread_id

    return str(current_thread_id() or "")


def _size(size: int) -> str:
    from row_bot.chat_file_delete import size_words

    return size_words(size)


def _recorded(ref: str) -> str:
    """A recording's length and why it ended, which tell one from another: ", 3:42:10 long, stopped after …"."""
    from row_bot import recordings

    record = recordings.of_file(ref)
    if record is None:
        return ""
    ended = {"idle": ", ended when its page stopped changing", "turn_ended": ", ended with its turn",
             "limit": ", ended at its time limit"}.get(record.stopped_by, "")
    return f", {recordings.clock_words(record.duration_seconds)} long{ended}"


def _looks(kind: str, name: str) -> str:
    from row_bot import media_library

    found = media_library.looks(kind, name)
    if not found:
        return (f"No {kind} named {name.strip()!r} is saved." if name.strip() else f"No {kind} is saved yet.") + (
            f" Save one by tagging a few of its pictures '{kind}: <name>' with media_tag.")
    lines = [f"{len(found)} {kind}(s), each with its newest pictures:"]
    for look, pictures in found.items():
        shown = ", ".join(f"{item['name']} ({item['ref']})" for item in pictures[:media_library.LOOKS[kind]])
        lines.append(f"- {look}: {len(pictures)} picture(s): {shown}")
    return "\n".join(lines)


def _media_find(query: str = "", kind: Literal["", "image", "video", "audio", "character", "style"] = "",
                limit: int = 20) -> str:
    from row_bot import chat_file_delete, media_library

    if kind in media_library.LOOKS:
        return _looks(kind, query)
    found = media_library.items(query=query, kind=kind, limit=max(1, min(limit, 50)))
    if not found:
        return "Nothing in the media library matches." if query or kind else "The media library is empty."
    lines = [f"{len(found)} item(s), newest first:"]
    chats = {item["ref"].rpartition(":")[0] for item in found}
    back = frozenset().union(*(chat_file_delete.brought_back(chat) for chat in chats))
    for item in found:
        undone = " · deleted earlier, but the person brought it back with Undo: it is here" if item["ref"] in back else ""
        tags = f" · tags: {', '.join(item['tags'])}" if item["tags"] else ""
        parts = f", {item['parts']} parts" if item["parts"] > 1 else ""
        lines.append(f"- {item['name']} ({item['kind']}{parts}, {_size(item['size'])}{_recorded(item['ref'])}) · "
                     f"{item['ref']} · from "
                     f"“{item['conversation_title']}” · {item['added_at'][:16].replace('T', ' ')}{tags}{undone}")
    return "\n".join(lines)


def _media_tag(ref: str, tags: list[str]) -> str:
    from row_bot import media_library

    try:
        kept = media_library.set_tags(ref, tags)
    except media_library.MediaError as exc:
        return str(exc)
    return f"Tags for {ref}: {', '.join(kept)}." if kept else f"{ref} has no tags now."


def _media_bring(ref: str) -> str:
    from row_bot import media_library

    conversation = _conversation()
    if not conversation:
        return "Bringing media needs a conversation."
    try:
        copied = media_library.bring(ref, conversation)
    except media_library.MediaError as exc:
        return str(exc)
    return (f"{copied['name']} is in this chat's files ({copied['attachment_ref']}); use it by that name, as "
            "any file the person added.")


def _to_delete(ref: str):
    """What deleting this item takes, wherever its chat is; an incognito chat's only from that chat."""
    from row_bot import chat_file_delete, media_library

    ref = str(ref or "").strip()
    chat = ref.rpartition(":")[0]
    if chat != _conversation():
        try:
            media_library._known(ref)
        except media_library.MediaError:
            raise chat_file_delete.DeleteError("There's no such item in the media library: give its reference from "
                                               "media_find.") from None
    return chat_file_delete.item(ref, chat)


def _delete_refusal(kwargs: dict) -> str:
    """Why this item can't be deleted, before anyone is asked: what uses it. "" when it can."""
    from row_bot import chat_file_delete

    try:
        found = _to_delete(kwargs.get("ref", ""))
    except chat_file_delete.DeleteError as exc:
        return f"Nothing was deleted. {exc}"
    why = chat_file_delete.in_use(found)
    return f"“{found.title}” wasn't deleted. {why} Tell the person." if why else ""


def _delete_card(kwargs: dict) -> tuple[str, str, str]:
    """The card names the item, how much goes and, when it isn't this one, its chat. Any of them changed since it
    was approved makes it another question."""
    from row_bot import chat_file_delete, media_library

    found = _to_delete(kwargs.get("ref", ""))
    where = ""
    if found.conversation_id != _conversation():
        title = media_library._folders(found.conversation_id)[1].get(found.conversation_id) or "Untitled conversation"
        where = f", from the chat “{title}”"
    return ("Delete file", f"Delete {found.title}?",
            f"{chat_file_delete.amount_words(found)}{where}. You can undo it for 10 minutes.")


def _media_delete(ref: str) -> str:
    from row_bot import chat_file_delete

    try:
        found = _to_delete(ref)
        held = chat_file_delete.delete(ref.strip(), found.conversation_id)
    except chat_file_delete.DeleteError as exc:
        return f"Nothing was deleted. {exc}"
    return (f"Deleted file ({held['hold_id']}): “{found.title}” ({chat_file_delete.amount_words(found)}).\n"
            f"This frees {_size(found.size_bytes)} in 10 minutes; until then the person can press Undo on "
            "this step's card.")


_media_delete.row_bot_refuses_first = _delete_refusal  # type: ignore[attr-defined]
_media_delete.row_bot_card = _delete_card  # type: ignore[attr-defined]


class _FindInput(BaseModel):
    query: str = Field(default="", description="Words in the name, a tag or the chat's title (a character's or "
                                               "style's name); empty lists the newest.")
    kind: Literal["", "image", "video", "audio", "character", "style"] = Field(
        default="", description="Only this kind; character or style lists the saved ones and their pictures.")
    limit: int = Field(default=20, description="How many to list (up to 50).")


class _TagInput(BaseModel):
    ref: str = Field(description="The item's reference from media_find.")
    tags: list[str] = Field(description="Its tags, replacing the old ones (up to 12; [] clears them).")


class _BringInput(BaseModel):
    ref: str = Field(description="The item's reference from media_find.")


class _DeleteInput(BaseModel):
    ref: str = Field(description="The item's reference from media_find.")


class MediaTool(BaseTool):

    @property
    def name(self) -> str:
        return "media"

    @property
    def display_name(self) -> str:
        return "🎞️ Media"

    @property
    def description(self) -> str:
        return ("Find, tag, reuse and delete every picture, video and sound in Row-Bot's chats: recordings, edits, voice "
                "lines, music and pictures (Library › Media).")

    @property
    def enabled_by_default(self) -> bool:
        return True

    @property
    def destructive_tool_names(self) -> set[str]:
        return {"media_delete"}

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_media_find, name="media_find",
                description=("Find media from any chat (Library › Media) by words, a tag or kind: its name, "
                             "reference, chat, date and tags."),
                args_schema=_FindInput),
            StructuredTool.from_function(
                func=_media_tag, name="media_tag",
                description=("Set an item's tags in the media library, so it's found again (e.g. 'x post', 'demo'). "
                             "'character: maya' on a few pictures, or 'style: noir' on a still, saves a character "
                             "or a look the image and video tools take by name."),
                args_schema=_TagInput),
            StructuredTool.from_function(
                func=_media_bring, name="media_bring",
                description="Copy an item from the media library into this chat's files, to use it here.",
                args_schema=_BringInput),
            StructuredTool.from_function(
                func=_media_delete, name="media_delete",
                description=("Delete one item a chat keeps (a recording, video, picture, sound or file) with all its "
                             "versions or parts. The person is asked, and can undo it for 10 minutes. If several "
                             "could be meant, ask which first."),
                args_schema=_DeleteInput),
        ]

    def execute(self, query: str) -> str:
        return _media_find(query)


registry.register(MediaTool())
