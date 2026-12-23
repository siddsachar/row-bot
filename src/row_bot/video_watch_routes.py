"""Native ways to watch a video (5.6 W4): a model that reads the video itself, behind the same ``watch_video`` tool.

Row-Bot's own frames (``frames``) are the default, on this computer. A native route sends the stretches its model
asks for to that model's company, on the person's own key, and answers the question in words. Each route is one
``Route`` row in ``ROUTES``; the tool, the Settings choice ("Watch videos with", Settings › Models › Vision) and the
``video_watch_route`` setting read only this table, so another route is one more row and its own ``watch``.

No route is offered until its gate passes (W7): a route is offered when its switch is on (``ROW_BOT_<ID>_VIDEO=1``,
or the route's own ``switch_env``) or ``offered_by_default`` is set. Turning a route on, in Settings or by a yes in
chat, is the consent (D4); a watch asks nothing more. There is no cost cap (D5): the approximate cost shows where the
person decides and on each watch. A route on the person's plan (W8: ``astra_plan``, on OpenAI's official ChatGPT
sign-in) costs no money, so its words say "uses your ChatGPT plan" wherever another route gives dollars.
"""

from __future__ import annotations

import logging
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FRAMES = "frames"
FRAMES_LABEL = "Row-Bot's frames"
FRAMES_HINT = "On this computer; nothing is sent. Hears speech only, through the local transcript."
# A video at least this long is "long": a native route watches all of it, where frames are spread thin.
LONG_SECONDS = 300.0
PLAN_PRICE = "uses your ChatGPT plan"
_YOUTUBE = re.compile(r"^(https?://)?(www\.|m\.)?(youtube\.com/(watch|shorts|live)|youtu\.be/)\S+$", re.IGNORECASE)


class NativeError(RuntimeError):
    """A native watch that couldn't finish: the message says why in a few plain words, never a path."""

    def __init__(self, message: str, cost: float = 0.0) -> None:
        super().__init__(message)
        self.cost = cost


@dataclass(frozen=True)
class Watching:
    """What a route is given: the video (as ffmpeg reads it, from *folder*), its facts and the question."""

    ffmpeg: Any
    source: str
    folder: Path
    key: str  # The frame cache's name for this video (``video_watch.video_key``).
    label: str
    info: Any  # ``video_editing.VideoInfo``
    start: float  # The stretch the chat model asked about (0, 0: the whole video).
    end: float
    question: str
    fps: float = 0.0  # The rate the chat model asked for (0: the route's own).
    link: str = ""  # A public YouTube link, watched as a link (W5): then there is no file, ffmpeg or info.


@dataclass
class Watched:
    """A route's answer, each read it made in words with its approximate cost, and their total in dollars."""

    answer: str
    reads: list[str] = field(default_factory=list)
    cost: float = 0.0
    note: str = ""  # Said after the reads: a limit reached, part of it unanswered.
    at_least: bool = False  # The cost is only what is known to be sent (a link no usage came back for).


@dataclass(frozen=True)
class Route:
    id: str
    label: str  # "GPT-6.3 Astra"
    short: str  # "Astra": the activity row's name for it.
    company: str  # Where it sends the video.
    key: str  # What it runs on, in the person's words: "your OpenAI key".
    provider: str  # Settings › Models' provider id, where the person adds that key.
    sends: str  # What leaves the computer.
    price: str  # "about $0.01 a minute with sound".
    hears: bool  # Hears all of the sound, not only speech.
    connected: Callable[[], bool]
    watch: Callable[[Watching], Watched]
    # Dollars to watch all of a video (``VideoInfo``) once, counted as the route counts a watch: the suggestion's
    # price, so it matches the watch's own row.
    estimate: Callable[[Any], float] | None = None
    terms: str = ""  # Said after the price wherever the person decides (the free tier's use of what is sent).
    links: bool = False  # Takes a public YouTube link (Row-Bot downloads nothing).
    offered_by_default: bool = False  # Set once the route's gate passes (W7).
    summary: str = ""  # The Settings row's one short line, what the person must know; the hint holds the rest.
    plan: bool = False  # Runs on the person's plan: no dollars, ``price`` says so.
    switch_env: str = ""  # The switch's own name, when not ``ROW_BOT_<ID>_VIDEO``.

    @property
    def switch(self) -> str:
        return self.switch_env or f"ROW_BOT_{self.id.upper()}_VIDEO"

    def offered(self) -> bool:
        value = os.environ.get(self.switch, "").strip().lower()
        if value in {"1", "on", "true", "yes"}:
            return True
        if value in {"0", "off", "false", "no"}:
            return False
        return self.offered_by_default

    @property
    def hint(self) -> str:
        price = f". {self.price[:1].upper()}{self.price[1:]}" if self.plan else f", {self.price}"
        return f"Sends {self.sends} to {self.company}{price}." + (f" {self.terms}" if self.terms else "")

    @property
    def needs(self) -> str:
        """What the person adds first, in Settings › Models."""
        return ("Sign in to ChatGPT (official) in Models first." if self.plan else
                f"Needs {self.key}: add it in Models first.")

    def costs(self, amount: float, *, at_least: bool = False) -> str:
        """A watch's or read's cost in words: dollars, or that it used the person's plan."""
        return self.price if self.plan else dollars(amount, at_least=at_least)


