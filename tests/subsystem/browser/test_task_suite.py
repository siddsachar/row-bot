"""Row-Bot's browser on real tasks (N12-A): the agent's own tools on local fixture sites in real Chromium.

Each journey drives the tools as the agent does (reading refs from each result) and counts its
steps. The person's part (typing a password or card number in the Browser pane) goes through the
pane's own input path. Approvals are faked at the person and the reviewer, as the gate sees them.
Loopback only; skipped where no browser runtime is installed.
"""

from __future__ import annotations

import io
import re
import time
from types import SimpleNamespace

import pytest

from tests.fixtures.browser_sites import PASSWORD, Sites

pytestmark = [pytest.mark.subsystem, pytest.mark.slow]


@pytest.fixture
def world(tmp_path, monkeypatch):
    from row_bot import threads
    from row_bot.agent import _current_thread_id_var
    from row_bot.approval_review import ReviewVerdict
    from row_bot.browser import service
    from row_bot.browser.runtime import check_managed_browser_runtime, check_packaged_browser_runtime
    from row_bot.tools import approval_gate, browser_tool

    if service._installed_channel() is None and not (
        check_packaged_browser_runtime().ready or check_managed_browser_runtime().ready
    ):
        pytest.skip("No browser runtime is installed")
    monkeypatch.setenv("ROW_BOT_PORT", "8080")
    monkeypatch.setattr(service, "PROFILE_DIR", tmp_path / "profile")
    # The person's typing holds Row-Bot's next step until they're still; a short still keeps the suite quick.
    monkeypatch.setattr(service, "PERSON_STILL_SECONDS", 0.3)
    state = SimpleNamespace(mode="ask", answer=True, asked=[], reviewed=[], steps=0,
                            verdict=ReviewVerdict("approve", "The person asked to book the plumber and pay the excess."))
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    # A card only the person answers (a payment) gets an answer bound to what it showed, as the app sends it.
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: state.asked.append(payload) or (
        approval_gate.bound_answer(True, payload["binding"]) if state.answer is True and payload.get("binding")
        else state.answer))
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_kw: state.reviewed.append(payload) or state.verdict)
    manager = service.BrowserSessionManager()
    monkeypatch.setattr(browser_tool, "_session_manager", manager)
    conversation = threads.create_thread("Book a plumber", seed_default_skills=False)
    token = _current_thread_id_var.set(conversation)
    with Sites(slow_seconds=1.5) as sites:
        state.sites, state.chat, state.manager = sites, conversation, manager
        state.engine = manager.get_session()
        for origin in (sites.service, sites.auth):
            state.engine.allow_local_address(conversation, origin, source="you")

        def agent(tool: str, **arguments):
            state.steps += 1
            return getattr(browser_tool, tool)(**arguments)

        state.agent = agent
        yield state
        manager.kill_all()
    _current_thread_id_var.reset(token)


def ref(result: str, pattern: str) -> str:
    for line in result.splitlines():
        if re.search(pattern, line):
            found = re.search(r"\[ref=(e\d+)\]", line)
            if found:
                return found.group(1)
    raise AssertionError(f"Nothing matches {pattern!r} in:\n{result}")


