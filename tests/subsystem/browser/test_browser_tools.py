"""The agent's browser tools (N12-A): passwords, approvals (D19), the person's control, local addresses (F4).

Row-Bot never types a password, one-time code or card number. Paying, sending, deleting and the
rest ask by the approval level: Ask asks the person, Auto the reviewer first, Hands-off runs it,
Block refuses. The page is shared: while the person uses it the agent waits. An address on this computer opens
once allowed in that chat; the local network and Row-Bot itself never do. Nothing launches a
browser: the engine's page work is a fake that records what would have run.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from row_bot.approval_review import ReviewVerdict
from row_bot.browser import guard
from row_bot.browser import service as service_module
from row_bot.browser.service import ActionResult, BrowserEngine, BrowserSessionManager
from row_bot.cancellation import CancellationScope, use_cancellation_scope
from row_bot.tools import approval_gate, browser_tool

pytestmark = pytest.mark.subsystem

CHECKOUT = {"role": "button", "name": "Confirm and pay £60", "url": "https://www.homeserve.co.uk/claim/5",
            "secret": "", "card": True, "price": True, "search": False, "submit": "Confirm and pay £60"}
SEND = {"role": "button", "name": "Send message", "url": "https://www.homeserve.co.uk/messages", "secret": "",
        "card": False, "price": False, "search": False, "submit": "Send message"}
NEXT = {"role": "button", "name": "Next", "url": "https://www.homeserve.co.uk/claim/1", "secret": "",
        "card": False, "price": False, "search": False, "submit": "Next"}


class FakeEngine(BrowserEngine):
    """The real engine's grants, the person's use of the page and pane state; page work is recorded, not run."""

    def __init__(self, state) -> None:
        super().__init__()
        self.state = state

    def inspect(self, chat_id, ref):
        return dict(self.state.targets.get(ref, {})) or None

    def act(self, chat_id, label, step, *, settle=True, timeout=120.0):
        if not self.state.browser:
            raise RuntimeError("Row-Bot's browser couldn't start.")
        self.state.acts.append((chat_id, label))
        return ActionResult(f"{label}: done", url=self.state.url)

    def current_url(self, chat_id="default"):
        return self.state.url

    def model_picture(self, chat_id):
        return None


@pytest.fixture
def browser(monkeypatch):
    monkeypatch.setenv("ROW_BOT_PORT", "8080")
    state = SimpleNamespace(conversation="conversation-a", acts=[], asked=[], reviewed=[], mode="approve",
                            answer=True, verdict=ReviewVerdict("approve", "You asked to book the plumber."),
                            servers=[], targets={}, url="https://www.homeserve.co.uk/claim/5", browser=True)
    manager = BrowserSessionManager()
    engine = FakeEngine(state)
    manager._engine = engine
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    monkeypatch.setattr(browser_tool, "_get_thread_id", lambda: state.conversation)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("langgraph.types.interrupt",
                        lambda payload: state.asked.append(payload) or _answer(state, payload))
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_kw: state.reviewed.append(payload) or state.verdict)
    monkeypatch.setattr("row_bot.background_processes.local_servers",
                        lambda conversation_id=None: [server for server in state.servers
                                                      if conversation_id in (None, server["conversation_id"])])
    state.engine = engine
    yield state
    engine.close()


def _answer(state, payload):
    """The person's answer, as the card sends it: a card only they answer gets one bound to what it showed."""
    if state.answer is True and payload.get("binding"):
        return approval_gate.bound_answer(True, payload["binding"])
    return state.answer


def _tool(name: str, **arguments) -> str:
    tools = {tool.name: tool for tool in browser_tool.BrowserTool().as_langchain_tools()}
    return tools[name].func(**arguments)


# ── Passwords, codes and card numbers ─────────────────────────────────────────


@pytest.mark.parametrize(("secret", "words"), [
    ("password", "never types passwords"), ("code", "one-time code"), ("card", "never types card numbers")])
def test_the_agent_never_types_a_password_code_or_card_number(browser, secret, words):
    browser.targets["e3"] = {**NEXT, "role": "textbox", "name": "Password", "secret": secret}

    result = _tool("browser_type", ref="e3", text="hunter2")

    assert words in result and "ask_person" in result
    assert browser.acts == []  # Nothing was typed.
    assert browser.engine.pane_state("conversation-a")["sign_in"] == secret  # The pane says "Sign in here".
    assert "Row-Bot never" in _tool("browser_press", ref="e3", key="a") or secret == "code"
    assert browser.acts == []
    _tool("browser_press", ref="e3", key="Tab")  # Moving on is fine.
    assert browser.acts == [("conversation-a", "Pressing Tab")]


