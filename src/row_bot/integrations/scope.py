"""Which apps a chat turn may use, and which app a tool belongs to.

The agent profile's tool rules are the ceiling. A chat's switches and the apps or
skills a message mentions only narrow what is left: an app that is off, not set
up, or outside the profile never gains a tool here, and a mention of one is
ignored. Nothing here changes approvals, which still apply when a tool runs.
"""
from __future__ import annotations

import json
import re
import time
from typing import TYPE_CHECKING, Any

from row_bot.integrations import facts, money

if TYPE_CHECKING:
    from collections.abc import Iterable
    from row_bot.integrations.apps import App

MAX_FOCUS = 8


def _mcp_items(strict: bool = False) -> list[dict]:
    """Connections (standalone or in a package) with the server their chat tools come from. ``strict``:
    refuse when a source could not be read, rather than leave its apps out of the answer."""
    rows, errors = facts.inventory()
    if strict and any(error.get("source") != "skills" for error in errors):
        raise RuntimeError("apps_unreadable")
    return [item for row in rows for item in (row, *row["children"]) if item["kind"] == "mcp" and item.get("server")]


def _items(strict: bool = False) -> list[dict]:
    """Every app a chat could use: connections, and Row-Bot's built-in ways that bring chat tools
    (Google's Gmail and Calendar, X, web search)."""
    from row_bot.integrations import builtin
    return _mcp_items(strict) + [row for row in builtin.rows() if row.get("tools")]


def _allowed(item: dict, allow: list[str] | tuple[str, ...] | None) -> bool:
    """Whether the agent profile's tool rules let this app's tools in at all (the ceiling)."""
    if allow is None:
        return True
    if item["kind"] == "builtin":
        return any(tool in allow for tool in item.get("tools") or [])
    from row_bot.mcp_client.safety import sanitize_name_component
    prefix = f"mcp_{sanitize_name_component(item['server'])}_"
    package = (item.get("parent_id") or "").removeprefix("plugin:")
    return "mcp" in allow or bool(package and package in allow) or any(name.startswith(prefix) for name in allow)


def _profile(conversation_id: str) -> dict | None:
    """The chat's agent profile as a turn would freeze it: {} when it names none, None when the one it
    names is gone or switched off (a turn is refused then)."""
    from row_bot.threads import get_thread_composer_context
    try:
        context = get_thread_composer_context(conversation_id)
    except ValueError:
        return {}
    reference = context["agent_profile_id"] or context["agent_profile_slug"]
    if not reference:
        return {}
    from row_bot.agent_profiles import get_agent_profile
    return get_agent_profile(reference, enabled_only=True) or None


def _name(item: dict) -> str:
    return (item.get("app") or {}).get("name") or item["name"]


def _shown(items: list[dict]) -> list[str]:
    """How the composer names each app: its app's name, or "App (connection)" when two share one."""
    names = [_name(item) for item in items]
    # A connection added by link may carry its server's own name: its address tells it from another.
    kept = [item["name"] if item.get("app") or item.get("parent_id") else item.get("server") or item["name"] for item in items]
    return [(name if names.count(name) == 1 else f"{name} ({own})")[:128] for name, own in zip(names, kept)]


def _not_in_chats(row: dict) -> str:
    """Why a ready built-in way has no switch in a chat: it brings no chat tools."""
    if row["owner_ref"].startswith("channel:"):
        return f"Lets you talk to Row-Bot from {_name(row)}; nothing to switch in a chat."
    return "Used by skills and Developer, not by chat tools."


def _needs_you(item: dict) -> str:
    """Why an added app that needs attention can't be used in chats now, or "" for one that can or is only starting."""
    if item["lifecycle"] != "installed" or item["readiness"] not in {"attention", "needs_sign_in"}:
        return ""
    return next((b["message"] for b in item["blockers"] if b["severity"] == "blocking" and b["message"]),
                "It needs attention in Apps.")


def chat_apps(conversation_id: str) -> list[dict]:
    """Every ready app, as Your apps lists them, for the composer: on unless switched off here, and
    unavailable (with why) when the app needs attention, so it never just disappears (B349). Built-in
    ways without chat tools (the GitHub account, channels) are listed without a switch, saying why."""
    from row_bot.integrations import builtin
    from row_bot.threads import get_thread_apps_off
    off = set(get_thread_apps_off(conversation_id))
    listed = [item for item in _items() if item["lifecycle"] == "installed" and item["readiness"] == "ready"
              or _needs_you(item)]
    found = []
    for item, name in zip(listed, _shown(listed)):
        attention = _needs_you(item)
        found.append({"item_id": item["id"], "app_id": (item.get("app") or {}).get("id", ""),
                      "name": name, "icon": item["icon"], "on": item["id"] not in off, "available": not attention,
                      "switchable": True, "reason": attention})
    for row in builtin.rows():
        if not row.get("tools") and row["lifecycle"] == "installed" and row["readiness"] == "ready":
            found.append({"item_id": row["id"], "app_id": (row.get("app") or {}).get("id", ""), "name": row["name"][:128],
                          "icon": row["icon"], "on": True, "available": True, "switchable": False,
                          "reason": _not_in_chats(row)})
    return sorted(found, key=lambda app: (not app["switchable"], app["name"].casefold(), app["item_id"]))[:64]


