"""J2/J8: product cards draw a product Row-Bot read in this chat by its id, with the page's own facts.

The card's price, availability and photos come from what was read, never from the reply's own words, and a
product is kept with its chat, so a card still shows after a restart and in a fork of that chat.
"""

# ruff: noqa: F401, F811 -- imported pytest fixtures are requested by name.

from __future__ import annotations

import json

import pytest
from bs4 import BeautifulSoup

from tests.subsystem.client_protocol.test_protocol_application import _client, service
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

TEAPOT = {"@type": "Product", "name": "Stoneware Teapot", "brand": "Kiln & Co",
          "image": ["https://cdn.shop.example/teapot-1.jpg", "https://cdn.shop.example/teapot-2.jpg"],
          "offers": {"@type": "Offer", "price": "34.50", "priceCurrency": "GBP",
                     "availability": "https://schema.org/InStock", "seller": {"name": "Pottery Lane"}}}


def _read(chat: str, page: dict = TEAPOT, url: str = "https://shop.example/teapot") -> str:
    from row_bot import product_reader

    soup = BeautifulSoup(f'<script type="application/ld+json">{json.dumps(page)}</script>', "html.parser")
    return product_reader.read(soup, b"", url, chat).id


@pytest.fixture
def chat(service):
    from row_bot import threads

    return threads.create_thread("Teapots", seed_default_skills=False)


def test_a_card_reads_the_product_s_facts_and_photo_count_never_its_photo_addresses(service, chat):
    product = _read(chat)

    with _client(service) as client:
        _, headers = bootstrap(client)
        card = client.get(f"/api/v1/conversations/{chat}/products/{product}", headers=headers)
        missing = client.get(f"/api/v1/conversations/{chat}/products/prod-0000000000", headers=headers)

    assert card.status_code == 200, card.text
    view = card.json()
    assert {key: view[key] for key in ("name", "brand", "price", "currency", "availability", "retailer", "images")} == {
        "name": "Stoneware Teapot", "brand": "Kiln & Co", "price": "34.50", "currency": "GBP",
        "availability": "in stock", "retailer": "Pottery Lane", "images": 2}
    assert view["url"] == "https://shop.example/teapot"
    assert "cdn.shop.example" not in card.text
    # An id this chat never read was made up by a reply: its card says Row-Bot couldn't find it (F2b).
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"


def test_a_product_outlives_a_restart_and_goes_with_a_fork(service, chat, monkeypatch):
    from langchain_core.messages import AIMessage, HumanMessage
    from row_bot import product_reader, threads

    product = _read(chat)
    monkeypatch.setattr(product_reader, "_PRODUCTS", product_reader.safe.TtlCache(3600, 8))  # a restart

    assert product_reader.view(chat, product)["name"] == "Stoneware Teapot"
    threads.append_checkpoint_messages(chat, [HumanMessage(id="h1", content="Find me a teapot"),
                                              AIMessage(id="a1", content="Here's one.")])
    forked = threads.fork_conversation(chat, at_message_id="a1", include_message=True).conversation_id
    assert product_reader.view(forked, product)["price"] == "34.50"
    assert product_reader.view("another-chat", product) is None


def test_deleting_a_chat_deletes_its_products(service, chat):
    from row_bot import product_reader, thread_cleanup, threads

    product = _read(chat)
    assert threads.load_products(chat)

    assert thread_cleanup.delete_thread(chat).deleted

    assert threads.load_products(chat) == {}
    assert product_reader.view(chat, product) is None  # nor in memory
    assert product_reader.line(product) == ""
    with _client(service) as client:
        _, headers = bootstrap(client)
        gone = client.get(f"/api/v1/conversations/{chat}/products/{product}", headers=headers)
    assert gone.status_code == 404


def test_an_older_threads_database_gains_the_products_column_and_keeps_its_chats(tmp_path, reload_for_data_dir):
    import sqlite3

    data = tmp_path / "old"
    data.mkdir()
    with sqlite3.connect(data / "threads.db") as conn:  # a threads.db from before products were kept
        conn.execute("CREATE TABLE thread_meta (thread_id TEXT PRIMARY KEY, name TEXT, created_at TEXT, "
                     "updated_at TEXT)")
        conn.execute("INSERT INTO thread_meta VALUES ('old-chat', 'Teapots', '2026-11-01T09:00:00', "
                     "'2026-11-02T10:00:00')")

    (threads,) = reload_for_data_dir(data, "row_bot.threads")
    assert threads.load_products("old-chat") == {}
    assert threads.save_products("old-chat", {"prod-0123456789": {"name": "Teapot"}})
    (threads,) = reload_for_data_dir(data, "row_bot.threads")  # opened again: nothing added twice

    with sqlite3.connect(data / "threads.db") as conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(thread_meta)")]
        row = conn.execute("SELECT name, created_at, updated_at, payment_asked_at FROM thread_meta "
                           "WHERE thread_id = 'old-chat'").fetchone()
    # Both columns added this release (products here, Payments' marker): once each, old rows untouched.
    assert columns.count("products_json") == 1 and columns.count("payment_asked_at") == 1
    assert row == ("Teapots", "2026-11-01T09:00:00", "2026-11-02T10:00:00", "")
    assert threads.load_products("old-chat") == {"prod-0123456789": {"name": "Teapot"}}
    assert not threads.payment_asked("old-chat")


