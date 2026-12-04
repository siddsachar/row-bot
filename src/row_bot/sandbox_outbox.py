"""A sandbox's made-up outbox (X5): in a sandbox's own process, what a workflow delivers and every email Row-Bot
sends is written to the ``outbox`` folder of its workspace instead. Nothing reaches anyone; the person reads it
there. Outside a sandbox nothing here does anything.

A sandbox offers two made-up delivery targets, "Made-up Telegram" and "Made-up email"; a workflow brought in
from this Row-Bot gets the one matching where it delivers here.
"""

from __future__ import annotations

import contextlib
import contextvars
import re
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from row_bot.channels.base import Channel, ChannelCapabilities

FOLDER = "outbox"
SENT = "Sent to the made-up outbox"
# Where a workflow delivers here -> its made-up target in a sandbox.
MADE_UP_TARGETS = {"telegram": "made-up-telegram", "email": "made-up-email"}
_LABELS = {"made-up-telegram": "Made-up Telegram", "made-up-email": "Made-up email"}
_written: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("sandbox_outbox_written", default=None)


def folder() -> Path | None:
    """The outbox, in a sandbox's own process only (its workspace's ``outbox``); None anywhere else."""
    from row_bot.data_paths import sandbox_workspace

    workspace = sandbox_workspace()
    return workspace / FOLDER if workspace is not None else None


def active() -> bool:
    return folder() is not None


def write(kind: str, to: str, subject: str, body: str) -> str:
    """Write one made-up message to the outbox; its path in the workspace (``outbox/<file>``)."""
    outbox = folder()
    if outbox is None:
        raise RuntimeError("The made-up outbox is only in a sandbox.")
    outbox.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", f"{kind} {subject}".lower()).strip("-")[:60] or "message"
    path = outbox / f"{stamp} {slug}.md"
    count = 1
    while path.exists():
        count += 1
        path = outbox / f"{stamp} {slug} {count}.md"
    path.write_text(f"# {subject or '(no subject)'}\n\n{kind} · to {to or 'you'} · {stamp}\n\n{body}\n",
                    encoding="utf-8")
    name = f"{FOLDER}/{path.name}"
    written = _written.get()
    if written is not None:
        written.append(name)
    return name


def sent_line(name: str) -> str:
    return f"{SENT}: {name}"


@contextlib.contextmanager
def collecting() -> Iterator[list[str]]:
    """The outbox files written while it is open, in this thread (a workflow's delivery)."""
    written: list[str] = []
    token = _written.set(written)
    try:
        yield written
    finally:
        _written.reset(token)


def made_up_channels(names: list[str] | None) -> list[str] | None:
    """A brought workflow's delivery in a sandbox: the made-up target matching each of its channels here
    (None, "as the sandbox's own default", when it delivers nowhere that has one)."""
    found = [MADE_UP_TARGETS[name] for name in names or [] if name in MADE_UP_TARGETS]
    return list(dict.fromkeys(found)) or None


class MadeUpChannel(Channel):
    """A delivery target in a sandbox that writes to its outbox."""

    def __init__(self, name: str) -> None:
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    @property
    def display_name(self) -> str:
        return _LABELS[self._name]

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities()

    @property
    def config_fields(self) -> list:
        return []

    async def start(self) -> bool:
        return True

    async def stop(self) -> None:
        return None

    def is_configured(self) -> bool:
        return True

    def is_running(self) -> bool:
        return True

    def is_set_up(self) -> bool:
        return True

    def get_default_target(self) -> str | int:
        return "you"

    def send_message(self, target: str | int, text: str) -> None:
        title, _, rest = str(text).partition("\n")
        write(self.display_name, str(target), title.removeprefix("📋 ").strip(), rest.strip() or title)


def register_channels() -> bool:
    """In a sandbox's own process, add its made-up delivery targets; elsewhere nothing."""
    if not active():
        return False
    from row_bot.channels import registry

    for name in _LABELS:
        if registry.get(name) is None:
            registry.register(MadeUpChannel(name))
    return True