# ── Approvals (D19) ───────────────────────────────────────────────────────────


def test_paying_asks_the_person_in_plain_words_and_runs_once_they_say_yes(browser):
    browser.targets["e9"] = CHECKOUT

    result = _tool("browser_click", ref="e9")

    [card] = browser.asked
    assert card["question"] == "Pay on homeserve.co.uk?"
    assert card["description"].splitlines() == [
        'Row-Bot will click "Confirm and pay £60" on homeserve.co.uk. This can charge you.',
        "Only you can approve payments."]
    assert result == 'Clicking button "Confirm and pay £60": done'


def test_a_payment_the_person_refuses_never_runs(browser):
    browser.targets["e9"] = CHECKOUT
    browser.answer = False

    result = _tool("browser_click", ref="e9")

    assert "The person said no" in result
    assert browser.acts == []
    assert browser.engine.pane_state("conversation-a")["waiting"] == ""


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_payment_is_the_persons_own_to_approve_under_every_level(browser, level):
    """PAY0: neither the Auto reviewer nor Hands-off ever approves money, whatever the person asked for."""
    browser.targets["e9"] = CHECKOUT
    browser.mode = level

    result = _tool("browser_click", ref="e9")

    assert browser.reviewed == []
    [card] = browser.asked
    assert card["person_only"] is True and card["review"]["reason"] == "Only you can approve payments."
    assert "always_allow" not in card  # No standing rule can be made from it.
    assert result.endswith("done") and len(browser.acts) == 1


# ── A product card's Buy press (J7) ───────────────────────────────────────────


@pytest.fixture
def turn():
    """Sets the running turn's messages, as the agent holds them while one of its tools runs."""
    from row_bot import agent

    tokens = []
    yield lambda *messages: tokens.append(agent._current_turn_messages_var.set(tuple(messages)))
    for token in reversed(tokens):
        agent._current_turn_messages_var.reset(token)


def _person(text: str, **extra):
    from langchain_core.messages import HumanMessage

    return HumanMessage(content=text, additional_kwargs=extra)


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_buy_press_stops_at_the_shops_payment_with_the_basket_ready(browser, turn, level):
    """With Payments off, a Buy press fills the basket and hands the payment to the person: no payment card, nothing
    pressed, whatever the level; the step's first line is the one the chat shows with Open checkout."""
    browser.targets["e9"] = CHECKOUT
    browser.mode = level
    turn(_person("Buy the Trail jacket, size M.", buy_press=True))

    result = _tool("browser_click", ref="e9")

    assert result.splitlines()[0] == "Basket ready at homeserve.co.uk."
    assert 'Not pressed: "Confirm and pay £60"' in result and "Open checkout" in result
    assert browser.asked == [] and browser.reviewed == [] and browser.acts == []
    assert browser.engine.pane_state("conversation-a")["waiting"] == ""


@pytest.mark.parametrize("checkout", ["https://sauce-demo.myshopify.com/checkouts/cn/abc123",
                                      "https://shop.example/checkout/"])
def test_a_buy_press_that_reaches_the_shops_checkout_hands_it_over_there(browser, turn, checkout):
    """Many checkouts ask for the person's details before any pay button: the basket is ready on the checkout page."""
    browser.targets["e5"] = {**NEXT, "name": "Check out", "url": "https://shop.example/cart"}
    browser.url = checkout
    turn(_person("Buy the Trail jacket, size M.", buy_press=True))

    result = _tool("browser_click", ref="e5")

    site = checkout.split("/")[2]
    assert result.splitlines()[0] == f"Basket ready at {site}."
    assert "Open checkout" in result and result.endswith('Clicking button "Check out": done')
    assert browser.asked == [] and len(browser.acts) == 1


@pytest.mark.parametrize("case", ["no buy press", "not a checkout", "payments on"])
def test_other_steps_on_a_checkout_say_nothing_about_a_basket(browser, turn, monkeypatch, case):
    import row_bot.payments as payments

    browser.targets["e5"] = {**NEXT, "name": "Check out", "url": "https://shop.example/cart"}
    browser.url = "https://shop.example/cart" if case == "not a checkout" else "https://shop.example/checkout"
    turn(_person("Buy the Trail jacket, size M.", buy_press=case != "no buy press"))
    monkeypatch.setattr(payments, "is_enabled", lambda: case == "payments on")

    result = _tool("browser_click", ref="e5")

    assert "Basket ready" not in result and result == 'Clicking button "Check out": done'