def turned_off() -> list[str]:
    """The apps added here but turned off everywhere, by name: a mention of one is ignored, and its card turns it on."""
    return [_name(item) for item in _items() if item["lifecycle"] == "off"][:8]


def awaiting_account() -> set[str]:
    """The built-in tools whose account isn't set up here (Gmail without a Google account): switching one on
    does nothing, so they are an app to connect, not a tool that is off."""
    from row_bot.integrations import builtin
    return {tool for row in builtin.rows() if row["id"].startswith("builtin:account:") and row["lifecycle"] == "available"
            for tool in row.get("tools") or ()}


def apps_to_connect(message: str, messages: Iterable[Any] = ()) -> list[str]:
    """The apps a person's message asks to work in that Row-Bot could connect, by name. Not one that is here in any
    state (turned off, or ``apps_not_ready``), nor one whose card this chat has shown before and the person left."""
    from row_bot.integrations import apps, builtin, plans
    from row_bot.integrations.asked import apps_asked
    called = [app for app in apps_asked(message) if app.refs and not app.note]
    if not called:
        return []
    added = [item for item in _items() if item["lifecycle"] != "available"]
    here = {(item.get("app") or {}).get("id") for item in added}
    here |= {app.id for item in added for app, _ in apps.names_in(_name(item))}  # The person's own "Todoist" server.
    for app in called:  # Signed in to GitHub here; a channel only when the app is nothing else (Telegram, not Slack).
        channel_only = all(ref.startswith("channel:") for ref in app.refs)
        if any(row["lifecycle"] != "available" and (channel_only or not row["id"].startswith("builtin:channel:"))
               for row in builtin.app_ways(app)):
            here.add(app.id)
    shown = _cards_shown(messages)
    waiting = [app for app in called if app.id not in here and app.name not in shown]
    setting_up = plans.being_set_up() if waiting else set()
    return [app.name for app in waiting if app.id not in setting_up]


def apps_not_ready(message: str, messages: Iterable[Any] = (), conversation_id: str = "") -> list[str]:
    """The apps a person's message asks for, or asks about being ready, that are added or being set up here but can't
    be used yet (connecting, signed out, a key missing), by name. Not one with another way that is ready, one switched
    off (its own line says so), or one whose card this chat has shown."""
    from row_bot.integrations import apps, plans
    from row_bot.integrations.asked import apps_asked, apps_checked
    from row_bot.threads import get_thread_apps_off
    called = {app.id: app for app in [*apps_asked(message), *apps_checked(message)] if app.refs and not app.note}
    if not called:
        return []
    off = set(get_thread_apps_off(conversation_id)) if conversation_id else set()
    states: dict[str, set[str]] = {}
    for item in _items():
        if item["lifecycle"] == "available":
            continue
        state = "off" if item["lifecycle"] != "installed" or item["id"] in off else item["readiness"]
        for ident in {(item.get("app") or {}).get("id"), *(app.id for app, _ in apps.names_in(_name(item)))} & set(called):
            states.setdefault(ident, set()).add(state)
    waiting = {ident for ident, found in states.items() if not found & {"ready", "off"}}
    shown = _cards_shown(messages)
    waiting |= plans.being_set_up() & (set(called) - set(states))
    return [app.name for app in called.values() if app.id in waiting and app.name not in shown]


def packages_ended(message: str, messages: Iterable[Any] = ()) -> list[str]:
    """What the directory says of each ended package a person's message names, in a line for the model. Its reason is
    the directory's own note, as search and the app's page give it. Some of these servers were never the vendor's own
    (the MCP project's one for GitHub), so the line says what a server is for, not whose it is."""
    from row_bot.application.client_integrations import app_ways
    from row_bot.integrations import upkeep
    shown, lines = _cards_shown(messages), []
    help_ = "help them add it in Settings › Apps as a custom connection; don't refuse."
    for app, way, state in upkeep.packages_named(message):
        line = (f"PACKAGE THIS MESSAGE NAMES: {way.package.partition(':')[2]} is an old server for {app.name} "
                f"({'renamed' if state['state'] == 'moved' else state['state']}). {state['note'].rstrip('.')}."
                + (" It gets no more security fixes." if state["no_fixes"] else ""))
        if app.name in shown:
            line += f" This chat has already shown {app.name}'s card. If the person still wants the old one, {help_}"
        elif any(other["supported"] and not upkeep.ended(other) for other in app_ways(app)):
            line += (" If the person wants it set up or asks about it, tell them this in one sentence, and to set it up call "
                     f"suggest_apps with {app.name} first: its card offers the current one. Nothing needs looking up before "
                     f"that. If they still want the old one after that, {help_}")
        else:
            line += (" If the person wants it set up or asks about it, tell them this in one sentence; nothing needs looking "
                     f"up before that. If they still want it, {help_}")
        lines.append(line)
    return lines


