"""Browser pages in a chat on a local model (5.6 F2b).

In a qwen shopping chat each browser step sent the whole page's controls, about 12K characters, and one turn of them
filled 74% of a 64K window. On a local model every page but the newest is sent as what was done, its title and
address, and its first words (headings, prices, the description). The newest page stays whole, so the model can act
on it. Cloud models get every page whole, and a page's text the model read (no controls) is left as it is.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import ToolMessage

import row_bot.agent as agent
from tests.helpers.agent_requests import AgentConversation, is_prefix

pytestmark = pytest.mark.subsystem

NOTE = "(An earlier page: its controls are left out. Look at the page again to act on it.)"


@pytest.fixture(autouse=True)
def thread_db(tmp_path, monkeypatch):
    from row_bot import threads

    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    # A page is fenced, as the browser tools declare.
    monkeypatch.setattr(agent, "_untrusted_tool_names",
                        lambda: frozenset({"browser_navigate", "browser_click", "browser_extract"}))


def _page(number: int, said: str = "") -> str:
    """A browser step's result: what it did, the page's title and address, then its controls (an even page's start
    with "…", a part left out above the view)."""
    controls = "\n".join(f'- link "Menu item {item}" [ref=e{item + 3}]:\n  - /url: https://shop.example/m/{item}'
                         for item in range(250))
    return (f"{said or f'Opened https://shop.example/jacket-{number}.'}\n"
            f"Page: Leather jacket {number} | Shop (https://shop.example/jacket-{number})\n"
            f"{'…' + chr(10) if number % 2 == 0 else ''}"
            f'- heading "Leather jacket {number}" [level=1] [ref=e1]\n'
            f"- generic: £{200 + number}.00\n"
            "- paragraph: Slim fit, soft lambskin.\n"
            f"{controls}")


def _receipt(number: int, said: str = "") -> str:
    return (f"{said or f'Opened https://shop.example/jacket-{number}.'}\n"
            f"Page: Leather jacket {number} | Shop (https://shop.example/jacket-{number})\n"
            f"On the page: Leather jacket {number} · £{200 + number}.00 · Slim fit, soft lambskin.\n"
            f"{NOTE}")


def _results(request: list) -> list[str]:
    texts = []
    for message in request:
        if isinstance(message, ToolMessage):
            text = str(message.content)
            if text.startswith("<EXTERNAL_CONTENT"):
                text = text.split("block.\n", 1)[1].rsplit("\n</EXTERNAL_CONTENT>", 1)[0]
            texts.append(text)
    return texts


def _browsing(provider: str, monkeypatch, pages: int = 3, **window) -> AgentConversation:
    conversation = AgentConversation(agent, monkeypatch, **window)
    conversation.policy.provider_id = provider
    conversation.say("Show me pictures of the jackets.")
    for number in range(1, pages + 1):
        conversation.tool("browser_navigate", _page(number))
    return conversation


def test_a_local_model_gets_earlier_pages_as_what_they_showed_and_the_newest_whole(monkeypatch):
    conversation = _browsing("ollama", monkeypatch)
    conversation.tool("browser_click", _page(3, 'Clicked button "Accept all".'))

    assert _results(conversation.request()) == [
        _receipt(1), _receipt(2), _receipt(3), _page(3, 'Clicked button "Accept all".')]


def test_the_folded_pages_are_the_same_bytes_on_every_later_call(monkeypatch):
    conversation = _browsing("ollama", monkeypatch)
    before = conversation.request()
    conversation.tool("browser_navigate", _page(4))
    after = conversation.request()

    newest = max(index for index, message in enumerate(before) if isinstance(message, ToolMessage))
    assert is_prefix(before[:newest], after), "the prompt cache keeps everything before the newest page"


def test_cloud_models_and_a_pages_text_are_left_whole(monkeypatch):
    assert _results(_browsing("openai", monkeypatch).request()) == [_page(1), _page(2), _page(3)]

    conversation = _browsing("ollama", monkeypatch, pages=1)
    text = "Page text of https://shop.example/jacket-1:\n" + "Soft lambskin, a slim fit. " * 400
    conversation.tool("browser_extract", text)
    conversation.tool("browser_navigate", _page(2))

    assert _results(conversation.request()) == [_receipt(1), text, _page(2)], "what the model read stays whole"


def test_a_long_browsing_turn_keeps_its_pages_short_without_a_clearing_jump(monkeypatch):
    # Hygiene counted the folded pages at full size and cleared them to bare stubs (a cache rewrite, the words gone).
    request = _browsing("ollama", monkeypatch, pages=8, context_window=64_000).request()

    assert _results(request) == [*(_receipt(number) for number in range(1, 8)), _page(8)]


def test_a_local_browsing_turn_sends_far_fewer_tokens_of_pages(monkeypatch):
    def pages(provider: str) -> int:
        request = _browsing(provider, monkeypatch, pages=6).request()
        return agent._count_prepared_tokens([message for message in request if isinstance(message, ToolMessage)], ())

    assert pages("ollama") < pages("openai") * 0.25, "five pages as receipts and one whole, against six whole"