def test_a_buy_press_still_asks_before_other_consequential_actions(browser, turn):
    browser.targets["e4"] = SEND
    turn(_person("Buy the Trail jacket, size M.", buy_press=True))

    _tool("browser_click", ref="e4")

    [card] = browser.asked
    assert card["question"].startswith("Send")


def test_typed_words_or_a_later_message_get_the_payment_card_as_before(browser, turn):
    """Only the Buy press hands over: "buy it" typed, or a message after the press, asks the person to pay (PAY0)."""
    browser.targets["e9"] = CHECKOUT
    turn(_person("Buy the Trail jacket, size M.", buy_press=True), _person("Go ahead and pay for it."))

    _tool("browser_click", ref="e9")

    [card] = browser.asked
    assert card["question"] == "Pay on homeserve.co.uk?" and card["person_only"] is True


def test_with_payments_on_a_buy_press_pays_on_the_website_as_before(browser, turn, monkeypatch):
    """The Payments preview's own flow (PAY3) takes the payment: the person's payment card, then the shop's button."""
    import row_bot.payments as payments

    browser.targets["e9"] = CHECKOUT
    turn(_person("Buy the Trail jacket, size M.", buy_press=True))
    monkeypatch.setattr(payments, "is_enabled", lambda: True)
    paid = []
    monkeypatch.setattr(browser_tool, "_pay_on_page",
                        lambda session, thread_id, tool, consequence, url, verb, press: paid.append(tool) or "Paid.")

    assert _tool("browser_click", ref="e9") == "Paid."
    assert paid == ["browser_click"] and browser.asked == []


def test_an_approval_for_another_payment_never_pays_this_one(browser, monkeypatch):
    browser.targets["e9"] = CHECKOUT
    browser.mode = "full"
    monkeypatch.setattr("langgraph.types.interrupt",
                        lambda payload: browser.asked.append(payload) or approval_gate.bound_answer(True, "another"))

    result = _tool("browser_click", ref="e9")

    assert "changed" in result and browser.acts == []


def test_a_standing_rule_or_a_chat_allowance_never_covers_a_payment(browser, monkeypatch):
    from row_bot import approval_rules
    from row_bot.application import approval_grants

    browser.targets["e9"] = CHECKOUT
    browser.mode = "auto"
    monkeypatch.setattr(approval_rules, "match", lambda _scope: pytest.fail("a rule was looked up for money"))
    monkeypatch.setattr(approval_grants, "granted", lambda *_a: pytest.fail("a chat grant was looked up for money"))

    _tool("browser_click", ref="e9")

    assert len(browser.asked) == 1 and len(browser.acts) == 1


def test_a_sandboxs_made_up_shop_is_judged_like_any_other_action(browser, monkeypatch):
    from row_bot import sandboxes

    monkeypatch.setattr(sandboxes, "name_at", lambda url: "Tea shop")
    browser.targets["e9"] = CHECKOUT
    browser.mode = "full"

    _tool("browser_click", ref="e9")

    assert browser.asked == [] and len(browser.acts) == 1  # No money moves there: Hands-off runs it.


@pytest.mark.parametrize("role", ["link", "button", "tab"])
def test_a_plain_click_on_a_site_that_shows_prices_is_not_money(browser, role):
    """PAY0 (the evals' edge): a prediction market's "Trending" click is navigation; money is the control's own
    words, never the site it's on."""
    browser.targets["e9"] = {"role": role, "name": "Trending", "url": "https://polymarket.com/", "secret": "",
                             "card": False, "price": True, "search": False, "submit": ""}
    browser.mode = "full"

    result = _tool("browser_click", ref="e9")

    assert browser.asked == [] and browser.reviewed == [] and len(browser.acts) == 1
    assert result.endswith("done")


def test_under_auto_the_reviewer_decides_and_asks_the_person_when_unsure(browser):
    browser.targets["e9"] = SEND
    browser.mode = "auto"
    _tool("browser_click", ref="e9")
    assert browser.asked == [] and len(browser.reviewed) == 1 and len(browser.acts) == 1

    browser.verdict = ReviewVerdict("ask", "The person asked to check cover, not to write to anyone.")
    _tool("browser_click", ref="e9")
    assert len(browser.asked) == 1 and len(browser.acts) == 2


