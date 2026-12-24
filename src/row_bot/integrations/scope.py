"""Which apps a chat turn may use, and which app a tool belongs to.

The agent profile's tool rules are the ceiling. A chat's switches and the apps or
skills a message mentions only narrow what is left: an app that is off, not set
up, or outside the profile never gains a tool here, and a mention of one is
ignored. Nothing here changes approvals, which still apply when a tool runs.
"""
from __future__ import annotations

import re

from row_bot.integrations import facts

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


def suggestions(need: str) -> list[dict]:
    """Apps that could do what a chat needs, from what is set up here and the local catalogs only (no
    network). One the person added answers alone: unfinished or off, its card turns it on, where adding it
    again would be refused; ready, it comes back marked ``ready`` (it is only out of this turn). Otherwise
    vendors and featured apps, then the community. A need that names an app ("Sentry organizations") finds
    it though its listing never says the other words. Only ids come back; nothing is installed."""
    from row_bot.application.client_integrations import read_items
    from row_bot.integrations import apps
    need = " ".join(str(need or "").split())[:200]
    if not need:
        return []
    catalog = apps.catalog()[0]
    # Also one the person added themselves, which the catalog doesn't know.
    known = dict.fromkeys([*(_name(item) for item in _mcp_items()), *(app.name for app in catalog.values())])
    named = [name for name in known if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", need, re.IGNORECASE)]
    found, seen = [], set()
    for where in ("installed", "catalog"):
        for query in dict.fromkeys([need, *named]):
            for row in read_items(owner_id="chat-suggestions", query=query, kind="app", scope=where, limit=24)["items"]:
                app = (row.get("app") or {}).get("id") or row["id"]
                ready = where == "installed" and row["lifecycle"] == "installed" and row["readiness"] == "ready"
                card = None if app in seen or row["compatibility"] == "unsupported" else app_card(row["id"])
                seen.add(app)  # An app already in use is never offered again from the catalog.
                if card is not None:
                    # Added but off or unfinished: its card offers what it needs ("Turn on"), never to connect again.
                    found.append({**card, "ready": True} if ready else {**card, "action": row["next_action"]["label"]}
                                 if where == "installed" else card)
                    # Talking to Row-Bot from the app is its own card beside it ("connect Slack" can mean either).
                    for ref in getattr(catalog.get(app), "refs", ()):
                        way = "builtin:" + ref
                        if ref.startswith("channel:") and way != row["id"] and len(found) < MAX_SUGGESTIONS:
                            found.extend(filter(None, [app_card(way)]))
                if len(found) >= MAX_SUGGESTIONS:
                    return found[:MAX_SUGGESTIONS]
        if found:  # The person already chose these: no lookalikes from the catalog beside them.
            return found
    return found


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
    from row_bot.integrations import builtin, sources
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
    return {"item_id": row["id"], "name": name[:128], "icon": row["icon"]}
