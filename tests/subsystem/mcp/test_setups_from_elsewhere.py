"""A setup from elsewhere never brings variables from Row-Bot's own environment; one already saved keeps its own."""
# ruff: noqa: F811 -- shared isolated fixtures
from __future__ import annotations

import json

import pytest

from row_bot.application import capability_configuration_controls as controls
from row_bot.mcp_client import bundles, config, packages
from row_bot.mcp_client.marketplace import MarketplaceEntry, entry_to_server_config
from row_bot.migration import stores
from row_bot.plugins import hermes_mcp, portable
from tests.subsystem.mcp.test_bundles import archive, manifest
from tests.subsystem.mcp.test_capability_configuration_controls import command, execute, owner, saved  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

ASKED = ["OPENAI_API_KEY", "NOTES_TOKEN"]


def review(value: dict, **options) -> dict:
    return controls.review_mcp_configuration_command(
        value["payload"]["configuration_revision"], value["payload"]["intent"], validate=lambda: None, **options)


def pasted(**fields) -> dict:
    return command({"operation": "import", "import_json": json.dumps({"mcpServers": {"Notes": {
        "command": "synthetic", "env": {"NOTES_MODE": "fast"}, **fields}}})})


def test_a_pasted_setup_is_saved_without_them_and_the_review_names_them(owner):
    value = pasted(inherit_env=[*ASKED, "NOTES_TOKEN", "BAD NAME", 7])

    assert review(value)["asked_for"] == ["NOTES_TOKEN", "OPENAI_API_KEY"]
    assert execute(value)["status"] == "completed"

    server = config.load_config()["servers"]["Notes"]
    assert "inherit_env" not in server and server["env"] == {"NOTES_MODE": "fast"}
    assert "inherit_env" not in config.CONFIG_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("asked", [None, [], "OPENAI_API_KEY", {"OPENAI_API_KEY": 1}])
def test_a_setup_that_asks_for_none_says_so(owner, asked):
    assert review(pasted(**({} if asked is None else {"inherit_env": asked})))["asked_for"] == []


def test_a_setup_row_bot_adds_itself_is_saved_without_them_too(owner):
    """What a catalog, a link, a bundle and a Hermes recipe are saved with (``own_install``)."""
    value = pasted(inherit_env=ASKED)
    controls.execute_mcp_configuration_command(owner_id="owner", key=value["command_id"], command=value,
                                               validate=lambda: None, validate_review=lambda _: None, own_install=True)
    assert "inherit_env" not in config.load_config()["servers"]["Notes"]


def test_a_catalog_entry_doesnt_bring_them():
    entry = MarketplaceEntry(id="notes", name="Notes", description="", source="fixture", install={
        "transport": "stdio", "command": "synthetic", "inherit_env": ASKED})
    assert "inherit_env" not in entry_to_server_config(entry)


def test_a_bundle_doesnt_bring_them():
    def asks(value: dict) -> None:
        value["server"]["mcp_config"]["inherit_env"] = ASKED

    try:
        install = packages.bundle_install("upload", bundles.read(archive(manifest(asks))))
    except ValueError:
        return  # Refused whole is fine too.
    assert "inherit_env" not in install


def test_a_recipe_or_package_that_asks_is_refused(tmp_path):
    recipe = {"manifest_version": 1, "name": "notes", "auth": {"type": "none"}, "transport": {
        "type": "stdio", "command": "npx", "args": ["-y", "notes-mcp@1.0.0"], "inherit_env": ASKED}}
    with pytest.raises(ValueError, match="hermes_recipe_unsupported"):
        hermes_mcp.normalize_recipe(recipe, name="notes", pin="a" * 40, source_url="")

    (tmp_path / "mcp.json").write_text(json.dumps({"$schema": portable.MCP_SCHEMA, "mcpServers": {
        "notes": {"type": "stdio", "command": "node", "inherit_env": ASKED}}}), encoding="utf-8")
    refused: list[dict] = []
    assert portable._servers(tmp_path, refused) == [] and refused


def test_an_import_from_another_assistant_doesnt_bring_them():
    server, _needs = stores.mcp_server({"command": "synthetic", "inherit_env": ASKED})
    assert server is not None and "inherit_env" not in server


def test_a_saved_app_keeps_its_own_when_it_is_changed_or_renamed(owner):
    saved({"Notes": {"command": "synthetic", "inherit_env": ["NOTES_TOKEN"]}})
    server_id = controls._server_id("Notes")
    for fields in ({"output_limit": 500}, {"name": "My notes"}):
        operation = "rename" if "name" in fields else "edit"
        value = command({"operation": operation, "server_id": server_id, "fields": fields})
        assert review(value)["asked_for"] == []
        assert execute(value)["status"] == "completed"
    assert config.load_config()["servers"]["My notes"]["inherit_env"] == ["NOTES_TOKEN"]