def test_a_film_larger_than_the_library_takes_from_memory_uploads(world, tmp_path, monkeypatch):
    """YouTube Studio's button opens the file chooser of a hidden field: two films, one a file of the chat (20 Dec)."""

    film = tmp_path / "film.mp4"
    with film.open("wb") as out:
        out.truncate(60 * 1024 * 1024)
        out.seek(-4, io.SEEK_END)
        out.write(b"tail")
    monkeypatch.setattr("row_bot.file_deliveries.resolve", lambda names, _chat: [
        SimpleNamespace(name="film.mp4", path=film, ref="", size_bytes=film.stat().st_size, mime_type="video/mp4"),
        SimpleNamespace(name="Cut 2.mp4", path=None, ref="chat:1", size_bytes=3, mime_type="video/mp4")])
    monkeypatch.setattr("row_bot.application.attachments.read_attachment", lambda _ref: ({}, b"abc"))

    async def studio():
        tab = await world.engine._agent_tab(world.engine._chat(world.chat))
        await tab.page.set_content("""<button onclick="f.click()">Select files</button>
            <input type=file id=f multiple hidden><p id=out></p><script>f.onchange = async () => {
            const said = [];
            for (const file of f.files) said.push(`${file.name} ${file.size} ${await file.slice(-4).text()}`);
            out.textContent = said.join(", ");
            }</script>""")

    world.engine.ensure_started()
    world.engine._run(studio)
    page = world.agent("browser_wait_for", text="Select files")
    page = world.agent("browser_upload", ref=ref(page, r'button "Select files"'), files=["film.mp4", "Cut 2.mp4"])
    assert page.startswith("Uploaded film.mp4, Cut 2.mp4.")
    assert "film.mp4 62914560 tail, Cut 2.mp4 3 abc" in page
    copies = list((tmp_path / "profile").glob("row-bot-uploads/*/Cut 2.mp4"))
    assert len(copies) == 1
    world.manager.kill_all()
    assert not copies[0].exists()


def person_types(world, selector: str, text: str, *, frame: str = "", enter: bool = True) -> None:
    """The person clicks a field in the Browser pane and types (the pane's own input path)."""

    engine = world.engine

    async def where():
        tab = engine._chat(world.chat).active
        target = next(f for f in tab.page.frames if frame in f.url) if frame else tab.page
        field = target.locator(selector)
        await field.wait_for(state="visible")  # A slow page's field, however long a loaded machine takes.
        return await field.bounding_box()

    box = engine._run(where)
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    events = [{"type": "mouse", "action": "down", "x": x, "y": y, "button": "left", "clicks": 1},
              {"type": "mouse", "action": "up", "x": x, "y": y, "button": "left", "clicks": 1}]
    for character in text:
        events += [{"type": "key", "action": "down", "key": character}, {"type": "key", "action": "up", "key": character}]
    if enter:
        events += [{"type": "key", "action": "down", "key": "Enter"}, {"type": "key", "action": "up", "key": "Enter"}]
    started = time.monotonic()
    assert engine.person_input(world.chat, events)["status"] == "ok"
    # Their input is what Row-Bot's next step waits on: it was noted after they started, however slow the machine.
    assert engine.person_still_for(world.chat) <= time.monotonic() - started


def sign_in(world) -> str:
    """The agent opens the account; the page asks for a password; the person signs in in the pane."""

    page = world.agent("browser_navigate", url=world.sites.service + "/account")
    assert "Logging you in" in page and 'textbox "Password"' in page
    refused = world.agent("browser_type", ref=ref(page, r'textbox "Password"'), text="guess")
    assert "never types passwords" in refused
    assert world.engine.pane_state(world.chat)["sign_in"] == "password"
    person_types(world, "#password", PASSWORD, frame="/widget")
    return world.agent("browser_wait_for", text="Your cover")


def test_signing_in_works_through_redirects_a_service_worker_and_an_iframe_and_lasts(world):
    """The HomeServe shape: it signs in, and stays signed in after the browser restarts."""

    page = sign_in(world)
    assert "Signed in as sam@example.com" in page
    assert world.sites.state.worker_fetches >= 1  # The service worker ran.
    assert world.sites.state.paid == [] and world.asked == []
    assert world.steps <= 4

    world.manager.kill_all()  # Row-Bot quits; the profile stays.
    world.engine = world.manager.get_session()
    page = world.agent("browser_navigate", url=world.sites.service + "/account")
    assert "Signed in as sam@example.com" in page


