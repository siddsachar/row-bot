"""Small context for local models in a computer-use loop (5.6 S7).

On a local model every computer result but the newest is sent as a receipt: what was done, with the control's
id, and the window it left. The controls an earlier result listed belong to a picture that is gone. A receipt
depends on the stored result alone, so each request starts with the one before it up to the newest result, and
llama.cpp or Ollama reuse their prompt cache. Cloud models get every result whole: folding the result a Claude
cache entry ends on would leave that entry unread.
"""

from __future__ import annotations

import pytest
from langchain_core.messages import ToolMessage

import row_bot.agent as agent
from tests.helpers.agent_requests import AgentConversation, is_prefix

pytestmark = pytest.mark.subsystem

CONTROLS = "; ".join(f"[{number}] Button {number} ({number * 10},{number * 7})" for number in range(1, 120))


@pytest.fixture(autouse=True)
def thread_db(tmp_path, monkeypatch):
    from row_bot import threads

    monkeypatch.setattr(threads, "DB_PATH", str(tmp_path / "threads.db"))
    # A computer result carries an app's text, so it is fenced, as the computer tool declares; a receipt too.
    monkeypatch.setattr(agent, "_untrusted_tool_names", lambda: frozenset({"computer"}))


def _result(step: int) -> str:
    """A computer result as the tool writes it: what was done, the window, what it says, its controls."""
    return (f"Clicked [{step}] Button {step} in Editor.\n"
            f'Editor · "notes {step}.txt - Editor" · screenshot 1280×800\n'
            f'It says: "Saved {step}"\n'
            f"Controls: {CONTROLS}")


def _loop(provider: str, monkeypatch, steps: int = 4) -> list[list]:
    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = provider
    conversation.say("Save every note in Editor.")
    requests = []
    for step in range(1, steps + 1):
        conversation.tool("computer", _result(step))
        requests.append(conversation.request())
    return requests


def _results(request: list) -> list[str]:
    """The text of each tool result the model reads, inside its fence when it has one."""
    texts = []
    for message in request:
        if isinstance(message, ToolMessage):
            text = str(message.content)
            if text.startswith("<EXTERNAL_CONTENT"):
                text = text.split("block.\n", 1)[1].rsplit("\n</EXTERNAL_CONTENT>", 1)[0]
            texts.append(text)
    return texts


def test_on_a_local_model_earlier_computer_results_are_receipts_and_the_newest_is_whole(monkeypatch):
    request = _loop("ollama", monkeypatch)[-1]

    *earlier, newest = _results(request)
    assert newest == _result(4)
    assert earlier[0] == ('Clicked [1] Button 1 in Editor. Then: Editor · "notes 1.txt - Editor". '
                          "(An earlier step: its controls are left out.)")
    assert all("Controls:" not in result for result in earlier)
    assert len(earlier) == 3


def test_each_request_starts_with_the_one_before_it_up_to_its_newest_result(monkeypatch):
    requests = _loop("ollama", monkeypatch, steps=5)

    for before, after in zip(requests, requests[1:]):
        newest = max(index for index, message in enumerate(before) if isinstance(message, ToolMessage))
        assert is_prefix(before[:newest], after), "the prompt cache keeps everything before the newest result"


def test_a_receipt_is_the_same_on_every_later_call(monkeypatch):
    requests = _loop("ollama", monkeypatch, steps=5)

    receipts = [_results(request)[0] for request in requests[1:]]
    assert len(set(receipts)) == 1


def test_a_local_loop_sends_far_fewer_tokens_of_tool_output(monkeypatch):
    folded = _loop("ollama", monkeypatch, steps=10)[-1]
    whole = _loop("openai", monkeypatch, steps=10)[-1]

    def output(request: list) -> int:
        return agent._count_prepared_tokens([message for message in request if isinstance(message, ToolMessage)], ())

    assert output(folded) < output(whole) * 0.25, "nine receipts and one whole result against ten whole results"


def test_cloud_models_get_every_result_whole(monkeypatch):
    request = _loop("openai", monkeypatch)[-1]

    assert _results(request) == [_result(step) for step in range(1, 5)]


def test_other_tools_and_results_without_a_window_are_left_as_they_are(monkeypatch):
    conversation = AgentConversation(agent, monkeypatch)
    conversation.policy.provider_id = "ollama"
    conversation.say("Find the note, then save it.")
    conversation.tool("read_file", "line one\nline two\nline three")
    conversation.tool("computer", "Error: There's no control [9] in the latest picture or find.\n"
                                  "Fix: Use an id from the latest picture's list.")
    conversation.tool("computer", _result(1))

    assert _results(conversation.request()) == [
        "line one\nline two\nline three",
        "Error: There's no control [9] in the latest picture or find.\nFix: Use an id from the latest picture's list.",
        _result(1)]
