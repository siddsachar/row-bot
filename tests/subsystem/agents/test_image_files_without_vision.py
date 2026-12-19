"""Reading an image file says to look at it only where this run can.

It always said "use analyze_image", also in a chat or a helper without that tool, and a reply then said it had
looked at a picture nobody had seen. The tools here are Row-Bot's own, assembled as a turn's are.
"""
from __future__ import annotations

import pytest
from PIL import Image

from tests.subsystem.agents.test_agent_tool_filtering import (  # noqa: F401 -- shared harness
    _bound_tools,
    _prepare_graph,
    _restore_agent_context_after_filtering_test,
)

pytestmark = pytest.mark.subsystem

LOOK = "To look at it, use analyze_image with source='file' and file_path='sign.png'"
UNSEEN = "Nobody has seen what they show, so say that wasn't checked and claim nothing about how it looks"


@pytest.fixture
def read_sign(tmp_path, monkeypatch):
    from row_bot.agent_budget import reset_agent_budget_test_state
    from row_bot.tools import registry, vision_tool

    reset_agent_budget_test_state()  # In an earlier test's turn, the fourth read would be blocked as a repeat.
    Image.new("RGB", (40, 20), "white").save(tmp_path / "sign.png")
    tools = registry.get_tool("filesystem")
    monkeypatch.setattr(tools, "_get_workspace_root", lambda: str(tmp_path))
    vision = type("Vision", (), {"cannot_see": lambda self: self.why, "why": ""})()
    monkeypatch.setattr(vision_tool, "_get_vision_service", lambda: vision)
    agent = _prepare_graph(monkeypatch)

    def read(groups, *, allow=None, why="", scope=None) -> str:
        vision.why = why
        agent._current_app_scope_var.set(scope)
        graph = agent.get_agent_graph(groups, tool_allowlist=allow)
        return _bound_tools(graph)["workspace_read_file"].invoke({"file_path": "sign.png"})

    return read


def test_with_vision_the_answer_says_how_to_look(read_sign):
    reply = read_sign(["filesystem", "vision"])

    assert reply.startswith("Image: sign.png (") and reply.endswith(f"{LOOK}.")


@pytest.mark.parametrize(
    "run",
    [
        {"groups": ["filesystem"]},  # Vision is off in this chat's tools.
        {"groups": ["filesystem", "vision"], "allow": ["filesystem"]},  # A helper with fewer tools.
        {"groups": ["filesystem", "vision"], "scope": {"exclude_tools": ["vision"]}},  # Left out of this turn.
        {"groups": ["filesystem", "vision"], "why": "The chat model can't see images."},
    ],
    ids=["off", "helper", "turn", "model"],
)
def test_where_it_cant_be_looked_at_the_answer_says_nobody_saw_it(read_sign, run):
    reply = read_sign(**run)

    assert UNSEEN in reply
    assert "use analyze_image" not in reply
    assert ("The chat model can't see images" in reply) == ("why" in run)


@pytest.mark.parametrize(
    ("groups", "ending"),
    [
        (["presentation", "file_delivery"], "; to show it to the person, use present."),
        (["file_delivery"], "; to show it to the person, use send_file."),  # A chat app, a row-bot run.
        ([], f"{LOOK}."),
    ],
    ids=["chat", "no present", "neither"],
)
def test_the_answer_names_only_a_way_to_show_the_picture_that_this_run_has(read_sign, groups, ending):
    reply = read_sign(["filesystem", "vision", *groups])

    assert reply.endswith(ending)
    assert ("to show it" in reply) == bool(groups)