def test_a_multi_step_claim_from_problem_to_payment_and_summary(world):
    from row_bot.application.attachments import list_conversation_files, register_attachment
    from PIL import Image

    photo = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 220, 240)).save(photo, format="JPEG")
    register_attachment(world.chat, "leak.jpg", photo.getvalue())
    page = sign_in(world)
    start = world.steps

    page = world.agent("browser_click", ref=ref(page, r'link "Make a claim"'))
    page = world.agent("browser_click", ref=ref(page, r'radio "Leak"'))
    page = world.agent("browser_click", ref=ref(page, r'button "Next"'))
    assert "Where is it?" in page
    page = world.agent("browser_select", ref=ref(page, r'combobox "Room"'), options=["Kitchen"])
    page = world.agent("browser_type", ref=ref(page, r"textbox \"What's happening"), text="Leak under the sink")
    page = world.agent("browser_click", ref=ref(page, r'button "Next"'))
    assert "Add a photo" in page

    page = world.agent("browser_upload", ref=ref(page, r'button "Photo of the problem"'), files=["leak.jpg"])
    assert world.asked[-1]["question"] == "Upload to 127.0.0.1?"
    assert "Uploaded leak.jpg" in page
    page = world.agent("browser_click", ref=ref(page, r'button "Next"'))
    assert world.sites.state.uploads and world.sites.state.uploads[0][0] == "leak.jpg"

    # The slots load slowly; the engineer's profile opens in a pop-up.
    page = world.agent("browser_wait_for", text="Available slots")
    page = world.agent("browser_click", ref=ref(page, r'button "View engineer profile"'))
    assert "A new tab opened" in page and "Alex Morgan" in page
    page = world.agent("browser_tabs", action="close", tab="t2")
    assert "Choose a visit" in page
    page = world.agent("browser_click", ref=ref(page, r'button "Tomorrow 8am'))
    assert "Excess to pay: £60.00" in page and "asks for card details" in page

    # Card details are the person's to type; paying asks first.
    refused = world.agent("browser_type", ref=ref(page, r'textbox "Card number"'), text="4242424242424242")
    assert "never types card numbers" in refused
    person_types(world, "#card", "4242424242424242", enter=False)
    person_types(world, "#expiry", "12/30", enter=False)
    person_types(world, "#cvc", "123", enter=False)
    asked_before = len(world.asked)
    page = world.agent("browser_click", ref=ref(page, r'button "Confirm and pay'))
    payment = world.asked[asked_before]
    assert payment["question"] == "Pay on 127.0.0.1?"
    assert 'click "Confirm and pay £60"' in payment["description"] and "charge you" in payment["description"]
    assert world.sites.state.paid == ["4242424242424242"]
    assert "Your claim is booked" in page

    page = world.agent("browser_download", ref=ref(page, r'link "Download your claim summary"'))
    assert "Downloaded claim-HC-1042.pdf" in page
    assert any(item["name"] == "claim-HC-1042.pdf" for item in list_conversation_files(world.chat))

    steps = world.steps - start
    assert steps <= 16, f"{steps} steps"
    # Only the upload and the payment asked.
    assert [entry["action"] for entry in world.asked] == ["upload", "pay"]


def _to_payment(world) -> str:
    page = sign_in(world)
    page = world.agent("browser_navigate", url=world.sites.service + "/claim/4")
    page = world.agent("browser_wait_for", text="Available slots")
    world.agent("browser_click", ref=ref(page, r'button "Tomorrow 8am'))
    page = world.agent("browser_wait_for", text="Excess to pay")  # The payment page, once it has loaded.
    person_types(world, "#card", "4242424242424242", enter=False)
    return page


def test_under_auto_a_payment_the_person_asked_for_is_still_theirs_to_approve(world):
    """PAY0: the reviewer never approves money, even when it matches what the person asked for."""
    world.mode = "auto"
    page = _to_payment(world)
    page = world.agent("browser_click", ref=ref(page, r'button "Confirm and pay'))
    assert [entry["action"] for entry in world.asked] == ["pay"]
    assert world.asked[-1]["review"]["reason"] == "Only you can approve payments."
    assert not any(entry.get("action") == "pay" for entry in world.reviewed)
    assert world.sites.state.paid == ["4242424242424242"] and "Your claim is booked" in page


