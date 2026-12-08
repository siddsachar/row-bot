"""J9: in a chat app, products an interface showed read as numbered named links with the facts Row-Bot read.

The person can answer with a number; no product id or JSON reaches the chat.
"""
from __future__ import annotations

import json

import pytest
from bs4 import BeautifulSoup

pytestmark = pytest.mark.subsystem


def _read(name: str, price: str, url: str, **offer) -> str:
    from row_bot import product_reader

    page = {"@type": "Product", "name": name, "offers": {"price": price, "priceCurrency": "GBP", **offer}}
    soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")
    return product_reader.read(soup, b"", url, "chat-words").id


def test_products_in_an_interface_read_as_numbered_named_links_in_a_chat_app():
    from row_bot.channels.agent_output import assemble_agent_answer

    teapot = _read("Stoneware Teapot", "34.50", "https://shop.example/teapot",
                   availability="https://schema.org/InStock", seller={"name": "Pottery Lane"})
    kettle = _read("Glass Kettle", "29", "https://kettles.example/glass")
    surface = {"title": "Teapots", "surfaceId": "pots", "components": [
        {"id": "root", "component": "Column", "children": ["pick", "both"]},
        {"id": "pick", "component": "Product", "product": teapot},
        {"id": "both", "component": "Compare", "products": [teapot, kettle]}]}

    words = assemble_agent_answer(f"Two good ones.\n\n```rowbot-ui\n{json.dumps(surface)}\n```", [])

    lines = [line for line in words.splitlines() if line[:2] in {"1.", "2.", "3."}]
    assert lines[0].startswith("1. [Stoneware Teapot](https://shop.example/teapot): 34.50 GBP, in stock, "
                               "at Pottery Lane, checked ")
    # The teapot in the comparison keeps its number: each product is numbered once.
    assert len(lines) == 2
    assert lines[1].startswith("2. [Glass Kettle](https://kettles.example/glass): 29.00 GBP, at kettles.example")
    assert "prod-" not in words and "rowbot-ui" not in words
