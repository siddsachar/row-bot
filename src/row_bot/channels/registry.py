"""Central registry for Row-Bot channel adapters."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from row_bot.channels.base import Channel

log = logging.getLogger("row_bot.channels.registry")


@dataclass(frozen=True)
class ChannelSource:
    kind: str = "core"
    plugin_id: str = ""
    label: str = ""


_channels: dict[str, "Channel"] = {}
_channel_sources: dict[str, ChannelSource] = {}
_seen_states: dict[str, tuple] | None = None
# The server's event loop, where channels start and stop: a bot binds to the loop that started it.
_loop: asyncio.AbstractEventLoop | None = None
# How often a channel's own changes (a WhatsApp link dropping, a bot's polling ending) are looked for.
STATE_CHECK_SECONDS = 10


def clear_agent_cache_if_loaded() -> None:
    """Invalidate agent graphs without importing the agent runtime at startup."""

    seen_modules: set[int] = set()
    for module_name in ("row_bot.agent", "agent"):
        agent_mod = sys.modules.get(module_name)
        if agent_mod is None or id(agent_mod) in seen_modules:
            continue
        seen_modules.add(id(agent_mod))
        clear_cache = getattr(agent_mod, "clear_agent_cache", None)
        if callable(clear_cache):
            try:
                clear_cache()
            except Exception:
                log.debug("Agent cache invalidation failed", exc_info=True)


def register(channel: "Channel", *, source: ChannelSource | None = None) -> None:
    """Register a channel adapter instance."""

    source = source or ChannelSource()
    existing_source = _channel_sources.get(channel.name)
    if existing_source and existing_source != source:
        raise ValueError(
            f"Channel '{channel.name}' is already registered by "
            f"{existing_source.kind}:{existing_source.plugin_id or 'core'}"
        )
    _channels[channel.name] = channel
    _channel_sources[channel.name] = source
    log.debug("Registered channel: %s from %s", channel.name, source)
    clear_agent_cache_if_loaded()


def get(name: str) -> "Channel | None":
    """Return the channel with *name*, or ``None``."""

    return _channels.get(name)


def get_source(name: str) -> ChannelSource:
    """Return source metadata for a registered channel."""

    return _channel_sources.get(name, ChannelSource())


def all_channels() -> list["Channel"]:
    """Return all registered channels in insertion order."""

    return list(_channels.values())


def running_channels() -> list["Channel"]:
    """Return only channels that are currently active."""

    return [channel for channel in _channels.values() if channel.is_running()]


def configured_channels() -> list["Channel"]:
    """Return only channels that have valid configuration."""

    return [channel for channel in _channels.values() if channel.is_configured()]


def unregister(name: str) -> None:
    """Remove a channel registration."""

    existed = name in _channels or name in _channel_sources
    _channels.pop(name, None)
    _channel_sources.pop(name, None)
    if existed:
        clear_agent_cache_if_loaded()


def unregister_plugin_channels(plugin_id: str) -> None:
    """Remove all channels owned by a plugin."""

    for name, source in list(_channel_sources.items()):
        if source.kind == "plugin" and source.plugin_id == plugin_id:
            unregister(name)


def deliver(channel_name: str, target: str | int, text: str) -> tuple[str, str]:
    """Deliver a message via *channel_name*."""

    channel = _channels.get(channel_name)
    if channel is None:
        return "delivery_failed", f"Unknown channel: {channel_name}"
    if not channel.is_running():
        return "delivery_failed", f"{channel.display_name} is not running"
    try:
        channel.send_message(target, text)
        return "delivered", f"Delivered via {channel.display_name}"
    except Exception as exc:
        log.warning("Delivery via %s failed: %s", channel_name, exc)
        return "delivery_failed", f"{channel.display_name} delivery failed: {exc}"


def validate_delivery(channel_name: str | None, target: str | None) -> None:
    """Raise ``ValueError`` if delivery settings are invalid."""

    if not channel_name and not target:
        return

    # A channel that isn't here is named first, with the ones set up (F5′, PawBench 5 Dec: "console" was
    # refused, and the retry guessed again): results always show in Row-Bot, so empty is a real choice.
    if channel_name and channel_name not in _channels:
        names = ", ".join(channel.name for channel in configured_channels())
        raise ValueError(
            (f"There is no '{channel_name}' channel. Channels set up here: {names}. " if names
             else f"There is no '{channel_name}' channel, and no channels are set up here. ")
            + "Leave delivery_channel empty to show results in Row-Bot only."
        )

    from row_bot.sandbox_outbox import is_outbox

    # A sandbox's outbox is written for the person to read: it has no one to address (F5, a reminder "on Telegram"
    # in a sandbox was refused for want of a chat id, and qwen asked the person for one).
    if channel_name and not target and channel_name != "telegram" and not is_outbox(channel_name):
        raise ValueError(
            f"delivery_channel is '{channel_name}' but delivery_target is empty."
        )
    if target and not channel_name:
        raise ValueError("delivery_target is set but delivery_channel is empty.")

    if channel_name == "telegram":
        return
    if "@" in str(target or ""):
        return
    if target:
        return


def _state(channel: "Channel") -> tuple:
    """What Monitor reads of a channel: running, its link, whether it can be reached."""
    link = channel.link_status()
    check = getattr(channel, "reachability_problem", None)
    return (channel.is_configured(), channel.is_running(), (link or {}).get("state"),
            check() if callable(check) else None)


def publish_state_changes() -> bool:
    """Tell open clients when a channel changed by itself (B410), so Monitor shows it now, not on its next read.

    Adapters keep their own state; this compares it with the last look. It reads only local state.
    """
    global _seen_states
    states = {}
    for name, channel in list(_channels.items()):
        try:
            states[name] = _state(channel)
        except Exception:
            log.debug("Could not read %s's state", name, exc_info=True)
    changed = _seen_states is not None and states != _seen_states
    _seen_states = states
    if changed:
        from row_bot.application.live_updates import publish

        publish("monitor")
    return changed


def schedule_state_checks(scheduler: Any) -> None:
    scheduler.add_job(publish_state_changes, trigger="interval", seconds=STATE_CHECK_SECONDS,
                      id="channel_state_changes", replace_existing=True, coalesce=True, max_instances=1)


def remember_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """The server's event loop, set once at start-up, so a channel can be restarted from another thread."""
    global _loop

    _loop = loop


