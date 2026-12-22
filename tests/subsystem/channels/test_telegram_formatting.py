from __future__ import annotations

import pytest

from row_bot.channels.telegram import _md_to_html

pytestmark = pytest.mark.subsystem


def test_a_named_link_arrives_in_telegram_as_a_link_not_raw_markdown() -> None:
    line = (
        "1. [Charlie II Leather Racer Jacket](https://shop.example/jackets/charlie-ii?colour=black&size=m): "
        "299.00 GBP, in stock"
    )

    assert _md_to_html(line) == (
        '1. <a href="https://shop.example/jackets/charlie-ii?colour=black&amp;size=m">'
        "Charlie II Leather Racer Jacket</a>: 299.00 GBP, in stock"
    )


@pytest.mark.parametrize(
    ("markdown", "html"),
    [
        # Only http and https become links; any other scheme stays as written.
        ("[run me](javascript:alert(1))", "[run me](javascript:alert(1))"),
        ("[a file](file:///etc/passwd)", "[a file](file:///etc/passwd)"),
        # An address keeps its own brackets, and only those.
        (
            "(see [ISBN](https://en.wikipedia.org/wiki/ISBN_(identifier)))",
            '(see <a href="https://en.wikipedia.org/wiki/ISBN_(identifier)">ISBN</a>)',
        ),
        # A quote can't close the address early; markup in the text stays text.
        (
            '[shop](https://shop.example/a"onclick="x)',
            '<a href="https://shop.example/a&quot;onclick=&quot;x">shop</a>',
        ),
        ("[<b>bold</b>](https://shop.example)", '<a href="https://shop.example">&lt;b&gt;bold&lt;/b&gt;</a>'),
        # Code shows a link as written.
        ("`[x](https://shop.example)`", "<code>[x](https://shop.example)</code>"),
        # Bold and italic around a link never reach into its address.
        (
            "**Best:** [Racer](https://shop.example/*sale*/racer) *now*",
            '<b>Best:</b> <a href="https://shop.example/*sale*/racer">Racer</a> <i>now</i>',
        ),
    ],
)
def test_a_named_link_becomes_a_telegram_link_only_when_safe(markdown: str, html: str) -> None:
    assert _md_to_html(markdown) == html
