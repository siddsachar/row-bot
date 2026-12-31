"""The memory prompts show the model made-up examples, and it once saved one as the person's own: "Alex is a software
engineer based in London" (U91). What a reply repeats of them is left out, unless the chat itself says it.
"""
from __future__ import annotations

import json
import re

import pytest

from tests.fixtures.memory_stack import chat_turn

pytestmark = pytest.mark.subsystem


@pytest.fixture
def extraction(tmp_path, monkeypatch, reload_for_data_dir):
    from row_bot.providers import background

    (module,) = reload_for_data_dir(tmp_path / "data", "row_bot.memory_extraction")
    module.reply = []
    monkeypatch.setattr(background, "invoke_background",
                        lambda *_args, **_kwargs: json.dumps({"memories": module.reply}))
    return module


def _examples() -> tuple[list[str], list[dict]]:
    """What the examples in the reading prompt say, and what they answer."""
    from row_bot.prompts import EXTRACTION_PROMPT

    shown = EXTRACTION_PROMPT.format(conversation="", dated="")
    parts = re.findall(r'^Example — .*?says "(.*?)":\n(\[\n.*?^\])', shown, re.MULTILINE | re.DOTALL)
    return [said for said, _answer in parts], [entry for _said, answer in parts for entry in json.loads(answer)]


def test_a_reply_that_repeats_the_prompts_examples_saves_none_of_them(extraction) -> None:
    said, extraction.reply = _examples()
    assert len(said) == 2 and len(extraction.reply) > 10

    left = extraction._extract_from_conversation("User: I'm Alex and I work for Beacon in London now.")

    # Only "Dad is the father of User", which says nothing new and is saved only beside a dad already known.
    assert [(entry.get("content"), entry.get("source_subject")) for entry in left] == [(None, "Dad")]


def test_a_person_who_really_says_those_words_has_them_saved(extraction) -> None:
    said, extraction.reply = _examples()

    kept = extraction._extract_from_conversation(f"User: {' '.join(said)}")

    assert [entry.get("content") for entry in kept] == [entry.get("content") for entry in extraction.reply]


def test_only_the_example_goes_from_a_memory_that_also_says_something_real(extraction) -> None:
    extraction.reply = [{"category": "person", "subject": "User", "aliases": "Alex, Zephrin", "said_by": "user",
                         "content": "Works for Beacon in London. Mapwright based in Ellowmere. Birthday is <date>."}]

    [entry] = extraction._extract_from_conversation("User: I'm Alex and I work for Beacon in London now.")

    assert (entry["content"], entry["aliases"]) == ("Works for Beacon in London.", "Alex")


def test_a_chat_never_saves_an_example_from_its_instructions(tmp_path, monkeypatch, reload_for_data_dir) -> None:
    from langchain_core.messages import HumanMessage

    kg, _memory, _evolution, _reconcile, tool = reload_for_data_dir(
        tmp_path / "data", "row_bot.knowledge_graph", "row_bot.memory", "row_bot.memory_evolution",
        "row_bot.memory_reconcile", "row_bot.tools.memory_tool")
    kg._skip_reindex = True
    monkeypatch.setattr(kg, "semantic_search", lambda *_args, **_kwargs: [])

    with chat_turn(HumanMessage("My mom loves jam.")):
        assert "nothing was saved" in tool._save_memory("person", "Mom", "Mom's name is Ombrelind.")
    assert kg.count_entities() == 0
    with chat_turn(HumanMessage("My mom is called Ombrelind.")):
        assert "saved successfully" in tool._save_memory("person", "Mom", "Mom's name is Ombrelind.")
