"""One web_search for the model, over the search sources the person keeps on (tools audit WP3, D5).

Settings keeps a switch per source; the model gets one ``web_search(query, source)`` listing only the sources this
chat has, each run by its own tool. The old names (duckduckgo, wikipedia, arxiv, youtube_search) still run, as
web_search with their source. Built through Row-Bot's real tool assembly (the B1 plain chat); every search engine
is a fake, so nothing reaches the network.
"""
from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage

from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem

OLD = {"duckduckgo", "wikipedia", "arxiv", "youtube_search"}


@pytest.fixture
def searched(monkeypatch):
    """Each source's engine replaced by one that records the query and says which engine answered."""
    from row_bot.tools import arxiv_tool, duckduckgo_tool, web_search_tool, wikipedia_tool, youtube_tool

    asked: list[tuple[str, str]] = []

    def engine(label):
        def run(*args, **kwargs):
            asked.append((label, str(kwargs.get("query") or args[-1])))
            return f"{label} results"
        return run

    monkeypatch.setattr(duckduckgo_tool, "keyless_search", engine("duckduckgo"))
    monkeypatch.setattr(wikipedia_tool.WikipediaTool, "execute", engine("wikipedia"))
    monkeypatch.setattr(arxiv_tool.ArxivTool, "execute", engine("arxiv"))
    monkeypatch.setattr(youtube_tool, "_search_youtube", engine("youtube"))
    monkeypatch.setattr(web_search_tool.WebSearchTool, "execute", engine("tavily"))
    return asked


def _schema(tool) -> dict:
    return tool.args_schema.model_json_schema()["properties"]


def test_a_plain_chat_has_one_web_search_over_every_source_and_no_old_names(plain_chat, searched):  # noqa: F811
    bound, on_demand = plain_chat.graph()

    assert "web_search" in bound and not OLD & (set(bound) | set(on_demand))
    assert _schema(bound["web_search"])["source"]["enum"] == ["web", "wikipedia", "arxiv", "youtube"]
    assert "youtube_transcript" in on_demand  # reading a video stays where it was


@pytest.mark.parametrize("source", ["web", "wikipedia", "arxiv", "youtube"])
def test_each_source_is_searched_by_its_own_engine(plain_chat, searched, source):  # noqa: F811
    search = plain_chat.graph()[0]["web_search"]

    assert search.invoke({"query": "Ada Lovelace", "source": source}) == \
        f"{'duckduckgo' if source == 'web' else source} results"
    assert searched == [("duckduckgo" if source == "web" else source, "Ada Lovelace")]


def test_the_web_is_tavily_when_the_person_turned_it_on(plain_chat, searched):  # noqa: F811
    plain_chat.enabled.append("web_search")

    plain_chat.graph()[0]["web_search"].invoke({"query": "rain in Leeds"})

    assert searched == [("tavily", "rain in Leeds")]


def test_a_source_switched_off_in_settings_is_not_offered(plain_chat, searched):  # noqa: F811
    plain_chat.enabled.remove("arxiv")
    search = plain_chat.graph()[0]["web_search"]

    assert _schema(search)["source"]["enum"] == ["web", "wikipedia", "youtube"]
    with pytest.raises(Exception):
        search.invoke({"query": "transformers", "source": "arxiv"})
    assert searched == []


def test_with_only_a_rarely_used_source_on_the_search_is_offered_on_demand(plain_chat, searched):  # noqa: F811
    for name in ("duckduckgo", "arxiv", "youtube"):
        plain_chat.enabled.remove(name)
    bound, on_demand = plain_chat.graph()

    assert "web_search" not in bound and "web_search" in on_demand
    assert "source" not in _schema(on_demand["web_search"][1])  # one source: nothing to choose


@pytest.mark.parametrize(("old", "engine"), [("duckduckgo", "duckduckgo"), ("wikipedia", "wikipedia"),
                                              ("arxiv", "arxiv"), ("youtube_search", "youtube")])
def test_an_old_name_still_runs_its_search(plain_chat, searched, old, engine):  # noqa: F811
    from langgraph.graph import END, START, MessagesState, StateGraph

    call = {"id": "call-0", "name": old, "args": {"query": "Ada Lovelace"}, "type": "tool_call"}

    def run(graph, _on_demand):
        flow = StateGraph(MessagesState)
        flow.add_node("tools", graph.tools)
        flow.add_edge(START, "tools")
        flow.add_edge("tools", END)
        return flow.compile().invoke({"messages": [AIMessage(content="", tool_calls=[call], id="ai-0")]})

    reply = plain_chat.run(run)["messages"][-1]

    assert searched == [(engine, "Ada Lovelace")] and f"{engine} results" in str(reply.content)


def test_web_search_results_stay_untrusted_with_tavily_off():
    import row_bot.agent as agent

    assert "web_search" in agent._untrusted_tool_names()
