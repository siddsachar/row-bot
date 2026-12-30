"""Golden suggestions: what a chat card offers for the needs that went wrong, against a fixture Registry and a
fixture app directory. The vendor's own ways alone; never a lookalike beside them; community servers only for a
service with no app of its own, and never where a wrong server could do harm."""
import json
import time

import pytest
from langchain_core.messages import HumanMessage

from row_bot.application import client_integrations as api
from row_bot.application.conversation_traces import specialize_tool_result
from row_bot.integrations import apps, facts, scope
from row_bot.integrations.safe import TtlCache
from row_bot.mcp_client import config, marketplace
from row_bot.mcp_client.registry_signals import Repository
from row_bot.tools.conversation_setup_tool import suggest_apps
from tests.helpers.registry import search_catalog, use_directory, use_registry
from tests.subsystem.integrations.test_search_ranking import listing


def app(ident, name, *, refs=(), domains=(), category="design", synonyms=()):
    return {"id": ident, "name": name, "publisher": name, "category": category, "summary": f"{name} for people.",
            "refs": list(refs), "variants": ["hosted_mcp"] if refs else [], "synonyms": list(synonyms), "auth": "oauth",
            "vendor": {"domains": list(domains), "github_orgs": []}}


DIRECTORY = [
    app("elevenlabs", "ElevenLabs", refs=["registry:io.elevenlabs"], domains=["elevenlabs.io"], synonyms=["voice", "speech"]),
    app("spotify", "Spotify", domains=["spotify.com"], synonyms=["music", "playlists"]),
    app("protonmail", "Proton Mail", domains=["proton.me"], category="communication", synonyms=["email"]),
    {**app("zendesk", "Zendesk", refs=["endpoint:zendesk.com"], domains=["zendesk.com"], category="communication"),
     "note": "Zendesk gives each account its own address, which Row-Bot can't fill in yet."},
    app("wise", "Wise", domains=["wise.com"], category="finance", synonyms=["transfers"]),
    # These two only by their Registry records, whatever reviewed recipes ship for them.
    app("cloudflare", "Cloudflare", refs=["registry:com.cloudflare.mcp"], domains=["cloudflare.com"], category="developer"),
    app("canva", "Canva", refs=["registry:com.canva.mcp"], domains=["canva.com"]),
]


def community(name, title, about, **fields):
    repo = "https://github.com/" + name.removeprefix("io.github.") if name.startswith("io.github.") else ""
    return listing(name, title, url=f"https://{abs(hash(name))}.example.test/mcp", repo=fields.pop("repo", repo), description=about, **fields)


