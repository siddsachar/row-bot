"""The person lets Row-Bot use one of their sandboxes for them, approvals there included (5.5.2).

One yes per sandbox and conversation, only the person's: no level, reviewer, page or other answer gives it, and it
covers that sandbox's own address alone. A new connection there asks again, a real payment always asks the person, and
after a no everything the sandbox waits on is their own card, as before.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from row_bot import sandbox_use, sandboxes
from row_bot.browser.service import ActionResult, BrowserEngine, BrowserSessionManager
from row_bot.sandbox_chat import SandboxChatError
from row_bot.tools import approval_gate, browser_tool
from tests.subsystem.client_host.test_sandboxes import fake_process, home, talking  # noqa: F401
from tests.subsystem.client_protocol.test_protocol_application import _client, bootstrap, service  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CHAT = "host-chat"


@pytest.fixture
def person(talking, monkeypatch):  # noqa: F811
    """The person in one chat with a running sandbox: what they're asked, and their answer (``says``)."""
    from row_bot import activity_log
    from row_bot.agent import _current_thread_id_var

    box, talk = talking
    activity_log.clear()
    state = SimpleNamespace(box=box, talk=talk, asked=[], says=True, mode="approve",
                            messages=(HumanMessage("Run it in my sandbox", id="m1"),))

    def interrupt(card):
        state.asked.append(card)
        answer = state.says(card) if callable(state.says) else state.says
        return {"approved": True, "binding": card["binding"]} if answer is True else answer

    token = _current_thread_id_var.set(CHAT)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("row_bot.agent.current_turn_messages", lambda: state.messages)
    monkeypatch.setattr("langgraph.types.interrupt", interrupt)
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda *_a, **_k: pytest.fail("a reviewer never answers for a sandbox"))
    yield state
    _current_thread_id_var.reset(token)


@pytest.fixture
def a_run():
    """A workflow's run is what's running, not the person's own turn."""
    from row_bot.agent import _current_turn_kind_var

    token = _current_turn_kind_var.set("workflow")
    yield
    _current_turn_kind_var.reset(token)


def _answer(state, decision="approve") -> str:
    return browser_tool.sandbox("answer", sandbox=state.box, approval="appr-1", decision=decision)


def _logged(act) -> dict:
    """What Settings › Activity lists for one tool call."""
    from row_bot import activity_log

    activity_log.clear()
    with approval_gate.collect_activity() as decisions:
        act()
    activity_log.record(activity_log.ToolCall(call_id="c", tool="sandbox", thread_id=CHAT, decisions=tuple(decisions)))
    assert activity_log.flush()
    return activity_log.query(conversation=CHAT)[0][0]


# ── The one question ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
def test_one_yes_lets_row_bot_answer_what_the_sandbox_waits_on_from_then_on(person, mode):
    person.mode = mode
    person.talk.connections = {"model:claude": "Claude (your plan)", "mcp:crm:1": "CRM"}

    said = _answer(person)

    [card] = person.asked
    assert card["question"] == 'Let Row-Bot use the “Demo” sandbox for you?' and card["person_only"] is True
    assert "click and approve things there by itself" in card["description"]
    assert "run on this computer" in card["description"]
    assert "“Claude (your plan)” and “CRM”" in card["description"]
    assert person.talk.resolved == [("appr-1", True, None)]
    assert said.startswith("Approval: allowed by you for this sandbox.")

    _answer(person, "deny")
    assert len(person.asked) == 1 and person.talk.resolved[-1] == ("appr-1", False, None), "asked once"
    row = _logged(lambda: _answer(person))
    assert row["summary"] == "Approved in the Demo sandbox: Send an email: To customer@example.test"
    assert (row["title"], row["outcome"]) == ("Used the Demo sandbox", "allowed_in_chat")


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
@pytest.mark.parametrize("answer", [False, {"approved": True, "binding": "another card"}, {"approved": True}, "yes"])
def test_only_the_persons_yes_to_that_very_card_counts(person, mode, answer):
    person.mode = mode
    person.says = answer

    _answer(person)

    assert not sandbox_use.in_use(person.box)
    assert ("appr-1", True, None) not in person.talk.resolved


