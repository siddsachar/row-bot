"""A tool guide names only tools Row-Bot has: a model sent to wiki_stats, which was gone, found nothing to call (U111)."""
from __future__ import annotations

import importlib
import json
import pkgutil
import re
from pathlib import Path

import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool

pytestmark = pytest.mark.subsystem

ROOT = Path(__file__).resolve().parents[3]
GUIDES = sorted((ROOT / "tool_guides").glob("*/SKILL.md"))
_NAME = re.compile(r"(?<![\w<{])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?!\w)")
# Neither a tool nor in what a tool says of itself: the words of a result, a profile, a setting or a guide's header.
OTHER_WORDS = {"display_name", "allow_tools", "quality_reviewer", "execution_mode", "sandbox_pending_change_id",
               "skipped_versions", "page_kind"}


@pytest.fixture
def known_names(monkeypatch) -> set[str]:
    """Every tool a chat can have, as with each account connected and a design open, and the words those tools
    describe themselves with. Nothing is asked of a service."""
    import row_bot.tools as package
    from row_bot.channels.telegram import TelegramChannel
    from row_bot.channels.tool_factory import create_channel_tools
    from row_bot.designer import tool as designer_tool
    from row_bot.questions import build_tool as question_tool
    from row_bot.skill_discovery import build_skill_discovery_tools
    from row_bot.tool_outputs import build_reader_tool
    from row_bot.tools import registry
    from tests.fixtures.designer import sample_designer_project

    owned = {f"row_bot.tools.{module.name}" for module in pkgutil.iter_modules(package.__path__)}
    for name in sorted(owned):
        importlib.import_module(name)
    owners = [owner for owner in registry.get_all_tools()
              if type(owner).__module__ in owned | {designer_tool.__name__} and owner.name != "mcp"]
    for kind in {type(owner) for owner in owners}:
        for connected in ("has_credentials_file", "has_credentials", "is_authenticated", "_sign_in_usable"):
            if hasattr(kind, connected):
                monkeypatch.setattr(kind, connected, lambda self: True)
    tools = [question_tool(), build_reader_tool(), *create_channel_tools(TelegramChannel()),
             *build_skill_discovery_tools([], thread_id="", context_tokens=100_000)]
    for mode in ("deck", "app_mockup"):  # Each kind of design has tools of its own.
        project = sample_designer_project()
        project.mode = mode
        monkeypatch.setattr(designer_tool, "get_active_project", lambda project=project: project)
        tools += [tool for owner in owners for tool in owner.as_langchain_tools()]
    names = {owner.name for owner in owners}
    for owner in owners:  # Also those a person may leave out, such as sending with Gmail.
        names |= set(owner.destructive_tool_names)
    for tool in tools:
        names |= {tool.name, *_NAME.findall(json.dumps(convert_to_openai_tool(tool)))}
    return names


def test_every_name_in_a_guide_is_a_tool_or_a_tools_own_word(known_names) -> None:
    skills = {skill.parent.name for skill in (ROOT / "bundled_skills").glob("*/SKILL.md")}
    known = known_names | skills | OTHER_WORDS | {guide.parent.name for guide in GUIDES}

    unknown = {guide.parent.name: names for guide in GUIDES
               if (names := sorted(set(_NAME.findall(guide.read_text(encoding="utf-8"))) - known))}

    assert GUIDES and unknown == {}