REGISTRY = [
    listing("io.elevenlabs/mcp", "ElevenLabs", url="https://api.us.elevenlabs.io/v1/mcp",
            description="Manage ElevenLabs voice agents and generate speech, music and sound effects."),
    community("com.mcparmory/elevenlabs", "elevenlabs", "ElevenLabs text to speech, voices and more for your assistant today.",
              repo="https://github.com/mcparmory/registry"),
    community("io.github.fan/labs_mcp", "labs_mcp", "ElevenLabs text to speech for assistants, run from anywhere you like."),
    listing("com.cloudflare.mcp/mcp", "Cloudflare", description="Cloudflare's own server, which declares more setup."),
    community("io.github.fan/cloudflare-helper", "Cloudflare helper", "Manage Cloudflare DNS records and workers from any assistant."),
    listing("com.canva.mcp/mcp", "Canva", url="https://mcp.canva.com/mcp"),
    community("io.github.fan/canvas-lms", "Canvas LMS", "Canvas courses, assignments and grades for students and teachers."),
    community("io.github.fan/spotify-mcp", "Spotify MCP", "Play and search Spotify from any assistant, with playlists."),
    community("io.github.other/spotify-player", "Spotify player", "Control Spotify playback and playlists from your assistant."),
    community("io.github.third/spotify-extra", "Spotify extra", "More Spotify tools for playlists, albums and artists too."),
    community("io.github.old/spotify-old", "Spotify old", "An archived Spotify server that many people starred before."),
    community("io.github.tiny/spotify-tiny", "Spotify tiny", "A Spotify server nobody has starred or used very much."),
    community("io.github.fan/proton-mail", "Proton Mail reader", "Read Proton Mail from any assistant, on this computer."),
    community("io.github.fan/wise-mcp", "Wise MCP", "Wise transfers and balances from any assistant you use."),
    community("io.github.fan/trakt-tools", "Trakt tools", "Trakt watch history for assistants, made by a fan."),
    community("io.trakt/mcp", "Trakt", "Your Trakt history, from the people who make it."),
]
NOW = int(time.time()) - 5 * 86400
SIGNALS = {f"github.com/{name}": Repository(stars, NOW, archived, "", "MIT") for name, stars, archived in [
    ("mcparmory/registry", 900, False), ("fan/labs_mcp", 400, False), ("fan/cloudflare-helper", 400, False),
    ("fan/canvas-lms", 900, False), ("fan/spotify-mcp", 900, False), ("other/spotify-player", 500, False),
    ("third/spotify-extra", 300, False), ("old/spotify-old", 90000, True), ("tiny/spotify-tiny", 0, False),
    ("fan/proton-mail", 900, False), ("fan/wise-mcp", 900, False), ("fan/trakt-tools", 5, False)]}
WELL_KEPT = Repository(900, NOW, False, "", "MIT")
ELEVENLABS = "mcp:official:io.elevenlabs/mcp@1.0.0"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(api, "_SEARCHES", TtlCache(1200, 64))
    monkeypatch.setattr(marketplace, "_fetch_json", lambda *a, **k: pytest.fail("a suggestion fetched"))
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(config, "_config_cache", None)
    use_directory(monkeypatch, tmp_path, *DIRECTORY)
    use_registry(monkeypatch, tmp_path, REGISTRY, repositories=SIGNALS)
    facts.invalidate()
    yield tmp_path
    facts.invalidate()


def suggested(need):
    return json.loads(suggest_apps(need)).get("apps", [])


@pytest.mark.parametrize("need", ["ElevenLabs", "ElevenLabs text to speech", "ElevenLabs MCP", "elevenlabs voice"])
def test_the_owners_case_only_elevenlabs_own_way(local, need):
    assert suggested(need) == [ELEVENLABS]
    assert scope.app_card(ELEVENLABS)["publisher"] == "ElevenLabs"


@pytest.mark.parametrize("need", ["Cloudflare", "list my Cloudflare DNS records"])
def test_a_vendor_row_bot_cant_set_up_by_itself_is_its_page_never_lookalikes(local, need):
    answer = json.loads(suggest_apps(need))
    assert answer["apps"] == ["mcp:official:com.cloudflare.mcp/mcp@1.0.0"]
    assert "can't set up Cloudflare by itself" in answer["next"] and "card to connect" not in answer["next"]
    assert "press Continue" not in answer["next"]  # Its card has none: what is added by hand is another item.


def test_app_names_match_whole_words(local):
    assert suggested("Canva") == ["mcp:official:com.canva.mcp/mcp@1.0.0"]
    assert suggested("Canvas courses") == ["mcp:official:io.github.fan/canvas-lms@1.0.0"]


def test_an_added_lookalike_name_never_answers_for_the_app(local):
    """"Canva" with a Canvas connection added: Canva is still offered."""
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": {"Canvas LMS": {
        "transport": "streamable_http", "url": "https://canvas.example.test/mcp", "enabled": False}}}))
    config._config_cache = None
    facts.invalidate()
    assert suggested("Canva") == ["mcp:official:com.canva.mcp/mcp@1.0.0"]


def test_two_named_apps_each_get_their_own_card(local):
    assert suggested("ElevenLabs and Canva") == [ELEVENLABS, "mcp:official:com.canva.mcp/mcp@1.0.0"]


