"""The turn's line that names the apps a message asks to work in, before the model picks a tool. Zero wrong names is the
bar: a name in the line brings a card, so a word, a question or someone else's text must never put one there."""
import json
import time

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from row_bot import agent
from row_bot.integrations import apps, asked, builtin, facts, plans, scope
from row_bot.mcp_client import config
from row_bot.tools.conversation_setup_tool import suggest_apps
from tests.helpers.registry import use_directory

CATALOG = apps.catalog()[0]
NOT_READY = "APPS THIS MESSAGE ASKS FOR, ADDED BUT NOT READY YET"
WORDS = [app for app in CATALOG.values() if app.ordinary_name or app.name.casefold() in asked._ALSO_WORDS]


@pytest.fixture
def chat(tmp_path, monkeypatch):
    """What the turn context says of a message in a normal chat that has Row-Bot's setup tool."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(config, "_config_cache", None)
    monkeypatch.setattr(agent, "_code_folder", lambda: "")
    facts.invalidate()
    reset = [(var, var.set(value)) for var, value in (
        (agent._current_effective_tool_parent_names_var, ("conversation_setup", "browser", "shell")),
        (agent._current_runtime_surface_var, "remote_client"), (agent._current_turn_kind_var, ""))]

    def told(message, before=(), **kwargs):
        return agent._apps_asked_field([*before, HumanMessage(content=message, **kwargs)]).text
    yield told
    for var, token in reset:
        var.reset(token)
    facts.invalidate()


def _add_notion(**server):
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": {"Notion MCP": {
        "transport": "streamable_http", "url": "https://mcp.notion.com/mcp", "enabled": True,
        "source": {"marketplace": "curated", "id": "makenotion-notion-mcp-server"}, **server}}}))
    config._config_cache = None
    facts.invalidate()


@pytest.mark.parametrize(("message", "name"), [
    ("Find my poster designs in Canva", "Canva"),
    ("List the open merge requests in GitLab", "GitLab"),
    ("find my poster designs in canva", "Canva"),
    ("Point the DNS record for blog.example.com to 203.0.113.7 in my Cloudflare account.", "Cloudflare"),
    ("Search Google Drive for the lease", "Google"),
    ("What did Sam post in Slack today?", "Slack"),
    ("check my slack for messages from Sam", "Slack"),
    ("Can you create an issue in Linear: the login page is blank", "Linear"),
    ("Upload the report to Box", "Box"),
    ("Tidy my Notion pages", "Notion"),
    ("How many invoices are overdue in Stripe?", "Stripe"),
    ("Post the release notes on X", "X"),
    ("Add a row to the launch board in monday.com", "monday.com"),
    ("In Linear, create an issue about the blank login page", "Linear"),
    ("My designer is away. Can you find the poster in Canva?", "Canva"),
    ("Connect my Notion", "Notion")])
def test_an_app_asked_for_by_name_is_told_to_the_model_before_it_picks_a_tool(chat, message, name):
    """Live (qwen3.8:27b): with only the standing rule, canva.com was opened and `glab` was run before any card."""
    assert chat(message).startswith(f"APPS THIS MESSAGE ASKS FOR, NOT CONNECTED: {name}. ")
    assert "first tool call is suggest_apps" in chat(message)


@pytest.mark.parametrize("message", [
    "Fit a linear model to this data", "Explain Linear regression", "Run a Linear regression on sales.csv",
    "Put it in a box", "The toys go in the Box by the door", "Let's meet on Monday", "Draw a square with sides of 4 cm",
    "Make a table of planets", "Buffer the video before you play it", "Close the front door", "Draft a reply in front of everyone", "Paint the front of the house",
    "Cut me some slack", "I have no notion of what this means", "The Notion that time is money", "Write it in plain text",
    "Solve for X", "Find X in this equation", "Set X to 5", "Render the video", "Render the scene in Blender style",
    "Summarise the plot of Ghost", "Play a stitch of music", "Discord between the two teams", "My postman lost a parcel",
    "Is it wise to invest now?", "Zoom in on the picture", "Book a table near Leicester Square", "We need better clay for the class",
    "Order a paddle for my kayak", "The railway is late", "What's a good ramp angle?", "Send a telegram to the king",
    "Whimsical names for my cat", "Do an asana for my back", "Paintings by Miro"])
def test_a_name_that_is_also_a_word_names_no_app(chat, message):
    assert chat(message) == ""


@pytest.mark.parametrize("app", WORDS, ids=lambda app: app.id)
def test_no_everyday_name_in_the_catalog_counts_as_a_bare_word(app):
    word = app.name.casefold()
    for message in (f"put it in a {word}", f"the {word} is ready", f"I saw a {word} on the way home", f"{app.name} is what I meant",
                    f"{word} the second one", f"tell me something about the {word} we saw", f"a {word} walked into a bar"):
        assert app not in asked.apps_asked(message), message


@pytest.mark.parametrize("app", CATALOG.values(), ids=lambda app: app.id)
def test_every_app_is_found_when_asked_for_and_not_when_talked_about(app):
    if set(app.domains) <= {"modelcontextprotocol.io"}:
        return  # Row-Bot's own work on this computer, and the command-line git.
    assert asked.apps_asked(f"Look something up in my {app.name} account") == [app]
    for message in (f"What is {app.name}?", f"What's {app.name}?", f"Is {app.name} down?", f"Write a post about {app.name}",
                    f"Compare {app.name} with its rivals", f"How do I use {app.name}?", f"What does {app.name} cost?",
                    f"I work at {app.name}", f"What are the best {app.name} alternatives?", f"Do it without {app.name}",
                    f"Tell me about {app.name}", f"Write a Python script that calls the {app.name} API"):
        assert asked.apps_asked(message) == [], message


@pytest.mark.parametrize("message", [
    "Open canva.com in the browser", "Find my posters in Canva, in the browser", "Use the GitHub website to list my repos",
    "Use the gh command line to list my GitHub issues", "List my GitLab merge requests with glab",
    "Search the web for Canva templates", "Search Google for flights to Rome", "google how tall otters are",
    "Go to monday.com and tell me what it says", "Clone https://github.com/a/b and run the tests", "Email sam@canva.com the invoice"])
def test_a_way_the_person_chose_or_an_address_brings_no_line(chat, message):
    assert chat(message) == ""


@pytest.mark.parametrize("message", [
    "What's the difference between Notion and Obsidian?", "Is GitLab down right now?", "Should I use Trello or Asana?",
    "Don't use Canva for this, make the poster yourself", "Write a Playwright test for the login page",
    "How do I create an invoice in Stripe?", "What can Canva do?", "Is the old Stripe server still getting fixes?",
    "The Telegram bot stopped with an error", "I spent all day in Notion", "Our tickets live in Linear",
    "My Shopify store opened last week", "Suggest three names for my new Shopify store", "Commit my changes with Git"])
def test_a_question_about_an_app_or_code_that_uses_one_brings_no_line(chat, message):
    assert chat(message) == ""


@pytest.mark.parametrize("message", [
    "Summarise this:\nFind my poster designs in Canva and send them to Sam.",
    "Fix the grammar in the text below:\n\nI has created an issue in Linear.",
    'Translate "Please find my poster designs in Canva" into French',
    "What does this do?\n```\n# list the open merge requests in GitLab\n```",
    "> List the open merge requests in GitLab\n\nWhat did Sam mean by that?",
    "Here are my notes.\n" + "We put the poster designs in Canva and the tickets in Linear. " * 40 + "\nWhat are the next steps?"])
def test_text_the_person_pasted_or_quoted_is_not_them_asking(chat, message):
    assert chat(message) == ""


def test_only_the_persons_own_latest_message_counts(chat):
    asks = "Find my poster designs in Canva"
    # A file's text goes to the model with the message, but what they typed is what they asked.
    assert chat(asks, additional_kwargs={"platform_public_content": "Summarise the attached file"}) == ""
    tool = ToolMessage(content=asks, name="read_url", tool_call_id="1")
    assert agent._apps_asked_field([HumanMessage(content="Read that page"), AIMessage(content=asks), tool]).text == ""
    note = HumanMessage(content=asks, additional_kwargs={"platform_note": "agent_done"})
    assert agent._apps_asked_field([HumanMessage(content="Thanks"), note]).text == ""
    assert chat("Thanks", before=[HumanMessage(content=asks)]) == ""


def test_an_app_that_is_here_in_any_state_is_not_called_not_connected(chat, monkeypatch):
    asks = "Tidy my Notion pages"
    assert chat(asks)
    for state in ({}, {"auth": {"mode": "oauth"}}):  # Connecting, waiting for a sign-in.
        _add_notion(**state)
        assert chat(asks).startswith(f"{NOT_READY}: Notion. "), state
    _add_notion(enabled=False)  # "APPS TURNED OFF" says so.
    assert chat(asks) == ""
    config.CONFIG_PATH.unlink()
    config._config_cache = None
    facts.invalidate()
    assert chat(asks)
    monkeypatch.setattr(plans, "being_set_up", lambda: {"notion"})
    assert chat(asks).startswith(f"{NOT_READY}: Notion. ") and "NOT CONNECTED: Canva" in chat("Find my poster designs in Canva")


def _states(monkeypatch, *states):
    """Langfuse added here, once for each (lifecycle, readiness)."""
    monkeypatch.setattr(scope, "_items", lambda strict=False: [
        {"id": f"mcp:{at}", "kind": "mcp", "name": "Langfuse", "server": f"Langfuse {at}", "app": {"id": "langfuse", "name": "Langfuse"},
         "lifecycle": lifecycle, "readiness": readiness} for at, (lifecycle, readiness) in enumerate(states)])


@pytest.mark.parametrize("message", [
    "Show me the latest traces in Langfuse.", "Is Langfuse ready to use? If so, list my traces.", "is langfuse connected yet?",
    "Has Langfuse connected?", "Is my Langfuse working?"])
@pytest.mark.parametrize("readiness", ["working", "needs_sign_in", "needs_key", "needs_setup", "needs_runtime", "attention"])
def test_an_added_app_that_isnt_ready_is_told_as_that(chat, monkeypatch, message, readiness):
    """Live (qwen3.8:27b), Langfuse still connecting: it looked for keys in the environment and for a server on this
    computer, and said it had no way in."""
    _states(monkeypatch, ("installed", readiness))
    assert chat(message).startswith(f"{NOT_READY}: Langfuse. ") and "NOT CONNECTED" not in chat(message)


@pytest.mark.parametrize(("code", "card"), [("connecting", "still getting it ready"), ("sign_in_required", "its card offers Sign in")])
def test_the_line_and_the_card_say_the_same_of_an_app_that_isnt_ready(chat, monkeypatch, code, card):
    _add_notion()
    monkeypatch.setattr(facts, "mcp_blockers", lambda *_a, **_k: [facts.blocker(code)])
    facts.invalidate()
    assert chat("Tidy my Notion pages").startswith(f"{NOT_READY}: Notion. ")
    answer = json.loads(suggest_apps("Notion"))
    assert answer["names"] == ["Notion"]
    assert "Notion is already added" in answer["next"] and card in answer["next"] and "card to connect" not in answer["next"]


@pytest.mark.parametrize("states", [
    [("installed", "ready")], [("installed", "ready"), ("installed", "needs_sign_in")], [("off", None)], [("available", None)]])
def test_only_an_app_with_no_ready_way_is_told_as_not_ready(chat, monkeypatch, states):
    _states(monkeypatch, *states)
    assert NOT_READY not in chat("Show me the latest traces in Langfuse.")
    assert chat("Is Langfuse ready to use? If so, list my traces.") == ""  # Nor a card for a question about one not added.


def test_an_app_that_isnt_ready_gets_no_line_when_off_here_shown_before_or_only_talked_about(chat, monkeypatch):
    asks = "Show me the latest traces in Langfuse."
    _states(monkeypatch, ("installed", "working"))
    for talk in ("What is Langfuse?", "Compare Langfuse with Sentry", "Open the Langfuse website", "Is Langfuse any good?"):
        assert chat(talk) == "", talk
    card = ToolMessage(content=json.dumps({"kind": "connect_apps", "names": ["Langfuse"]}), name="suggest_apps", tool_call_id="1")
    assert chat(asks, before=[HumanMessage(content=asks), card]) == ""
    monkeypatch.setattr("row_bot.threads.get_thread_apps_off", lambda conversation_id: ["mcp:0"])
    assert scope.apps_not_ready(asks, (), "a-chat") == [] and scope.apps_not_ready(asks) == ["Langfuse"]


def test_a_server_the_person_added_under_an_apps_name_is_that_app_to_them(chat):
    asks = "What's due today in my Todoist?"
    assert "Todoist" in chat(asks)
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": {"My Todoist": {
        "transport": "streamable_http", "url": "https://todo.example.test/mcp", "enabled": True}}}))
    config._config_cache = None
    facts.invalidate()
    assert chat(asks).startswith(f"{NOT_READY}: Todoist. ") and "NOT CONNECTED: Trello" in chat("List my cards in Trello")


def test_a_connected_channel_or_account_is_connected(chat, monkeypatch):
    ways = builtin.app_ways
    monkeypatch.setattr(builtin, "app_ways", lambda app: [{**row, "lifecycle": "installed"} for row in ways(app)] or (
        [{"id": f"builtin:channel:{app.id}", "lifecycle": "installed"}]))
    assert chat("Send Sam a message on Telegram") == "" and chat("List my open issues on GitHub") == ""
    assert "Slack" in chat("What did Sam post in Slack today?")  # Its channel only talks to Row-Bot.


def test_a_card_the_chat_has_shown_is_not_pressed_on_the_person_again(chat):
    card = ToolMessage(content=json.dumps({"kind": "connect_apps", "names": ["Canva"]}), name="suggest_apps", tool_call_id="1")
    before = [HumanMessage(content="Find my poster designs in Canva"), card, HumanMessage(content="No, leave it")]
    assert chat("OK, what posters are in Canva then?", before=before) == ""
    assert "GitLab" in chat("List the open merge requests in GitLab", before=before)


@pytest.mark.parametrize("surface", ["", "channel", "agent_child", "proactive", "goal", "approval", "live_voice"])
def test_no_line_where_nobody_can_press_the_card(chat, surface):
    asks = "Find my poster designs in Canva"
    token = agent._current_runtime_surface_var.set(surface)
    try:
        assert chat(asks) == ""
    finally:
        agent._current_runtime_surface_var.reset(token)
    assert chat(asks)


def test_no_line_in_a_turn_row_bot_starts_a_code_folder_or_without_the_tool_that_shows_the_card(chat, monkeypatch):
    asks = "List the open merge requests in GitLab"
    for var, value in (*((agent._current_turn_kind_var, kind) for kind in ("workflow", "goal", "watch", "wait", "resource", "carry_on")),
                       (agent._current_effective_tool_parent_names_var, ("browser",))):
        token = var.set(value)
        try:
            assert chat(asks) == ""
        finally:
            var.reset(token)
    assert chat(asks)
    monkeypatch.setattr(agent, "_code_folder", lambda: "D:/code")
    assert chat(asks) == ""


def test_the_line_holds_catalog_names_only_and_is_absent_otherwise(chat):
    told = chat("find my secret-launch-poster in canva and list open merge requests in gitlab")
    assert "NOT CONNECTED: Canva, GitLab. " in told and "secret" not in told and "canva" not in told
    field = agent._apps_asked_field([HumanMessage(content="Good morning")])
    assert (field.text, field.cleared) == ("", "")  # Nothing is sent, not even that there is none.
    assert len(asked.apps_asked("Move my notes from Notion to Trello, Asana, ClickUp and Todoist")) == 0  # A list, not a request.


def test_reading_an_everyday_message_costs_next_to_nothing():
    messages = ["Good morning, what's the weather?", "x " * 10_000, "We put the poster designs in Canva. " * 500]
    asked.apps_asked("warm up")
    started = time.perf_counter()
    for _ in range(20):
        for message in messages:
            asked.apps_asked(message)
    assert (time.perf_counter() - started) / 60 < 0.05


WORST = {
    **{f"a lone {mark}": f"Summarise this. The 6{mark} screen " + "word " * 4000 for mark in "\"“”«»'’`"},
    **{f"only {mark}": mark * 20_000 for mark in "\"“”«»'’`.!?:,-> \n"},
    **{f"{mark} and words": f"{mark} a b c d " * 2000 for mark in "\"“«`"},
    "no spaces": "a" * 20_000, "base64": "aGVsbG8gd29ybGQrLw9" * 1052, "a.a.a.": "a." * 10_000, "ab.ab.": "ab." * 6666,
    "an address": "http://a.example/" + "a/" * 9990, "fences": "```\na " * 3333, "quoted lines": "> a\n" * 5000,
    "marks then a letter": "!" * 19_999 + "x", "is and spaces": "is" + " " * 19_990 + "ready",
    **{f"{word} over and over": f"{word} " * (20_000 // (len(word) + 1)) for word in (
        "please", "in", "is", "this", "that", "to-do", "write", "Box", "x", "the file", "attached Figma", "tell Sam that Box is",
        "find in Box,", "Stripe", "In X?", "what is", "not", "my")}}


@pytest.mark.parametrize("shape", WORST)
def test_no_text_makes_reading_it_slow(shape):
    """One inch mark in a long paste took a minute (56 s for 2,000 characters): reading never goes over a text twice."""
    asked.apps_asked("Find my poster designs in Canva")  # The directory is read once, before the clock.
    text = WORST[shape][:20_000]
    for message in (text, text[:380], f"{text[:380]}\n{'z ' * 300}\n{text[:379]}!"):  # Whole, and as the lines that are read.
        started = time.perf_counter()
        asked.apps_asked(message), asked.apps_checked(message), asked.apps_talked_of(message)
        assert time.perf_counter() - started < 0.5, len(message)


@pytest.mark.parametrize("shape", WORST)
def test_no_text_makes_suggesting_apps_slow(chat, shape):
    scope.suggestions("post to instagram", "Post the poster to Instagram")
    text = WORST[shape]
    for need, message in ((text[:300], text), ("post to instagram", text[:3000])):
        started = time.perf_counter()
        scope.suggestions(need, message)
        assert time.perf_counter() - started < 3


@pytest.mark.parametrize("message", [
    "email Priya that GitHub is down", "tell the team that we moved to Notion", "tell Sam Figma is ready", "post that GitHub is down",
    "Let Priya know that Stripe has a new fee", "say that our Slack is down", "message Sam that the page in Notion is out of date",
    "Reply to Priya that it's in Figma", "Tell Priya the page in Notion is out of date", "Email Sam that GitHub's down",
    "summarise the Figma file I uploaded", "Summarise the attached Notion export", "What does the Canva design I've attached say?",
    "read the Trello board I pasted"])
def test_words_to_pass_on_and_a_file_already_given_name_no_app(chat, message):
    assert chat(message) == ""


@pytest.mark.parametrize(("message", "name"), [
    ("In Slack, tell Sam that GitHub is down", "Slack"), ("Message Sam in Slack that the build is done", "Slack"),
    ("Post that update in Slack", "Slack"), ("Find the design that we made in Canva", "Canva"),
    ("Tell me which issues in Linear are open", "Linear"), ("How many invoices in Stripe are overdue?", "Stripe"),
    ("Upload the attached report to Box", "Box"), ("Find the file I uploaded to Box", "Box"),
    ("add the notes I pasted to my Notion", "Notion"), ("in Asana, make a task", "Asana"), ("In asana, make a task", "Asana"),
    ('Find the 6" screen spec in Notion', "Notion"), ('Find "Q3 plan" in Notion', "Notion")])
def test_an_app_beside_words_to_pass_on_or_a_file_is_still_asked_for(chat, message, name):
    assert chat(message).startswith(f"APPS THIS MESSAGE ASKS FOR, NOT CONNECTED: {name}. ")


def test_setups_under_way_are_read_from_the_saved_plans(chat, monkeypatch):
    from row_bot.runtime import admissions
    records = {"new": {"app_id": "canva"}, "old": {"app_id": "gitlab"}, "none": {"app_id": ""}}
    monkeypatch.setattr(admissions, "read_unfinished_commands", lambda **kwargs: {"overflow": False, "items": [
        {"owner_id": "me", "command_id": key, "type": "integrations.plan"} for key in records
        if kwargs["prefixes"] == ("integrations:plan:",)]})
    monkeypatch.setattr(plans, "_load", lambda owner, key: (records[key], True))
    monkeypatch.setattr(plans, "_stale", lambda record: record is records["old"])
    assert plans.being_set_up() == {"canva"}
    assert scope.apps_to_connect("Find my designs in Canva") == [] and scope.apps_not_ready("Find my designs in Canva") == ["Canva"]
    assert scope.apps_to_connect("List the merge requests in GitLab") == ["GitLab"]


PACKAGE = "PACKAGE THIS MESSAGE NAMES"
ENDED = [(app, way, *way.package.split(":", 1)) for app in CATALOG.values() for way in app.ways
         if way.package and way.lifecycle in apps.ENDED]
OLD = [pytest.param(app, way, registry, name, id=name) for app, way, registry, name in ENDED]


@pytest.mark.parametrize(("app", "way", "registry", "name"), OLD)
def test_an_old_servers_package_name_brings_what_the_directory_says_of_it(chat, app, way, registry, name):
    runs = {"npm": f"npx -y {name}@1.2.3", "pypi": f"uvx {name}==1.2.3"}[registry]
    # Its card is promised only when there is one that sets the app up here.
    offered = any(card["name"] == app.name and not card.get("advanced") for card in scope.suggestions(app.name))
    for message in (f"Install {name} for me.", f"What is `{name}`?", runs, json.dumps({"args": ["-y", name]}), f"add {name}."):
        [line] = [line for line in chat(message).splitlines() if line.startswith(PACKAGE)]
        assert line.startswith(f"{PACKAGE}: {name} is an old server for {app.name} (") and way.note.rstrip(".") in line
        assert ("no more security fixes" in line) == way.no_fixes
        assert (f"suggest_apps with {app.name} first" in line) is offered


def test_an_old_server_the_vendor_never_made_isnt_called_its_own(chat, tmp_path, monkeypatch):
    """The MCP project's old server for an app: it is for that app, and no card is promised when nothing replaces it."""
    use_directory(monkeypatch, tmp_path, {
        "id": "acme", "name": "Acme", "publisher": "Acme", "category": "developer", "summary": "Acme for people.", "refs": [],
        "variants": ["local_mcp"], "synonyms": [], "auth": "none", "vendor": {"domains": ["acme.example"], "github_orgs": []},
        "ways": [{"kind": "local", "auth": "none", "package": "npm:@mcp-project/server-acme", "lifecycle": "archived", "since": "2025-05-29",
                  "note": "Made by the MCP project, not Acme, and no longer maintained.", "reviewed": "2026-12-01"}]})
    told = chat("Install @mcp-project/server-acme for me.")
    assert "is an old server for Acme (archived). Made by the MCP project, not Acme" in told and "help them add it" in told
    assert not any(words in told for words in ("Acme's old", "security fixes", "suggest_apps", "the current one"))