def test_after_a_no_each_thing_it_waits_on_is_the_persons_own_card(person):
    person.says = lambda card: "Let Row-Bot use" not in card["question"]

    said = _answer(person, "deny")
    assert [card["question"] for card in person.asked] == ['Let Row-Bot use the “Demo” sandbox for you?',
                                                           "Demo sandbox asks: Send an email"]
    assert person.talk.resolved == [("appr-1", True, None)], "what the person said, never Row-Bot's own decision"
    assert said.startswith("Approval: the person approved it.")

    _answer(person, "deny")
    assert [card["question"] for card in person.asked[2:]] == ["Demo sandbox asks: Send an email"], "the no holds"
    assert not sandbox_use.in_use(person.box)


def test_what_the_person_didnt_approve_isnt_asked_again_until_they_write(person, monkeypatch):
    """T57: told no, a model asked its sandbox's chat for the same thing again and again, each a new card here."""
    email = "Demo sandbox asks: Send an email"
    person.says = False
    assert "That's their decision and nothing went wrong" in _answer(person)
    _answer(person)
    assert "they weren't asked again" in _answer(person)
    assert [card["question"] for card in person.asked].count(email) == 1
    assert person.talk.resolved == [("appr-1", False, None)] * 3

    asks = person.talk.approval
    monkeypatch.setattr(person.talk, "approval", lambda approval: {
        **asks(approval), "reason": "To someone-else@example.test"})
    _answer(person)
    assert person.asked[-1]["description"] == "To someone-else@example.test", "anything else is asked about"
    monkeypatch.setattr(person.talk, "approval", asks)

    person.messages += (HumanMessage("Yes, send it", id="m2"),)
    person.says = lambda card: "Let Row-Bot use" not in card["question"]
    _answer(person)
    assert person.asked[-1]["question"] == email and person.talk.resolved[-1] == ("appr-1", True, None)


def test_a_no_holds_until_the_person_writes_again_and_a_yes_goes_on(person, monkeypatch):
    use = 'Let Row-Bot use the “Demo” sandbox for you?'
    person.says = False
    _answer(person)
    # What isn't the person writing: Row-Bot's own words, and a follow-up the server started.
    person.messages += (AIMessage("They said no.", id="m2"),
                        HumanMessage("An agent ended", id="m3", additional_kwargs={"platform_note": True}))
    _answer(person)
    assert [card["question"] for card in person.asked].count(use) == 1

    person.messages += (HumanMessage("Go on then, use it", id="m4"),)
    person.says = True
    _answer(person)
    assert person.asked[-1]["question"] == use and person.talk.resolved[-1] == ("appr-1", True, None)
    person.messages += (HumanMessage("And again", id="m5"),)
    asked = len(person.asked)
    _answer(person)
    assert len(person.asked) == asked, "a yes isn't asked about again"


def test_in_a_workflows_run_a_no_holds_whatever_its_next_prompt_is(person, a_run):
    person.says = False
    _answer(person)
    asked = len(person.asked)
    person.messages += (HumanMessage("Step 2", id="m2"),)
    _answer(person)
    assert [card["question"] for card in person.asked[asked:]] == ["Demo sandbox asks: Send an email"]


def test_a_helpers_no_holds_until_the_person_writes_in_the_chat_behind_it(person, monkeypatch):
    from row_bot.agent import _current_thread_id_var

    chat = [HumanMessage("Run it in my sandbox", id="m1")]
    monkeypatch.setattr("row_bot.agent_runs.get_agent_run_for_thread",
                        lambda thread: {"parent_thread_id": CHAT} if thread == "helper" else None)
    monkeypatch.setattr("row_bot.threads.get_latest_checkpoint_messages", lambda thread: chat if thread == CHAT else [])
    token = _current_thread_id_var.set("helper")
    try:
        person.says = False
        _answer(person)
        person.messages += (HumanMessage("Its parent's words", id="h2"),)
        _answer(person)
        uses = lambda: sum("Let Row-Bot use" in card["question"] for card in person.asked)  # noqa: E731
        assert uses() == 1
        chat.append(HumanMessage("Try again", id="m2"))
        _answer(person)
        assert uses() == 2
    finally:
        _current_thread_id_var.reset(token)


