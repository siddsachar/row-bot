"""Product pages read in a chat on a local model (5.6 F2).

In a qwen shopping chat the third turn reached 86% of the window, mostly from the product pages read earlier. On a
local model, a product page read in an earlier turn is sent as its facts: its PRODUCT block (the id its card uses, the
name, price, availability, retailer) and a line saying the page's text is left out. The turn that reads it sees the
whole page. Cloud models get every page whole, and other pages are left as they are.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import ToolMessage

import row_bot.agent as agent
from tests.helpers.agent_requests import AgentConversation, is_prefix

pytestmark = pytest.mark.subsystem

PAGE = "\n\n".join(f"Paragraph {number}: soft leather, a slim fit, and a long care guide." for number in range(400))


@pytest.fixture(autouse=True)
def thread_db(tmp_path, monkeypatch):
    from row_bot import threads

    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    # A page is fenced, as read_url declares; its facts too.
    monkeypatch.setattr(agent, "_untrusted_tool_names", lambda: frozenset({"read_url"}))


def _facts(number: int) -> str:
    return (f"SOURCE_URL: https://shop.example/jacket-{number}\n\n"
            f"PRODUCT prod-{number:010x}\n"
            f"name: Black leather jacket {number}\n"
            f"price: {100 + number}.00 GBP\n"
            "availability: in stock\n"
            "retailer: shop.example\n"
            "checked: 22 Dec 2026\n"
            "images: 4\n")


def _read(number: int) -> str:
    """read_url's result for a product page: its facts first, then the page."""
    return f"{_facts(number)}\n{PAGE}"


def _results(request: list) -> list[str]:
    texts = []
    for message in request:
        if isinstance(message, ToolMessage):
            text = str(message.content)
            if text.startswith("<EXTERNAL_CONTENT"):
                text = text.split("block.\n", 1)[1].rsplit("\n</EXTERNAL_CONTENT>", 1)[0]
            texts.append(text)
    return texts


def _shopping(provider: str, monkeypatch) -> AgentConversation:
    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = provider
    conversation.say("Find me a men's black leather jacket under £300.")
    conversation.tool("read_url", _read(1))
    conversation.tool("read_url", _read(2))
    conversation.answer("Two jackets: 1 at £101 and 2 at £102.")
    conversation.say("Show me pictures.")
    conversation.tool("read_url", _read(3))
    return conversation


def test_a_local_model_gets_earlier_turns_product_pages_as_their_facts(monkeypatch):
    first, second, newest = _results(_shopping("ollama", monkeypatch).request())

    note = "(Read earlier: the page's text is left out. Read it again for more.)"
    assert first == _facts(1) + note
    assert second == _facts(2) + note
    assert newest == _read(3), "this turn's read is whole"


def test_the_turn_that_reads_a_page_sees_all_of_it(monkeypatch):
    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = "ollama"
    conversation.say("Compare these two jackets.")
    conversation.tool("read_url", _read(1))
    conversation.tool("read_url", _read(2))

    assert _results(conversation.request()) == [_read(1), _read(2)]


def test_a_turn_that_reads_many_product_pages_keeps_the_newest_two_whole(monkeypatch):
    """F2b: qwen read up to 11 product pages in one turn (75% of its window); the older ones go as their facts."""
    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = "ollama"
    conversation.say("Find me a men's black leather jacket under £300.")
    for number in range(1, 6):
        conversation.tool("read_url", _read(number))

    note = "(Read earlier: the page's text is left out. Read it again for more.)"
    assert _results(conversation.request()) == [_facts(1) + note, _facts(2) + note, _facts(3) + note,
                                                _read(4), _read(5)]

    conversation.policy.provider_id = "openai"
    assert _results(conversation.request()) == [_read(number) for number in range(1, 6)], "a cloud model reads all"


def test_the_folded_pages_are_the_same_bytes_on_every_later_call(monkeypatch):
    conversation = _shopping("ollama", monkeypatch)
    before = conversation.request()
    conversation.tool("read_url", _read(4))
    after = conversation.request()

    newest = max(index for index, message in enumerate(before) if isinstance(message, ToolMessage))
    assert is_prefix(before[:newest], after), "the prompt cache keeps everything before the newest read"


def test_cloud_models_and_other_pages_are_left_whole(monkeypatch):
    assert _results(_shopping("openai", monkeypatch).request()) == [_read(1), _read(2), _read(3)]

    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = "ollama"
    conversation.say("What does this article say?")
    article = f"SOURCE_URL: https://news.example/story\n\n{PAGE}"
    conversation.tool("read_url", article)
    conversation.answer("It is about leather care.")
    conversation.say("And the next page?")
    conversation.tool("read_url", article + "\n\n[Characters 0–8,000 of 20,000. Continue with offset=8000.]")

    assert _results(conversation.request())[0] == article, "a page that sells nothing is not a product read"


def test_a_local_shopping_chat_sends_far_fewer_tokens_of_pages(monkeypatch):
    def pages(provider: str) -> int:
        request = _shopping(provider, monkeypatch).request()
        return agent._count_prepared_tokens([message for message in request if isinstance(message, ToolMessage)], ())

    assert pages("ollama") < pages("openai") * 0.5, "two pages as facts and one whole, against three whole"
