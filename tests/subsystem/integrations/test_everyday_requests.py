"""What people ask for in their own words, against the shipped directory: the apps each request should bring and,
where a wrong one is tempting, the apps it should not. A request matches an app's ``jobs`` in apps.json, so a new app
is found by the jobs it lists; nothing here is a list the matching reads."""
import json

import pytest

from row_bot.integrations import apps, facts, scope
from row_bot.mcp_client import config
from row_bot.tools.conversation_setup_tool import suggest_apps
from tests.helpers.registry import use_directory, use_registry
from tests.subsystem.integrations.test_search_ranking import listing

EMAIL = "google outlook"
# The request, the apps it must bring, and any it must not.
REQUESTS = [
    # Calendar
    ("read my calendar", EMAIL, ""),
    ("what's on my calendar tomorrow", EMAIL, ""),
    ("add an event to my calendar", EMAIL, ""),
    ("put dentist on Friday at 3 in my calendar", EMAIL, ""),
    ("schedule a call for monday morning", EMAIL, "monday vapi telnyx"),
    ("book a meeting with Sam next week", EMAIL, ""),
    ("cancel my 3pm meeting", EMAIL, ""),
    ("move my dentist appointment to Thursday", EMAIL, ""),
    ("when is my next meeting", EMAIL, "fireflies"),
    ("am I free on Friday afternoon", "google", ""),
    ("schedule a zoom meeting", "zoom", ""),
    # Email
    ("check my email", EMAIL, "mailchimp"),
    ("reply to an email", EMAIL, "resend"),
    ("email Sam the invoice", EMAIL, "stripe"),
    ("send an email to my landlord", EMAIL, "resend"),
    ("write an email to HR about my holiday", EMAIL, ""),
    ("any unread emails from the bank", EMAIL, "mercury"),
    ("summarise my inbox", EMAIL, "front"),
    # Files, documents and sheets
    ("find a file in my drive", "google", "box dropbox"),
    ("find the contract in my drive", "google", "docusign"),
    ("find a file in onedrive", "microsoft-365", "google"),
    ("share a file with Sam", "dropbox", ""),
    ("upload the report to box", "box", "google"),
    ("make a spreadsheet", "google", "coda"),
    ("add a row to my budget spreadsheet", "google", "ramp"),
    # Lists, tasks and notes
    ("my todo list for monday", "todoist", "monday"),
    ("add milk to my shopping list", "todoist", "shopify"),
    ("what do I need to do today", "todoist", ""),
    ("tick off buy stamps on my to-do list", "todoist", ""),
    ("create a task", "asana todoist", ""),
    ("add a task to call the plumber", "todoist", "google vapi"),
    ("move a card to another list", "trello", ""),
    ("search my notes", "notion", ""),
    ("make a note about the boiler", "evernote", ""),
    ("save this link for later", "raindrop-io", ""),
    # Messages and meetings
    ("send a message to my team", "slack", "zoom telegram"),
    ("post an update in our team chat", "slack", "x"),
    ("catch me up on the team channel", "slack", "youtube"),
    ("message Sam on slack", "slack", "telegram"),
    ("summarise my meetings", "otter", "google pagerduty"),
    ("get the action items from yesterday's call", "fireflies", "vapi"),
    ("find the recording of monday's meeting", "zoom", "monday"),
    ("share it on zoom", "zoom", ""),
    ("post a tweet", "x", ""),
    ("post on x", "x", "basecamp"),
    # Customers and work
    ("look up a customer", "stripe", ""),
    ("add a contact to my crm", "pipedrive", ""),
    ("update the deal with Acme", "hubspot", ""),
    ("draft a newsletter", "mailchimp", ""),
    ("create a survey for my customers", "typeform", ""),
    ("make a sign-up form", "jotform", ""),
    ("find open tickets", "freshdesk", ""),
    # Money
    ("create an invoice for a client", "stripe paypal", ""),
    ("refund a payment", "stripe", ""),
    ("check my business account balance", "mercury", ""),
    ("create a payment", "stripe", ""),
    ("get a stock quote for Apple", "alpha-vantage", ""),
    # Design and websites
    ("make an instagram post", "canva", "wordpress-com"),
    ("draw a flowchart of our sign-up", "whimsical", ""),
    ("make a mind map", "whimsical", ""),
    ("put sticky notes on our whiteboard", "miro", ""),
    ("read this text out loud", "elevenlabs", ""),
    ("turn this text into speech", "elevenlabs", ""),
    ("make a voiceover for my video", "elevenlabs", ""),
    ("transcribe this recording", "elevenlabs", ""),
    ("publish a post on my blog", "wordpress-com", "x"),
    ("update my website", "webflow", ""),
    # Developers and data
    ("review my pull request", "github", ""),
    ("why did the build fail", "circleci", "expo"),
    ("write a commit message", "git", "slack"), ("find a feature flag", "launchdarkly", ""),
    ("check my latest deployment", "vercel", ""),
    ("run a sql query on our database", "supabase", ""),
    ("how many visitors did my website have last week", "google-analytics", ""),
    ("who is on call", "pagerduty", "google"),
    ("scrape a web page", "firecrawl", ""),
    ("solve an equation", "wolfram-alpha", ""),
    ("report a bug", "linear", ""), ("find a vulnerability in my code", "snyk", "circleci"),
    # People, travel and studies
    ("request time off", "bamboohr deel rippling", ""),
    ("find candidates for the sales role", "ashby greenhouse", ""),
    ("add a note to a candidate", "ashby", "craft"),
    ("find a hotel in Rome", "expedia", ""),
    ("find me a flight to Rome", "expedia", ""),
    ("find research papers on sleep", "consensus semantic-scholar", ""),
    ("search our company documents", "glean", "google"),
    # Accounts, sales and media
    ("record a payment from Acme in my books", "xero", "stripe adyen"),
    ("check my profit for March", "xero", ""),
    ("get a bitcoin price", "coingecko coinmarketcap", ""),
    ("find a sales call with Acme", "gong", "vapi"),
    ("remove filler words from my podcast", "descript", ""),
    ("make a video clip from this script", "runway", ""),
    ("draft a blog post about dogs", "ghost wordpress-com", ""),
    ("add a page to my website", "framer", ""),
    ("look up a customer's invoices", "chargebee", ""),
    ("check campaign performance", "meta-ads", "strava"),
    # Told by name, however it is typed
    ("connect my box account", "box", ""),
    ("trello cards", "trello", ""),
    ("my linear issues", "linear", ""),
]
# An app named by an everyday word, in small letters: it answers alone when the request speaks of what it does.
SMALL_LETTERS = [
    ("check a failed run in dbt", "dbt"), ("check my dbt models", "dbt"), ("trace lineage in dbt", "dbt"), ("candidates in greenhouse", "greenhouse"),
    ("payments in mollie", "mollie"), ("campaigns in braze", "braze"), ("find a workbook in tableau", "tableau"),
    ("file a bug in linear", "linear"), ("list my linear issues", "linear"), ("search box for the contract document", "box"),
    ("put the files in box", "box"), ("refund a payment in stripe", "stripe"), ("search stripe for failed payments", "stripe"),
    ("list today's orders in square", "square"), ("check mercury for last week's transactions", "mercury"),
    ("deploy my app on railway", "railway"), ("check the logs on render", "render"), ("query traces in honeycomb", "honeycomb"),
    ("create a database branch in neon", "neon"), ("publish a document in sanity", "sanity"),
    ("draw a flowchart in whimsical", "whimsical"), ("add sticky notes in mural", "mural"), ("add a note in craft", "craft"),
    ("update a card in guru", "guru"), ("find the transcript in fathom", "fathom"), ("find a story in shortcut", "shortcut"),
    ("enrich these contacts in clay", "clay"), ("triage the new tickets in plain", "plain"),
    ("search the shared inbox in front", "front"), ("search transactions on ramp", "ramp"),
]
# The same words, said of the everyday thing.
EVERYDAY_WORDS = [
    "find clay for the pottery class", "model it in clay", "find my box of chocolates", "upload a photo of the box",
    "check my linear algebra homework", "update my linear equations", "find the square root", "book a table at the square",
    "check the railway timetable", "render the image", "build a ramp", "take a shortcut", "find a shortcut to work",
    "open the front door", "draft a reply in front of everyone", "reply in plain text", "explain it in plain words",
    "plan the craft fair", "craft a message to Sam", "can't fathom why", "find a stripe pattern", "measure mercury in fish",
    "a sanity check", "order some honeycomb", "write a whimsical poem", "paint a mural on the wall",
]
# Nothing fits: no app does it, it is Row-Bot's own work, or an everyday word only looks like one.
NOTHING = [
    "check the time", "check my performance", "check my backups", "find my profile", "trace my lineage",
    "summarize this training", "check my credits", "find candidates in the election", "find me a job",
    "write a product description", "add a page to my report",
    "create a chart of my weight", "look up an author I like", "summarize this case", "a dbt worksheet for therapy",
    "send money to my mum", "connect my bank account", "text my brother", "play some jazz", "book a table for two",
    "order a taxi", "find a ticket to Paris", "tickets for the concert", "track my run", "update my cv", "sell my car",
    "find a card for our anniversary", "make a card for mum's birthday", "create an app for my bakery",
    "fix the table in my kitchen", "remind me to call mum at 6", "set an alarm for 7", "what is the price of bitcoin",
    "check the weather", "translate this to French", "summarise this article", "draft a reply to this letter",
    "post the letter to grandma", "plan a trip to Lisbon", "find a model for my dress", "put the toys in a box",
    "make a payment plan for my debts", "record a payment reminder", "make a meeting agenda", "book a meeting room",
    "find my keys", "find my car keys", "find a job", "find a recipe", "read me a story", "find my flag", "track my order", "check the score",
    "write a macro", "make a card", "send a payment link to a customer", "add a note to this chat", "change the table booking to 8pm", "write a stripe pattern",
]
MADE_HERE = ["make a presentation", "make me a slide deck for monday", "design a poster", "make a logo",
             "write a document about dogs", "write a story for my daughter", "create an image of a cat"]


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    """A Registry with one record from each app that has any: the real one takes too long to index here."""
    folder = tmp_path_factory.mktemp("everyday")
    owners = {app.id: ref.removeprefix("registry:") for app in apps.catalog()[0].values()
              for ref in app.refs if ref.startswith("registry:")}
    records = [listing(owner if "/" in owner else owner + "/mcp", apps.catalog()[0][ident].name, description="Fixture",
                       url=f"https://{ident}.example.test/mcp") for ident, owner in owners.items()]
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ROW_BOT_DATA_DIR", str(folder))
        use_registry(patch, folder, records)
    return folder