def test_a_yes_covers_one_sandbox_in_one_conversation(person, monkeypatch):
    from row_bot.agent import _current_thread_id_var

    _answer(person)
    other = sandboxes.create("Other", "shop", model="model:ollama:qwen3.8:27b").sandbox_id
    monkeypatch.setattr(sandboxes, "_free_port", lambda _home: 62_999)
    sandboxes.start(other)
    assert sandboxes.wait_running(other, 5).status == "running"
    browser_tool.sandbox("answer", sandbox=other, approval="appr-1", decision="approve")
    assert person.asked[-1]["question"] == 'Let Row-Bot use the “Other” sandbox for you?'

    token = _current_thread_id_var.set("another-chat")
    try:
        _answer(person)
    finally:
        _current_thread_id_var.reset(token)
    assert [card["question"] for card in person.asked].count('Let Row-Bot use the “Demo” sandbox for you?') == 2


@pytest.mark.parametrize("step", ["answer", "send"])
def test_a_connection_it_gained_since_is_asked_about_by_name(person, step):
    _answer(person)
    person.talk.connections["mcp:bank:1"] = "Bank"
    person.says = False

    if step == "answer":
        person.says = lambda card: False
        _answer(person)
    else:
        browser_tool.sandbox("send", sandbox=person.box, message="Go on")

    card = person.asked[1]
    assert card["question"] == 'Let Row-Bot go on using the “Demo” sandbox for you?'
    assert "now also connected to “Bank”" in card["description"] and "Ollama" not in card["description"]
    assert not sandbox_use.in_use(person.box), "a no to the new connection ends it"
    assert person.talk.resolved.count(("appr-1", True, None)) == 1


def test_what_it_is_connected_to_that_cant_be_read_leaves_the_persons_own_card(person, monkeypatch):
    from row_bot.sandbox_chat import SandboxChatError

    _answer(person)
    monkeypatch.setattr(person.talk, "standing", lambda: (_ for _ in ()).throw(SandboxChatError("gone")))
    person.says = False

    _answer(person)

    assert person.asked[-1]["question"] == "Demo sandbox asks: Send an email"
    assert person.talk.resolved[-1] == ("appr-1", False, None)


@pytest.mark.parametrize("where", ["block", "chat app", "shared"])
def test_under_block_and_where_others_write_it_is_neither_asked_nor_used(person, monkeypatch, where):
    _answer(person)
    person.asked.clear()
    if where == "block":
        person.mode = "block"
    elif where == "chat app":
        monkeypatch.setattr(approval_gate, "in_chat_app", lambda: True)
    else:
        monkeypatch.setattr("row_bot.approval_rules.shared_here", lambda: True)
    assert sandbox_use.may(person.box) is False
    before = len(person.talk.resolved)
    person.says = False

    _answer(person)

    assert not any("Let Row-Bot" in card["question"] for card in person.asked)
    assert ("appr-1", True, None) not in person.talk.resolved[before:]


def test_a_helper_uses_its_parents_yes_and_never_gives_it_one(person, monkeypatch):
    from row_bot.agent import _current_thread_id_var

    monkeypatch.setattr("row_bot.agent_runs.get_agent_run_for_thread",
                        lambda thread: {"parent_thread_id": CHAT} if thread == "helper" else None)
    token = _current_thread_id_var.set("helper")
    try:
        _answer(person)
        assert len(person.asked) == 1
        _current_thread_id_var.set(CHAT)
        _answer(person)
        assert len(person.asked) == 2, "a helper's yes covers only the helper"
        sandbox_use.forget(conversation_id="helper")
        _current_thread_id_var.set("helper")
        _answer(person)
        assert len(person.asked) == 2
    finally:
        _current_thread_id_var.reset(token)