def test_hands_off_runs_it_and_block_refuses_it(browser):
    browser.targets["e9"] = SEND
    browser.mode = "full"
    _tool("browser_click", ref="e9")
    assert browser.asked == [] and browser.reviewed == [] and len(browser.acts) == 1

    browser.mode = "block"
    result = _tool("browser_click", ref="e9")
    assert result.startswith("BLOCKED: Send on homeserve.co.uk needs approval")
    assert len(browser.acts) == 1

    browser.targets["e9"] = CHECKOUT
    result = _tool("browser_click", ref="e9")
    assert result.startswith("BLOCKED: Pay on homeserve.co.uk needs approval")
    assert len(browser.acts) == 1 and browser.asked == []


def test_without_chrome_or_edge_the_browser_asks_once_to_download_its_own_then_goes_on(browser, monkeypatch):
    """5.3.1 beta: on a Mac without Chrome or Edge the browser only said it couldn't start; it now offers its own,
    as ffmpeg and the voice do."""
    from row_bot.browser import runtime

    browser.targets["e2"] = NEXT
    browser.browser = False
    downloads: list[str] = []

    def install(**_kw):
        downloads.append("chromium")
        browser.browser = True
        return runtime.BrowserRuntimeInstallResult(True, "Installed.")

    monkeypatch.setattr(service_module, "can_start", lambda: browser.browser)
    monkeypatch.setattr(runtime, "install_managed_browser_runtime", install)
    monkeypatch.setattr(runtime, "browser_download", lambda: runtime.BrowserDownload(322_716_204, about=False))

    browser.answer = False
    refused = _tool("browser_click", ref="e2")
    assert "The person didn't allow downloading Row-Bot's browser; nothing was downloaded." in refused
    assert "Settings › System › Browser and computer use" in refused and downloads == []
    [card] = browser.asked
    assert card["question"] == ("To use websites, Row-Bot needs a browser, and this computer has no Chrome or "
                                "Edge: a one-time download of Row-Bot's own (323 MB).")
    # What it downloads, from where, and the room it takes once unpacked (U29).
    assert card["description"] == ("Row-Bot will download Chromium, the open-source browser Chrome is built on: "
                                   "323 MB from cdn.playwright.dev, about 550 MB once unpacked in Row-Bot's "
                                   "data folder. This happens once.")

    browser.mode = "block"
    assert _tool("browser_click", ref="e2").startswith("BLOCKED: using websites needs a browser")

    browser.mode, browser.answer = "approve", True
    done = _tool("browser_click", ref="e2")
    assert done.endswith('Clicking button "Next": done') and downloads == ["chromium"]
    assert _tool("browser_click", ref="e2") == 'Clicking button "Next": done', "once: it's there now"
    assert len(browser.asked) == 2


def test_a_browser_that_is_there_but_fails_to_start_offers_no_download(browser, monkeypatch):
    browser.targets["e2"] = NEXT
    browser.browser = False
    monkeypatch.setattr(service_module, "can_start", lambda: True)

    assert _tool("browser_click", ref="e2").startswith("Row-Bot's browser couldn't start.")
    assert browser.asked == []


def test_ordinary_steps_run_without_asking(browser):
    browser.targets["e2"] = NEXT
    browser.targets["e5"] = {**NEXT, "role": "radio", "name": "Leak"}
    _tool("browser_click", ref="e5")
    _tool("browser_click", ref="e2")
    _tool("browser_select", ref="e7", options=["Kitchen"])
    assert browser.asked == [] and len(browser.acts) == 3


def _run_steps(browser, monkeypatch, locator) -> None:
    """Run each page step against one fake control, as the real engine would."""
    import asyncio

    page = SimpleNamespace(page=SimpleNamespace(url=browser.url))

    async def locate(_tab, _ref):
        return locator

    monkeypatch.setattr(browser.engine, "locate", locate)
    monkeypatch.setattr(browser.engine, "act",
                        lambda chat, label, step, **_kw: ActionResult(asyncio.run(step(page))))


class _Covered:
    """A control something lies over: a click waits for it and times out; its key still works."""

    def __init__(self) -> None:
        self.pressed: list[str] = []

    async def click(self, **_kw):
        raise TimeoutError("Timeout 8000ms exceeded. <div class=scrim> intercepts pointer events")

    async def press(self, key, **_kw):
        self.pressed.append(key)