def fixes_ended(message: str) -> list[str]:
    """For each app a person's message names whose server here gets no more security fixes, a line that says so.
    Found live: "is the old Stripe server still getting security fixes?" was searched for on the web for 69 seconds."""
    from row_bot.integrations.asked import apps_talked_of
    called = {app.id: app.name for app in apps_talked_of(message) if any(way.no_fixes for way in app.ways)}
    if not called:
        return []
    notes = {(item.get("app") or {}).get("id"): item["upkeep"]["note"].rstrip(".") for item in _mcp_items()
             if (item.get("upkeep") or {}).get("no_fixes")}
    return [f"ADDED HERE, AN OLD SERVER: {name}. {notes[ident]}. It gets no more security fixes. If the person asks whether it "
            "is still kept up, updated or safe, answer from this: nothing needs looking up. Otherwise leave it out."
            for ident, name in called.items() if ident in notes]


def _cards_shown(messages: Iterable[Any]) -> set[str]:
    """The names on the app cards a chat has shown so far."""
    names: set[str] = set()
    for message in messages:
        if getattr(message, "type", "") != "tool" or getattr(message, "name", "") != "suggest_apps":
            continue
        try:
            names.update(str(name) for name in json.loads(message.content).get("names") or [])
        except (AttributeError, TypeError, ValueError):
            continue  # Shortened to save room: no longer read as a card.
    return names


def servers_off(conversation_id: str) -> set[str]:
    """The servers of the apps switched off in this chat (a mention never turns one back on)."""
    from row_bot.threads import get_thread_apps_off
    off = set(get_thread_apps_off(conversation_id)) if conversation_id else set()
    return {item["server"] for item in _mcp_items() if item["id"] in off} if off else set()


def _mentioned(text: str, names: dict[str, tuple[str, ...]], sigil: str) -> list[str]:
    """Which ids ``names`` (shown name -> ids) the text mentions as ``@name`` or ``/name``. The longest
    name wins where several start alike: "@Tavily (Web search)" is never also "@Tavily"."""
    found: list[str] = []
    for name in sorted(names, key=len, reverse=True):
        pattern = rf"(?<![\w{re.escape(sigil)}./]){re.escape(sigil + name.lstrip(sigil))}(?![\w-])"
        text, count = re.subn(pattern, " ", text, flags=re.IGNORECASE)
        if count:
            found.extend(item for item in names[name] if item not in found)
    return found[:MAX_FOCUS]


def _skill_names() -> dict[str, tuple[str, ...]]:
    from row_bot import slash_commands
    return {name: (spec.skill_name,) for spec in slash_commands.get_command_specs() if spec.handler_key == "activate_skill"
            for name in spec.all_names}


def turn_scope(conversation_id: str, text: str, allow: list[str] | tuple[str, ...] | None,
               previous: dict | None = None) -> dict | None:
    """What one turn leaves out: apps switched off in this chat and, when the message mentions
    apps, every other app; plus the skills it mentions, loaded for this turn only. ``previous``
    (the turn being continued) can only narrow it further. None: nothing to narrow.

    ``off_servers`` and ``off_tools`` are the part that comes from this chat's switches: a setting
    of the conversation, so those tools are not bound at all. The rest of what a turn leaves out
    stays bound, and a call to it is refused for that turn (WP A5: the tool list, and with it the
    cached start of every request, stays the same from turn to turn)."""
    from row_bot.threads import get_thread_apps_off
    off = set(get_thread_apps_off(conversation_id))
    items = _items()
    if off - {item["id"] for item in items}:  # An app switched off here is not in the answer: unreadable, or removed.
        items = _items(strict=True)  # Refuse rather than let an unread app back in.
    ready = [item for item in items if item["lifecycle"] == "installed" and item["readiness"] == "ready"]
    usable: dict[str, tuple[str, ...]] = {}
    for item, shown in zip(ready, _shown(ready)):  # As the composer names them; a shared app name means each.
        if item["id"] not in off and _allowed(item, allow):
            for name in {shown, _name(item)}:
                usable[name] = (*usable.get(name, ()), item["id"])
    focus = _mentioned(text, usable, "@") if text else []
    left_out = [item for item in items if item["id"] in off or (focus and item["id"] not in focus)]
    servers = {item["server"] for item in left_out if item.get("server")}
    parents = {tool for item in left_out for tool in item.get("tools") or []}
    switched_off = [item for item in items if item["id"] in off]
    skills = _mentioned(text, _skill_names(), "/") if text else []
    previous = previous or {}
    servers |= {str(name) for name in previous.get("exclude_servers") or []}
    skills = list(dict.fromkeys([*skills, *(str(name) for name in previous.get("skills") or [])]))[:MAX_FOCUS]
    tools = sorted(parents | {str(name) for name in previous.get("exclude_tools") or []})
    if not (servers or skills or tools):
        return None
    found = {"exclude_servers": sorted(servers), "exclude_tools": tools, "focus": focus, "skills": skills}
    if switched_off:
        found["off_servers"] = sorted({item["server"] for item in switched_off if item.get("server")})
        found["off_tools"] = sorted({tool for item in switched_off for tool in item.get("tools") or []})
    return found