def test_a_chat_keeps_its_latest_products_only(chat, monkeypatch):
    from row_bot import product_reader, threads

    monkeypatch.setattr(product_reader, "MAX_KEPT", 3)
    ids = [_read(chat, url=f"https://shop.example/teapot-{number}") for number in range(5)]

    kept = threads.load_products(chat)
    assert [key for key, value in kept.items() if not value.get("dropped")] == ids[2:]
    # The two let go are remembered as read here, so their cards say so rather than that they were never read.
    assert [product_reader.was_read(chat, product) for product in ids] == [True] * 5
    assert not product_reader.was_read(chat, "prod-0000000000")


def test_a_card_for_a_product_let_go_says_so_and_one_never_read_says_it_wasn_t_found(service, chat, monkeypatch):
    from row_bot import product_reader

    monkeypatch.setattr(product_reader, "MAX_KEPT", 1)
    first = _read(chat, url="https://shop.example/teapot-1")
    _read(chat, url="https://shop.example/teapot-2")
    product_reader._PRODUCTS.forget(lambda key: True)  # As after a restart: only the kept copy is left.

    with _client(service) as client:
        _, headers = bootstrap(client)
        let_go = client.get(f"/api/v1/conversations/{chat}/products/{first}", headers=headers)
        made_up = client.get(f"/api/v1/conversations/{chat}/products/prod-0193227799", headers=headers)

    assert let_go.status_code == 404 and let_go.json()["code"] == "resource_unavailable"
    assert made_up.status_code == 404 and made_up.json()["code"] == "not_found"


def test_the_interface_names_products_by_id_and_compares_two_to_four():
    from row_bot.application import surfaces

    def drawn(*components: dict) -> dict[str, dict]:
        tree = surfaces.read_surface(json.dumps({"title": "Teapots", "surfaceId": "pots", "components": [
            {"id": "root", "component": "Column", "children": [component["id"] for component in components]},
            *components]}))
        return {component["id"]: component for component in tree["components"]}

    kept = drawn({"id": "a", "component": "Product", "product": "prod-0123456789", "facts": ["Holds 1.2 litres"]},
                 {"id": "b", "component": "Compare", "products": ["prod-0123456789", "prod-abcdef0123"]})
    assert kept["a"]["product"] == "prod-0123456789" and kept["a"]["facts"] == ["Holds 1.2 litres"]
    assert kept["b"]["products"] == ["prod-0123456789", "prod-abcdef0123"]

    refused = drawn({"id": "a", "component": "Product", "product": "a teapot at £20"},
                    {"id": "b", "component": "Product", "product": {"@path": "/pick"}},
                    {"id": "c", "component": "Compare", "products": ["prod-0123456789"]},
                    {"id": "d", "component": "Compare", "products": [f"prod-{n:010d}" for n in range(5)]})
    assert not {"a", "b", "c", "d"} & set(refused)


@pytest.mark.parametrize(("budget", "kept"), [
    ({"amount": 150, "currency": "GBP"}, {"amount": "150", "currency": "GBP"}),
    ({"amount": "149.50", "currency": " gbp "}, {"amount": "149.5", "currency": "GBP"}),
    ({"amount": "£150", "currency": "GBP"}, None),
    ({"amount": 150, "currency": "£"}, None),
    ({"amount": 150, "currency": "POUNDS"}, None),
    ({"amount": 0, "currency": "GBP"}, None),
    ({"amount": True, "currency": "GBP"}, None),
    ({"amount": "NaN", "currency": "GBP"}, None),
    ("under £150", None),
])
def test_a_budget_the_person_gave_goes_with_the_card_and_anything_else_is_dropped_never_the_card(budget, kept):
    """Fx: a budget is an amount above 0 and an ISO 4217 code; one Row-Bot can't read is left off, and the card
    and its comparison are still drawn."""
    from row_bot.application import surfaces

    tree = surfaces.read_surface(json.dumps({"title": "Jackets", "surfaceId": "jackets", "components": [
        {"id": "root", "component": "Column", "children": ["a", "b"]},
        {"id": "a", "component": "Product", "product": "prod-0123456789", "budget": budget},
        {"id": "b", "component": "Compare", "products": ["prod-0123456789", "prod-abcdef0123"], "budget": budget}]}))
    drawn = {component["id"]: component for component in tree["components"]}

    assert drawn["a"]["product"] == "prod-0123456789"
    assert drawn["b"]["products"] == ["prod-0123456789", "prod-abcdef0123"]
    assert drawn["a"].get("budget") == kept and drawn["b"].get("budget") == kept