@pytest.mark.parametrize(("role", "key"), [("button", "Enter"), ("switch", "Space")])
def test_a_click_something_lies_over_presses_the_control_instead(browser, monkeypatch, role, key):
    """R6 (12 Nov): 12 clicks on Row-Bot's own Models page "didn't respond"; pressing Enter on the same button worked."""
    browser.targets["e5"] = {**NEXT, "role": role, "name": "Add a provider"}
    covered = _Covered()
    _run_steps(browser, monkeypatch, covered)

    result = _tool("browser_click", ref="e5")

    assert result == f'Clicked {role} "Add a provider" (pressed {key}: something was over it).'
    assert covered.pressed == [key]


@pytest.mark.parametrize(("tool", "arguments"), [
    ("browser_download", {}), ("browser_select", {"options": ["Now"]})])
def test_a_download_or_a_custom_dropdown_is_still_a_click_that_asks(browser, tool, arguments):
    """Both press what the ref names, so "Delete account" asks there as it does in browser_click."""
    browser.targets["e8"] = {**NEXT, "name": "Delete account"}
    browser.mode, browser.answer = "ask", False

    assert "said no" in _tool(tool, ref="e8", **arguments)
    assert len(browser.asked) == 1 and browser.acts == []

    browser.targets["e8"] = {**NEXT, "name": "Download your statement"}
    _tool(tool, ref="e8", **arguments)
    assert len(browser.asked) == 1 and len(browser.acts) == 1


def test_a_control_that_shows_up_only_after_it_was_judged_is_not_pressed(browser, monkeypatch):
    covered = _Covered()
    _run_steps(browser, monkeypatch, covered)

    assert "nothing was done" in _tool("browser_click", ref="e9")
    assert covered.pressed == []


def test_a_key_with_nothing_named_goes_to_the_page(browser, monkeypatch):
    pressed = []

    async def press(key):
        pressed.append(key)

    async def nothing_secret(_page):
        return ""

    monkeypatch.setattr(browser_tool, "_focused_secret", nothing_secret)
    monkeypatch.setattr(browser.engine, "act", lambda chat, label, step, **_kw: ActionResult(asyncio.run(step(
        SimpleNamespace(page=SimpleNamespace(url=browser.url, keyboard=SimpleNamespace(press=press)))))))

    assert _tool("browser_press", key="Escape") == "Pressed Escape." and pressed == ["Escape"]


def test_a_covered_control_without_a_key_still_says_it_did_not_respond(browser, monkeypatch):
    browser.targets["e6"] = {**NEXT, "role": "generic", "name": "Can I use Row-Bot from another device?"}
    covered = _Covered()
    _run_steps(browser, monkeypatch, covered)

    assert "didn't respond" in _tool("browser_click", ref="e6")
    assert covered.pressed == []


def test_pressing_enter_in_a_message_box_asks_like_its_send_button(browser):
    browser.targets["e4"] = {**NEXT, "role": "textbox", "name": "Message", "submit": "Send",
                             "url": "https://mail.example.com/compose"}
    _tool("browser_type", ref="e4", text="On my way", submit=True)
    assert browser.asked[-1]["question"] == "Send on mail.example.com?"
    _tool("browser_type", ref="e4", text="On my way")
    assert len(browser.asked) == 1  # Typing alone never asks.


def test_uploading_a_file_asks_and_names_it(browser, monkeypatch):
    source = SimpleNamespace(name="leak.jpg", size_bytes=5, mime_type="image/jpeg", ref="chat:1", path=None)
    monkeypatch.setattr("row_bot.file_deliveries.resolve", lambda files, conversation: [source])
    monkeypatch.setattr(browser_tool, "_upload_path", lambda _session, item: f"C:/files/{item.name}")
    _tool("browser_upload", ref="e12", files=["leak.jpg"])
    assert browser.asked[-1]["question"] == "Upload to homeserve.co.uk?"
    assert "leak.jpg" in browser.asked[-1]["description"]
    assert browser.acts == [("conversation-a", "Uploading leak.jpg")]