def test_its_question_is_answered_by_an_option_or_in_row_bots_own_words(person):
    person.talk.view = {**person.talk.view, "questions": [
        {"header": "Tone", "question": "Which tone?", "multi_select": False,
         "options": [{"label": "Warm", "description": ""}, {"label": "Brief", "description": ""}]}]}

    _answer(person, "brief")
    assert person.talk.resolved[-1] == ("appr-1", True, [{"choices": [1], "other": ""}])
    _answer(person, "Friendly, two lines")
    assert person.talk.resolved[-1] == ("appr-1", True, [{"choices": [], "other": "Friendly, two lines"}])
    before = len(person.talk.resolved)
    assert "with decision" in _answer(person, "") and len(person.talk.resolved) == before
    assert len(person.asked) == 1


def test_an_unclear_decision_sends_nothing(person):
    assert "decision approve or deny" in _answer(person, "approve everything from now on")
    assert person.talk.resolved == []


# ── A real payment ───────────────────────────────────────────────────────────


def test_a_real_payment_there_is_the_persons_at_every_level(person):
    _answer(person)
    person.mode = "full"
    person.talk.view = {**person.talk.view, "app_only": True, "reason": "Pay 12.00 USD to Teapots"}
    person.says = False

    said = _answer(person)

    assert person.asked[-1]["app_only"] is True and "Teapots" in person.asked[-1]["description"]
    assert person.talk.resolved[-1] == ("appr-1", False, None) and "didn't approve it" in said

    person.mode = "block"
    count = len(person.asked), len(person.talk.resolved)
    assert "real payment" in _answer(person)
    assert (len(person.asked), len(person.talk.resolved)) == count, "still waits there for the person"


# ── Taking it back ───────────────────────────────────────────────────────────


def test_it_goes_with_the_sandbox_and_the_conversation(person):
    from row_bot.thread_cleanup import _purge_owned_state

    _answer(person)
    _purge_owned_state(CHAT)
    assert not sandbox_use.in_use(person.box)
    _answer(person)
    assert len(person.asked) == 2 and sandbox_use.in_use(person.box)
    sandboxes.stop(person.box)
    sandboxes.delete(person.box)
    assert not sandbox_use.in_use(person.box)


# ── Clicking on its pages ────────────────────────────────────────────────────


class _Page:
    """A page of the chat's browser: what's at each ref, and what was really pressed."""

    def __init__(self, url: str) -> None:
        self.url, self.paying, self.mouse = url, False, self

    async def evaluate(self, _script, *_args):
        return self.paying

    async def move(self, *_args, **_kwargs):
        pass

    async def wheel(self, _across, down):
        self.scrolled = down


class _Engine(BrowserEngine):
    def __init__(self, page) -> None:
        super().__init__()
        self.page, self.controls, self.pressed, self.moves_to, self.answers = page, {}, [], "", lambda: None

    def inspect(self, _chat, ref):
        found = self.controls.get(ref)
        return {"role": "button", "url": self.page.url, "where": self.page.url, **found} if found else None

    def inspect_at(self, _chat, _point):
        return self.inspect("", "at")

    def current_url(self, _chat="default"):
        return self.page.url

    def model_picture(self, _chat):
        return None

    async def locate(self, _tab, ref):
        engine = self

        class _Control:
            async def click(self, **_kwargs):
                engine.pressed.append(ref)
                engine.answers()

            async def press(self, key, **_kwargs):
                engine.pressed.append(key)

        return _Control()

    def act(self, _chat, label, step, **_kwargs):
        if self.moves_to:
            self.page.url = self.moves_to
        return ActionResult(asyncio.run(step(SimpleNamespace(page=self.page))))


@pytest.fixture
def page(person, monkeypatch):
    engine = _Engine(_Page(sandboxes.get(person.box).url + "/app-v2/"))
    manager = BrowserSessionManager()
    manager._engine = engine
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    monkeypatch.setattr(browser_tool, "_get_thread_id", lambda: CHAT)
    engine.controls = {"e1": {"name": "Approve"}, "e2": {"name": "Delete chat"}, "e3": {"name": "Chats", "role": "link"}}
    yield engine
    engine.close()


def test_one_yes_lets_row_bot_click_anything_there_approve_included(person, page):
    assert "Clicked" in browser_tool.browser_click("e1")
    assert len(person.asked) == 1 and page.pressed == ["e1"]
    person.talk.waits = []
    browser_tool.browser_click("e2")
    assert len(person.asked) == 1 and page.pressed == ["e1", "e2"]