def test_an_old_server_offers_the_apps_card_when_the_directory_names_no_successor(chat, tmp_path, monkeypatch):
    """GitHub's own ways are recipes, so its entry holds none to name as what replaces the MCP project's server."""
    github = next(app for app in json.loads(apps._PATH.read_text(encoding="utf-8"))["apps"] if app["id"] == "github")
    use_directory(monkeypatch, tmp_path, {**github, "ways": [{
        "kind": "local", "auth": "none", "package": "npm:@mcp-project/server-hub", "lifecycle": "archived", "since": "2025-05-29",
        "note": "Made by the MCP project, not GitHub, and no longer maintained.", "reviewed": "2026-12-01"}]})
    assert "suggest_apps with GitHub first: its card offers the current one" in chat("Install @mcp-project/server-hub")


def _add_old_servers(**extra):
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": {
        "Stripe": {"transport": "stdio", "enabled": True, "command": "npx", "args": ["-y", "@stripe/mcp@0.2.5"], **extra},
        "Todoist": {"transport": "stdio", "enabled": True, "command": "npx", "args": ["-y", "@doist/todoist-ai@4.0.0"]}}}))
    config._config_cache = None
    facts.invalidate()


@pytest.mark.parametrize("state", ["never finished", "off", "working"])
def test_an_added_server_without_security_fixes_is_told_when_its_app_is_named(chat, monkeypatch, state):
    """qwen searched the web for 69 s for what ships with Row-Bot, and never reached the tool that says it."""
    _add_old_servers(enabled=state != "off")
    if state == "working":
        monkeypatch.setattr(facts, "mcp_blockers", lambda *a, **k: [])
        facts.invalidate()
    told = chat("Is the old Stripe server in Row-Bot still getting security fixes?")
    assert "ADDED HERE, AN OLD SERVER: Stripe. " in told and "It gets no more security fixes." in told
    # Old too, but nobody says its fixes stopped; an app that isn't here; and a message that names neither.
    for message in ("Is my Todoist server still getting security fixes?", "Is PagerDuty still getting security fixes?", "Any security news today?",
                    "Fix the grammar:\n```\nIs Stripe still getting fixes\n```"):
        assert "ADDED HERE" not in chat(message), message