@pytest.mark.parametrize(("address", "sizes", "said"), [
    ("https://studio.youtube.com/", [89, 87], "done"),
    ("http://localhost:5173/", [20, 20], "done"),
    ("http://localhost:5173/", [89], "clip-0.mp4 is over 50 MB: too large to upload to a page on this computer"),
    ("http://192.168.1.20/", [30, 30], "These files are over 50 MB together: too large"),
])
def test_only_a_page_on_the_local_network_has_an_upload_limit(browser, monkeypatch, address, sizes, said):
    browser.targets["e12"] = {**NEXT, "name": "Select files", "url": address}
    monkeypatch.setattr("row_bot.file_deliveries.resolve", lambda files, conversation: [
        SimpleNamespace(name=f"clip-{index}.mp4", size_bytes=size * 1024 * 1024, mime_type="video/mp4", ref="",
                        path=f"C:/clips/clip-{index}.mp4") for index, size in enumerate(sizes)])
    assert said in _tool("browser_upload", ref="e12", files=["clips"])
    assert bool(browser.acts) is (said == "done")


# ── The shared page: the person uses it whenever they like ─────────────────────


@pytest.fixture
def page_open(browser, monkeypatch):
    """A page open in the chat: the person's input is played (recorded), not refused."""

    monkeypatch.setattr(BrowserEngine, "running", property(lambda self: True))
    browser.engine._chat("conversation-a").active = SimpleNamespace(page=None)
    played: list[list[dict]] = []
    monkeypatch.setattr(browser.engine, "_run", lambda job, **_kw: played.append(True) or {"status": "ok",
                                                                                            "copied": ""})
    return played


def test_hovering_never_makes_row_bot_wait_and_the_person_is_never_refused(browser, page_open):
    engine = browser.engine
    move = {"type": "mouse", "action": "move", "x": 10, "y": 10}
    assert engine.person_input("conversation-a", [move, move])["status"] == "ok"
    assert engine.person_still_for("conversation-a") == float("inf")  # Hovering isn't using the page.
    # Mid-action too: the person is never told to wait or take anything over.
    engine._chat("conversation-a").acting = 'Clicking button "Next"'
    assert engine.person_input("conversation-a", [{"type": "key", "action": "down", "key": "a"}])["status"] == "ok"
    assert engine.person_still_for("conversation-a") < 1
    assert len(page_open) == 2


