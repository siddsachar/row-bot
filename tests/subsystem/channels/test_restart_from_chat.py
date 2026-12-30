"""Row-Bot restarts a chat app when asked in a chat (row_bot_update_setting 'restart_channel'): only one that's set
up and meant to be running, approved by the chat's approval level, on the server's loop. A restart sends nothing to
anyone and keeps the channel's pairing, allow-list and settings.

Channel delivery semantics: these stay in the pull-request lane.
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

from row_bot import self_health, self_settings
from row_bot.channels import auth, registry
from tests.fixtures.channels import FakeChannel
from tests.subsystem.tools.test_row_bot_update_setting import level, person, profile  # noqa: F401

pytestmark = pytest.mark.subsystem


class CountingChannel(FakeChannel):
    """A chat app that counts its starts and stops, and records anything it would send."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.starts = self.stops = 0
        self.loops: list[asyncio.AbstractEventLoop] = []

    async def start(self) -> bool:
        self.starts += 1
        self.loops.append(asyncio.get_running_loop())
        return await super().start()

    async def stop(self) -> None:
        self.stops += 1
        await super().stop()

    def sent(self) -> list:
        return [*self.messages, *self.photos, *self.documents, *self.approvals, *self.approval_updates]


@pytest.fixture
def server_loop():
    """The server's event loop, running in its own thread as uvicorn's does."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="test-server-loop", daemon=True)
    thread.start()
    registry.remember_loop(loop)
    yield loop
    registry.remember_loop(None)
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


@pytest.fixture
def telegram(profile, monkeypatch, server_loop):  # noqa: F811
    """Telegram set up, paired with one person, on its allow-list, and set to start with Row-Bot."""
    from row_bot.channels import config as channel_config

    monkeypatch.setattr(channel_config, "_CONFIG_PATH", profile / "channels_config.json")
    # A restart delivers nothing waiting: start-up's catch-up is its own, and isn't run here.
    for owner, name in (("row_bot.channels.thread_notifications", "reconcile_pending_channel_notifications"),
                        ("row_bot.agent_orchestrator", "retry_pending_deliveries")):
        monkeypatch.setattr(f"{owner}.{name}", lambda *_a, **_k: pytest.fail(f"{name} ran on a restart"))
    registry._reset()
    registry.remember_loop(server_loop)
    channel = CountingChannel(name="telegram", display_name="Telegram", default_target="4242")
    registry.register(channel)
    auth._add_approved_user("telegram", "4242", "Sam")
    channel_config.set("telegram", "auto_start", True)
    channel_config.set("telegram", "fake_target", "4242")
    asyncio.run_coroutine_threadsafe(channel.start(), server_loop).result(timeout=5)
    channel.starts, channel.loops = 0, []
    yield channel
    registry._reset()


def _settings(profile) -> dict:  # noqa: F811
    return json.loads((profile / "channels_config.json").read_text(encoding="utf-8"))


def test_a_restart_sends_nothing_and_keeps_pairing_allow_list_and_settings(profile, level, person, telegram,  # noqa: F811
                                                                           server_loop):
    before = _settings(profile)

    answer = self_settings.change("restart_channel", "Telegram")

    assert answer == "Restarted Telegram. Nothing was sent; to check it, the person messages it from Telegram."
    [card] = person["cards"]
    assert card["label"] == "Restart Telegram"
    assert (telegram.stops, telegram.starts, telegram.is_running()) == (1, 1, True)
    assert telegram.loops == [server_loop], "a bot starts on the server's loop, where it lives"
    assert telegram.sent() == [], "a restart sends nothing to anyone"
    assert _settings(profile) == before
    assert auth.is_user_approved("telegram", "4242") and auth.get_user_names("telegram") == {"4242": "Sam"}
    assert self_settings.UNDO_PREFIX not in answer, "a restart has nothing to undo"


def test_a_chat_app_stopped_by_a_fault_starts_again_and_still_starts_with_row_bot(profile, level, person,  # noqa: F811
                                                                                 telegram, server_loop):
    asyncio.run_coroutine_threadsafe(telegram.stop(), server_loop).result(timeout=5)  # Its polling ended.

    assert self_settings.change("restart_channel", "telegram") == "Restarted Telegram. Nothing was sent; to check it, the person messages it from Telegram."
    assert telegram.is_running() and telegram.sent() == []
    assert _settings(profile)["telegram"]["auto_start"] is True


def test_a_chat_app_the_person_turned_off_stays_off_and_nobody_is_asked(profile, level, person, telegram,  # noqa: F811
                                                                       server_loop):
    from row_bot.channels import config as channel_config

    asyncio.run_coroutine_threadsafe(telegram.stop(), server_loop).result(timeout=5)
    channel_config.set("telegram", "auto_start", False)  # As Apps' Stop leaves it.

    answer = self_settings.change("restart_channel", "telegram")

    assert "the person turned it off" in answer and "/settings/apps/telegram" in answer
    assert person["cards"] == [] and telegram.starts == 0 and not telegram.is_running()


def test_a_chat_app_that_isnt_set_up_or_isnt_there_is_refused_before_anyone_is_asked(profile, level, person,  # noqa: F811
                                                                                    telegram):
    registry.register(CountingChannel(name="discord", display_name="Discord", configured=False))

    assert "Discord isn't set up" in self_settings.change("restart_channel", "discord")
    assert "isn't a chat app Row-Bot has" in self_settings.change("restart_channel", "carrier pigeon")
    assert person["cards"] == []


def test_a_declined_restart_leaves_the_chat_app_as_it_was(profile, level, person, telegram):  # noqa: F811
    person["answer"] = False

    assert self_settings.change("restart_channel", "telegram") == "Telegram wasn't restarted."
    assert (telegram.stops, telegram.starts, telegram.is_running()) == (0, 0, True)
    # Its card asks the restart as itself ("Restart Telegram?", a Restart button), and says what Row-Bot hears.
    [card] = person["cards"]
    assert card["change"]["after"] == "Restart Telegram" and card["change"]["before"] == ""
    assert card["change"]["action"] == {"verb": "Restart", "doing": "Restarting Telegram…",
                                        "declined": "Telegram wasn't restarted."}


def test_with_no_server_loop_the_person_is_pointed_to_apps(profile, level, person, telegram):  # noqa: F811
    registry.remember_loop(None)

    answer = self_settings.change("restart_channel", "telegram")

    assert answer.startswith("Telegram can't be restarted right now.") and "/settings/apps/telegram" in answer
    assert (telegram.stops, telegram.starts) == (0, 0)


def test_monitors_stopped_chat_app_is_one_row_bot_can_restart(monkeypatch):
    problem = self_health.Problem("health:channel:telegram", "Telegram: Stopped", "Stopped", "warn",
                                  {"kind": "restart_channel", "target": "telegram", "name": "Telegram",
                                   "href": "/settings/apps/telegram"})
    monkeypatch.setattr(self_health, "problems", lambda: [problem])

    answer = self_health.fix(problem.id)

    assert "setting 'restart_channel' and value 'telegram'" in answer
    assert "[Restart Telegram](/settings/apps/telegram)" in answer
