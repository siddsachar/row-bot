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
    from row_bot.tools import (arxiv_tool, duckduckgo_tool, searchapi_search_tool, web_search_tool, wikipedia_tool,
                               youcom_search_tool, youtube_tool)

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
    monkeypatch.setattr(youcom_search_tool.YouComSearchTool, "execute", engine("youcom"))
    monkeypatch.setattr(searchapi_search_tool.SearchApiSearchTool, "execute", engine("searchapi"))
    return asked


def _schema(tool) -> dict:
    return tool.args_schema.model_json_schema()["properties"]


def test_a_plain_chat_has_one_web_search_over_every_source_and_no_old_names(plain_chat, searched):  # noqa: F811
    bound, on_demand = plain_chat.graph()

    assert "web_search" in bound and not OLD & (set(bound) | set(on_demand))
    assert _schema(bound["web_search"])["source"]["enum"] == ["web", "wikipedia", "arxiv", "youtube"]
    assert "youtube_transcript" not in on_demand  # read_url reads a video link (WP3d)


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


def test_the_web_is_youcom_when_the_person_turned_it_on_and_the_model_sees_no_other_tool(plain_chat, searched):  # noqa: F811
    """You.com joins the one web_search: same name, words and arguments as with DuckDuckGo alone, and nothing more
    in the tool list or in tool search."""
    before, before_on_demand = plain_chat.graph()
    plain_chat.enabled.append("youcom_search")
    bound, on_demand = plain_chat.graph()

    assert set(bound) == set(before) and set(on_demand) == set(before_on_demand)
    assert _schema(bound["web_search"]) == _schema(before["web_search"])
    assert bound["web_search"].description == before["web_search"].description
    bound["web_search"].invoke({"query": "rain in Leeds"})
    assert searched == [("youcom", "rain in Leeds")]


@pytest.mark.parametrize(("key", "engine"), [("tvly-synthetic", "tavily"), ("", "youcom")])
def test_tavily_comes_before_youcom_only_while_it_has_a_key(plain_chat, searched, monkeypatch, key, engine):  # noqa: F811
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda name: key if name == "TAVILY_API_KEY" else "")
    plain_chat.enabled += ["web_search", "youcom_search"]

    plain_chat.graph()[0]["web_search"].invoke({"query": "rain in Leeds"})

    assert searched == [(engine, "rain in Leeds")]


@pytest.mark.parametrize(("on", "keys", "engine"), [
    ([], {"SEARCHAPI_API_KEY"}, "searchapi"),
    ([], set(), "searchapi"),  # On without a key, it says so itself: the words go nowhere else.
    (["youcom_search"], {"SEARCHAPI_API_KEY"}, "youcom"),
    (["web_search"], {"TAVILY_API_KEY", "SEARCHAPI_API_KEY"}, "tavily"),
    (["web_search"], {"SEARCHAPI_API_KEY"}, "searchapi"),
    (["web_search"], set(), "searchapi"),
])
def test_searchapi_comes_after_the_services_already_there_and_before_duckduckgo(
        plain_chat, searched, monkeypatch, on, keys, engine):  # noqa: F811
    monkeypatch.setattr("row_bot.api_keys.get_key", lambda name: "synthetic" if name in keys else "")
    before = set(plain_chat.graph()[0])
    plain_chat.enabled += ["searchapi_search", *on]
    bound = plain_chat.graph()[0]

    assert set(bound) == before
    bound["web_search"].invoke({"query": "rain in Leeds"})
    assert searched == [(engine, "rain in Leeds")]


def test_searching_for_youcoms_own_name_finds_web_search_while_it_is_on(plain_chat, searched):  # noqa: F811
    import json

    def first(graph, _on_demand):
        found = json.loads(graph.tools.tools_by_name["tool_search"].invoke({"query": "youcom_search"}))["results"]
        return found[0]["name"] if found else None

    assert plain_chat.run(first) != "web_search"
    plain_chat.enabled.append("youcom_search")
    assert plain_chat.run(first) == "web_search"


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