def with_tools_left_out(scope: dict | None, tool_groups: list[str] | tuple[str, ...]) -> dict | None:
    """*scope* (from turn_scope, or None) also leaving these tool groups out of the turn, as a media
    request does for the media family it doesn't ask for. Only ever narrows."""
    groups = {str(name) for name in tool_groups or () if str(name)}
    if not groups:
        return scope
    found = dict(scope or {"exclude_servers": [], "exclude_tools": [], "focus": [], "skills": []})
    found["exclude_tools"] = sorted({str(name) for name in found.get("exclude_tools") or []} | groups)
    return found


def app_for_tool(tool_name: str) -> dict | None:
    """The app a chat tool belongs to (``{item_id, name, icon, tool}``, ``tool`` being the tool's readable
    title), from its exact runtime name; None for Row-Bot's own and for a name no app issued."""
    from row_bot.integrations import builtin
    from row_bot.mcp_client import runtime
    server = runtime.server_for_tool(tool_name) if tool_name.startswith("mcp_") else None
    if not server:
        parent = builtin.tool_parent(tool_name)
        found = builtin.tool_app(parent) if parent else None
        return {**found, "tool": builtin.tool_title(tool_name)} if found else None
    item = next((item for item in _mcp_items() if item["server"] == server), None)
    if item is None:
        return None
    from row_bot.integrations import views
    return {"item_id": item["id"], "name": _name(item)[:128], "icon": item["icon"], "tool": runtime.tool_title(tool_name),
            "view": views.has_view(tool_name, item)}


MAX_FAMILIES = 12
# Words of a tool search that say nothing about what is wanted: "ElevenLabs list voices" asks for voices.
_ANY_TOOL = frozenset("""a all an and any app available by call create do find for from get id in is it list lookup make mcp
    my of on or read run search server show tool tools the this to update use using what with""".split())


def _without_name(query: tuple[str, ...], name: str) -> tuple[str, ...] | None:
    """A search's words without an app's name, however it is spelled ("ElevenLabs", "eleven labs"); None when
    the search doesn't name the app."""
    from row_bot.capability_search import normalize_tokens
    joined = "".join(normalize_tokens(name))
    for start in range(len(query)):
        for end in range(start + 1, min(len(query), start + 6) + 1):
            if joined and "".join(query[start:end]) == joined:
                return (*query[:start], *query[end:])
    return None


def tool_families(tool_names: list[str], query: str = "") -> list[dict]:
    """What the connected apps behind these chat tools can do, briefly, for a tool search they have no answer to:
    each app's tools by the first word of their names, with counts ("agents_* (72)"), what its vendor documents
    tools for that none here is named for, what the person's sign-in wasn't allowed, whether the list is cut
    short, and whether the app can be allowed more (``limited``). With *query*, only the
    apps it names none of whose tools is named for what it asks. Reads what is known here; never connects."""
    from row_bot.capability_search import normalize_tokens, words_and_stems
    from row_bot.integrations import apps, permissions
    from row_bot.mcp_client import config, runtime
    from row_bot.mcp_client.safety import sanitize_name_component
    tools: dict[str, list[str]] = {}
    for issued in filter(None, map(runtime.issued_tool, tool_names)):
        tools.setdefault(issued[0], []).append(issued[1])
    items = {item["server"]: item for item in _mcp_items()} if tools else {}
    saved = config.get_servers() if items else {}
    asked, found = normalize_tokens(query), []
    for server, names in tools.items():
        item = items.get(server)
        if item is None:
            continue
        known = words_and_stems(" ".join(names))
        if asked:
            rest = next((rest for name in (_name(item), server)
                         if (rest := _without_name(asked, name)) is not None), None)
            if rest is None or words_and_stems(" ".join(word for word in rest if word not in _ANY_TOOL)) & known:
                continue
        own, groups = set(normalize_tokens(_name(item) + " " + server)), {}
        for name in names:
            words = normalize_tokens(name) or ("other",)  # "notion-search": the app's own name says nothing.
            groups.setdefault("_".join(words[:2 if words[0] in own else 1])[:40], []).append(name)
        families = [f"{first}_* ({len(group)})" if len(group) > 1 else sanitize_name_component(group[0])[:64]
                    for first, group in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0]))]
        cut = len(families) > MAX_FAMILIES
        if cut:
            families = [*families[:MAX_FAMILIES], f"and {len(families) - MAX_FAMILIES} more kinds"]
        cfg = saved.get(server) or {}
        refused = (permissions.view(cfg) or {}).get("not_allowed", [])
        found.append({"app": _name(item)[:64], "tools": families, "cut": cut,
                      "limited": (limited := out_of_turn(item["id"], "") == "changes_off"),
                      # What it wasn't allowed to do yet has its tools switched off: never said to be missing.
                      "missing": [] if limited else [
                          topic for topic in apps.documented_tools(cfg) if not words_and_stems(topic) <= known][:MAX_FAMILIES],
                      "not_allowed": [scope["label"] for scope in refused][:MAX_FAMILIES]})
    return sorted(found, key=lambda app: app["app"].casefold())[:8]