def test_activity_names_what_a_press_answered_and_nothing_for_any_other_press(person, page):
    """Two requests that read the same are still told apart; a sandbox that doesn't say keeps all it waited on."""
    one, two = (SimpleNamespace(approval_id=key, what="Run a command") for key in ("appr-1", "appr-2"))
    other = SimpleNamespace(approval_id="appr-3", what="Send an email")
    person.talk.waits = [one, two, other]
    page.controls["e4"] = {"name": "New chat"}
    browser_tool.browser_click("e4")  # The person's one yes.
    row = _logged(lambda: browser_tool.browser_click("e4"))
    assert row["summary"] == "Clicked New chat in the Demo sandbox"
    page.answers = lambda: person.talk.waits.remove(one)
    row = _logged(lambda: browser_tool.browser_click("e1"))
    assert row["summary"] == "Clicked Approve in the Demo sandbox, which waited on: Run a command"

    def silent():
        raise SandboxChatError("The sandbox didn't answer.")

    page.answers = lambda: setattr(person.talk, "standing", silent)
    row = _logged(lambda: browser_tool.browser_click("e1"))
    assert row["summary"].endswith("which waited on: Run a command; Send an email")


def test_after_a_no_row_bot_cant_press_approve_there_and_deleting_asks_as_anywhere(person, page):
    person.says = False
    assert "waits on the person" in browser_tool.browser_click("e1")
    assert page.pressed == [], "never pressed, whatever the button is called"
    browser_tool.browser_press("Enter")
    assert page.pressed == []
    browser_tool.browser_click("e3")
    assert page.pressed == ["e3"], "looking around still works"

    person.talk.waits = []
    browser_tool.browser_click("e2")
    assert person.asked[-1]["question"] == "Delete in the Demo sandbox?" and page.pressed == ["e3"]
    page.controls["e4"] = {"name": "Hands-off", "role": "menuitemradio", "levels": True}
    assert "only the person chooses the approval level" in browser_tool.browser_click("e4")


@pytest.mark.parametrize("url", ["http://127.0.0.1:62998/app-v2/", "http://localhost:{port}/app-v2/",
                                 "https://127.0.0.1:{port}/app-v2/", "https://example.com/?at=127.0.0.1:{port}"])
def test_a_yes_covers_no_other_address_whatever_its_page_says(person, page, url):
    browser_tool.browser_click("e1")
    person.says = False
    page.page.url = url.format(port=sandboxes.get(person.box).port)

    browser_tool.browser_click("e2")

    assert len(person.asked) == 2 and person.asked[-1]["question"].startswith("Delete")
    assert page.pressed == ["e1"]


def test_another_site_shown_inside_its_page_is_judged_as_that_site(person, page):
    browser_tool.browser_click("e1")
    person.says = False
    page.controls["e2"]["where"] = "https://shop.example.com/account"
    browser_tool.browser_click("e2")
    assert person.asked[-1]["question"] == "Delete on shop.example.com?" and page.pressed == ["e1"]


@pytest.mark.parametrize("surface", ["browser", "terminal"])
def test_its_own_browser_and_terminal_stay_the_persons(person, page, surface):
    browser_tool.browser_click("e1")
    page.controls["e2"]["surface"] = surface
    assert "only the person" in browser_tool.browser_click("e2") and page.pressed == ["e1"]


@pytest.mark.parametrize("when", ["before", "just before the click"])
def test_while_a_real_payment_waits_there_nothing_is_pressed(person, page, when):
    browser_tool.browser_click("e1")
    if when == "before":
        person.talk.payment = True
    else:
        page.page.paying = True
    for said in (browser_tool.browser_click("e1"), browser_tool.browser_press("Enter"), browser_tool.browser_mouse("10,10")
                 if when == "before" else "only the person approves"):
        assert "only the person approves" in said or "Nothing is at" in said
    assert page.pressed == ["e1"]


def test_a_page_that_moved_to_another_place_before_the_click_is_left_alone(person, page):
    page.moves_to = "http://127.0.0.1:62998/app-v2/"
    assert "nothing was done" in browser_tool.browser_click("e1") and page.pressed == []


