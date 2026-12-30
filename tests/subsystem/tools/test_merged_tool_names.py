"""Tools that became one (tools audit WP3d): weather, row_bot_proposal, and the listing inside search_conversations.

get_current_weather and get_weather_forecast are weather (days); row_bot_apply/reject/verify_proposal are
row_bot_proposal (action); list_conversations is search_conversations with no query. A model that learnt an old
name still gets what that name did. Built through Row-Bot's real tool assembly (the B1 plain chat); the weather
service and the proposal store are fakes that say what they were asked, so nothing reaches the network.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem


@pytest.fixture
def fakes(plain_chat, monkeypatch):  # noqa: F811
    from row_bot.tools import conversation_search_tool, row_bot_status_tool, weather_tool

    monkeypatch.setattr(weather_tool, "_get_current_weather", lambda location: f"now in {location}")
    monkeypatch.setattr(weather_tool, "_get_weather_forecast", lambda location, days=3: f"{days} days in {location}")
    monkeypatch.setattr(row_bot_status_tool, "_apply_controlled_proposal", lambda pid: f"applied {pid}")
    monkeypatch.setattr(row_bot_status_tool, "_reject_controlled_proposal",
                        lambda pid, reason="": f"rejected {pid}: {reason}")
    monkeypatch.setattr(row_bot_status_tool, "_verify_controlled_proposal",
                        lambda pid, note="": f"verified {pid}: {note}")
    monkeypatch.setattr(conversation_search_tool, "_list_conversations", lambda: "Saved conversations: Taxes, Trip")
    return plain_chat


def _call(chat, name: str, args: dict) -> str:
    """Call *name* as a model would, by name: a bound tool, one offered on demand, or an old name."""
    def run(graph, _on_demand):
        tool = graph.tools.tools_by_name.get(name)
        request = SimpleNamespace(tool=tool, tool_call={"name": name, "args": args, "id": "call-1"})
        request.override = lambda **change: SimpleNamespace(
            tool=change.get("tool", request.tool), tool_call=change.get("tool_call", request.tool_call),
            override=request.override)
        return chat.agent._wrap_platform_tool_call(request, lambda req: req.tool.invoke(req.tool_call["args"]))

    return str(getattr(result := chat.run(run), "content", result))


def test_one_tool_each_where_there_were_two_or_three(fakes):
    bound, on_demand = fakes.graph()
    offered = set(bound) | set(on_demand)

    assert {"weather", "row_bot_proposal", "search_conversations"} <= offered
    assert not {"get_current_weather", "get_weather_forecast", "row_bot_apply_proposal", "row_bot_reject_proposal",
                "row_bot_verify_proposal", "list_conversations"} & offered


@pytest.mark.parametrize(("name", "args", "says"), [
    ("weather", {"location": "Lisbon"}, "now in Lisbon"),
    ("weather", {"location": "Lisbon", "days": 5}, "5 days in Lisbon"),
    ("row_bot_proposal", {"action": "apply", "proposal_id": "p1"}, "applied p1"),
    ("row_bot_proposal", {"action": "reject", "proposal_id": "p1", "reason": "too broad"}, "rejected p1: too broad"),
    ("row_bot_proposal", {"action": "verify", "proposal_id": "p1", "note": "works"}, "verified p1: works"),
    ("search_conversations", {}, "Saved conversations: Taxes, Trip"),
])
def test_each_tool_does_what_its_arguments_ask(fakes, name, args, says):
    assert _call(fakes, name, args) == says


@pytest.mark.parametrize(("old", "args", "says"), [
    ("get_current_weather", {"location": "Oslo"}, "now in Oslo"),
    ("get_weather_forecast", {"location": "Oslo"}, "3 days in Oslo"),
    ("get_weather_forecast", {"location": "Oslo", "days": 7}, "7 days in Oslo"),
    ("row_bot_apply_proposal", {"proposal_id": "p2"}, "applied p2"),
    ("row_bot_reject_proposal", {"proposal_id": "p2", "reason": "not now"}, "rejected p2: not now"),
    ("row_bot_verify_proposal", {"proposal_id": "p2"}, "verified p2: "),
    ("list_conversations", {}, "Saved conversations: Taxes, Trip"),
])
def test_an_old_name_still_does_what_it_did(fakes, old, args, says):
    assert _call(fakes, old, args) == says
