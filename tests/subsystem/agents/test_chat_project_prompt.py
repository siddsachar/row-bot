"""A chat project's name and instructions reach every turn of its chats (5.6 Projects P3).

Drives the real request preparation with the prefix-stability harness and the real tool assembly: the block is a
stable section for a chat in a project and absent otherwise, its bytes hold between turns, a small window cuts it
at a whole line and binds ``project_info`` for the rest, and Chat Only gets it too. Nothing reaches the network.
"""
from __future__ import annotations

import json

import pytest

from row_bot.chat_project_prompt import END_MARKER, START_MARKER
from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401  (fixture)
from tests.subsystem.agents.test_prompt_prefix_stability import (
    SHAPES_BY_ID,
    Harness,
    PrefixBroken,
    _answer,
    _paragraphs,
    _step,
    assert_prefix,
)

pytestmark = [pytest.mark.subsystem]

RULE = "Answer in British English, in under 100 words."


class Projects:
    """The store's view of one project, as the prompt reads it; ``members`` are its chats."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.project = {"id": "p-1", "name": "Writing", "description": "Essays and posts", "instructions": RULE,
                        "defaults": {}, "revision": "1"}
        self.members: set[str] = set()
        monkeypatch.setattr("row_bot.chat_projects.project_of",
                            lambda conversation_id: "p-1" if conversation_id in self.members else "")
        monkeypatch.setattr("row_bot.chat_projects.get_project",
                            lambda project_id: dict(self.project) if project_id == "p-1" else None)


@pytest.fixture
def agent_module(tmp_path, reload_for_data_dir):
    agent, _activation = reload_for_data_dir(tmp_path / "data", "row_bot.agent", "row_bot.skills_activation")
    return agent


@pytest.fixture
def projects(monkeypatch) -> Projects:
    return Projects(monkeypatch)


def _system(request: dict) -> str:
    return json.dumps(request["system"], ensure_ascii=False)


def _block(request: dict) -> str:
    system = _system(request)
    return system[system.index(START_MARKER):system.index(END_MARKER) + len(END_MARKER)]


def _long_instructions(count: int = 150) -> str:
    return "\n".join(f"Rule {index}: keep paragraph {index} short and plain, and cite a source." for index in range(count))


def test_a_project_chat_carries_its_instructions_and_other_chats_do_not(agent_module, monkeypatch, projects) -> None:
    harness = Harness(agent_module, monkeypatch, SHAPES_BY_ID["anthropic"])
    state = harness.new_turn(None, "Draft the intro.", turn="t1")

    assert START_MARKER not in _system(harness.agent_request(state, turn="t1"))

    projects.members.add(harness.thread_id)
    state = harness.new_turn(None, "Draft the intro.", turn="t2")
    block = _block(harness.agent_request(state, turn="t2"))

    assert 'project \\"Writing\\" (\\"Essays and posts\\")' in block
    assert RULE in block
    assert "the person's own messages in this chat win" in block
    assert "never change approvals" in block
    assert "project_info" not in block  # nothing was cut


def test_the_block_holds_its_bytes_between_turns_until_the_project_changes(agent_module, monkeypatch,
                                                                            projects) -> None:
    harness = Harness(agent_module, monkeypatch, SHAPES_BY_ID["anthropic"])
    projects.members.add(harness.thread_id)
    state = harness.new_turn(None, "Draft the intro.", turn="t1")
    first = harness.agent_request(state, turn="t1")
    projects.project["instructions"] = "Answer in French."  # edited mid-turn
    _step(state, "call_1", "web_search", {"query": "tides"}, _paragraphs("result", 4))
    second = harness.agent_request(state, turn="t1")

    assert_prefix(first, second)
    assert RULE in _block(second)

    _answer(state, "Here is the intro.")
    state = harness.new_turn(state, "Now the ending.", turn="t2")
    next_turn = harness.agent_request(state, turn="t2")

    with pytest.raises(PrefixBroken, match="system changed"):
        assert_prefix(second, next_turn)
    assert "Answer in French." in _block(next_turn) and RULE not in _block(next_turn)

    _answer(state, "Voici la fin.")
    state = harness.new_turn(state, "And a title.", turn="t3")
    assert_prefix(next_turn, harness.agent_request(state, turn="t3"))  # unchanged project: same bytes


def test_a_small_window_cuts_at_a_whole_line_and_names_project_info(agent_module, monkeypatch, projects) -> None:
    projects.project["instructions"] = _long_instructions()
    harness = Harness(agent_module, monkeypatch, SHAPES_BY_ID["anthropic"])
    harness.context_window = 32_768
    projects.members.add(harness.thread_id)
    state = harness.new_turn(None, "Draft the intro.", turn="t1")

    block = _block(harness.agent_request(state, turn="t1"))
    escaped = block.split("<project_instructions>\\n", 1)[1].split("\\n</project_instructions>", 1)[0]
    shown = json.loads(f'"{escaped}"')

    assert len(shown) <= 2_000
    assert shown.split("\n")[-1].startswith("Rule ") and shown.endswith("cite a source.")  # a whole line
    assert "The instructions continue; read them in full with project_info." in block


def test_a_large_window_keeps_up_to_8000_characters(agent_module, monkeypatch, projects) -> None:
    projects.project["instructions"] = _long_instructions()[:7_000]
    harness = Harness(agent_module, monkeypatch, SHAPES_BY_ID["anthropic"])
    harness.context_window = 200_000
    projects.members.add(harness.thread_id)
    state = harness.new_turn(None, "Draft the intro.", turn="t1")

    block = _block(harness.agent_request(state, turn="t1"))

    assert "project_info" not in block
    assert json.dumps(projects.project["instructions"].strip())[1:-1] in block


def test_chat_only_gets_the_block_without_a_tool_to_read_the_rest(agent_module, monkeypatch, projects) -> None:
    projects.project["instructions"] = _long_instructions()
    harness = Harness(agent_module, monkeypatch, SHAPES_BY_ID["anthropic"])
    harness.context_window = 32_768
    projects.members.add(harness.thread_id)

    request = json.dumps(harness.chat_only_request([], "Hello", turn="t1"), ensure_ascii=False)

    assert START_MARKER in request and "Rule 0:" in request
    assert "project_info" not in request
    assert "this model's window is too small for the rest" in request


def test_project_info_is_bound_only_when_the_instructions_were_cut(plain_chat, monkeypatch) -> None:  # noqa: F811
    projects = Projects(monkeypatch)
    projects.members.add(plain_chat.thread_id)
    projects.project["instructions"] = _long_instructions(120)  # under 8,000 characters, the most a project holds
    assert len(projects.project["instructions"]) <= 8_000

    bound, _on_demand = plain_chat.graph()  # 200K: nothing cut
    assert "project_info" not in bound

    plain_chat.agent.clear_agent_cache()
    monkeypatch.setattr(plain_chat.agent, "get_context_size", lambda *args, **kwargs: 32_768)
    bound, on_demand = plain_chat.graph()
    assert "project_info" in bound and "project_info" not in on_demand

    result = plain_chat.run(lambda graph, on_demand: graph.tools.tools_by_name["project_info"].invoke({}))
    assert result.startswith("Project: Writing") and "Rule 119:" in result

    projects.members.clear()
    plain_chat.agent.clear_agent_cache()
    assert "project_info" not in plain_chat.graph()[0]