@pytest.fixture(autouse=True)
def nothing_added(registry, tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(registry))
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(config, "_config_cache", None)
    facts.invalidate()
    yield
    facts.invalidate()


def offered(need: str) -> list[str]:
    """The names a card would show, as the directory writes them."""
    return [card["name"].removesuffix(" channel") for card in scope.suggestions(need)]


def names(ids: str) -> set[str]:
    return {apps.catalog()[0][ident].name for ident in ids.split()}


@pytest.mark.parametrize(("need", "wanted", "wrong"), REQUESTS, ids=[need for need, _, _ in REQUESTS])
def test_an_everyday_request_brings_the_apps_that_do_it(need, wanted, wrong):
    found = set(offered(need))
    assert names(wanted) <= found and not names(wrong) & found, found


@pytest.mark.parametrize("need", ["upload the report to box", "share it on zoom", "message Sam on slack", "post on x"])
def test_a_name_in_small_letters_after_what_the_app_does_answers_alone(need):
    assert len(set(offered(need))) == 1


@pytest.mark.parametrize(("need", "ident"), SMALL_LETTERS, ids=[need for need, _ in SMALL_LETTERS])
def test_an_app_with_an_everyday_name_is_known_in_small_letters_by_what_it_does(need, ident):
    assert set(offered(need)) == names(ident)