def app_named_by_tool(tool_name: str) -> dict | None:
    """For an approval's words only (B388): the one set-up app whose connection an ``mcp_<server>_`` runtime
    name starts with, when this runtime never issued that name (an approval still waiting from before a
    restart). A name two connections could make names neither: "Counter" + "update_counter" and "Counter
    update" + "counter" look alike. Never used to scope or allow tools."""
    if not tool_name.startswith("mcp_"):
        return None
    from row_bot.mcp_client.safety import sanitize_name_component
    found = []
    for item in _mcp_items():
        prefix = f"mcp_{sanitize_name_component(item['server'])}_"
        words = " ".join(tool_name[len(prefix):].replace("_", " ").replace("-", " ").split())
        if tool_name.startswith(prefix) and words:
            found.append((item, words))
    if len(found) != 1:
        return None
    item, words = found[0]
    return {"item_id": item["id"], "name": _name(item)[:128], "icon": item["icon"],
            "tool": (words[:1].upper() + words[1:])[:128]}


MAX_SUGGESTIONS = 3
MAX_COMMUNITY = 2
# Work where a wrong server could do real harm: never handed to a community server from a chat. Money has words of
# its own (``money``), looked for in more places; these only in what the model asks for and in a server's name.
_SENSITIVE = frozenset("accounts credentials credit email emails file files folder folders gmail identity inbox mail "
                       "password passwords storage transactions".split())


def suggestions(need: str, message: str = "") -> list[dict]:
    """Apps that could do what a chat needs, from what is set up here and the local catalogs only (no
    network). One the person added answers alone: unfinished or off, its card turns it on, where adding it
    again would be refused; ready, it comes back marked ``ready`` (it is only out of this turn). ``no_fixes``: it
    gets no more security fixes. Then an app
    the need names answers alone, by its own ways: never lookalikes beside it, even when Row-Bot can't set it
    up by itself (``advanced``). Otherwise apps a vendor or Row-Bot stands behind, and only when there are
    none, community servers (``_community``). One nobody stands behind says what it does (``about``) and, when its
    words don't cover what the need or the person's ``message`` asks for, what is missing (``unsaid``); it is left
    out when another one covers it. Only ids come back; nothing is installed."""
    from row_bot.application.client_integrations import app_ways, read_items
    from row_bot.integrations import apps, builtin, upkeep
    need = " ".join(str(need or "").split())[:200]
    if not need:
        return []
    asked = (need, " ".join(str(message or "").split())[:2000])

    def search(query: str, where: str) -> list[dict]:
        return read_items(owner_id="chat-suggestions", query=query, kind="app", scope=where, limit=24)["items"]

    def own(app: apps.App) -> list[dict]:
        """The app's own way (its card opens it; the others are on its page) and its channel: talking to
        Row-Bot from the app is its own card beside it ("connect Slack" can mean either). Row-Bot's own GitHub sign-in
        brings a chat no tools, so GitHub's server is offered instead."""
        ways = [way for way in app_ways(app) if not upkeep.ended(way)]
        ways = [way for way in ways if not builtin.only_a_sign_in(way["id"])] or ways
        ids = [way["id"] for way in ways]
        chosen = ids[:1] + [id_ for id_ in ids[1:] if id_.startswith("builtin:channel:")][:1]
        supported = {way["id"]: way["supported"] for way in ways}
        return [card if supported[id_] else {**card, "advanced": True} for id_ in chosen if (card := app_card(id_))]

    def working(those: list[apps.App]) -> list[dict]:
        """The way to connect each app that does the work; one Row-Bot can't set up by itself only when no other does."""
        cards = [card for app in those for card in own(app)[:1]]
        return [card for card in cards if not card.get("advanced")] or cards

    # "Show the account balance", of the bank only the person named: that bank, never another one's app.
    called = apps.named(need) or (_companies(message) if money.about(need) else [])
    # With none of the directory's named, also one the person added themselves, by the name it has here.
    added = [] if called else [_name(item) for item in _mcp_items() if not item.get("app")
                               and re.search(rf"(?<!\w){re.escape(_name(item))}(?!\w)", need, re.IGNORECASE)]
    if not called and not added and apps.made_here(need):
        return []  # A presentation is a design here: an app only when one is named.
    sure = [] if called else apps.doing(need, sure=True)
    found, satisfied, seen = [], set(), set()
    old = {app.id for text in (need, message) for app, *_ in upkeep.packages_named(text)}
    for query in dict.fromkeys([need, *(app.name for app in called or sure), *added]):
        # An old server its vendor ended comes after what replaced it, unless it is the one that works; Row-Bot's own
        # sign-in without chat tools after any server the person added.
        for row in sorted(search(query, "installed"), key=lambda row: (
                builtin.only_a_sign_in(row["id"]), upkeep.ended(row) and row["readiness"] != "ready")):
            app = (row.get("app") or {}).get("id") or ""
            if query not in {need, *added} and not called and app not in {a.id for a in sure}:
                continue
            meant = {app} & {a.id for a in called} or {a.id for a in apps.named(row["name"])} & {a.id for a in called}
            if called and not meant or row["id"] in seen:
                continue  # "Canva" never means an added "Canvas".
            ready = row["lifecycle"] == "installed" and row["readiness"] == "ready"
            if builtin.only_a_sign_in(row["id"]) and (not ready or app in old):
                continue  # No use to a chat unfinished, nor to one who asks for the app's old server: its current one is.
            if not row["id"].startswith("builtin:channel:"):  # Talking to Row-Bot from Slack isn't Slack's own app.
                satisfied |= meant
            if app and app in seen:
                continue
            seen |= {row["id"], app}
            if row["compatibility"] != "unsupported" and (card := app_card(row["id"])):
                card = {**card, "no_fixes": bool((row.get("upkeep") or {}).get("no_fixes"))}
                # Added but off or unfinished: its card offers what it needs ("Turn on"), never to connect again.
                found.append({**card, "ready": True} if ready else {**card, "starting": True} if row["readiness"] == "working"
                             else {**card, "action": row["next_action"]["label"], **_replaced(row)})
                channel = next((ref for ref in getattr(apps.catalog()[0].get(app), "refs", ())
                                if ref.startswith("channel:") and "builtin:" + ref != row["id"]), "")
                found += filter(None, [app_card("builtin:" + channel)] if channel else [])
    if called:
        for app in called:
            if app.id not in satisfied:
                found += own(app) or (_community(app.name, app, texts=asked) if not app.refs else [])
        return _once(found, *asked)
    if found:  # The person already chose these: no lookalikes from the catalog beside them.
        return _once(found, *asked)
    guessed = apps.named(need, loosely=True)
    if does := working(sure):
        return _fitting(_once([*(card for app in guessed if apps.on_topic(app, need) for card in own(app)), *does], *asked))
    listed = [row for row in search(need, "catalog") if row["compatibility"] != "unsupported" and not upkeep.ended(row)]
    plain = {app.id for app in apps.only_words(need)} - {app.id for app in guessed}
    listed = [row for row in listed if (row.get("app") or {}).get("id") not in plain]  # "A sanity check" isn't Sanity.
    backed = [row for row in listed if row["label"] != "community"]
    said = [row for row in backed if row["match"] != "description"]
    # A mention alone never pads the card, and one word of an everyday request isn't enough: "find a job" isn't CircleCI.
    backed = said or ([] if apps.asks_for_one_thing(need) else backed)
    if backed:  # An app perhaps named ("tickets in plain") comes first, never instead of what the words ask for.
        found = [card for app in guessed if apps.on_topic(app, need) for card in own(app)]
        found += [card for row in backed for card in (
            own(apps.catalog()[0][row["app"]["id"]])[:1] if builtin.only_a_sign_in(row["id"]) else [app_card(row["id"])]) if card]
        return _fitting(_once(found, *asked))
    for app in guessed:
        found += own(app)
    return _once(found or working(apps.doing(need)), *asked) or _once(
        (card for name in _brands(need) for card in _community(need, name=name, texts=asked)), *asked) or _once(
        _community(need, texts=asked), *asked)