def test_product_cards_written_but_left_out_of_the_tree_are_still_drawn():
    from row_bot.application import surfaces

    a, b, c = "prod-000000000a", "prod-000000000b", "prod-000000000c"
    tree = surfaces.read_surface(json.dumps({"title": "Jackets", "surfaceId": "jackets", "components": [
        # A local model's tree: the root lists the words but none of the cards.
        {"id": "root", "component": "Column", "children": ["intro", "shown"]},
        {"id": "intro", "component": "Text", "text": "Three jackets under £300"},
        {"id": "shown", "component": "Product", "product": a},
        {"id": "again", "component": "Product", "product": a},  # already shown: not a second card
        {"id": "biker", "component": "Product", "product": b},
        {"id": "bomber", "component": "Product", "product": c},
        {"id": "both", "component": "Compare", "products": [b, c]},  # every product already shown
        {"id": "draft", "component": "Text", "text": "An unwired draft line"},
    ]}))
    root = tree["components"][0]
    assert root["children"] == ["intro", "shown", "biker", "bomber"]
    assert {component["id"] for component in tree["components"]} == {"root", "intro", "shown", "biker", "bomber"}


def test_an_untitled_product_interface_is_named_by_the_product_not_its_link(monkeypatch):
    from row_bot import product_reader
    from row_bot.application import surfaces

    monkeypatch.setattr(product_reader, "line", lambda product_id: (
        "[Copper teapot](https://shop.example/teapot): 34.50 GBP (was 45.00), in stock, at Shop Example"))

    def untitled(*components: dict) -> dict:
        return surfaces.read_surface(json.dumps({"surfaceId": "s", "components": [
            {"id": "root", "component": "Column", "children": [component["id"] for component in components]},
            *components]}))

    card = untitled({"id": "a", "component": "Product", "product": "prod-0123456789"})
    assert card["title"] == "Copper teapot"
    # Its words already start with its name, so they are not given the name twice.
    assert surfaces.surface_text(card).startswith("1. [Copper teapot](https://shop.example/teapot)")

    steps = untitled({"id": "a", "component": "Text", "text": "1. Preheat the oven"})
    assert steps["title"] == "1. Preheat the oven"
    linked = untitled({"id": "a", "component": "Text", "text": "See [the recipe](https://cook.example/r) first"})
    assert linked["title"] == "See the recipe first"


@pytest.mark.parametrize("read_first", [False, True])
def test_show_me_pictures_in_a_chat_with_products_carries_no_media_turn_note(service, monkeypatch, read_first):
    """F1: after products are read, "Show me pictures." means their photos, which the card shows. The turn
    leaves no media tool out, so no note about media tools sends the model off to fetch pictures."""
    from types import SimpleNamespace
    from uuid import uuid4

    from langchain_core.messages import AIMessage

    from row_bot.tools import registry
    from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream
    from tests.subsystem.client_protocol.test_protocol_application import _command

    monkeypatch.setattr(registry, "get_enabled_tools",
                        lambda: [SimpleNamespace(name=name) for name in ("image_gen", "video_gen", "filesystem")])
    fake = ScriptedAgentStream((CheckpointCommit((AIMessage(id="answer", content="Here they are."),), "answer"),
                                ("done", None)))
    seen = []

    def stream(text, enabled, config, *, stop_event=None):
        seen.append(config["configurable"].get("app_scope"))
        yield from fake.stream(text, enabled, config, stop_event=stop_event)
    service.stream_factory = stream
    with _client(service) as client:
        _, headers = bootstrap(client)
        created = _command(client, headers, "conversation.create", {"title": "Jackets"})
        conversation = created.json()["conversation_id"]
        if read_first:
            _read(conversation)
        submitted = _command(client, headers, "conversation.submit", {
            "submission_id": str(uuid4()), "text": "Show me pictures.", "attachment_refs": [],
            "model_selection": {"provider_id": "fixture", "model_ref": "fixture::model"}},
            target=conversation, revision=service.get_conversation(conversation)["revision"])
        assert submitted.status_code == 202, submitted.text
        assert service.registry.get(submitted.json()["execution_id"]).producer_done.wait(5)

    left_out = (seen[-1] or {}).get("exclude_tools", [])
    assert left_out == ([] if read_first else ["video_gen"])