class RestartUnavailable(RuntimeError):
    """No server loop to restart a channel on (Row-Bot is starting or stopping), or asked from that loop itself."""


def restart(name: str, *, timeout: float = 60.0) -> bool:
    """Stop *name* and start it again on the server's loop, as it is set up; True when it's running again.

    Nothing else changes: its settings, its pairing and who may message it stay, whether it starts with Row-Bot
    stays, and nothing is sent to anyone (a start sends nothing; queued notices wait for their own retry). A
    channel's ``ChannelStartRefused`` (its service said why) is raised to the caller.
    """
    channel = get(name)
    if channel is None:
        raise KeyError(name)
    loop = _loop
    if loop is None or loop.is_closed() or not loop.is_running():
        raise RestartUnavailable("Row-Bot's channels aren't running yet")
    try:
        on_loop = asyncio.get_running_loop() is loop
    except RuntimeError:
        on_loop = False
    if on_loop:
        raise RestartUnavailable("A channel can't be restarted from the server's own loop")

    async def again() -> bool:
        if channel.is_running():
            await channel.stop()
        return bool(await channel.start())

    pending = asyncio.run_coroutine_threadsafe(again(), loop)
    try:
        started = pending.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        log.warning("Restarting %s is taking longer than %ss", name, timeout)
        return False
    finally:
        clear_agent_cache_if_loaded()
    return started


def _reset() -> None:
    """Clear all channels (testing only)."""
    global _seen_states, _loop

    _channels.clear()
    _channel_sources.clear()
    _seen_states = None
    _loop = None