def _brands(need: str) -> list[str]:
    """Words of a need written as a name ("Trakt" in "log a film on Trakt"); its first word only when no other is."""
    written = [(at, word) for at, word in enumerate(re.findall(r"[^\W_]+", need)) if word != word.lower() and len(word) > 2]
    return [word for at, word in written if at] or [word for _, word in written]


# What a person asks an app to do that changes something, whether the app must be where it happens ("post on
# Reddit": "send me the top posts" is Row-Bot's own work), and the words a listing uses for the same. Looking
# things up isn't here, as nearly every app does and few say so; nor is writing or making, which Row-Bot does itself.
_MANAGES = frozenset("automate automates automation control controls manage management manages".split())
_DOES = tuple((frozenset(asked.split()), there, _MANAGES | frozenset(f"{asked} {also}".split())) for asked, there, also in (
    ("listen pause play queue resume skip stream", False, "playback player"),
    ("book buy order purchase reserve", False, "booking bookings checkout payment payments purchases reservations"),
    ("archive cancel delete remove trash", False, "edit modify organise organize"),
    ("post publish schedule share tweet upload", True, "comment compose create draft submit write"),
    ("email forward message reply send", True, "chat compose post write"),
    ("add change edit insert log move record rename save update", True,
     "capture compose create draft modify organise organize post publish track upload write"),
))
_CLAUSES = re.compile(r"[^\w\s'’-]+|\s[-–—]\s|\b(?:and|then|but)\b")
_POLITE = re.compile(r"^(?:(?:can|could|would|you|i|we|want|need|like|would|let|me|to|please|just|also|help|hey|ok|okay)\s+)*", re.IGNORECASE)