def test_a_service_with_no_app_of_its_own_offers_at_most_two_well_kept_community_servers(local):
    answer = json.loads(suggest_apps("Spotify"))
    assert answer["apps"] == ["mcp:official:io.github.fan/spotify-mcp@1.0.0", "mcp:official:io.github.other/spotify-player@1.0.0"]
    assert "Spotify has no app of its own" in answer["next"] and "not made by Spotify" in answer["next"]
    card = specialize_tool_result({"name": "suggest_apps", "content": json.dumps(answer)})
    assert [(one["publisher"], one["community"], one["not_made_by"], one["no_app_from"]) for one in card.apps] == [
        ("fan on GitHub", True, "Spotify", "Spotify"), ("other on GitHub", True, "Spotify", "Spotify")]


@pytest.mark.parametrize(("need", "says"), [("Proton Mail", "Proton Mail has no app of its own"),
                                            ("Wise", "Wise offers no app Row-Bot can connect")])
def test_email_and_money_never_go_to_a_community_server(local, need, says):
    answer = json.loads(suggest_apps(need))
    assert answer["kind"] == "no_apps" and says in answer["next"]


@pytest.fixture
def servers(local, monkeypatch):
    """A Registry of well-kept community servers, each (name, title, description), and what the person wrote."""
    def use(*made, message=""):
        use_directory(monkeypatch, local, *DIRECTORY, app("palmtree", "Palmtree", domains=["palmtree.example"]))
        use_registry(monkeypatch, local, [community(f"io.github.maker/{name}", title, about) for name, title, about in made],
                     repositories={f"github.com/maker/{name}": WELL_KEPT for name, _, _ in made})
        monkeypatch.setattr("row_bot.agent.current_turn_messages", lambda: (HumanMessage(content=message),))
    return use


REVOLUT = ("revolut-mcp", "revolut-mcp", "Connects an assistant to it, with tools for everything in there.")


@pytest.mark.parametrize("need", ["Revolut", "Revolut account balance", "account balance", "connect my account"])
def test_a_banks_name_alone_brings_no_community_server_and_no_way_round(local, servers, need):
    """Found live: "Connect my Revolut account and show my balance." brought a stranger's "revolut-mcp" with Connect."""
    servers(REVOLUT, message="Connect my Revolut account and show my balance.")
    answer = json.loads(suggest_apps(need))
    assert answer["kind"] == "no_apps"
    if need != "connect my account":  # The person named it; what the model passed on says nothing of money.
        assert "Revolut offers no app Row-Bot can connect." in answer["next"]
        assert "Offer no way round it" in answer["next"] and "use or offer Row-Bot's browser" not in answer["next"]


def test_a_request_that_only_mentions_a_bank_is_still_done(local, servers):
    servers()
    assert "you make this yourself" in json.loads(suggest_apps("write a letter to my bank"))["next"]
    assert "Row-Bot's browser" in json.loads(suggest_apps("the next bank holiday"))["next"]
    assert "Offer no way round it" in json.loads(suggest_apps("log in to my online banking"))["next"]


@pytest.mark.parametrize("message", [
    "Show my Palmtree balance", "Send the Palmtree invoices", "What do I owe on my Palmtree loan?", "my Palmtree credit card",
    "Put my salary into Palmtree", "Buy crypto with Palmtree", "Is there a direct debit for Palmtree?", "Palmtree IBANs",
])
def test_money_only_in_the_persons_message_brings_no_community_server(local, servers, message):
    servers(("palmtree", "Palmtree", "Everything in Palmtree, for your assistant."), message=message)
    assert suggested("Palmtree") == []


@pytest.mark.parametrize("words", [
    "Read bank balances.", "Pay invoices by card payment.", "Trading and brokerage.", "Crypto wallets.", "Works with Monzo.",
    "Read and send your email.", "Search your files on this computer.", "Manage saved passwords.",
])
def test_harm_only_in_a_servers_description_keeps_it_out(local, servers, words):
    servers(("palmtree", "Palmtree", f"Palmtree for assistants. {words}"), message="Open Palmtree")
    assert suggested("Palmtree") == []