@pytest.mark.parametrize("where", ["a read-only Agent Profile", "Proactive Row-Bot's preparation"])
@pytest.mark.parametrize(("extra", "engine"), [("", "duckduckgo"), ("web_search", "tavily"), ("youcom_search", "youcom"),
                                               ("searchapi_search", "searchapi")])
def test_a_search_is_a_read_where_only_reads_may_run(plain_chat, searched, where, extra, engine):  # noqa: F811
    """Security: a read-only Agent Profile, and Proactive Row-Bot's background preparation, run only reviewed reads;
    each search source was one, and every source of the one web_search still is."""
    if extra:
        plain_chat.enabled.append(extra)

    def search_every_source(graph, _on_demand):
        import row_bot.agent as agent

        if where == "a read-only Agent Profile":
            agent._current_agent_profile_snapshot_var.set(
                {"id": "reader", "enabled": True, "tool_policy_json": {"capability": "read_only"}})
        else:
            agent._current_runtime_surface_var.set("proactive")
        search = graph.tools.tools_by_name["web_search"]
        return [search.invoke({"query": "Ada", "source": source}) for source in ("web", "wikipedia", "arxiv", "youtube")]

    assert plain_chat.run(search_every_source) == [
        f"{engine} results", "wikipedia results", "arxiv results", "youtube results"]


def test_tavily_switched_off_in_this_chat_leaves_the_other_sources(plain_chat, searched):  # noqa: F811
    """Tavily is an app a chat can switch off: its search goes, the web is DuckDuckGo's, and the rest stay."""
    plain_chat.enabled.append("web_search")

    plain_chat.app_scope = {"off_tools": ["web_search"], "exclude_tools": ["web_search"]}
    search = plain_chat.graph()[0]["web_search"]

    assert _schema(search)["source"]["enum"] == ["web", "wikipedia", "arxiv", "youtube"]
    assert search.invoke({"query": "rain in Leeds"}) == "duckduckgo results"


def test_a_turn_that_leaves_tavily_out_searches_the_web_with_duckduckgo_and_refuses_nothing_else(
        plain_chat, searched):  # noqa: F811
    """An @mention of another app leaves Tavily out of that turn only: the tool list stays, the web is searched
    with DuckDuckGo, and Wikipedia is never refused for Tavily's sake."""
    plain_chat.enabled.append("web_search")

    def turn(graph, _on_demand):
        import row_bot.agent as agent

        agent._current_app_scope_var.set({"exclude_tools": ["web_search"]})
        search = graph.tools.tools_by_name["web_search"]
        return [search.invoke({"query": "Ada", "source": source}) for source in ("web", "wikipedia")]

    assert plain_chat.run(turn) == ["duckduckgo results", "wikipedia results"]
    assert searched == [("duckduckgo", "Ada"), ("wikipedia", "Ada")]


def test_a_turn_that_leaves_out_the_only_web_source_is_refused_and_searches_nothing(
        plain_chat, searched):  # noqa: F811
    plain_chat.enabled.remove("duckduckgo")
    plain_chat.enabled.append("web_search")

    def turn(graph, _on_demand):
        import row_bot.agent as agent

        agent._current_app_scope_var.set({"exclude_tools": ["web_search"]})
        return graph.tools.tools_by_name["web_search"].invoke({"query": "Ada", "source": "web"})

    assert plain_chat.run(turn).startswith("BLOCKED: web_search is not part of this turn.")
    assert searched == []


def test_web_search_results_stay_untrusted_with_tavily_off():
    import row_bot.agent as agent

    assert "web_search" in agent._untrusted_tool_names()


def test_a_search_for_a_sources_old_name_finds_web_search_only_while_the_source_is_on(plain_chat, searched):  # noqa: F811
    """web_search is bound, so not in tool search's catalog: searching "wikipedia" finds it while Wikipedia is one
    of its sources (tools audit WP3d), and not once Wikipedia is switched off."""
    import json

    def first(query):
        def search(graph, _on_demand):
            return json.loads(graph.tools.tools_by_name["tool_search"].invoke({"query": query}))["results"]
        found = plain_chat.run(search)
        return found[0]["name"] if found else None

    assert first("wikipedia") == "web_search"
    plain_chat.enabled.remove("wikipedia")
    assert first("wikipedia") != "web_search"
