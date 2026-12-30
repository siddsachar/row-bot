"""The conversations one started or proposed, read over the client API (5.3.1 C)."""

from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def test_a_conversations_proposals_are_read_with_their_state(service, monkeypatch):  # noqa: F811
    from row_bot import linked_conversations, threads
    from row_bot.application import client_platform

    monkeypatch.setattr(client_platform, "client_platform_service", service)
    monkeypatch.setattr(linked_conversations, "_SCHEMA_READY", None)
    chat = threads.create_thread("Launch", seed_default_skills=False)
    proposal = linked_conversations._insert(source_id=chat, kind="proposal", status="proposed",
                                            title="Make the demo video", message="Script it.")
    with _client(service) as client:
        _, headers = bootstrap(client)
        page = client.get(f"/api/v1/conversations/{chat}/links", headers=headers)
        missing = client.get("/api/v1/conversations/not-a-chat/links", headers=headers)

    assert page.status_code == 200, page.text
    assert page.json()["items"] == [{"link_id": proposal["id"], "title": "Make the demo video",
                                     "conversation_id": None, "state": "proposed", "proposed": True,
                                     "started": False, "mode": "fresh"}]
    assert missing.status_code == 404


def test_what_waits_since_before_row_bot_closed_is_counted(service, monkeypatch):  # noqa: F811
    from row_bot import linked_conversations, threads
    from row_bot.application import client_platform

    monkeypatch.setattr(client_platform, "client_platform_service", service)
    monkeypatch.setattr(linked_conversations, "_SCHEMA_READY", None)
    monkeypatch.setattr(linked_conversations, "_KEPT", set())
    chat, part = (threads.create_thread(name, seed_default_skills=False) for name in ("Launch", "Part 1"))
    linked_conversations._insert(source_id=chat, target_id=part, kind="message", status="queued", message="Use blue.")
    linked_conversations._insert(source_id=part, target_id=chat, kind="reply", status="queued", message="It's in.")
    linked_conversations.recover(service)
    with _client(service) as client:
        _, headers = bootstrap(client)
        page = client.get(f"/api/v1/conversations/{chat}/links", headers=headers).json()

    assert (page["results"], page.get("messages", 0)) == (1, 0)
    assert page["items"][0]["waiting"] == 1


def test_a_proposed_conversations_card_reads_its_state_after_background_reads_use_up_their_budget(
        service, monkeypatch):  # noqa: F811
    """A reply sets off many reads at once; the card still learns it may offer Start (5.3.1 C)."""
    from fastapi.testclient import TestClient

    from row_bot import linked_conversations, threads
    from row_bot.api.v1.routes import create_client_platform_app
    from row_bot.api.v1.security import ClientSecurity, ProtocolError
    from row_bot.application import client_platform
    from tests.helpers.access import person_window

    monkeypatch.setattr(client_platform, "client_platform_service", service)
    monkeypatch.setattr(linked_conversations, "_SCHEMA_READY", None)
    chat = threads.create_thread("Launch", seed_default_skills=False)
    linked_conversations._insert(source_id=chat, kind="proposal", status="proposed",
                                 title="Make the demo video", message="Script it.")
    security = ClientSecurity("fixture-instance", clock=lambda: 10)
    app = create_client_platform_app(service, security=security, choices=lambda: {"models": [], "capabilities": []},
                                     session_authenticator=person_window)
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 12345)) as client:
        handshake, headers = bootstrap(client)
        current = security._sessions[handshake["client_session_id"]]
        with pytest.raises(ProtocolError, match="rate_limited"):
            for _ in range(31):
                security.rate(current, "query")
        page = client.get(f"/api/v1/conversations/{chat}/links", headers=headers)

    assert page.status_code == 200, page.text
    assert page.json()["items"][0]["state"] == "proposed"


# The list shows one line of plain text, so none of these marks reach it; names written as code stay whole.
SAID = """## Three shops so far:

- **Cheapest:** 35.50 in `prices.md`

| Shop | Price |
|---|---:|
| A_1 | **40** |

See [the page](https://example.com/a) and `__init__.py`.

```python
def __init__(self): 2 * 3 * 4
```
"""


def test_a_started_conversation_is_read_with_its_step_and_last_words_under_a_long_name(service, monkeypatch):  # noqa: F811
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage

    from row_bot import linked_conversations, threads
    from row_bot.application import client_platform
    from row_bot.coordinated_chats import note_step

    monkeypatch.setattr(client_platform, "client_platform_service", service)
    monkeypatch.setattr(linked_conversations, "_SCHEMA_READY", None)
    chat = threads.create_thread("Launch", seed_default_skills=False)
    part = threads.create_thread("Research " * 40, seed_default_skills=False)
    threads.append_checkpoint_messages(part, [HumanMessage("Find prices.", id="m1"),
                                              AIMessage(SAID, id="m2")])
    linked_conversations._insert(source_id=chat, target_id=part, kind="started", status="working", title="Research")
    handle = SimpleNamespace(conversation_id=part, started_at=1_766_000_000.0, step=None, status="running")
    note_step(handle, {"name": "web_search", "args": {"query": "keyboard prices", "limit": 5}})
    with _client(service) as client:
        _, headers = bootstrap(client)
        with monkeypatch.context() as working:
            working.setattr(service.registry, "active", lambda conversation_id=None: [handle])
            page = client.get(f"/api/v1/conversations/{chat}/links", headers=headers)

    assert page.status_code == 200, page.text
    [item] = page.json()["items"]
    assert (item["state"], item["started"], item["last"]) == (
        "working", True, "Three shops so far: Cheapest: 35.50 in prices.md Shop · Price A_1 · 40 See the page and "
                         "__init__.py. def __init__(self): 2 * 3 * 4")
    assert item["step"]["tool"] == "web_search" and "keyboard" not in str(item["step"]), "a search's words stay there"
    assert item["since"].startswith("2025-12-1") and len(item["title"]) <= 160


def test_the_names_of_linked_chats_are_read_for_the_chat_they_are_shown_in(service):  # noqa: F811
    from row_bot import threads

    here = threads.create_thread("Today", seed_default_skills=False)
    kitchen = threads.create_thread("Kitchen", seed_default_skills=False)
    secret = threads.create_thread("Surprise party", seed_default_skills=False, incognito=True)
    with _client(service) as client:
        _, headers = bootstrap(client)

        def read(chat: str, ids: str):
            return client.get(f"/api/v1/conversations/{chat}/linked-chats", params={"ids": ids}, headers=headers)

        page = read(here, f"{kitchen},{secret},nosuchchat")
        refused = [read(here, "../settings"), read(here, ""), read(here, ",".join(f"a{n}" for n in range(21)))]
        elsewhere = read("not-a-chat", kitchen)

    assert page.status_code == 200, page.text
    assert page.json()["items"] == [
        {"id": kitchen, "state": "present", "name": "Kitchen"},
        {"id": secret, "state": "unknown", "name": ""},
        {"id": "nosuchchat", "state": "unknown", "name": ""},
    ]
    assert "Surprise" not in page.text
    assert [item.status_code for item in refused] == [422, 422, 422]
    assert elsewhere.status_code == 404
