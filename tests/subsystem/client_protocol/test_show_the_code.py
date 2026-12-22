"""F3: a reply to "Show me the JSON" shows the JSON as code; the same JSON in any other reply is drawn."""
# ruff: noqa: F811 -- reused pytest fixture.
from __future__ import annotations

import json

import pytest

from tests.subsystem.client_protocol.test_protocol_application import _client, service  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_security import bootstrap

pytestmark = pytest.mark.subsystem

PICKS = {"title": "Black jackets", "surfaceId": "jackets", "components": [
    {"id": "root", "component": "Column", "children": ["intro", "pick"]},
    {"id": "intro", "component": "Text", "text": "Three jackets under £300"},
    {"id": "pick", "component": "Text", "text": "My pick: the biker"}]}
LOOSE = "Here it is:\n\n```json\n" + json.dumps(PICKS) + "\n```"
TAGGED = "Here it is:\n\n```rowbot-ui\n" + json.dumps(PICKS) + "\n```"


@pytest.mark.parametrize(("ask", "reply", "kinds"), [
    ("Show me the JSON for that interface.", LOOSE, ["markdown"]),
    ("What's its source?", json.dumps(PICKS), ["markdown"]),
    ("Show me the jackets again.", LOOSE, ["markdown", "surface"]),
    ("Show me the jackets again.", json.dumps(PICKS), ["surface"]),
    # A tagged interface is drawn whatever was asked: the model chose to draw it.
    ("Show me the JSON and draw it too.", TAGGED, ["markdown", "surface"]),
    ("Send it as JSON.", LOOSE, ["markdown"]),
    # Asking for something made, where code or JSON is only the subject, is drawn (F22).
    ("Make a checklist for reviewing the code.", LOOSE, ["markdown", "surface"]),
    ("Turn this JSON into a table.", LOOSE, ["markdown", "surface"]),
    ("Can you explain the source of the delay?", json.dumps(PICKS), ["surface"]),
])
def test_a_reply_to_a_request_for_the_code_keeps_its_json_as_code(service, ask, reply, kinds):
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from row_bot import threads

    conversation = threads.create_thread("Jackets", seed_default_skills=False)
    assert threads.append_checkpoint_messages(conversation, [
        HumanMessage(id="ask-1", content="Find me a black leather jacket."),
        AIMessage(id="first", content=TAGGED),
        HumanMessage(id="ask-2", content=ask),
        AIMessage(id="look", content="", tool_calls=[{"id": "c1", "name": "read_tool_output", "args": {}}]),
        ToolMessage(id="seen", content="ok", tool_call_id="c1"),
        AIMessage(id="answer", content=reply)])

    with _client(service) as client:
        _, headers = bootstrap(client)
        page = client.get(f"/api/v1/conversations/{conversation}/transcript", headers=headers)

    assert page.status_code == 200, page.text
    rows = {row["message_id"]: row for row in page.json()["rows"]}
    assert [block["type"] for block in rows["first"]["blocks"]][-1] == "surface", "the earlier reply is still drawn"
    shown = [block["type"] for block in rows["answer"]["blocks"]]
    assert shown == kinds
    if kinds == ["markdown"]:
        assert '"surfaceId": "jackets"' in rows["answer"]["blocks"][0]["text"]