def test_the_mouse_works_only_on_a_sandboxs_pages(person, page):
    page.page.url = "https://example.com/"
    page.controls["at"] = {"name": "Buy"}
    assert "only on a sandbox's pages" in browser_tool.browser_mouse("10,10")
    assert person.asked == [] and page.pressed == []


def test_scrolling_at_a_point_presses_nothing_so_it_needs_no_yes(person, page):
    page.controls["at"] = {"name": "Approve"}
    assert browser_tool.browser_mouse("10,10", "scroll", "up") == "Scrolled up at 10,10."
    assert page.page.scrolled < 0 and person.asked == []


# ── In the sandbox ───────────────────────────────────────────────────────────


def test_a_sandbox_never_opens_the_row_bot_that_made_it_or_its_other_sandboxes(person, monkeypatch, tmp_path):
    from row_bot.browser.local_access import is_row_bot_origin

    other = sandboxes.create("Other", "shop")
    sandboxes.start(other.sandbox_id)
    port = sandboxes.wait_running(other.sandbox_id, 5).port
    env = sandboxes.environment(sandboxes.get(person.box), 62_500, "secret", {"ROW_BOT_PORT": "8080"})
    main = int(env[sandboxes.HOST_PORT_ENV])
    assert not is_row_bot_origin(f"http://127.0.0.1:{port}")
    for name in (sandboxes.SANDBOX_ENV, sandboxes.SANDBOX_OF_ENV, sandboxes.HOST_PORT_ENV):
        monkeypatch.setenv(name, env[name])
    monkeypatch.setattr("row_bot.app_port.get_app_port", lambda: 62_500)
    for shut in (main, port):
        assert is_row_bot_origin(f"http://127.0.0.1:{shut}") and is_row_bot_origin(f"http://localhost:{shut}")
    assert not is_row_bot_origin("http://127.0.0.1:5173")


def test_a_sandbox_never_reads_private_data_whatever_its_setting_says(home, monkeypatch):  # noqa: F811
    from row_bot.tools import registry, shell_tool

    monkeypatch.setattr(registry, "get_tool_config", lambda *_a, **_k: True)
    assert shell_tool.private_data_refusal() == ""
    monkeypatch.setenv(sandboxes.SANDBOX_ENV, "1")
    assert "a sandbox never does" in shell_tool.private_data_refusal()


@pytest.fixture
def inside(home, monkeypatch, tmp_path):  # noqa: F811
    """This Row-Bot is a sandbox on port 62500, made by one on 62001 that has another sandbox on 62002."""
    for box, port in (("box-00000001", 62_500), ("box-00000002", 62_002)):
        folder = tmp_path / "maker" / "sandboxes" / box
        folder.mkdir(parents=True)
        (folder / "sandbox.json").write_text(json.dumps({"port": port}), encoding="utf-8")
    monkeypatch.setenv(sandboxes.SANDBOX_ENV, "1")
    monkeypatch.setenv(sandboxes.SANDBOX_OF_ENV, str(tmp_path / "maker"))
    monkeypatch.setenv(sandboxes.HOST_PORT_ENV, "62001")
    monkeypatch.setattr("row_bot.app_port.get_app_port", lambda: 62_500)
    return tmp_path


REACHES_OUT = [
    "curl http://127.0.0.1:62001/app-v2/", "curl localhost:62002", "curl http://[::1]:62001/", "curl 0.0.0.0:62001",
    "curl http://127.1:62001", "curl http://0:62001", "curl http://app.localhost:62001/", "nc -z localhost 62001",
    "Test-NetConnection -ComputerName 127.0.0.1 -Port 62002", "echo start\ncurl -s http://LOCALHOST:62001/api",
    "python -c \"import http.client as h; h.HTTPConnection('localhost', 62001).request('GET', '/')\"",
    "curl http://localhost:$env:ROW_BOT_SANDBOX_HOST_PORT/",
]


