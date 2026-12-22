"""One web_search for the model, over the search sources the person keeps on (tools audit WP3, D5).

Settings keeps a switch per source (DuckDuckGo, Tavily's Web Search, Wikipedia, arXiv, YouTube), and a profile's
allowlist still names them. The model gets one ``web_search(query, source)``: ``source`` lists only the sources
this chat has, and each runs its own tool, with its own error handling and limits. ``web`` is Tavily when it is on
(it falls back to the keyless search by itself), else DuckDuckGo. The four old names still run, as
``web_search`` with their source (``ROUTED``). Every result stays untrusted, as each source's was.
"""
from __future__ import annotations

from typing import Any, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

# The tool each source runs, by the tool's own name, best first.
_RUNNERS = (("web", ("web_search", "duckduckgo")), ("wikipedia", ("wikipedia",)), ("arxiv", ("arxiv",)),
            ("youtube", ("youtube_search",)))
MERGED = frozenset(name for _source, names in _RUNNERS for name in names)
# An old name runs web_search with its source.
ROUTED = {"duckduckgo": "web", "wikipedia": "wikipedia", "arxiv": "arxiv", "youtube_search": "youtube"}
# What each other source is for (an arXiv result says how to read the paper).
_SAYS = {"wikipedia": "wikipedia (encyclopedia, when they want a source)",
         "arxiv": "arxiv (papers, newest first; ti:, au:, abs:, cat:)", "youtube": "youtube (videos)"}


def _description(sources: list[str]) -> str:
    lead = "Search the web: news, prices, anything current." if "web" in sources else "Search."
    others = [_SAYS[source] for source in sources if source in _SAYS]
    return lead + (" source: " + ", ".join(others) + "." if others else "")


def build(runners: dict[str, Any]) -> StructuredTool:
    """The one web_search over *runners* (source -> the tool that searches it)."""
    sources = [source for source, _names in _RUNNERS if source in runners]
    default = sources[0]
    fields: dict[str, Any] = {"query": (str, ...)}
    if len(sources) > 1:
        fields["source"] = (Literal[tuple(sources)], Field(default=default))  # type: ignore[valid-type]
    schema = create_model("WebSearchInput", **fields)

    def search(query: str, source: str = default) -> str:
        return str(runners[source].invoke({"query": query}))

    return StructuredTool.from_function(func=search, name="web_search", description=_description(sources),
                                        args_schema=schema)


def merge(entries: list[dict]) -> list[dict]:
    """*entries* (the agent's own tools, ``{"tool", "source", "parent"}``) with the search tools made one.

    The merged tool takes the place, and the group, of its best source: the web's when there is one, so it is
    bound where DuckDuckGo was, and offered on demand where only the rarely used sources are on.
    """
    by_name = {str(getattr(entry["tool"], "name", "")): entry for entry in entries
               if entry.get("source") == "core" and str(getattr(entry["tool"], "name", "")) in MERGED}
    runners: dict[str, Any] = {}
    lead: dict | None = None
    for source, names in _RUNNERS:
        found = next((by_name[name] for name in names if name in by_name), None)
        if found is not None:
            runners[source] = found["tool"]
            lead = lead or found
    if lead is None:
        return entries
    merged = {"tool": build(runners), "source": "core", "parent": lead["parent"]}
    kept = {id(entry) for entry in by_name.values()}
    return [merged if entry is lead else entry for entry in entries if entry is lead or id(entry) not in kept]
