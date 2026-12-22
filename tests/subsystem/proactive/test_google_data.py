"""Proactive keeps nothing from Google's mail and calendar once Google is disconnected, and no moment from them
longer than 30 days (A1, Google's Workspace AI Tools Addendum); Outlook's and Row-Bot's own moments stay.
Privacy: these stay in the pull request lane."""

from __future__ import annotations

import pytest

from row_bot.proactive.model import Candidate, Evidence

pytestmark = pytest.mark.subsystem

NOW = 1_800_000_000.0
DAY = 86_400.0


def _moment(store, key: str, source: str, *, kind: str = "follow_up", evidence: str = "thread", ago: float = 0):
    candidate = Candidate(kind=kind, key=key, title=f"About {key}", summary="",
                          evidence=(Evidence(evidence, key.split(":")[-1], key, source),))
    return store.add_moment(candidate, title=f"About {key}", body="", now=NOW - ago)["id"]


@pytest.fixture
def held(proactive, monkeypatch):
    """Moments, drafts and cursors from Google's mail and calendar, Outlook and Row-Bot's own memory."""

    store = proactive.store
    deleted: list[str] = []
    monkeypatch.setattr("row_bot.thread_cleanup.delete_thread", deleted.append)
    ids = {
        "gmail": _moment(store, "waiting:gmail:t1", "gmail"),
        "meeting": _moment(store, "meeting:primary|e1:1800003600", "google_calendar", kind="meeting_prep",
                           evidence="event"),
        "outlook": _moment(store, "waiting:outlook:t2", "outlook"),
        "date": _moment(store, "date:m1:birthday:2027-01-02", "memory", kind="date", evidence="memory"),
    }
    reply = store.add_draft(ids["gmail"], "reply", "Reply to Amy", "Thanks, Amy", thread_id="prep-gmail", now=NOW)
    store.save_draft_edit(reply["id"], to="amy@example.test", subject="Re: Q1", body="Thanks!", now=NOW)
    store.add_draft(ids["outlook"], "reply", "Reply to Ben", "Thanks, Ben", thread_id="prep-outlook", now=NOW)
    store.add_draft("", "brief", "Meeting brief", "Agenda", thread_id="prep-meeting", now=NOW,
                    ref="meeting:primary|e1:1800003600")
    store.add_draft("", "reply", "Reply to Cy", "Hi Cy", thread_id="prep-ahead-outlook", now=NOW,
                    ref="waiting:outlook:t3")
    store.save_cursor("mail", {"emitted": ["waiting:gmail:t1", "waiting:outlook:t2"]}, now=NOW)
    store.save_cursor("calendar", {"events": {
        "primary|e1": {"source": "google_calendar", "title": "Q1 review", "start": NOW + 3600},
        "o1": {"source": "outlook_calendar", "title": "Standup", "start": NOW + 7200}}}, now=NOW)
    return store, ids, deleted


def test_disconnecting_google_leaves_proactive_nothing_from_its_mail_or_calendar(held):
    from row_bot import google_content

    store, ids, deleted = held

    removed = google_content.forget_google_data(memories=False)

    assert removed["proactive_moments"] == 2
    assert {moment["id"] for moment in store.list_moments()} == {ids["outlook"], ids["date"]}
    assert sorted(draft["title"] for draft in store.drafts(waiting=True)) == ["Reply to Ben", "Reply to Cy"]
    assert sorted(deleted) == ["prep-gmail", "prep-meeting"]
    assert store.cursor("mail")["emitted"] == ["waiting:outlook:t2"]
    assert list(store.cursor("calendar")["events"]) == ["o1"]


def test_proactive_keeps_no_moment_from_google_longer_than_thirty_days(proactive, monkeypatch):
    from row_bot import google_content

    store = proactive.store
    monkeypatch.setattr("row_bot.thread_cleanup.delete_thread", lambda _thread_id: None)
    old = _moment(store, "waiting:gmail:old", "gmail", ago=31 * DAY)
    new = _moment(store, "waiting:gmail:new", "gmail", ago=29 * DAY)
    outlook = _moment(store, "waiting:outlook:old", "outlook", ago=31 * DAY)
    store.save_cursor("mail", {"emitted": ["waiting:gmail:new"]}, now=NOW)

    assert google_content.keep_within_retention(now=NOW)["proactive_moments"] == 1

    assert {moment["id"] for moment in store.list_moments()} == {new, outlook}
    assert old not in {moment["id"] for moment in store.list_moments()}
    assert store.cursor("mail")["emitted"] == ["waiting:gmail:new"]  # the watcher's own window keeps it short
