"""An open page takes no field it doesn't know, so an approval names what its card leaves to Review only when it does."""
from __future__ import annotations

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform as platform
from tests.contracts.client_platform.test_protocol_boundaries import client as client, protocol_clock as protocol_clock
from tests.contracts.client_platform.test_recordings import post_command
from tests.helpers.client_platform_fakes import RecordedProtocolTrace, ScriptedAgentStream, fixture_id

pytestmark = pytest.mark.contract
LONG = "python tidy.py " + "a-folder " * 3_000


def waiting(platform, client, card: dict) -> str:
    fake = ScriptedAgentStream((("interrupt", [{"__interrupt_id": fixture_id("ask"), "args": {}, **card}]),))
    platform.stream_factory = fake.stream
    sent = post_command(client, RecordedProtocolTrace("F-P01"), "conversation.submit", "asks", {
        "submission_id": fixture_id("asks"), "text": "Synthetic request", "attachment_refs": [],
        "model_selection": {"provider_id": "fixture", "model_ref": "fixture/model"}})
    assert sent.status_code == 202, sent.text
    paused = platform.registry.get(sent.json()["execution_id"])
    assert paused.producer_done.wait(10) and paused.status == "waiting_approval"
    return "/api/v1/approvals/" + paused.approval_id


def test_a_request_its_card_shows_whole_has_neither_field(platform, client):
    at = waiting(platform, client, {"tool": "fixture_action", "description": "Tidy the folder"})

    for view in (client.get(at).json(), client.get(at + "?whole=true").json()):
        assert view["reason"] == "Tidy the folder"
        assert not {"cut", "changes"} & view.keys()


def test_a_longer_request_says_so_and_its_review_has_all_of_it(platform, client):
    at = waiting(platform, client, {"tool": "fixture_action", "description": LONG})

    card, review = client.get(at).json(), client.get(at + "?whole=true").json()

    assert card["cut"] is True and "changes" not in card and len(card["reason"]) < len(LONG)
    assert review["reason"].strip() == LONG.strip() and not {"cut", "changes"} & review.keys()


def test_a_command_says_what_the_chats_yes_covers_only_to_a_page_that_asks(platform, client):
    at = waiting(platform, client, {"tool": "run_command", "description": "Run npm test", "args": {
        "command": "npm test"}, "command_covers": {"kinds": ["run_command"], "folder": "work"}})

    old, new = client.get(at).json(), client.get(at + "?covers=true").json()

    assert old["repeatable"] is True and "covers" not in old
    assert "in this folder" in new["covers"]
    assert not {"cut", "command_covers"} & new.keys(), "its card shows the whole request"