def test_the_wait_counts_from_the_last_key_the_page_received_however_long_the_typing_took(
        browser, monkeypatch):
    """A long password plays key by key; Row-Bot's wait starts when the last key lands, not when the first did."""

    clock = [100.0]
    monkeypatch.setattr(service_module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(BrowserEngine, "running", property(lambda self: True))

    async def press(_key: str) -> None:
        clock[0] += 0.5  # A slow machine: each key takes half a second to reach the page.

    keyboard = SimpleNamespace(down=press, up=press)
    engine = browser.engine
    engine._chat("conversation-a").active = SimpleNamespace(page=SimpleNamespace(keyboard=keyboard))
    monkeypatch.setattr(engine, "_run", lambda job, **_kw: asyncio.run(job()))
    keys = [{"type": "key", "action": action, "key": "a"} for _ in range(4) for action in ("down", "up")]

    assert engine.person_input("conversation-a", keys)["status"] == "ok"
    assert clock[0] == 104.0  # Four seconds of typing, longer than the wait itself.
    assert engine.person_still_for("conversation-a") == 0.0


def test_while_the_person_uses_the_page_the_agent_waits_until_they_are_still(browser, page_open, monkeypatch):
    browser.targets["e2"] = NEXT
    engine = browser.engine
    engine.person_input("conversation-a", [{"type": "mouse", "action": "down", "x": 5, "y": 5}])
    looks: list[tuple[str, list]] = []

    def still_for(_engine, thread_id: str) -> float:
        # The person is at the page for the first looks, then still.
        looks.append((engine.pane_state(thread_id)["waiting"], list(browser.acts)))
        return 0.0 if len(looks) < 4 else 60.0

    monkeypatch.setattr(BrowserEngine, "person_still_for", still_for)
    result = _tool("browser_click", ref="e2")

    # While it waited the pane said so, and nothing was done under the person's hand.
    assert looks[1:4] == [("Waiting while you use the page", [])] * 3
    assert len(browser.acts) == 1 and result.endswith(": done")
    assert engine.pane_state("conversation-a")["waiting"] == ""


def test_stop_ends_the_wait_while_the_person_uses_the_page(browser, page_open):
    browser.targets["e2"] = NEXT
    browser.engine.person_input("conversation-a", [{"type": "key", "action": "down", "key": "a"}])
    scope = CancellationScope()
    threading.Timer(0.2, scope.cancel).start()
    with use_cancellation_scope(scope):
        result = _tool("browser_click", ref="e2")
    assert result == service_module.STOPPED and browser.acts == []


def test_without_a_page_the_persons_input_has_nothing_to_play(browser):
    result = browser.engine.person_input("conversation-a", [{"type": "key", "action": "down", "key": "a"}])
    assert result == {"status": "no_page", "copied": ""}


# ── Addresses on this computer (F4) ───────────────────────────────────────────


def test_ask_asks_about_one_address_once_then_it_opens(browser):
    _tool("browser_navigate", url="localhost:5173")
    assert browser.asked[-1]["question"] == "Allow Row-Bot's browser to open localhost:5173 in this chat?"
    assert browser.acts == [("conversation-a", "Opening http://localhost:5173")]
    _tool("browser_navigate", url="http://localhost:5173/settings")
    assert len(browser.asked) == 1 and len(browser.acts) == 2
    [grant] = browser.engine.local_address_grants("conversation-a")
    assert (grant.address, grant.source) == ("localhost:5173", "you")


def test_a_file_address_says_to_serve_its_folder_and_asks_nothing(browser):
    # A file:/// address is not a host called "file" on the person's network.
    result = _tool("browser_navigate", url="file:///D:/Shop/workspace/hello.html")

    assert result.startswith("BLOCKED: Files don't open in Row-Bot's browser.") and "http.server" in result
    assert browser.asked == [] and browser.acts == []


def test_a_denied_address_never_opens(browser):
    browser.answer = False
    result = _tool("browser_navigate", url="http://localhost:5173")
    assert "didn't allow localhost:5173" in result and browser.acts == []


def test_a_grant_covers_one_origin_in_one_conversation(browser):
    _tool("browser_navigate", url="http://localhost:5173")
    granted = browser.engine._granted
    assert guard.allowed("http://localhost:5173/app", "conversation-a", granted)
    assert guard.allowed("ws://localhost:5173/hmr", "conversation-a", granted)
    assert guard.allowed("http://localhost:5173/api", "conversation-a", granted, "POST")  # Forms work too.
    assert not guard.allowed("http://localhost:5174/", "conversation-a", granted)
    assert not guard.allowed("http://localhost:5173/", "conversation-b", granted)
    browser.conversation = "conversation-b"
    _tool("browser_navigate", url="http://localhost:5173")
    assert len(browser.asked) == 2


def test_auto_and_hands_off_allow_it_and_record_who_did(browser):
    browser.mode = "auto"
    _tool("browser_navigate", url="http://localhost:5173")
    browser.mode = "full"
    _tool("browser_navigate", url="http://localhost:3000")
    assert browser.asked == []
    assert [(g.address, g.source) for g in browser.engine.local_address_grants("conversation-a")] == [
        ("localhost:5173", "reviewer"), ("localhost:3000", "hands_off")]


def test_block_refuses_a_local_address(browser):
    browser.mode = "block"
    assert _tool("browser_navigate", url="http://localhost:5173").startswith("BLOCKED: Opening localhost:5173")
    assert browser.acts == []


def test_a_server_row_bot_started_in_this_chat_opens_without_asking(browser):
    browser.servers = [{"origin": "http://localhost:5173", "port": 5173, "process_id": "proc-0000000a",
                        "conversation_id": "conversation-a", "verified": True}]
    result = _tool("browser_navigate", url="http://localhost:5173")
    assert result.startswith("Opened without asking: Row-Bot started the server at localhost:5173")
    assert browser.asked == []


@pytest.mark.parametrize("mode", ["block", "approve", "auto", "full"])
@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/", "http://metadata.google.internal/",
                                 "http://[fe80::1]/"])
def test_a_cloud_metadata_address_never_opens_at_any_level(browser, mode, url):
    browser.mode = mode
    result = _tool("browser_navigate", url=url)
    assert result.startswith("BLOCKED: Row-Bot's browser never opens a cloud metadata address")
    assert browser.asked == [] and browser.reviewed == [] and browser.acts == []


