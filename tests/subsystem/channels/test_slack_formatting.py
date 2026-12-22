from __future__ import annotations

import pytest

from row_bot.channels.slack import _md_to_mrkdwn

pytestmark = pytest.mark.subsystem


@pytest.mark.parametrize(
    ("markdown", "mrkdwn"),
    [
        ("[Docs](https://a.test/docs) and (more)", "<https://a.test/docs|Docs> and (more)"),
        # An address keeps its own brackets, and only those.
        (
            "(see [ISBN](https://en.wikipedia.org/wiki/ISBN_(identifier)))",
            "(see <https://en.wikipedia.org/wiki/ISBN_(identifier)|ISBN>)",
        ),
        ("`[x](https://a.test/b_(c))`", "`[x](https://a.test/b_(c))`"),
    ],
)
def test_a_named_link_becomes_a_slack_link_to_its_whole_address(markdown: str, mrkdwn: str) -> None:
    assert _md_to_mrkdwn(markdown) == mrkdwn