def unsaid(says: str, *asked: str) -> str:
    """The action asked for ("play") that an app's own words don't say it does, or "". The first text that asks
    for one counts: what the model asked for, then the person's message, since a model often passes a name alone."""
    listed = {word for word in re.findall(r"[^\W_]+", says.casefold())}
    said = listed | {form for word in listed if word.endswith("ing") for form in (word[:-3], word[:-3] + "e", word[:-4])}
    for text in asked:
        found = []
        for clause in _CLAUSES.split(text.casefold()):
            words = re.findall(r"[^\W_]+", _POLITE.sub("", clause.strip()))
            if not words or words[1:2] in (["me"], ["us"]) or words[:2] in (["log", "in"], ["log", "out"], ["log", "into"]):
                continue
            places = [words[at + 1:] for at, word in enumerate(words) if at and word in {"at", "in", "into", "on", "onto", "to"}]
            # The last place named is where it happens, or the one right after the action ("post on Reddit that ...").
            places = places[-1:] + (places[:1] if words[1:2] and words[1] in {"in", "on", "to"} else [])
            there = any(set(place[:2]) & listed - {"a", "an", "my", "our", "the"} for place in places)
            found += [(words[0], also) for actions, needs, also in _DOES if words[0] in actions and (there or not needs)]
        if found:
            return "" if any(also & said for _, also in found) else found[0][0]
    return ""


def _replaced(row: dict) -> dict:
    """For an added server its vendor ended before it was usable here: its card offers what replaces it, as its page
    does, not to finish the old one."""
    from row_bot.application.client_integrations import read_item
    from row_bot.integrations import upkeep
    if not upkeep.ended(row) or row["next_action"]["kind"] not in upkeep.FINISHES:
        return {}
    after = read_item(owner_id="chat-suggestions", item_id=row["id"])[0]["about"]["successor"]
    return {"action": "Switch", "ended": row["upkeep"]["state"]} if after and not after["installed"] else {}


def _claims(card: dict, *asked: str) -> dict:
    """What an app to add that nobody stands behind says it does (its maker's words), and what it doesn't."""
    from row_bot.integrations import sources
    listed = None if card.get("ready") or card.get("action") else sources.catalog_entry(card["item_id"])
    if listed is None or listed[0]["verified"]:
        return {}
    says = listed[0]["description"]
    return {"about": says, "unsaid": unsaid(f"{card['name']} {says}", *asked)}


def _once(cards: Iterable[dict], *asked: str) -> list[dict]:
    kept: dict[str, dict] = {}
    for card in cards:
        if card["item_id"] not in kept:
            kept[card["item_id"]] = card if "about" in card else {**card, **_claims(card, *asked)}
    return list(kept.values())[:MAX_SUGGESTIONS]


def _fitting(cards: list[dict]) -> list[dict]:
    """Without those whose words don't cover what is asked for, when another one's do."""
    return [card for card in cards if not card.get("unsaid")] or cards


def _companies(text: str) -> list[App]:
    """The banks, brokers, wallets and payment companies a text names that have no app Row-Bot can connect."""
    from row_bot.integrations import apps
    return [app for app in apps.named(text) if app.category == "finance" and not app.refs]


def _of_money(*texts: str) -> bool:
    """Whether any text speaks of money, or names a company of money: its name alone is enough."""
    from row_bot.integrations import apps
    return money.about(*texts) or any(app.category == "finance" for text in texts for app in apps.named(text))


def _community(need: str, vendor: App | None = None, name: str = "", *, texts: tuple[str, ...] = ()) -> list[dict]:
    """At most two community servers, when no vendor or reviewed way does the work, whose words cover what the
    ``texts`` ask for before others: well kept (as a community best match must be) and neither archived nor
    deprecated, or published from the domain of the name asked for. For a ``vendor``
    with no app of its own, only ones named after it; for a ``name`` the catalog doesn't know, only what is
    published from that name's own domain. Never for money (in the need, the person's message or the server's own
    words), email, files or accounts."""
    from row_bot.application.client_integrations import read_items
    from row_bot.integrations import apps, index, sources, upkeep
    about = [need, *((vendor.name, *vendor.synonyms) if vendor else ())]
    if vendor and vendor.category == "finance" or facts.words(" ".join(about)) & _SENSITIVE or _of_money(*about, *texts):
        return []
    query = vendor.name if vendor else name or need
    asked, kept, now = {word for word in facts.words(query) if len(word) > 2}, [], time.time()
    known = apps.catalog()[0]
    for row in read_items(owner_id="chat-suggestions", query=query, kind="app", scope="catalog", labels=["community"],
                          limit=24)["items"]:
        listed = sources.catalog_entry(row["id"]) if row["compatibility"] != "unsupported" else None
        if listed is None or upkeep.ended(listed[0]) or _harmful(listed[0]):
            continue
        claimed = known.get(listed[0]["not_made_by"])
        if claimed is not vendor if vendor else claimed is not None and claimed.refs:
            continue  # Named after another service, or after one that has its own app.
        namespace = row["id"].removeprefix("mcp:official:").partition("/")[0]
        if not facts.words(row["name"]) & asked:
            continue  # Its description only mentions it: a server for something else.
        own_domain = not vendor and not namespace.startswith("io.github.") and index.owner_label(namespace) in asked
        well_kept = not name and sources.standing(listed[0], now) >= sources.BEST_STANDING
        if (own_domain or well_kept) and (card := app_card(row["id"])):
            kept.append((not own_domain, {**card, **_claims(card, *texts)}))
    return _fitting([card for _, card in sorted(kept, key=lambda item: item[0])])[:MAX_COMMUNITY]


