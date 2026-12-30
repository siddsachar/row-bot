"""One web_search for the model, over the search sources the person keeps on (tools audit WP3, D5).

Settings keeps a switch per source (DuckDuckGo, Tavily's Web Search, You.com, SearchApi, Wikipedia, arXiv, YouTube),
and a profile's allowlist still names them. The model gets one ``web_search(query, source)``: ``source`` lists only the
sources this chat has, and each runs its own tool, with its own error handling and limits. ``web`` is Tavily when it is
on (it falls back to the keyless search by itself), else You.com, else SearchApi, else DuckDuckGo; Tavily with no key
steps aside for You.com or SearchApi, which the person turned on too. Each source's own name still
runs, as ``web_search`` with its source (``ROUTED``). Every result stays untrusted, as each source's was.

Tavily is an app a chat can switch off, or a message leave out for one turn: switched off, it is gone before the
merge; left out, each call checks the tool group of the source it runs (``left_out``), so the web is searched with
DuckDuckGo that turn and Wikipedia is never refused for Tavily's sake.
"""
from __future__ import annotations

from typing import Any, Callable, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, create_model

# The tool each source runs, by the tool's own name, best first.
_RUNNERS = (("web", ("web_search", "youcom_search", "searchapi_search", "duckduckgo")), ("wikipedia", ("wikipedia",)),
            ("arxiv", ("arxiv",)), ("youtube", ("youtube_search",)))
MERGED = frozenset(name for _source, names in _RUNNERS for name in names)
# An old name runs web_search with its source.
ROUTED = {"duckduckgo": "web", "youcom_search": "web", "searchapi_search": "web", "wikipedia": "wikipedia",
          "arxiv": "arxiv", "youtube_search": "youtube"}
# What each other source is for (an arXiv result says how to read the paper).
_SAYS = {"wikipedia": "wikipedia (encyclopedia, when they want a source)",
         "arxiv": "arxiv (papers, newest first; ti:, au:, abs:, cat:)", "youtube": "youtube (videos)"}


def _description(sources: list[str]) -> str:
    lead = "Search the web: news, prices, anything current." if "web" in sources else "Search."
    others = [_SAYS[source] for source in sources if source in _SAYS]
    return lead + (" source: " + ", ".join(others) + "." if others else "")


def _tavily_without_key(parent: str) -> bool:
    from row_bot.api_keys import get_key

    return parent == "web_search" and not get_key("TAVILY_API_KEY")


def build(runners: dict[str, list[tuple[str, Any]]], left_out: Callable[[str], str | None] | None = None
          ) -> StructuredTool:
    """The one web_search over *runners* (source -> its ``(tool group, tool)``s, best first). *left_out* gives
    the refusal for a tool group this turn leaves out, or None."""
    sources = [source for source, _names in _RUNNERS if source in runners]
    default = sources[0]
    fields: dict[str, Any] = {"query": (str, ...)}
    if len(sources) > 1:
        fields["source"] = (Literal[tuple(sources)], Field(default=default))  # type: ignore[valid-type]
    schema = create_model("WebSearchInput", **fields)

    def search(query: str, source: str = default) -> str:
        refusal = ""
        for place, (parent, tool) in enumerate(runners[source]):
            refusal = left_out(parent) if left_out else None
            if refusal is not None:
                continue
            if any(other in {"youcom_search", "searchapi_search"} and (left_out is None or left_out(other) is None)
                   for other, _tool in runners[source][place + 1:]) and _tavily_without_key(parent):
                continue
            return str(tool.invoke({"query": query}))
        return str(refusal)

    absorbed = tuple(str(tool.name) for source in sources for _parent, tool in runners[source])
    return StructuredTool.from_function(func=search, name="web_search", description=_description(sources),
                                        args_schema=schema, metadata={"absorbed": absorbed})


def merge(entries: list[dict], left_out: Callable[[str], str | None] | None = None) -> list[dict]:
    """*entries* (the agent's own tools, ``{"tool", "source", "parent"}``) with the search tools made one.

    The merged tool takes the place, and the group, of its best source: the web's when there is one, so it is
    bound where DuckDuckGo was, and offered on demand where only the rarely used sources are on.
    """
    by_name = {str(getattr(entry["tool"], "name", "")): entry for entry in entries
               if entry.get("source") == "core" and str(getattr(entry["tool"], "name", "")) in MERGED}
    runners: dict[str, list[tuple[str, Any]]] = {}
    lead: dict | None = None
    for source, names in _RUNNERS:
        found = [by_name[name] for name in names if name in by_name]
        if found:
            runners[source] = [(str(entry["parent"]), entry["tool"]) for entry in found]
            lead = lead or found[0]
    if lead is None:
        return entries
    merged = {"tool": build(runners, left_out), "source": "core", "parent": lead["parent"]}
    kept = {id(entry) for entry in by_name.values()}
    return [merged if entry is lead else entry for entry in entries if entry is lead or id(entry) not in kept]