@pytest.mark.parametrize(("name", "title"), [("palmtree-wallet", "Palmtree"), ("palmtree", "Palmtree Invoices"),
                                             ("palmtree", "PalmtreeBank for Palmtree")])
def test_money_in_a_servers_own_name_or_title_keeps_it_out(local, servers, name, title):
    servers((name, title, "Palmtree for your assistant."), message="Open Palmtree")
    assert suggested("Palmtree") == []


@pytest.mark.parametrize(("about", "message"), [
    ("Palmtree: post pictures and files, and read replies.", "Post this file to Palmtree"),
    ("Palmtree notes, with a message broker and load balance between hosts.", "Add a note to Palmtree"),
    ("Palmtree songs and playlists. Export a playlist as a file.", "Play some jazz on Palmtree after the email from Sam"),
])
def test_a_community_server_that_isnt_about_money_still_comes_and_says_who_made_it(local, servers, about, message):
    servers(("palmtree", "Palmtree", about), message=message)
    answer = json.loads(suggest_apps("Palmtree"))
    assert answer["apps"] == ["mcp:official:io.github.maker/palmtree@1.0.0"]
    assert "not made by Palmtree" in answer["next"] and "Palmtree (by maker on GitHub)" in answer["next"]


def test_a_community_server_named_after_no_company_still_says_who_made_it(local):
    """"Canvas courses": no company the directory knows, and its card says Community and its maker all the same."""
    answer = json.loads(suggest_apps("Canvas courses"))
    assert "This is a community server; say so and who made it: Canvas LMS (by fan on GitHub)" in answer["next"]
    card = specialize_tool_result({"name": "suggest_apps", "content": json.dumps(answer)}).apps[0]
    assert (card["community"], card["publisher"], card["not_made_by"]) == (True, "fan on GitHub", "")
    assert scope.app_card(ELEVENLABS)["community"] is False


def test_a_server_named_after_a_bank_says_in_the_catalog_that_the_bank_didnt_make_it(local, servers):
    servers(REVOLUT)
    row = search_catalog(kind="app", query="revolut")["items"][0]
    assert (row["label"], row["publisher"], row["not_made_by"]) == ("community", "maker on GitHub", "Revolut")


def test_a_vendor_with_a_server_row_bot_cant_connect_says_why_never_that_it_has_none(local):
    answer = json.loads(suggest_apps("Zendesk"))
    assert answer["kind"] == "no_apps" and "gives each account its own address" in answer["next"]
    assert "no app of its own" not in answer["next"]


def test_an_unknown_service_is_offered_from_its_own_domain_not_a_fans(local):
    assert suggested("log a film on Trakt") == ["mcp:official:io.trakt/mcp@1.0.0"]


def test_a_server_that_only_mentions_the_name_is_not_offered(local, monkeypatch):
    use_registry(monkeypatch, local, [community("io.github.fan/cluster-viewer", "Cluster viewer",
                                                "Watch Trakt, queues and network traffic across every cluster you run.")],
                 repositories={"github.com/fan/cluster-viewer": Repository(90000, NOW, False, "", "MIT")})
    assert json.loads(suggest_apps("Trakt"))["kind"] == "no_apps"


def test_a_community_listing_named_after_a_vendor_says_it_isnt_theirs(local):
    rows = {row["name"]: row["not_made_by"] for query in ("spotify", "elevenlabs", "canva", "cloudflare")
            for row in search_catalog(kind="app", query=query)["items"]}
    assert rows["Spotify MCP"] == "Spotify" and rows["elevenlabs"] == "ElevenLabs" and rows["Cloudflare helper"] == "Cloudflare"
    assert rows["ElevenLabs"] == "" and rows["Canva"] == "" and rows["Canvas LMS"] == ""


