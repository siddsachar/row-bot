"""A screenshot taken in a chat app's turn is kept in that chat's files under the name the tool gave, so the next
step finds it by that name, as in Row-Bot's own chats.

A chat-app turn has no client caches: the browser's screenshot waited in the made-picture slot instead, so
analyze_image answered "Couldn't find screenshot-….png in this chat's files" (R17, Discord). A made picture still
waits for the reply that sends it; a working file is never sent as one.
"""

from __future__ import annotations

import base64
import contextvars

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
NAME = "screenshot-2026-12-11-152930.png"


@pytest.fixture
def chat(tmp_path, reload_for_data_dir):
    (threads,) = reload_for_data_dir(tmp_path / "data", "row_bot.threads")
    return threads.create_thread("Shopping on Discord", seed_default_skills=False)


def _in(thread_id: str, action):
    from row_bot import agent

    def run():
        agent._current_thread_id_var.set(thread_id)
        return action()

    return contextvars.copy_context().run(run)


def test_a_screenshot_in_a_chat_app_turn_is_found_by_its_name_in_the_chats_files(chat):
    from row_bot import media_sources
    from row_bot.tools import browser_tool, image_gen_tool

    assert _in(chat, lambda: browser_tool._keep_image(PNG, NAME))

    [found] = media_sources.find(NAME, chat)
    assert found.label == NAME and found.read_bytes() == PNG
    # A working file: never sent as the picture the turn made.
    assert image_gen_tool.get_and_clear_last_image(chat) is None


def test_a_made_picture_still_waits_for_the_chat_apps_reply(chat):
    from row_bot import media_sources
    from row_bot.tools import image_gen_tool

    encoded = base64.b64encode(PNG).decode()
    _in(chat, lambda: image_gen_tool._set_pending_image(encoded))

    assert image_gen_tool.get_and_clear_last_image(chat) == encoded
    with pytest.raises(media_sources.SourceError):
        media_sources.find("generated-image.png", chat)


def test_a_screenshot_outside_any_chat_is_kept_nowhere(chat):
    from row_bot import media_sources
    from row_bot.tools import browser_tool, image_gen_tool

    assert _in("", lambda: browser_tool._keep_image(PNG, NAME))

    with pytest.raises(media_sources.SourceError):
        media_sources.find(NAME, chat)
    assert image_gen_tool.get_and_clear_last_image(chat) is None
