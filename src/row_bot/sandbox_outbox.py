"""A sandbox's made-up outbox (X5): in a sandbox's own process, what a workflow delivers and every email Row-Bot
sends is written to the ``outbox`` folder of its workspace instead. Nothing reaches anyone; the person reads it
there. Outside a sandbox nothing here does anything.

A sandbox offers made-up delivery targets: "Made-up Telegram" and "Made-up email" always, and one for each other
channel a workflow there delivers to ("Made-up Slack"), made when a brought workflow needs it.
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
PREFIX = "made-up-"
ALWAYS = ("made-up-telegram", "made-up-email")
# How a channel is named in a made-up target's label; any other is its name, capitalised ("matrix" -> "Matrix").
_NAMES = {"telegram": "Telegram", "email": "email", "slack": "Slack", "discord": "Discord", "sms": "SMS",
          "whatsapp": "WhatsApp"}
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
                    encoding="utf-8", newline="\n")
    name = f"{FOLDER}/{path.name}"
    written = _written.get()
    if written is not None:
        written.append(name)
    return name


def attach(conversation_id: str, name: str) -> str:
    """One outbox file, as a file of the run's conversation the person opens in the app; "" when it can't be."""
    from row_bot.application.attachments import register_attachment

    outbox = folder()
    try:
        data = (outbox.parent / name).read_bytes() if outbox is not None else b""
        return str(register_attachment(conversation_id, name.rsplit("/", 1)[-1], data,
                                       text_type="text/markdown")["attachment_ref"]) if data else ""
    except Exception:  # noqa: BLE001 - the line still names the file
        return ""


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


def label(name: str) -> str:
    """A made-up target's name as the person reads it: "Made-up Slack"."""
    channel = name.removeprefix(PREFIX)
    return f"Made-up {_NAMES.get(channel) or channel.replace('-', ' ').replace('_', ' ').capitalize()}"


def made_up_channels(names: list[str] | None) -> list[str] | None:
    """A brought workflow's delivery in a sandbox: the made-up target for each channel it delivers to here
    (None, "as the sandbox's own default", when it delivers nowhere but the app)."""
    found = [name if name.startswith(PREFIX) else (PREFIX + name)[:64] for name in names or [] if name]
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
        return label(self._name)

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


def register_channels(names: list[str] | None = None) -> bool:
    """In a sandbox's own process, add its made-up delivery targets: Telegram and email, each one its workflows
    deliver to, and ``names``; elsewhere nothing."""
    if not active():
        return False
    from row_bot import tasks
    from row_bot.channels import registry

    wanted = [*ALWAYS, *(names or [])]
    for task in tasks.list_tasks():
        wanted.extend(task.get("channels") or [])
    for name in dict.fromkeys(wanted):
        if isinstance(name, str) and name.startswith(PREFIX) and registry.get(name) is None:
            registry.register(MadeUpChannel(name))
    return True