@pytest.mark.parametrize("need", EVERYDAY_WORDS)
def test_the_same_word_of_an_everyday_thing_names_no_app(need):
    assert not {app.name for app in apps.named(need, loosely=True)} | set(offered(need)) & {
        app.name for app in apps.catalog()[0].values() if app.ordinary_name}


def test_a_word_of_an_apps_name_can_be_the_thing_itself(tmp_path, monkeypatch):
    """Meta Ads pauses an ad, and a payment link is not just a payment."""
    ads = {"id": "ads", "name": "Fixture Ads", "publisher": "Fixture", "category": "productivity", "summary": "Your ads.",
           "synonyms": [], "jobs": ["pause an ad", "create a payment link", "make a song"], "example_prompts": ["Pause the spring ad"]}
    use_directory(monkeypatch, tmp_path, ads)
    assert "ads" in [app.id for app in apps.doing("pause my ad")]
    assert "ads" in [app.id for app in apps.doing("create a payment link")]
    assert "ads" not in [app.id for app in apps.doing("create a payment")]
    assert "ads" in [app.id for app in apps.doing("make a music track for my video")]  # Two words for one thing.


@pytest.mark.parametrize(("british", "american"), [
    ("summarise my inbox", "summarize my inbox"), ("analyse a funnel", "analyze a funnel"), ("organise a folder", "organize a folder")])
def test_both_spellings_ask_for_the_same(british, american):
    assert offered(british) == offered(american) != []


@pytest.mark.parametrize("need", NOTHING)
def test_a_request_no_app_does_brings_none(need):
    assert offered(need) == []


def test_one_everyday_word_in_a_vendors_listing_is_not_enough(tmp_path, monkeypatch):
    """Found on the real index: "find a job" offered CircleCI, whose listing speaks of failed jobs."""
    use_registry(monkeypatch, tmp_path, [listing("com.circleci/mcp", "CircleCI", url="https://mcp.circleci.com/mcp",
                                                 description="Read the logs of a failed job.")])
    assert offered("find a job") == []
    assert offered("logs of a failed job") == ["CircleCI"]  # What the listing says, asked for in full.


@pytest.mark.parametrize("need", MADE_HERE)
def test_what_row_bot_makes_itself_needs_no_app_unless_one_is_named(need):
    answer = json.loads(suggest_apps(need))
    assert answer["kind"] == "no_apps" and "make this yourself" in answer["next"]
    assert offered(need + " in Canva") == ["Canva"]


def test_an_app_already_added_answers_alone_for_what_it_does(monkeypatch):
    """Todoist added: the shopping list goes there, with no card to connect it again or TickTick beside it."""
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": {"Todoist": {
        "transport": "streamable_http", "url": "https://ai.todoist.net/mcp", "enabled": False,
        "source": {"marketplace": "curated", "id": "todoist-mcp"}}}}), encoding="utf-8")
    config._config_cache = None
    facts.invalidate()
    added = next(row for row in facts.inventory()[0] if row["name"] == "Todoist")
    assert [card["item_id"] for card in scope.suggestions("add milk to my shopping list")] == [added["id"]]