@pytest.mark.parametrize(("url", "address"), [
    ("http://192.168.1.1/", "192.168.1.1"), ("http://10.0.0.20:8080/", "10.0.0.20:8080"),
    ("http://[fd00::1]:3000/", "[fd00::1]:3000"), ("http://printer.local/", "printer.local"),
    ("http://100.101.102.103:3000/", "100.101.102.103:3000"), ("http://jira/", "jira"),
])
def test_an_address_on_the_persons_network_asks_once_like_localhost(browser, url, address):
    """5.3.1 B3: a router, a NAS, another computer, Tailscale or an intranet name; asked once per chat."""
    _tool("browser_navigate", url=url)
    assert browser.asked[-1]["label"] == "Open an address on your network"
    assert browser.asked[-1]["question"] == f"Allow Row-Bot's browser to open {address} in this chat?"
    assert len(browser.acts) == 1
    _tool("browser_navigate", url=url)
    assert len(browser.asked) == 1
    granted = browser.engine._granted
    assert guard.allowed(url, "conversation-a", granted)
    assert not guard.allowed(url, "conversation-b", granted)


def test_block_refuses_an_address_on_the_network_and_hands_off_opens_it(browser):
    browser.mode = "block"
    assert _tool("browser_navigate", url="http://192.168.1.1/").startswith("BLOCKED: Opening 192.168.1.1")
    browser.mode = "full"
    _tool("browser_navigate", url="http://192.168.1.1/")
    assert browser.asked == [] and len(browser.acts) == 1


@pytest.mark.parametrize("mode", ["approve", "full"])
def test_row_bot_itself_never_opens_in_its_browser(browser, mode):
    browser.mode = mode
    assert _tool("browser_navigate", url="http://localhost:8080/app-v2/").startswith(
        "BLOCKED: localhost:8080 is Row-Bot itself.")
    with pytest.raises(ValueError):
        browser.engine.allow_local_address("conversation-a", "http://127.0.0.1:8080", source="you")


def test_a_grant_can_be_removed_runs_out_after_an_hour_and_ends_with_its_conversation(browser, monkeypatch):
    _tool("browser_navigate", url="http://localhost:5173")
    _tool("browser_navigate", url="http://localhost:3000")
    first, second = browser.engine.local_address_grants("conversation-a")
    assert second.expires_at - second.granted_at == 3600
    assert browser.engine.revoke_local_address("conversation-b", first.id) is False
    assert browser.engine.revoke_local_address("conversation-a", first.id) is True
    assert [g.address for g in browser.engine.local_address_grants("conversation-a")] == ["localhost:3000"]

    now = time.time()
    monkeypatch.setattr(service_module.time, "time", lambda: now + 3601)
    assert browser.engine.local_address_grants("conversation-a") == []
    browser.engine.allow_local_address("conversation-a", "http://localhost:3000", source="you")
    assert browser.engine.revoke_local_addresses("conversation-a") == 1


@pytest.mark.parametrize("url", ["http://0.0.0.0:5173/", "http://[::]:5173/"])
def test_an_every_address_bind_says_to_open_localhost(browser, url):
    assert _tool("browser_navigate", url=url).endswith("Open http://localhost:5173 instead.")
    assert browser.asked == [] and browser.acts == []


def test_a_null_for_an_optional_field_is_the_same_as_leaving_it_out(browser):
    """B1: optional fields carry no null branch in their schema, but models often send null anyway."""
    tools = {tool.name: tool for tool in browser_tool.BrowserTool().as_langchain_tools()}
    calls = [("browser_press", {"key": "Escape"}, {"ref": None}),
             ("browser_scroll", {"direction": "down"}, {"ref": None}),
             ("browser_wait_for", {}, {"text": None, "gone": None, "seconds": None}),
             ("browser_tabs", {"action": "list"}, {"tab": None, "url": None})]

    for name, given, nulls in calls:
        browser.acts.clear()
        tools[name].invoke(given)
        left_out = list(browser.acts)
        browser.acts.clear()
        tools[name].invoke({**given, **nulls})
        assert browser.acts == left_out and left_out, name
    assert tools["browser_extract"].args_schema.model_validate({"ref": None}).ref == ""


def test_a_no_says_what_the_card_asked(browser):
    """The model and the person reading the chat see what was refused, and a card that asked the wrong thing shows."""
    browser.targets["e8"] = {**NEXT, "name": "Delete account"}
    browser.mode, browser.answer = "ask", False

    result = _tool("browser_click", ref="e8")

    [card] = browser.asked
    assert f'The person said no to "{card["question"]}"' in result
    assert browser.acts == []