def _harmful(row: dict) -> bool:
    """Whether a community server is one a chat never offers: by its title, its own name and its description."""
    own = row["id"].removeprefix("mcp:official:").rpartition("/")[2].partition("@")[0].replace("-", " ")
    return (bool(facts.words(f"{row['name']} {own}") & _SENSITIVE) or _of_money(row["name"], own, row["description"])
            or money.reads_private(row["description"]))


def without_own_app(need: str) -> list[str]:
    """The services a need names that publish no app of their own (Spotify), by name; not a bank (``at_a_bank``)."""
    from row_bot.integrations import apps
    return [app.name for app in apps.named(need) if not app.refs and app.category != "finance"]


def at_a_bank(need: str, message: str = "") -> str:
    """What to say of a request about what the person holds at a bank, broker or wallet that no app here reaches, or
    "". Row-Bot offers no other way in: not a community server, and not its browser either."""
    those = _companies(need) or (_companies(message) if money.about(need) else [])
    if those:
        return " ".join(f"{app.name} offers no app Row-Bot can connect." for app in those)
    return "No app Row-Bot can connect does this with a bank, broker or wallet." if money.an_account(need) else ""


def not_connectable(need: str) -> list[tuple[str, str]]:
    """The apps a need names that publish one Row-Bot has no way to connect, with the directory's note on why."""
    from row_bot.integrations import apps
    return [(app.name, app.note) for app in apps.named(need) if app.refs and app.note]


def out_of_turn(item_id: str, conversation_id: str) -> str:
    """Why an app already added and ready doesn't do what a chat needs: ``off`` (switched off in this chat),
    ``left_out`` (the message mentions other apps), ``changes_off`` (it only looks things up), or ""."""
    from row_bot.agent import current_app_scope
    from row_bot.integrations import plans
    from row_bot.threads import get_thread_apps_off
    if conversation_id and item_id in set(get_thread_apps_off(conversation_id)):
        return "off"
    server = next((item["server"] for item in _mcp_items() if item["id"] == item_id), "")
    if server and server in set((current_app_scope() or {}).get("exclude_servers") or []):
        return "left_out"
    row = facts.read(item_id)
    return "changes_off" if row and _reads_only(plans.current_access(row)) else ""


def _reads_only(access: dict | None) -> bool:
    """Whether an app was connected, or is set, to look things up and could do more."""
    return bool(access) and (access["limited"] or access["preset"] == "read_only"
                             and any(tool["effect"] != "read_only" for tool in access["tools"]))


def looks_up_only(conversation_id: str) -> list[str]:
    """The apps on in this chat that were connected to look things up, each with what it can and can't do when its
    reviewed way says: without it, the model finds no tool for the work and says the app can't do it."""
    from row_bot.integrations import permissions, plans
    from row_bot.threads import get_thread_apps_off
    off, found = set(get_thread_apps_off(conversation_id)) if conversation_id else set(), []
    for item in _mcp_items():
        if item["id"] in off or item["lifecycle"] != "installed" or not _reads_only(plans.current_access(item)):
            continue
        cfg = plans.saved_connection(item)
        paid, beyond = permissions.paid(cfg), permissions.beyond(cfg)
        found.append(f"{_name(item)} (it {'can look things up, and ' + paid if paid else 'only looks things up'}"
                     + (f"; it can't {beyond} yet)" if beyond else ")"))
    return found[:8]


def app_card(item_id: str) -> dict | None:
    """One suggested app as a chat card shows it, re-read by id from installed items or the local
    catalogs; an id nothing local knows (or a skill) is dropped. Its name and logo come from here,
    never from the text that asked for it."""
    from row_bot.integrations import apps, builtin, sources
    if not isinstance(item_id, str) or not 0 < len(item_id) <= 512:
        return None
    row = facts.read(item_id) or builtin.read(item_id)  # Built in: Google for email, Telegram, web search.
    if row is None:
        found = sources.catalog_entry(item_id)
        row = found[0] if found else None
    if row is None or row["kind"] == "skill":
        return None
    # A channel is named as one ("Slack channel"): it is for talking to Row-Bot from the app, not connecting it.
    name = row["name"] if row["id"].startswith("builtin:channel:") else _name(row)
    vendor = apps.catalog()[0].get(row.get("not_made_by") or "")
    publisher = row["app"]["publisher"] if row["app"] and row["verified"] else row["publisher"]
    # Who publishes it, so two apps of one name are told apart, and whether that is just someone; the company it is
    # named after but didn't make it; and that name again when that company has no app of its own.
    return {"item_id": row["id"], "name": name[:128], "icon": row["icon"], "publisher": publisher[:160],
            "community": sources.label(row) == "community" and row["source"] != "user",
            "not_made_by": vendor.name if vendor else "",
            "no_app_from": vendor.name if vendor and not vendor.refs else ""}