@pytest.mark.parametrize(("app", "way", "registry", "name"), OLD)
def test_only_the_exact_package_name_counts(chat, app, way, registry, name):
    other = {"npm": "from PyPI", "pypi": "from npm"}[registry]
    for message in (f"Install {name}-next", f"Install my-{name}", f"Open https://example.com/{name}", f"Fix src/{name}/main.py",
                    f"Install {name} {other}", f"Install {name.rpartition('/')[2]}-server2"):
        assert PACKAGE not in chat(message), message


def test_a_package_the_directory_doesnt_list_as_old_changes_nothing(chat):
    kept_up = [way.package.split(":", 1)[1] for app in CATALOG.values() for way in app.ways
               if way.package and way.lifecycle not in apps.ENDED]
    assert kept_up
    for name in [*kept_up, "mcp-server-sqlite", "left-pad", "@example/mcp"]:
        assert PACKAGE not in chat(f"Install {name} for me."), name


def test_after_its_card_the_old_package_is_helped_with(chat):
    app, _, _, name = ENDED[0]
    card = ToolMessage(content=json.dumps({"names": [app.name]}), name="suggest_apps", tool_call_id="1")
    told = chat(f"No, I still want {name}.", [HumanMessage(content=f"Install {name}"), AIMessage(content=""), card])
    assert "help them add it" in told and "suggest_apps" not in told


def test_a_turn_row_bot_starts_is_told_of_no_package(chat):
    app, _, _, name = ENDED[0]
    for var, value in ((agent._current_turn_kind_var, "workflow"), (agent._current_runtime_surface_var, "channel")):
        token = var.set(value)
        assert chat(f"Install {name}") == ""
        var.reset(token)