def _astra_connected() -> bool:
    from row_bot.providers.media import media_api_key

    return bool(media_api_key("openai"))


def _astra_watch(watching: Watching) -> Watched:
    from row_bot import video_watch_openai

    return video_watch_openai.watch(watching)


def _astra_estimate(info: Any) -> float:
    from row_bot import video_watch_openai

    return video_watch_openai.estimate(info)


def _plan_connected() -> bool:
    from row_bot.hosting import official_chatgpt_sign_in
    from row_bot.providers.chatgpt_siwc import chatgpt_siwc_runtime_available

    return official_chatgpt_sign_in() and chatgpt_siwc_runtime_available(refresh_if_needed=False)


def _plan_watch(watching: Watching) -> Watched:
    from row_bot import video_watch_openai

    return video_watch_openai.watch(watching, plan=True)


def _gemini_connected() -> bool:
    from row_bot.providers.media import media_api_key

    return bool(media_api_key("google"))


def _gemini_watch(watching: Watching) -> Watched:
    from row_bot import video_watch_gemini

    return video_watch_gemini.watch(watching)


def _gemini_estimate(info: Any) -> float:
    from row_bot import video_watch_gemini

    return video_watch_gemini.estimate(info)


# Said once wherever Gemini is chosen: the Settings row's line, the hint and the chat's offer.
GEMINI_FREE_TIER = "Free tier: Google may use what you send to improve its products."

ROUTES: dict[str, Route] = {
    "astra": Route(
        id="astra", label="GPT-6.3 Astra", short="Astra", company="OpenAI", key="your OpenAI key", provider="openai",
        sends="the stretches it watches, picture and sound,",
        price="from about $0.20 a minute with sound; looking closer costs more", hears=True,
        connected=_astra_connected, watch=_astra_watch, estimate=_astra_estimate,
        summary="From about $0.20 a minute; looking closer costs more."),
    # The Astra loop on OpenAI's official ChatGPT sign-in (W8, D9, C1), pictures only: that route takes no video or
    # sound. Offered only while ROW_BOT_CHATGPT_PLAN_VIDEO=1. It can't hear, so it is never offered for sound.
    "astra_plan": Route(
        id="astra_plan", label="GPT-6.3 Astra (ChatGPT plan)", short="Astra", company="OpenAI",
        key="your official ChatGPT sign-in", provider="chatgpt_siwc",
        sends="still pictures of the stretches it watches", price=PLAN_PRICE, hears=False,
        connected=_plan_connected, watch=_plan_watch, terms="Sound isn't used on the ChatGPT plan.", plan=True,
        switch_env="ROW_BOT_CHATGPT_PLAN_VIDEO", summary="Uses your ChatGPT plan's limits; no extra charge."),
    "gemini": Route(
        id="gemini", label="Gemini 3.8 Flash", short="Gemini", company="Google", key="your Google key",
        provider="google", sends="the stretch it watches, picture and sound, or a YouTube link,",
        price="about $0.01 a minute with sound", hears=True, connected=_gemini_connected, watch=_gemini_watch,
        estimate=_gemini_estimate, links=True,
        terms=GEMINI_FREE_TIER, summary=GEMINI_FREE_TIER),
}