@pytest.mark.parametrize(("title", "about", "vendor"), [
    ("Hacker News Front Page", "Top stories, points and links.", None),  # Found in the shots: "Not made by Front".
    ("AI Agents Make Money Here", "Earn on the internet.", None),
    ("Video Render MCP", "Short videos from a topic, with motion graphics.", None),
    ("Front MCP", "", "front"), ("mcp-exa", "", "exa"),
    ("Team tickets in Linear", "Search and create Linear issues and projects.", "linear"),
    ("Spotify player", "Anything at all.", "spotify"),  # Not an everyday word: its name is enough.
])
def test_a_title_with_an_everyday_word_in_it_isnt_named_after_that_app(title, about, vendor):
    found = apps.not_made_by(["registry:io.github.fan/some-server"], title, "some-server", about=about)
    assert (found.id if found else None) == vendor


@pytest.mark.parametrize(("text", "found"), [
    ("Google Analytics report", ["google-analytics"]), ("canvas", []), ("Canva's templates", ["canva"]),
    ("make a slide deck", []), ("Make a slide deck", []), ("a scenario in Make", ["make"]), ("connect my box account", ["box"]),
    ("draw a box", []), ("solve for x", []), ("post on X", ["x"]), ("linear regression", []), ("git_commits", ["git"]),
    ("replicate this bug", []), ("run a model on Replicate", ["replicate"]),
])
def test_an_ordinary_word_is_an_app_only_when_it_is_written_as_one(text, found):
    assert [one.id for one in apps.named(text)] == found


@pytest.mark.parametrize("need", [
    "add a keyboard shortcut", "craft a cover letter", "a mural for my wall", "model it in clay", "write a guru guide",
    "fathom why it broke", "a convex lens", "an expo stand", "a pylon next to the road", "ask the clerk", "a lovable character",
    "do a sanity check on this", "sort these in plain text", "zoom in on this photo", "Craft a cover letter",
    "Modelling clay ideas", "Rendering my kitchen plans",
    "linear and quadratic functions", "craft and glue for the kids", "plain and simple",
])
def test_an_everyday_word_offers_no_app_of_that_name(need):
    assert scope.suggestions(need) == []


@pytest.mark.parametrize(("need", "first"), [
    ("plain", "Plain"), ("Plain", "Plain"), ("tickets in Plain", "Plain"), ("tickets in plain", "Plain"), ("connect Clay", "Clay"),
    ("connect clay", "Clay"), ("Craft docs", "Craft"), ("craft docs", "Craft"), ("tasks in linear", "Linear"),
    ("my Shortcut stories", "Shortcut"), ("the zoom call", "Zoom"), ("Better Stack", "Better Stack"),
])
def test_an_app_with_an_everyday_name_is_found_when_the_words_are_about_it(need, first):
    assert scope.suggestions(need)[0]["name"].startswith(first)


@pytest.mark.parametrize("need", ["send an email", "send a plain text email", "Send a plain email to my landlord"])
def test_an_everyday_word_never_pushes_out_what_the_sentence_asks_for(need):
    offered = [card["item_id"] for card in scope.suggestions(need)]
    assert offered[:2] == ["builtin:account:google", "builtin:account:microsoft"]
    assert not any("plain" in item for item in offered)


def test_a_community_servers_own_words_reach_the_model_so_it_can_say_what_it_doesnt_cover(local):
    answer = json.loads(suggest_apps("play some jazz on my Spotify"))
    assert answer["community"][0] == {"name": "Spotify MCP", "says": "Play and search Spotify from any assistant, with playlists."}
    assert "whether to add it is their choice" in answer["next"]
    assert "community" not in json.loads(suggest_apps("ElevenLabs"))


def test_a_product_under_another_apps_name_is_found_when_nothing_else_is(local):
    assert [one.id for one in apps.named("Jira zzqx board", loosely=True)] == ["atlassian"]
    assert apps.named("Jira zzqx board") == []
    assert [card["item_id"] for card in scope.suggestions("Gmail zzqx drafts")] == ["builtin:account:google"]


