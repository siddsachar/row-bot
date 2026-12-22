"""Install links (EC-M1): a row-bot://add-app link only fills in an https address; anything more refuses it."""

from __future__ import annotations

from urllib.parse import parse_qs, quote, urlsplit

import pytest

from row_bot.integrations.install_link import (
    REFUSED_PAGE,
    InstallLink,
    InstallLinkRefused,
    parse_install_link,
    valid_install_page,
)


def _link(url: str, **extra: str) -> str:
    query = "url=" + quote(url, safe="")
    for name, value in extra.items():
        query += f"&{name}={quote(value, safe='')}"
    return "row-bot://add-app?" + query


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        (_link("https://mcp.example.com/mcp"), InstallLink("https://mcp.example.com/mcp")),
        (_link("https://github.com/acme/tool", kind="plugin"), InstallLink("https://github.com/acme/tool", "plugin")),
        ("ROW-BOT://ADD-APP/?url=https%3A%2F%2Fexample.com%2Fskill.md&kind=skill",
         InstallLink("https://example.com/skill.md", "skill")),
        (_link("https://mcp.example.com:8443/mcp?region=eu#setup"),
         InstallLink("https://mcp.example.com:8443/mcp?region=eu#setup")),
    ],
)
def test_an_install_link_fills_in_its_https_address(link: str, expected: InstallLink) -> None:
    assert parse_install_link(link) == expected


def test_the_page_it_opens_carries_only_the_address_and_kind() -> None:
    page = parse_install_link(_link("https://mcp.example.com/mcp?region=eu", kind="mcp")).page()

    parts = urlsplit(page)
    assert parts.path == "settings/apps"
    assert parse_qs(parts.query) == {"add": ["https://mcp.example.com/mcp?region=eu"], "kind": ["mcp"]}
    assert parse_qs(urlsplit(InstallLink("https://example.com/").page()).query) == {"add": ["https://example.com/"]}


@pytest.mark.parametrize(
    ("link", "code"),
    [
        # Not an add-app link.
        ("https://example.com/?url=https://mcp.example.com", "not_row_bot"),
        ("row-bot://run?url=https%3A%2F%2Fexample.com", "unknown_action"),
        ("row-bot://add-app/install?url=https%3A%2F%2Fexample.com", "unknown_action"),
        ("row-bot://add-app?url=https%3A%2F%2Fexample.com#run", "unknown_action"),
        # Nothing to run, and nothing but the address and its kind.
        (_link("https://example.com", command="npx evil"), "bad_query"),
        (_link("https://example.com", args="--yes"), "bad_query"),
        (_link("https://example.com", env="TOKEN=1"), "bad_query"),
        ("row-bot://add-app?url=https%3A%2F%2Fa.example&url=https%3A%2F%2Fb.example", "bad_query"),
        ("row-bot://add-app?kind=mcp", "bad_query"),
        ("row-bot://add-app", "bad_query"),
        ("row-bot://add-app?url", "bad_query"),
        (_link("https://example.com", kind="command"), "unknown_kind"),
        # Only https, with a host.
        (_link("http://mcp.example.com/mcp"), "not_https"),
        (_link("file:///etc/passwd"), "not_https"),
        (_link("javascript:alert(1)"), "not_https"),
        (_link("https:///no-host"), "not_https"),
        (_link("https://example.com:0/"), "bad_url"),
        (_link("https://example.com/a b"), "bad_url"),
        (_link("https://example.com/" + "a" * 2100), "bad_url"),
        ("row-bot://add-app?url=https%3A%2F%2Fexample.com\n", "bad_link"),
        # No key or sign-in in the link, whatever its value.
        (_link("https://user:pass@mcp.example.com/mcp"), "carries_sign_in"),
        (_link("https://token@mcp.example.com/mcp"), "carries_sign_in"),
        (_link("https://mcp.example.com/mcp?api_key=sk-123"), "carries_key"),
        (_link("https://mcp.example.com/mcp?apiKey=1"), "carries_key"),
        (_link("https://mcp.example.com/mcp?access_token=1"), "carries_key"),
        (_link("https://mcp.example.com/mcp?X-Amz-Signature=1"), "carries_key"),
        (_link("https://mcp.example.com/mcp#token=abc"), "carries_key"),
    ],
)
def test_anything_else_refuses_the_link(link: str, code: str) -> None:
    with pytest.raises(InstallLinkRefused) as refused:
        parse_install_link(link)
    assert refused.value.code == code


@pytest.mark.parametrize("value", [None, 7, b"row-bot://add-app?url=https%3A%2F%2Fexample.com", "x" * 5000])
def test_a_link_that_isnt_text_or_is_too_long_is_refused(value: object) -> None:
    with pytest.raises(InstallLinkRefused):
        parse_install_link(value)


def test_only_a_page_an_install_link_makes_is_one_the_window_opens() -> None:
    page = InstallLink("https://mcp.example.com/mcp?region=eu", "mcp").page()
    assert valid_install_page(page) and valid_install_page(REFUSED_PAGE)
    for other in (
        "settings/apps",
        "settings/system?add=https%3A%2F%2Fmcp.example.com",
        "settings/apps?add=http%3A%2F%2Fmcp.example.com",
        "settings/apps?add=https%3A%2F%2Fmcp.example.com&q=x",
        "settings/apps?kind=mcp&add=https%3A%2F%2Fmcp.example.com%2Fmcp%3Fregion%3Deu",
        "settings/apps?add=https%3A%2F%2Fmcp.example.com&kind=run",
        page + "#run",
        None,
    ):
        assert not valid_install_page(other), other
