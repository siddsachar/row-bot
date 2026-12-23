"""read_url reads a YouTube link as the video's transcript, only while the person keeps YouTube on (tools audit WP3d).

youtube_transcript left the tool list: with YouTube on, read_url takes its links and its old name still runs.
A merged tool never gets round a switch: with YouTube switched off in Settings, or left out of a turn, a YouTube
link is read as the ordinary page it is, and the transcript tool is never reached. Built through Row-Bot's real
tool assembly (the B1 plain chat); the page reader and the transcript fetcher are fakes, so nothing reaches the
network.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from row_bot.tools.read_url_family import youtube_video_id
from tests.subsystem.agents.test_default_tool_budget import plain_chat  # noqa: F401 -- shared harness

pytestmark = pytest.mark.subsystem

VIDEO = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.fixture
def fetched(monkeypatch):
    """The page reader and the transcript fetcher, each replaced by one that records what it was asked."""
    from row_bot.tools import url_reader_tool, youtube_tool

    asked: list[tuple[str, ...]] = []

    def page(url, offset=0, limit=0, **_kwargs):
        asked.append(("page", url))
        return f"page of {url}"

    def transcript(url, language="en"):
        asked.append(("transcript", url, language))
        return f"transcript of {url} in {language}"

    monkeypatch.setattr(url_reader_tool, "_read_url", page)
    monkeypatch.setattr(youtube_tool, "_get_transcript", transcript)
    return asked


def _read(chat, name: str, args: dict, turn_scope: dict | None = None) -> str:
    """Call *name* as a model would, by name, in a turn that leaves out what *turn_scope* says."""
    def run(graph, _on_demand):
        import row_bot.agent as agent

        if turn_scope is not None:
            agent._current_app_scope_var.set(turn_scope)
        request = SimpleNamespace(tool=graph.tools.tools_by_name.get(name),
                                  tool_call={"name": name, "args": args, "id": "call-1"})
        request.override = lambda **change: SimpleNamespace(
            tool=change.get("tool", request.tool), tool_call=change.get("tool_call", request.tool_call),
            override=request.override)
        return chat.agent._wrap_platform_tool_call(request, lambda req: req.tool.invoke(req.tool_call["args"]))

    return str(getattr(result := chat.run(run), "content", result))


def test_with_youtube_on_read_url_reads_a_video_link_as_its_transcript(plain_chat, fetched):  # noqa: F811
    bound, on_demand = plain_chat.graph()

    assert "youtube_transcript" not in set(bound) | set(on_demand)
    assert "language" in bound["read_url"].args_schema.model_json_schema()["properties"]
    assert _read(plain_chat, "read_url", {"url": VIDEO}) == "transcript of jNQXAC9IVRw in en"
    assert _read(plain_chat, "read_url", {"url": "https://youtu.be/jNQXAC9IVRw", "language": "es"}) == \
        "transcript of jNQXAC9IVRw in es"
    assert _read(plain_chat, "read_url", {"url": "https://example.com/post"}) == "page of https://example.com/post"
    assert fetched == [("transcript", "jNQXAC9IVRw", "en"), ("transcript", "jNQXAC9IVRw", "es"),
                       ("page", "https://example.com/post")]


def test_the_old_name_still_reads_a_video_by_its_link_or_its_id(plain_chat, fetched):  # noqa: F811
    assert _read(plain_chat, "youtube_transcript", {"url": "jNQXAC9IVRw", "language": "fr"}) == \
        "transcript of jNQXAC9IVRw in fr"
    assert _read(plain_chat, "youtube_transcript", {"url": VIDEO}) == "transcript of jNQXAC9IVRw in en"


def test_with_youtube_switched_off_a_video_link_is_read_as_a_page_and_no_transcript_is_fetched(
        plain_chat, fetched):  # noqa: F811
    """The person's switch holds: read_url is the plain page reader, with no YouTube argument."""
    plain_chat.enabled.remove("youtube")
    bound, on_demand = plain_chat.graph()

    assert "youtube_transcript" not in set(bound) | set(on_demand)
    assert "language" not in bound["read_url"].args_schema.model_json_schema()["properties"]
    assert _read(plain_chat, "read_url", {"url": VIDEO}) == f"page of {VIDEO}"
    assert _read(plain_chat, "youtube_transcript", {"url": VIDEO}) == f"page of {VIDEO}"
    assert [call[0] for call in fetched] == ["page", "page"]


def test_a_turn_that_leaves_youtube_out_reads_a_video_link_as_a_page(plain_chat, fetched):  # noqa: F811
    assert _read(plain_chat, "read_url", {"url": VIDEO}, turn_scope={"exclude_tools": ["youtube"]}) == \
        f"page of {VIDEO}"
    assert fetched == [("page", VIDEO)]


def test_with_the_url_reader_off_reading_a_video_stays_youtubes_own_tool(plain_chat, fetched):  # noqa: F811
    plain_chat.enabled.remove("url_reader")
    bound, on_demand = plain_chat.graph()

    assert "read_url" not in set(bound) | set(on_demand)
    assert "youtube_transcript" in set(bound) | set(on_demand)


@pytest.mark.parametrize(("link", "video"), [
    (VIDEO, "jNQXAC9IVRw"),
    ("https://youtu.be/jNQXAC9IVRw?t=12", "jNQXAC9IVRw"),
    ("https://m.youtube.com/watch?v=jNQXAC9IVRw&list=x", "jNQXAC9IVRw"),
    ("https://www.youtube.com/shorts/jNQXAC9IVRw", "jNQXAC9IVRw"),
    ("youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
    ("jNQXAC9IVRw", "jNQXAC9IVRw"),
    ("https://www.youtube.com/@somechannel", None),
    ("https://example.com/watch?v=jNQXAC9IVRw", None),
    ("https://notyoutube.com/watch?v=jNQXAC9IVRw", None),
])
def test_a_youtube_video_link_is_told_from_any_other(link, video):
    assert youtube_video_id(link) == video


def _first_found(chat, query: str) -> str | None:
    import json

    def search(graph, _on_demand):
        return json.loads(graph.tools.tools_by_name["tool_search"].invoke({"query": query}))["results"]

    found = chat.run(search)
    return found[0]["name"] if found else None


def test_searching_for_youtube_transcripts_finds_read_url_only_while_it_reads_them(plain_chat, fetched):  # noqa: F811
    """read_url is bound, so not in tool search's catalog: a search for the old name still finds it, and with
    YouTube off (read_url only reads pages) it doesn't."""
    assert _first_found(plain_chat, "youtube transcript") == "read_url"
    plain_chat.enabled.remove("youtube")
    assert _first_found(plain_chat, "youtube transcript") != "read_url"
