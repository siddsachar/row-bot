"""Native ways to watch a video (5.6 W4): a model that reads the video itself, behind the same ``watch_video`` tool.

Row-Bot's own frames (``frames``) are the default, on this computer. A native route sends the stretches its model
asks for to that model's company, on the person's own key, and answers the question in words. Each route is one
``Route`` row in ``ROUTES``; the tool, the Settings choice ("Watch videos with", Settings › Models › Vision) and the
``video_watch_route`` setting read only this table, so another route is one more row and its own ``watch``.

No route is offered until its gate passes (W7): a route is offered when its switch is on (``ROW_BOT_<ID>_VIDEO=1``)
or ``offered_by_default`` is set. Turning a route on, in Settings or by a yes in chat, is the consent (D4); a watch
asks nothing more. There is no cost cap (D5): the approximate cost shows where the person decides and on each watch.
"""

from __future__ import annotations

import logging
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


@dataclass
class Watched:
    """A route's answer, each read it made in words with its approximate cost, and their total in dollars."""

    answer: str
    reads: list[str] = field(default_factory=list)
    cost: float = 0.0
    note: str = ""  # Said after the reads: a limit reached, part of it unanswered.


@dataclass(frozen=True)
class Route:
    id: str
    label: str  # "GPT-6.3 Astra"
    short: str  # "Astra": the activity row's name for it.
    company: str  # Where it sends the video.
    key: str  # What it runs on, in the person's words: "your OpenAI key".
    provider: str  # Settings › Models' provider id, where the person adds that key.
    sends: str  # What leaves the computer.
    price: str  # "about $0.20 a minute with sound".
    hears: bool  # Hears all of the sound, not only speech.
    connected: Callable[[], bool]
    watch: Callable[[Watching], Watched]
    links: bool = False  # Takes a public YouTube link (Row-Bot downloads nothing).
    offered_by_default: bool = False  # Set once the route's gate passes (W7).

    @property
    def switch(self) -> str:
        return f"ROW_BOT_{self.id.upper()}_VIDEO"

    def offered(self) -> bool:
        value = os.environ.get(self.switch, "").strip().lower()
        if value in {"1", "on", "true", "yes"}:
            return True
        if value in {"0", "off", "false", "no"}:
            return False
        return self.offered_by_default

    @property
    def hint(self) -> str:
        return f"Sends {self.sends} to {self.company}, {self.price}."


def _astra_connected() -> bool:
    from row_bot.providers.media import media_api_key

    return bool(media_api_key("openai"))


def _astra_watch(watching: Watching) -> Watched:
    from row_bot import video_watch_openai

    return video_watch_openai.watch(watching)


ROUTES: dict[str, Route] = {
    "astra": Route(
        id="astra", label="GPT-6.3 Astra", short="Astra", company="OpenAI", key="your OpenAI key", provider="openai",
        sends="the stretches it watches, picture and sound,", price="about $0.20 a minute with sound", hears=True,
        connected=_astra_connected, watch=_astra_watch),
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
    """(route, note): the chosen route when it can watch now, else None with why Row-Bot's frames are used."""
    from row_bot.tools import approval_gate

    route = chosen()
    if route is None:
        return None, ""
    if not route.connected():
        return None, f"{route.label} needs {route.key}, which isn't connected, so Row-Bot's frames were used."
    if approval_gate.current_approval_mode() == "block":
        # Sending a file off the computer: Block refuses it, and nothing is asked (D4).
        return None, f"This chat is on Block, so nothing was sent to {route.company}: Row-Bot's frames were used."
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
        options.append({"value": route.id, "label": route.label,
                        "hint": route.hint if ready else f"Needs {route.key}: add it in Models first.",
                        "available": ready, "provider": route.provider})
    return options


def is_youtube(value: str) -> bool:
    return bool(_YOUTUBE.match(str(value or "").strip()))


def suggestion(*, sound: bool = False, long: bool = False, link: bool = False) -> str:
    """One line for the model to pass on, naming a connected route that would help, what it sends and its price,
    or "" when none would. Only connected routes are named, never the frames route."""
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
        return (f"{route.label} ({route.key}) could {' and '.join(reasons)}: it sends {route.sends} to "
                f"{route.company}, {route.price}. If the question needs that, offer it in one sentence with that "
                f"cost; set video_watch_route to {route.id} only after the person says yes.")
    return ""


def dollars(amount: float) -> str:
    """``about $0.06``; ``under $0.01`` for less."""
    return "under $0.01" if amount < 0.005 else f"about ${amount:.2f}"