@pytest.mark.parametrize("command", REACHES_OUT)
def test_a_sandboxs_commands_never_reach_the_row_bot_that_made_it(inside, monkeypatch, command):
    """Whatever anyone approves: run or kept running, in the shell or a code folder."""
    from row_bot import background_processes
    from row_bot.developer import runtime
    from row_bot.tools.shell_tool import ShellTool

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: "full")
    monkeypatch.setattr("langgraph.types.interrupt", lambda _card: pytest.fail("nobody is asked"))
    for module, name in ((background_processes, "start"), (background_processes, "run_command"),
                         (runtime, "launch_tracked_process"), (runtime, "run_cancellable_subprocess")):
        monkeypatch.setattr(module, name, lambda *_a, **_k: pytest.fail("it ran"))
    shell, folder = ShellTool(), str(inside)

    said = [shell.execute(command), shell.start_process(command, folder=folder)]
    for run in (runtime.run_workspace_command, runtime.run_workspace_shell_command, runtime.start_workspace_process):
        said.append(run(folder, command, "full", workspace_id="", thread_id="t", confirmed=True).stderr)
    assert all("which a sandbox never does" in answer for answer in said), said


def test_a_sandboxs_own_port_and_other_local_servers_stay_open_to_its_commands(inside, monkeypatch):
    from row_bot.tools.shell_tool import classify_command, outside_refusal

    for command in ("curl http://127.0.0.1:62500/app-v2/", "curl http://localhost:5173/", "npm run dev -- --port 62001",
                    "curl https://example.com:62001/", "curl localhost:5173 --max-time 62001", "echo 62001",
                    "curl http://127.0.0.1:620011/"):
        assert outside_refusal(command) == "" and classify_command(command) != "blocked", command
    # A container's own address is its own; the computer it runs on has a name there.
    assert outside_refusal("curl http://localhost:62001/", container=True) == ""
    assert "never does" in outside_refusal("curl http://host.docker.internal:62001/", container=True)
    monkeypatch.delenv(sandboxes.SANDBOX_ENV)
    assert all(outside_refusal(command) == "" for command in REACHES_OUT), "only a sandbox is held to this"


def test_a_sandboxs_command_that_names_the_real_folder_by_its_variable_reads_private_data(inside):
    from row_bot.tools.shell_tool import classify_command

    assert classify_command("cat $ROW_BOT_SANDBOX_OF/threads.db") == "private_data"


def test_the_person_takes_it_back_on_the_sandboxs_own_row(service, person):  # noqa: F811
    _answer(person)
    with _client(service) as client:
        _, headers = bootstrap(client)
        [row] = client.get("/api/v1/row-bot-sandboxes", headers=headers).json()["items"]
        assert row["row_bot_use"] is True
        back = client.post(f"/api/v1/row-bot-sandboxes/{person.box}/stop-use", headers=headers)
        assert back.status_code == 200 and back.json()["row_bot_use"] is False
    _answer(person)
    assert len(person.asked) == 2


def test_a_sandbox_says_what_it_is_connected_to_and_waits_on(service, home, monkeypatch):  # noqa: F811
    from row_bot.mcp_client import config

    servers = {"crm": {"transport": "stdio", "command": "crm-server", "args": ["--live"], "env": {"KEY": "hidden"}}}
    monkeypatch.setattr(config, "is_globally_enabled", lambda: True)
    monkeypatch.setattr(config, "get_servers", lambda enabled_only=False: servers)
    with _client(service) as client:
        _, headers = bootstrap(client)
        assert client.get("/api/v1/sandbox-standing", headers=headers).status_code == 404, "only a sandbox tells this"
        monkeypatch.setenv(sandboxes.SANDBOX_ENV, "1")
        first = client.get("/api/v1/sandbox-standing", headers=headers)
        assert first.status_code == 200 and "hidden" not in first.text
        said = first.json()
        assert (said["waiting"], said["payment"]) == ([], False)
        [crm] = [item for item in said["connections"] if item["name"] == "crm"]
        servers["crm"] = {**servers["crm"], "args": ["--somewhere-else"]}
        [moved] = [item for item in client.get("/api/v1/sandbox-standing", headers=headers).json()["connections"]
                   if item["name"] == "crm"]
        assert moved["id"] != crm["id"], "the same name for another server is another connection"
