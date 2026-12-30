"""A chat whose tool calls share an id, as earlier versions saved them, still opens."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem


def test_a_chat_saved_with_a_repeated_call_id_opens_with_every_step(service):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from row_bot import threads

    def asked(name, *ids):
        return AIMessage(id=name, content="", tool_calls=[
            {"name": "wikipedia", "args": {"query": name}, "id": call_id, "type": "tool_call"} for call_id in ids])

    conversation = threads.create_thread("Repeated ids", seed_default_skills=False)
    assert threads.append_checkpoint_messages(conversation, [
        HumanMessage(id="u1", content="Look it up"),
        asked("one", "call_0"), ToolMessage(id="t1", content="First", tool_call_id="call_0", name="wikipedia"),
        asked("two", "call_0", "call_0"), ToolMessage(id="t2", content="Second", tool_call_id="call_0", name="wikipedia"),
        ToolMessage(id="t3", content="Third", tool_call_id="call_0", name="wikipedia"),
        asked("skipped", "call_0"), HumanMessage(id="u2", content="Hello?"), AIMessage(id="done", content="Here it is.")])

    with _client(service) as client:
        _, headers = bootstrap(client)
        page = client.get(f"/api/v1/conversations/{conversation}/transcript", headers=headers)

    assert page.status_code == 200, page.text
    items = [item for row in page.json()["rows"] for group in row.get("traces") or [] for item in group["items"]]
    assert [item["status"] for item in items] == ["succeeded"] * 3 + ["cancelled"]
    assert len({item["call_id"] for item in items}) == 4
    assert page.json()["rows"][-1]["message_id"] == "done"