def offered() -> list[Route]:
    """The routes this Row-Bot offers at all, connected or not."""
    return [route for route in ROUTES.values() if route.offered()]


def available() -> list[Route]:
    """The offered routes whose key is connected: the ones the person, or Row-Bot with their yes, may choose."""
    found = []
    for route in offered():
        try:
            if route.connected():
                found.append(route)
        except Exception:
            logger.debug("Couldn't read whether %s is connected", route.id, exc_info=True)
    return found


def chosen() -> Route | None:
    """The native route the person chose, while it is offered; None for Row-Bot's frames."""
    from row_bot.vision_runtime import get_vision_service

    route = ROUTES.get(str(get_vision_service().watch_route or FRAMES))
    return route if route is not None and route.offered() else None


def for_this_watch() -> tuple[Route | None, str]:
    """(route, why): the chosen route when it can watch now, else None with why it can't ("" while none is chosen)."""
    from row_bot.tools import approval_gate

    route = chosen()
    if route is None:
        return None, ""
    if not route.connected():
        return None, f"{route.label} needs {route.key}, which isn't connected"
    if approval_gate.current_approval_mode() == "block":
        # Sending a file off the computer: Block refuses it, and nothing is asked (D4).
        return None, f"This chat is on Block, so nothing was sent to {route.company}"
    return route, ""


def settings_options() -> list[dict[str, Any]]:
    """The "Watch videos with" choices, each with what it sends and costs; empty while no route is offered."""
    routes = offered()
    if not routes:
        return []
    options: list[dict[str, Any]] = [{"value": FRAMES, "label": FRAMES_LABEL, "hint": FRAMES_HINT,
                                      "available": True}]
    connected = {route.id for route in available()}
    for route in routes:
        ready = route.id in connected
        options.append({"value": route.id, "label": route.label, "hint": route.hint if ready else route.needs,
                        "summary": route.summary if ready else "", "available": ready, "provider": route.provider})
    return options


def is_youtube(value: str) -> bool:
    return bool(_YOUTUBE.match(str(value or "").strip()))


def suggestion(*, sound: bool = False, long: bool = False, link: bool = False, info: Any = None) -> str:
    """One line for the model to pass on, naming a connected route that would help, what it sends and its price,
    or "" when none would. Only connected routes are named, never the frames route; of several, the cheapest for
    this video, and a route on the person's plan before any that costs money. With the video's *info* the price is
    the route's own estimate for all of it (the same sum and rounding as its watch's row), so the two can't
    disagree; for a link, the price a minute."""
    found = []
    for route in available():
        reasons = []
        if link and route.links:
            reasons.append("watch this link itself")
        if sound and route.hears:
            reasons.append("hear all of its sound, not only speech")
        if long:
            reasons.append("watch the whole of it")
        if not reasons or (link and not route.links):
            continue
        cost = route.estimate(info) if info is not None and route.estimate is not None else None
        found.append((cost, route, reasons))
    if not found:
        return ""
    cost, route, reasons = min(found, key=lambda item: (not item[1].plan,
                                                        item[0] if item[0] is not None else float("inf")))
    if cost is not None:
        from row_bot.video_editing import clock

        price = f"{dollars(cost)} to watch all {clock(info.duration)} of it"
    else:
        price = route.price
    terms = f" {route.terms}" if route.terms else ""
    # Nothing else here watches a link, so for one the offer is the way to watch it at all.
    when = "To watch it, offer this" if link else "If the question needs that, offer it"
    return (f"{route.label} ({route.key}) could {' and '.join(reasons)}: it sends {route.sends} to "
            f"{route.company}, {price}.{terms} {when} in one sentence with that cost; set video_watch_route to "
            f"{route.id} only after the person says yes.")


def dollars(amount: float, *, at_least: bool = False) -> str:
    """``about $0.06``; ``under $0.01`` for less. *at_least*: only part of the cost is known, so its floor in tenths of
    a cent: ``at least $0.003``, ``at least $0.06``."""
    if at_least:
        floor = math.floor(amount * 1000 + 1e-9) / 1000
        return f"at least ${floor:.3f}" if floor < 0.01 else f"at least ${math.floor(amount * 100 + 1e-9) / 100:.2f}"
    return "under $0.01" if amount < 0.005 else f"about ${amount:.2f}"
