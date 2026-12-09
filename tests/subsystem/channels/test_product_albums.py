"""J9: in a chat app, the products a reply showed arrive as a photo album before its buttons.

Each photo carries the number the reply's words give its product, so the person can answer with it. Photos
come from what Row-Bot read in that chat; a product without one is left out of the album, never made up.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup

pytestmark = pytest.mark.subsystem

PNG = b"\x89PNG\r\n\x1a\n" + b"teapot"
JPEG = b"\xff\xd8\xff" + b"kettle"


@pytest.fixture
def shop(tmp_path, reload_for_data_dir, monkeypatch):
    """A chat whose latest reply showed two product cards and a comparison of three products."""
    reload_for_data_dir(tmp_path / "data", "row_bot.tasks", "row_bot.threads")
    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot import product_reader, threads
    from row_bot.channels import surface_buttons

    monkeypatch.setattr(surface_buttons, "_tokens", {})
    thread_id = threads.create_thread("Teapots", seed_default_skills=False)

    def read(name: str, url: str, photos: int) -> str:
        page = {"@type": "Product", "name": name, "offers": {"price": "30", "priceCurrency": "GBP"},
                "image": [f"{url}/photo-{n}.png" for n in range(1, photos + 1)]}
        soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")
        return product_reader.read(soup, b"", url, thread_id).id

    teapot = read("Stoneware Teapot", "https://shop.example/teapot", 2)
    kettle = read("Glass Kettle", "https://kettles.example/glass", 1)
    cups = read("Tea Cups", "https://cups.example/set", 0)
    product_reader._IMAGES.put((thread_id, teapot, 1), (PNG, "image/png"))
    product_reader._IMAGES.put((thread_id, kettle, 1), (JPEG, "image/jpeg"))
    surface = {"title": "Teapots", "surfaceId": "pots", "components": [
        {"id": "root", "component": "Column", "children": ["cards", "all"]},
        {"id": "cards", "component": "Row", "children": ["first", "second"]},
        {"id": "first", "component": "Product", "product": teapot},
        {"id": "second", "component": "Product", "product": cups},
        {"id": "all", "component": "Compare", "products": [teapot, cups, kettle]}]}
    reply = f"Two good ones.\n\n```rowbot-ui\n{json.dumps(surface)}\n```"
    assert threads.append_checkpoint_messages(thread_id, [
        HumanMessage(id=str(uuid4()), content="Find me a teapot"), AIMessage(id="drew", content=reply)])
    return SimpleNamespace(thread_id=thread_id, albums=surface_buttons.albums, reply=reply)


def test_the_album_numbers_each_photo_as_the_words_number_its_product(shop) -> None:
    from row_bot.channels.agent_output import assemble_agent_answer

    (album,) = shop.albums(shop.thread_id)

    # The cups have no photo: left out of the album, while their words keep number 2.
    assert [(photo.caption, photo.data, photo.filename) for photo in album] == [
        ("1. Stoneware Teapot", PNG, "product-1.png"),
        ("3. Glass Kettle", JPEG, "product-3.jpg"),
    ]
    words = assemble_agent_answer(shop.reply, [])
    assert [line.split("]")[0] for line in words.splitlines() if line[:2] in {"1.", "2.", "3.", "4."}] == [
        "1. [Stoneware Teapot", "2. [Tea Cups", "3. [Glass Kettle"]


def test_a_reply_with_no_products_has_no_album(shop) -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot import threads

    assert threads.append_checkpoint_messages(shop.thread_id, [
        HumanMessage(id=str(uuid4()), content="Thanks"), AIMessage(id="plain", content="You're welcome.")])

    assert shop.albums(shop.thread_id) == []
    assert shop.albums("") == []


class _Recorder:
    """A chat app's fake: every call it gets, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def __getattr__(self, name: str):
        async def call(*args: Any, **kwargs: Any) -> dict:
            self.calls.append((name, args, kwargs))
            return {"ok": True, "channel": "C1", "ts": "9.1"}

        return call


def test_telegram_sends_the_photos_as_one_album(shop) -> None:
    pytest.importorskip("telegram")
    from row_bot.channels import telegram

    chat = _Recorder()
    asyncio.run(telegram._send_surface_buttons(chat, shop.thread_id, message_thread_id=7))

    ((name, (media,), kwargs),) = chat.calls  # the products' interface has no buttons to follow
    assert (name, kwargs) == ("send_media_group", {"message_thread_id": 7})
    assert [(item.media.input_file_content, item.caption) for item in media] == [
        (PNG, "1. Stoneware Teapot"), (JPEG, "3. Glass Kettle")]


def test_slack_uploads_the_photos_together_in_the_thread(shop) -> None:
    pytest.importorskip("slack_sdk")
    from row_bot.channels import slack

    client = _Recorder()
    asyncio.run(slack._send_slack_surface_buttons(client, "C1", shop.thread_id, thread_ts="100.1"))

    ((name, _args, kwargs),) = client.calls
    assert name == "files_upload_v2"
    assert (kwargs["channel"], kwargs["thread_ts"]) == ("C1", "100.1")
    assert [(upload["title"], upload["filename"], upload["content"]) for upload in kwargs["file_uploads"]] == [
        ("1. Stoneware Teapot", "product-1.png", PNG), ("3. Glass Kettle", "product-3.jpg", JPEG)]


def test_discord_sends_the_photos_in_one_message(shop) -> None:
    pytest.importorskip("discord")
    from row_bot.channels import discord_channel

    channel = _Recorder()
    asyncio.run(discord_channel._send_discord_surface_buttons(channel, shop.thread_id))

    ((name, (content,), kwargs),) = channel.calls
    assert (name, content) == ("send", "1. Stoneware Teapot · 3. Glass Kettle")
    assert [(item.filename, item.description) for item in kwargs["files"]] == [
        ("product-1.png", "1. Stoneware Teapot"), ("product-3.jpg", "3. Glass Kettle")]
