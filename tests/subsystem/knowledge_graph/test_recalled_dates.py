"""Recall preserves effective dates without exposing contact details."""
import pytest

pytestmark = pytest.mark.subsystem


@pytest.fixture
def policy(tmp_path, reload_for_data_dir):
    return reload_for_data_dir(tmp_path / "data", "row_bot.memory_policy")[0]


@pytest.mark.parametrize("value", [
    "2026-12-07", "2028-02-29", "2026-12-07 11:30",
    "2026-12-07 23:59:02+00:00", "2026-12-07T11:30:00Z", "2026-12-21 - 2027-01-04", "2026-12-21 - 2027-01-04 09:00",
])
def test_valid_iso_dates_and_timestamps_survive_recall(policy, value):
    text = f"Approval effective {value}."
    assert policy.recalled_text(text, "approval") == text


@pytest.mark.parametrize("value", [
    "+44 20 7946 0958", "020 7946 0958", "202-555-0147", "2025550147",
    "2026-12-07 11", "2026-12-07 1130", "1234-56-78",
])
def test_phone_numbers_including_date_like_groups_stay_redacted(policy, value):
    assert policy.recalled_text(f"Call {value}.", "contact") == "Call [phone]."


@pytest.mark.parametrize("value", ["2026-02-29", "2026-13-01", "2026-12-07 25:30", "2026-12-21 - 2027-13-04"])
def test_invalid_calendar_dates_do_not_get_an_exemption(policy, value):
    text = policy.recalled_text(f"Record {value}.", "record")
    assert "[phone]" in text and value not in text


def test_recall_block_keeps_effective_dates_and_redacts_contacts_without_mutating_memory(policy):
    content = "Approved 2026-12-07 11:30; contact steward@example.test or +44 20 7946 0958."
    memory = {"id": "approval", "category": "fact", "subject": "Approval", "content": content}
    block = policy.format_recall_block([memory], query="approval")
    assert "2026-12-07 11:30" in block
    assert "[email]" in block and "[phone]" in block
    assert "steward@example.test" not in block and "7946" not in block
    assert memory["content"] == content