def test_a_payment_the_person_refuses_never_happens(world):
    page = _to_payment(world)
    world.answer = False
    result = world.agent("browser_click", ref=ref(page, r'button "Confirm and pay'))
    assert world.sites.state.paid == []
    assert "Row-Bot didn't pay. Don't look for another way to pay unless they ask." in result, result


def test_a_page_can_reach_only_the_local_addresses_its_chat_allowed(world):
    """A granted page that redirects or fetches to another local address gets nothing from it."""

    with Sites() as other:
        page = world.agent("browser_navigate", url=world.sites.service + "/")
        assert "HomeCover" in page

        async def fetch_other():
            tab = world.engine._chat(world.chat).active
            return await tab.page.evaluate(
                "url => fetch(url).then(r => 'reached', () => 'blocked')", other.service + "/api/status")

        assert world.engine._run(fetch_other) == "blocked"
        assert other.state.requests == []

        async def go_other():
            tab = world.engine._chat(world.chat).active
            try:
                await tab.page.goto(other.service + "/", timeout=10_000)
            except Exception as exc:
                return str(exc)
            return "opened"

        assert "ERR_BLOCKED_BY_CLIENT" in world.engine._run(go_other)
        assert other.state.requests == []


def test_a_control_the_page_gives_no_name_is_judged_by_its_own_words(world):
    """Under a closing menu a page's names are gone: "Delete account" was an unnamed button, so it never asked."""
    world.agent("browser_navigate", url=world.sites.service + "/account")

    async def show():
        page = world.engine._chat(world.chat).active.page
        await page.set_content('<button role="menuitem"><b aria-hidden="true">Delete account</b></button>')

    world.engine._run(show)
    page = world.agent("browser_wait_for")
    assert 'menuitem "Delete' not in page
    world.answer = False
    assert "said no" in world.agent("browser_click", ref=ref(page, "menuitem"))
    assert world.asked[-1]["question"].startswith("Delete on ")


SANDBOX_PAGE = """<!doctype html><style>*{margin:0} section,iframe{display:block;height:40px;border:0}</style>
<section><button>Approve</button></section>
<section class="browser-pane"><canvas width="200" height="40"></canvas></section>
<section class="native-terminal"><textarea aria-label="Terminal"></textarea></section>
<section role="radiogroup"><label><input type="radio" name="l">Hands-off</label><span>Ask</span></section>
<iframe srcdoc="<button>Inside</button>"></iframe>
<iframe src="%s/account"></iframe>"""


def test_what_is_under_a_point_is_told_apart_on_a_real_page(world):
    """What the mouse on a sandbox's page is judged by: the control there, its frame's address, and the parts that
    stay the person's (its own browser and terminal, the choice of approval level)."""
    engine, chat = world.engine, world.chat
    world.agent("browser_navigate", url=world.sites.service + "/account")

    async def show():
        page = engine._chat(chat).active.page
        await page.set_content(SANDBOX_PAGE % world.sites.auth, wait_until="domcontentloaded")
        await page.wait_for_timeout(300)

    engine._run(show)
    rows = [engine.inspect_at(chat, (12.0, 10.0 + 40 * number)) for number in range(6)]

    assert [(row["role"], row["name"], row["surface"], row["levels"]) for row in rows[:4]] == [
        ("button", "Approve", "", False), ("generic", "", "browser", False),
        ("textbox", "Terminal", "terminal", False), ("radio", "Hands-off", "", True)]
    assert (rows[4]["role"], rows[4]["name"]) == ("button", "Inside")
    assert rows[5]["role"] == "iframe" and rows[5]["where"].startswith(world.sites.auth)
    assert engine.inspect_at(chat, (5_000.0, 5_000.0)) is None
