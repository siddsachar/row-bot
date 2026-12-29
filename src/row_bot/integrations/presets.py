"""Access presets, expressed on the existing per-tool policy (Off, Ask first, Use).

Tools are grouped by their classified effect. A tool that is destructive or high
impact, or has an unknown effect, is approval-locked: no preset or override lets it
run without asking, and approvals still apply at invocation. A routine change runs
without asking only when the user allowed it (Full access, or "Use" for that tool),
which is recorded in ``run_without_asking``. A tool that uses the account's credits
(``spends``, from the app's reviewed way) is off in Read only and otherwise asks the
first time in each chat, in Full access too: only the user's choice for that one tool
lets it run without asking. A change that uses credits as well keeps both rules: it asks
every time, and in Full access the first time in each chat (``first``); letting that one
tool run is recorded in ``credits_without_asking`` too. ``first`` itself is recorded apart, in ``credits_ask_first``:
an older Row-Bot, which doesn't know that rule, then asks every time instead of never. A preset changes only the tools it is applied to; tools
discovered later wait for the user to accept them again.
"""
from __future__ import annotations

from row_bot.mcp_client.safety import can_spend

PRESETS = ("read_only", "ask", "full")  # Read only · Ask before changes · Full access.
DEFAULT = "ask"
STATES = ("use", "ask", "first", "off")  # ``first``: a change that uses credits, asked the first time in each chat.
CREDITS = "credits_without_asking"
CREDITS_FIRST = "credits_ask_first"


def locked(row: dict) -> bool:
    """Destructive, high impact, unknown, declared to need approval, or a broker's tool that runs code or
    acts for other apps: it asks in every preset (and in every approval mode).

    A routine change's ``requires_approval`` only reflects that it has not been allowed yet."""
    effect, spending = row.get("effect", "unknown"), spends(row)
    return (bool(row.get("destructive")) or (effect == "unknown" and not spending)
            or bool(row.get("runs_code") or row.get("always_asks"))
            or (bool(row.get("requires_approval")) and effect != "mutation" and not spending))


def spends(row: dict) -> bool:
    """Whether a tool was accepted as one that uses the account's credits and does nothing more."""
    return row.get("spends") is True and can_spend(bool(row.get("destructive")), row.get("effect", "unknown"))


def pays(row: dict) -> bool:
    """Whether a tool was accepted as one that uses the account's credits, whatever else it does."""
    return row.get("spends") is True and not row.get("destructive")


def _costs(row: dict) -> bool:
    return pays(row) and row.get("effect") == "mutation"


def tool_state(preset: str, row: dict) -> str:
    """One of ``STATES`` for one tool under one preset."""
    if preset not in PRESETS:
        raise ValueError("invalid_access_preset")
    if row.get("runs_code"):
        return "off"  # Runs code on someone else's computer (a broker's workbench): only if the person switches it on.
    if spends(row):
        return "off" if preset == "read_only" else "ask"
    if row.get("effect") == "read_only" and not locked(row):
        return "use"
    if preset == "read_only":
        return "off"
    if preset == "full" and not locked(row):
        return "first" if _costs(row) else "use"
    return "ask"


def set_state(tools: dict, name: str, state: str, row: dict) -> None:
    """Save one tool's state; a locked tool can never be set to run without asking."""
    if state not in STATES or (state in {"use", "first"} and locked(row)) or (state == "first" and not _costs(row)):
        raise ValueError("approval_required")
    tools.setdefault("enabled", {})[name] = state != "off"
    approvals, allowed = set(tools.get("require_approval", [])), set(tools.get("run_without_asking", []))
    allowed.discard(name)
    credits = set(tools.get(CREDITS, [])) - {name}
    first = set(tools.get(CREDITS_FIRST, [])) - {name}
    if state == "ask":
        approvals.add(name)
    elif state in {"use", "first"}:  # A tool switched off keeps its approval for when it is switched back on.
        approvals.discard(name)
        if state == "first":
            first.add(name)
        elif row.get("effect") == "mutation" or spends(row):
            allowed.add(name)
        if state == "use" and _costs(row):
            credits.add(name)
    if state != "off":
        if name in tools.get("exclude", []):
            tools["exclude"] = [other for other in tools["exclude"] if other != name]
        if tools.get("include") and name not in tools["include"]:
            tools["include"] = [*tools["include"], name]
    tools["require_approval"], tools["run_without_asking"] = sorted(approvals), sorted(allowed)
    for key, names in ((CREDITS, credits), (CREDITS_FIRST, first)):
        if names or key in tools:
            tools[key] = sorted(names)


def apply(tools: dict, preset: str, names: list[str] | None = None, overrides: dict | None = None) -> None:
    """Apply a preset to the named accepted tools (all of them by default); the user's explicit
    choices apply to any accepted tool."""
    catalog, overrides = tools.get("catalog") or {}, overrides or {}
    accepted = list(tools.get("accepted_names") or catalog)
    named = accepted if names is None else names
    for name in named:
        row = catalog.get(name, {})
        set_state(tools, name, overrides.get(name) or tool_state(preset, row), row)
    for name in sorted(set(overrides) & set(accepted) - set(named)):
        set_state(tools, name, overrides[name], catalog.get(name, {}))


def actual(tools: dict, name: str) -> str:
    """What one saved tool does now, matching the invocation gate."""
    row = (tools.get("catalog") or {}).get(name, {})
    if not (tools.get("enabled") or {}).get(name, False):
        return "off"
    asks = name in tools.get("require_approval", []) or locked(row) or (
        (row.get("effect") == "mutation" or spends(row)) and name not in tools.get("run_without_asking", [])
        and name not in tools.get(CREDITS_FIRST, []))
    if asks:
        return "ask"
    return "first" if _costs(row) and name not in tools.get(CREDITS, []) else "use"


def current(tools: dict) -> str:
    """The preset the saved policy matches exactly, otherwise ``custom``."""
    catalog = tools.get("catalog") or {}
    names = list(tools.get("accepted_names") or catalog)
    return next((preset for preset in PRESETS
                 if names and all(tool_state(preset, catalog.get(name, {})) == actual(tools, name) for name in names)), "custom")