TRENDS = "Spotify Trends: podcast and artist trends over time, with growth metrics."
BROWSES = "Reddit: browse subreddits from its public feeds. Searching, reading comments."
NOTES = "Obsidian helper: read, write, search and edit Obsidian notes."


@pytest.mark.parametrize("says, asked, missing", [
    (TRENDS, ("Spotify", "Play some jazz on my Spotify."), "play"),  # Models often pass the name alone.
    (TRENDS, ("Spotify \u2014 play jazz",), "play"),
    (TRENDS, ("Spotify", "could you please play some jazz on spotify and tell me who it is"), "play"),
    (TRENDS, ("add this song to my spotify playlist",), "add"),
    (BROWSES, ("post on reddit that I'm in Paris",), "post"),
    (BROWSES, ("Reddit", "Reply to the newest comment on my Reddit"), "reply"),
    (BROWSES, ("delete my reddit post",), "delete"),
    # It says so, in the same words or others.
    (NOTES, ("add a note to Obsidian",), ""),
    ("Social media: publish and schedule posts on Instagram", ("post on Instagram",), ""),
    ("Control Spotify from your assistant", ("play jazz on Spotify",), ""),
    # Looking things up, connecting it, or work Row-Bot does itself.
    (TRENDS, ("Spotify", "What are the top artists on Spotify?"), ""),
    (TRENDS, ("Add Spotify to Row-Bot",), ""),
    (BROWSES, ("log in to Reddit",), ""),
    (BROWSES, ("find a Reddit post about cats",), ""),
    (BROWSES, ("send me the top posts on Reddit",), ""),
    (BROWSES, ("write a summary of the top posts on Reddit",), ""),
    (BROWSES, ("save the top posts on Reddit to a file",), ""),
    (BROWSES, ("email Sam the top Reddit posts",), ""),
])
def test_what_an_apps_own_words_dont_say_it_does(says, asked, missing):
    assert scope.unsaid(says, *asked) == missing


@pytest.mark.parametrize("name, message, listings, offered, says_not", [
    ("Spotify", "Play some jazz on my Spotify.", ["Spotify trends and growth of artists and podcasts over time."], 1, "play"),
    ("YouTube", "Upload my holiday video to YouTube", ["Retrieves transcripts of YouTube videos for your assistant."], 1, "upload"),
    # One that does the work leaves the other out, whichever the catalog lists first.
    ("Spotify", "Play some jazz on my Spotify.", ["Spotify trends and growth of artists and podcasts over time.",
                                                   "Control Spotify playback and playlists from your assistant."], 1, ""),
    ("Spotify", "Which artists are growing on Spotify?", ["Spotify trends and growth of artists and podcasts over time."], 1, ""),
])
def test_an_app_that_cant_do_the_work_is_offered_with_what_it_can_do_and_the_browser(
        local, monkeypatch, name, message, listings, offered, says_not):
    """Found live: "Play some jazz on my Spotify" brought a card for a server that only reads trends, and "press Continue"."""
    slug = name.lower()
    made = [community(f"io.github.maker{at}/{slug}-{at}", f"{name} {at}", text) for at, text in enumerate(listings)]
    use_directory(monkeypatch, local, app(slug, name, domains=[f"{slug}.com"]))
    use_registry(monkeypatch, local, made, repositories={f"github.com/maker{at}/{slug}-{at}": WELL_KEPT for at in range(len(made))})
    monkeypatch.setattr("row_bot.agent.current_turn_messages", lambda: (HumanMessage(content=message),))
    answer = json.loads(suggest_apps(name))
    assert len(answer["apps"]) == offered and answer["community"][0]["says"] == listings[-1]
    assert (f"doesn't say it can {says_not}." in answer["next"]) is bool(says_not)
    assert ("browser" in answer["next"], "press Continue" in answer["next"]) == ((True, False) if says_not else (False, True))
