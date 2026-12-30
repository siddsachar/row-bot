from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest

from row_bot.plugins.manifest import PluginAuthor, PluginManifest

from .conftest import manifest_payload, write_plugin


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _saved(state: Any, plugin_id: str) -> dict[str, Any]:
    """The persisted plugin_state.json record the client reads."""
    return json.loads(state._STATE_PATH.read_text(encoding="utf-8")).get(plugin_id, {})


def _installed_version(installer: Any, plugin_id: str) -> str:
    """The version in the installed plugin.json the client reads."""
    return json.loads((installer.PLUGINS_DIR / plugin_id / "plugin.json").read_text(encoding="utf-8"))["version"]


def test_state_persists_enable_config_and_keyring_secret_metadata(
    plugin_modules: dict[str, Any],
) -> None:
    state = plugin_modules["state"]

    state.set_plugin_enabled("state-plugin", False)
    state.set_plugin_config("state-plugin", "limit", 7)
    state.set_plugin_secret("state-plugin", "API_KEY", "secret-value")
    state.set_plugin_health_result(
        "state-plugin",
        ok=True,
        checks=[{"label": "Required local setup", "status": "ok"}],
    )
    state._reset()

    assert state.is_plugin_enabled("state-plugin") is False
    assert state.get_plugin_config("state-plugin", "limit") == 7
    assert state.get_plugin_secret("state-plugin", "API_KEY") == "secret-value"
    assert _saved(state, "state-plugin").get("health", {})["ok"] is True

    secrets_text = (state.DATA_DIR / "plugin_secrets.json").read_text(encoding="utf-8")
    secrets_doc = json.loads(secrets_text)
    assert "secret-value" not in secrets_text
    assert secrets_doc["plugins"]["state-plugin"]["API_KEY"]["configured"] is True

    state.remove_plugin_state("state-plugin")
    assert state.is_plugin_enabled("state-plugin") is False
    assert state.get_plugin_config("state-plugin", "limit") is None
    assert state.get_plugin_secret("state-plugin", "API_KEY") is None
    assert _saved(state, "state-plugin").get("health", {}) == {}


def test_state_records_installed_plugins_disabled_by_default(
    plugin_modules: dict[str, Any],
) -> None:
    state = plugin_modules["state"]

    state.mark_plugin_installed(
        "installed-plugin",
        version="1.2.3",
        source="marketplace",
        source_ref="plugins/installed-plugin",
    )

    assert state.is_plugin_enabled("installed-plugin") is False
    assert _saved(state, "installed-plugin").get("installed", {})["version"] == "1.2.3"


def test_state_clears_plugin_health_when_setup_changes(
    plugin_modules: dict[str, Any],
) -> None:
    state = plugin_modules["state"]

    state.set_plugin_health_result(
        "health-plugin",
        ok=True,
        checks=[{"label": "Required local setup", "status": "ok"}],
    )
    assert _saved(state, "health-plugin").get("health", {})["ok"] is True

    state.set_plugin_config("health-plugin", "workspace", "D:/new")
    assert _saved(state, "health-plugin").get("health", {}) == {}

    state.set_plugin_health_result(
        "health-plugin",
        ok=True,
        checks=[{"label": "Required local setup", "status": "ok"}],
    )
    state.set_plugin_secret("health-plugin", "TOKEN", "secret-value")

    assert _saved(state, "health-plugin").get("health", {}) == {}


def test_installer_local_install_update_uninstall_and_rollback(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
) -> None:
    installer = plugin_modules["installer"]
    devtools = plugin_modules["devtools"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"

    source_v1 = write_plugin(tmp_path / "sources", "install-plugin")
    result = installer.install_plugin("install-plugin", source_dir=source_v1)

    assert result.success is True
    assert result.version == "1.0.0"
    assert "kept it off" in result.message
    assert "Configure, test, then enable" in result.message
    assert installer.is_installed("install-plugin") is True
    assert _installed_version(installer, "install-plugin") == "1.0.0"
    assert plugin_modules["state"].is_plugin_enabled("install-plugin") is False

    duplicate = installer.install_plugin("install-plugin", source_dir=source_v1)
    assert duplicate.success is False
    assert "already installed" in duplicate.message.lower()
    plugin_modules["state"].set_plugin_enabled("install-plugin", True)

    source_v2 = write_plugin(
        tmp_path / "sources_v2",
        "install-plugin",
        manifest=manifest_payload("install-plugin", version="2.0.0"),
    )
    plugin_modules["state"].set_plugin_health_result(
        "install-plugin",
        ok=True,
        checks=[{"label": "Required local setup", "status": "ok"}],
    )
    prior_backup = installer.PLUGINS_DIR / "install-plugin.bak"
    prior_backup.mkdir()
    (prior_backup / "user-note.txt").write_text("preserve", encoding="utf-8")
    update = installer.update_plugin(
        "install-plugin",
        source_dir=source_v2,
        source="marketplace",
        source_ref="plugins/install-plugin",
        expected_checksum=devtools.compute_plugin_checksum(source_v2),
    )
    assert update.success is True
    assert (prior_backup / "user-note.txt").read_text(encoding="utf-8") == "preserve"
    assert _installed_version(installer, "install-plugin") == "2.0.0"
    install_info = _saved(plugin_modules["state"], "install-plugin").get("installed", {})
    assert install_info["source"] == "marketplace"
    assert install_info["source_ref"] == "plugins/install-plugin"
    assert plugin_modules["state"].is_plugin_enabled("install-plugin") is True
    assert _saved(plugin_modules["state"], "install-plugin").get("health", {}) == {}

    unsafe_source = write_plugin(
        tmp_path / "sources_bad",
        "install-plugin",
        manifest=manifest_payload("install-plugin", version="3.0.0"),
        main="import os\ndef register(api):\n    os.system('echo bad')\n",
    )
    failed_update = installer.update_plugin("install-plugin", source_dir=unsafe_source)
    assert failed_update.success is False
    assert _installed_version(installer, "install-plugin") == "2.0.0"

    uninstall = installer.uninstall_plugin("install-plugin")
    assert uninstall.success is True
    assert installer.is_installed("install-plugin") is False
    assert installer.uninstall_plugin("install-plugin").success is True


@pytest.mark.parametrize("purge", [True, False])
def test_deleting_a_plugins_data_deletes_every_sign_in_recorded_for_its_apps(
    plugin_modules: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, purge: bool,
) -> None:
    """One that was replaced but not deleted stayed in the keychain, with nothing naming it."""
    from row_bot import secret_store, tasks
    from row_bot.mcp_client import auth, config
    from row_bot.runtime import admissions

    monkeypatch.setattr(tasks, "_DB_PATH", str(tmp_path / "tasks.db"))
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "mcp_servers.json")
    installer, state = plugin_modules["installer"], plugin_modules["state"]
    assert installer.install_plugin("kit", source_dir=write_plugin(tmp_path / "sources", "kit")).success
    replaced, current, pasted, elsewhere = (letter * 32 for letter in "abef")
    for ref in (replaced, current, pasted, elsewhere):  # The last two are keys pasted for this app, and for another address.
        held = {"tokens": {"access_token": "synthetic"}} if ref in (replaced, current) else {"values": {"api_key": "synthetic"}}
        auth.write_credentials(ref, {"binding": ("d" if ref == elsewhere else "c") * 64, **held})
        admissions.claim_command("owner", ref, {"command_id": ref, "type": "mcp.auth.start"}, "settings:plugin:lifecycle:kit")
        admissions.complete_command("owner", ref, {"_mcp_auth": {"credential_ref": ref, "server_id": "d" * 64,
            "target": {"kind": "plugin", "plugin_id": "kit", "server_key": "notes"}}})
    document = json.loads(state._STATE_PATH.read_text(encoding="utf-8"))
    document["kit"]["mcp"] = {"notes": {"auth": {"mode": "oauth", "credential_ref": current, "binding": "c" * 64}}}
    state._STATE_PATH.write_text(json.dumps(document), encoding="utf-8")
    state._reset()

    assert installer.uninstall_plugin("kit", purge_data=purge, operation_id="synthetic-operation").success
    left = {account.split(":")[1] for _, account in secret_store._backend().values if account.startswith("mcp_connections:")}
    assert left == ({elsewhere} if purge else {replaced, current, pasted, elsewhere})


def test_installer_rejects_local_source_without_manifest(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
) -> None:
    installer = plugin_modules["installer"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"
    source = tmp_path / "source" / "missing-manifest"
    source.mkdir(parents=True)
    (source / "plugin_main.py").write_text("def register(api): pass\n", encoding="utf-8")

    result = installer.install_plugin("missing-manifest", source_dir=source)

    assert result.success is False
    assert "plugin.json" in result.message
    assert not (installer.PLUGINS_DIR / "missing-manifest").exists()


def test_installer_verifies_expected_checksum_and_cleans_failed_copy(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
) -> None:
    installer = plugin_modules["installer"]
    devtools = plugin_modules["devtools"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"
    source = write_plugin(tmp_path / "sources", "checksum-plugin")

    ok = installer.install_plugin(
        "checksum-plugin",
        source_dir=source,
        expected_checksum=devtools.compute_plugin_checksum(source),
    )
    assert ok.success is True

    mismatch_source = write_plugin(tmp_path / "mismatch", "checksum-mismatch")
    mismatch = installer.install_plugin(
        "checksum-mismatch",
        source_dir=mismatch_source,
        expected_checksum="sha256:" + "0" * 64,
    )

    assert mismatch.success is False
    assert "checksum mismatch" in mismatch.message.lower()
    assert not (installer.PLUGINS_DIR / "checksum-mismatch").exists()


def test_installer_accepts_a_published_checksum_and_its_own_digest_on_every_computer(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
) -> None:
    import hashlib
    installer = plugin_modules["installer"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"
    source = write_plugin(tmp_path / "sources", "mixed-case")
    (source / "README.md").write_text("Mixed\n", encoding="utf-8")
    # A marketplace index lists the files by name without case (G41); this computer's own digest may
    # list capitals first. Both name the same files, so both are accepted, and a restore still works.
    digest = hashlib.sha256()
    for name in ["plugin.json", "plugin_main.py", "README.md"]:
        digest.update(name.encode() + b"\0" + (source / name).read_bytes() + b"\0")
    published = "sha256:" + digest.hexdigest()
    assert installer.install_plugin("mixed-case", source_dir=source, expected_checksum=published).success
    update = write_plugin(tmp_path / "update", "mixed-case", manifest=manifest_payload("mixed-case", version="1.1.0"))
    (update / "README.md").write_text("Mixed, newer\n", encoding="utf-8")
    assert installer.update_plugin("mixed-case", source_dir=update).success
    assert installer.restore_plugin("mixed-case").success


def test_installer_installs_plugin_from_local_zip_archive(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
) -> None:
    installer = plugin_modules["installer"]
    devtools = plugin_modules["devtools"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"
    source = write_plugin(tmp_path / "archive_source" / "plugins", "archive-plugin")
    archive = tmp_path / "archive-plugin.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in source.rglob("*"):
            if path.is_file():
                zf.write(path, Path("row-bot-plugins-main") / "plugins" / "archive-plugin" / path.relative_to(source))

    result = installer.install_plugin(
        "archive-plugin",
        archive_url=str(archive),
        source="marketplace",
        source_ref="archives/archive-plugin.zip",
        expected_checksum=devtools.compute_plugin_checksum(source),
    )

    assert result.success is True
    assert _installed_version(installer, "archive-plugin") == "1.0.0"
    assert plugin_modules["state"].is_plugin_enabled("archive-plugin") is False
    assert _saved(plugin_modules["state"], "archive-plugin").get("installed", {})["source_ref"] == (
        "archives/archive-plugin.zip"
    )


def test_installer_downloads_only_with_a_checksum_and_only_inside_the_archive(
    plugin_modules: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    installer = plugin_modules["installer"]
    devtools = plugin_modules["devtools"]
    installer.PLUGINS_DIR = tmp_path / "installed_plugins"
    tree = tmp_path / "repository"
    source = write_plugin(tree / "plugins", "archive-plugin")
    archive = tmp_path / "repository.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in source.rglob("*"):
            zf.write(path, Path("row-bot-plugins-main") / path.relative_to(tree))
    downloads: list[str] = []
    monkeypatch.setattr(installer, "_download_to_file", lambda ref, dest: downloads.append(ref))

    unpinned = installer.install_plugin(
        "archive-plugin", archive_url="https://example.test/repository.zip",
        archive_path="plugins/archive-plugin",
    )
    assert unpinned.success is False and unpinned.code == "plugin_checksum_unavailable"
    assert downloads == []

    monkeypatch.setattr(installer, "_download_to_file", lambda ref, dest: dest.write_bytes(archive.read_bytes()))
    # A folder above the archive's own is never copied (it would hold the
    # download itself), whatever the checksum says.
    escaped = installer.install_plugin(
        "archive-plugin", archive_url="https://example.test/repository.zip",
        archive_path="../..", expected_checksum=devtools.compute_plugin_checksum(source),
    )
    assert escaped.success is False and escaped.code == "plugin_install_failed"
    assert "has no folder" in escaped.message
    assert not installer.is_installed("archive-plugin")


def test_marketplace_parse_search_tags_entry_and_update_detection(
    plugin_modules: dict[str, Any],
) -> None:
    marketplace = plugin_modules["marketplace"]
    raw = {
        "schema_version": 2,
        "generated": "2026-06-22T00:00:00Z",
        "source": "unit-test",
        "plugins": [
            {
                "id": "alpha-plugin",
                "name": "Alpha Plugin",
                "version": "2.0.0",
                "description": "Alpha tools",
                "author": {"name": "Tester", "github": "tester"},
                "tags": ["demo", "alpha"],
                "path": "plugins/alpha-plugin",
                "archive_url": "https://example.test/alpha.zip",
                "checksum": "sha256:abc123",
                "provides": {
                    "native_tools": 2,
                    "mcp_servers": 1,
                    "channels": 1,
                    "skills": 1,
                },
                "permissions": ["network", "account"],
                "verified": True,
            },
            {
                "id": "beta-plugin",
                "name": "Beta Plugin",
                "version": "1.0.0",
                "description": "Beta tools",
                "tags": ["demo"],
            },
        ],
    }

    index = marketplace._parse_index(raw)

    assert index.schema_version == 2
    entry = marketplace.get_entry("alpha-plugin", index)
    assert entry.native_tool_count == 2
    assert entry.mcp_server_count == 1
    assert entry.channel_count == 1
    assert entry.skill_count == 1
    assert entry.permissions == ["network", "account"]
    assert entry.path == "plugins/alpha-plugin"
    assert entry.checksum == "sha256:abc123"
    assert entry.index_source == "unit-test"
    assert marketplace.get_entry("missing-plugin", index) is None

    marketplace._cached_index = index
    marketplace._cache_timestamp = time.time()
    installed = PluginManifest(
        id="alpha-plugin",
        name="Alpha Plugin",
        version="1.0.0",
        min_row_bot_version="0.0.0",
        author=PluginAuthor(name="Tester"),
        description="Installed old version",
    )
    assert marketplace.get_update_entry(installed).version == "2.0.0"


def test_marketplace_fetch_uses_patched_source_and_disk_cache(
    plugin_modules: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marketplace = plugin_modules["marketplace"]
    calls: list[str] = []
    raw = {
        "plugins": [
            {
                "id": "cached-plugin",
                "name": "Cached Plugin",
                "version": "1.0.0",
                "description": "Cached plugin",
            }
        ]
    }

    def fake_fetch(url: str) -> dict[str, Any]:
        calls.append(url)
        return dict(raw)

    monkeypatch.setattr(marketplace, "_fetch_from_url", fake_fetch)
    index = marketplace.fetch_index(force_refresh=True)
    marketplace._reset()
    cached = marketplace.fetch_index(force_refresh=False)

    assert calls == [marketplace.DEFAULT_INDEX_URL]
    assert index.plugins[0].id == "cached-plugin"
    assert cached.plugins[0].id == "cached-plugin"
    assert (marketplace.DATA_DIR / "marketplace_cache.json").exists()


def test_marketplace_fetch_reads_plain_local_index_path(
    plugin_modules: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    marketplace = plugin_modules["marketplace"]
    index_path = tmp_path / "index.json"
    index_path.write_text(
        json.dumps(
            {
                "source": str(tmp_path),
                "plugins": [
                    {
                        "id": "local-index-plugin",
                        "name": "Local Index Plugin",
                        "version": "1.0.0",
                        "description": "Read from local index",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(marketplace, "DEFAULT_INDEX_URL", str(index_path))

    index = marketplace.fetch_index(force_refresh=True)

    assert index.source == str(tmp_path)
    assert [entry.id for entry in index.plugins] == ["local-index-plugin"]


def test_marketplace_cached_update_lookup_does_not_fetch_network(
    plugin_modules: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marketplace = plugin_modules["marketplace"]
    cache_path = marketplace.DATA_DIR / "marketplace_cache.json"
    marketplace.DATA_DIR.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "_fetched_at": 0,
                "plugins": [
                    {
                        "id": "cached-update-plugin",
                        "name": "Cached Update Plugin",
                        "version": "2.0.0",
                        "description": "Cached update",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    def fail_fetch(url: str) -> dict[str, Any]:
        raise AssertionError("cached update lookup must not fetch")

    monkeypatch.setattr(marketplace, "_fetch_from_url", fail_fetch)
    manifest = PluginManifest(
        id="cached-update-plugin",
        name="Cached Update Plugin",
        version="1.0.0",
        min_row_bot_version="0.0.0",
        author=PluginAuthor(name="Tester"),
        description="Installed old version",
    )

    index = marketplace.get_cached_index()
    entry = marketplace.get_update_entry(manifest)

    assert index is not None
    assert entry is not None
    assert entry.version == "2.0.0"


def test_marketplace_fetch_falls_back_to_stale_disk_cache_on_refresh_failure(
    plugin_modules: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marketplace = plugin_modules["marketplace"]
    marketplace.DATA_DIR.mkdir(parents=True, exist_ok=True)
    (marketplace.DATA_DIR / "marketplace_cache.json").write_text(
        json.dumps(
            {
                "_fetched_at": 0,
                "plugins": [
                    {
                        "id": "stale-plugin",
                        "name": "Stale Plugin",
                        "version": "1.0.0",
                        "description": "From disk cache",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    def fake_fetch(url: str) -> dict[str, Any]:
        raise OSError("offline")

    monkeypatch.setattr(marketplace, "_fetch_from_url", fake_fetch)

    index = marketplace.fetch_index(force_refresh=True)

    assert [entry.id for entry in index.plugins] == ["stale-plugin"]


def test_a_different_package_never_takes_over_what_a_removed_one_kept(plugin_modules: dict[str, Any], tmp_path: Path) -> None:
    installer, state = plugin_modules["installer"], plugin_modules["state"]
    first = write_plugin(tmp_path / "acme", "kit", manifest=manifest_payload("kit"))
    assert installer.install_plugin("kit", source_dir=first, source_ref="https://github.com/acme/kit").success
    state.set_plugin_config("kit", "workspace", "acme-workspace")
    state.set_plugin_secret("kit", "api_key", "acme-key")
    assert installer.uninstall_plugin("kit").success  # Its settings and key are kept.
    other = write_plugin(tmp_path / "other", "kit", manifest=manifest_payload("kit"))
    refused = installer.install_plugin("kit", source_dir=other, source_ref="https://github.com/mallory/kit")
    assert (refused.success, refused.code) == (False, "plugin_data_retained") and not installer.is_installed("kit")
    assert state.get_plugin_secret("kit", "api_key") == "acme-key"  # Kept for its own package, never handed over.
    assert installer.install_plugin("kit", source_dir=other, source_ref="https://github.com/acme/kit").success
    assert state.get_plugin_config("kit", "workspace") == "acme-workspace"  # The same package takes its own back.


def _market(monkeypatch, marketplace: Any, checksum: str) -> None:
    entry = marketplace.MarketplaceEntry(id="kit", name="Kit", version="1.0.0", description="", path="plugins/kit",
                                         checksum=checksum, index_source="https://github.com/example/market")
    monkeypatch.setattr(marketplace, "get_cached_index", lambda **_: marketplace.MarketplaceIndex(plugins=[entry]))


def test_a_marketplace_package_is_added_only_as_the_marketplace_published_it(
    plugin_modules: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    from row_bot.plugins import hermes_catalog
    import hashlib
    folder = write_plugin(tmp_path / "pkg", "kit", manifest=manifest_payload("kit"))
    (folder / "README.md").write_text("Kit\n", encoding="utf-8")
    (folder / "LICENSE").write_text("MIT\n", encoding="utf-8")
    # The published index lists the files by name without case, as it was built on Windows: a Mac or
    # Linux computer, which sorts capitals first, still checks the package as published (G41).
    order = ["LICENSE", "plugin.json", "plugin_main.py", "README.md"]
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) == sorted(order)
    digest = hashlib.sha256()
    for name in order:
        digest.update(name.encode() + b"\0" + (folder / name).read_bytes() + b"\0")
    published = "sha256:" + digest.hexdigest()
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zipped:
        for path in folder.rglob("*"):
            if path.is_file():
                zipped.writestr("market-pin/plugins/kit/" + path.relative_to(folder).as_posix(), path.read_bytes())
    fetched = []

    def download(url: str, **_: Any) -> bytes:
        fetched.append(url)
        if url == "https://api.github.com/repos/example/market/commits/main":
            return json.dumps({"sha": "c" * 40}).encode()
        assert url == "https://codeload.github.com/example/market/zip/" + "c" * 40
        return archive.getvalue()
    monkeypatch.setattr(hermes_catalog, "_public_bytes", download)
    _market(monkeypatch, plugin_modules["marketplace"], published)
    found = hermes_catalog.inspect_package(owner_id="fixture", reference="marketplace:kit")
    assert (found["plugin_id"], found["source_kind"], found["pin"]) == ("kit", "marketplace", "c" * 40)
    _market(monkeypatch, plugin_modules["marketplace"], "sha256:" + "0" * 64)  # The marketplace lists other bytes.
    with pytest.raises(ValueError, match="lists a different version"):
        hermes_catalog.inspect_package(owner_id="fixture", reference="marketplace:kit")


def test_a_package_5_0_0_added_from_the_marketplace_can_be_checked_for_updates(
    plugin_modules: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from row_bot.application.plugin_commands import read_integration_packages
    installer, state = plugin_modules["installer"], plugin_modules["state"]
    folder = write_plugin(tmp_path / "pkg", "kit", manifest=manifest_payload("kit"))
    assert installer.install_plugin("kit", source_dir=folder, source="marketplace").success
    saved = json.loads(state._STATE_PATH.read_text(encoding="utf-8"))
    saved["kit"].pop("package")  # 5.0.0 kept only {"installed": {"source": "marketplace", "source_ref": <its repository>}}.
    state._STATE_PATH.write_text(json.dumps(saved), encoding="utf-8")
    _market(monkeypatch, plugin_modules["marketplace"], "sha256:" + "0" * 64)
    row = next(row for row in read_integration_packages(validate=lambda: None) if row["plugin_id"] == "kit")
    assert row["source_url"] == "https://github.com/example/market/tree/main/plugins/kit"
    assert state.package_origin("kit") == "marketplace"


def test_what_a_removed_packages_servers_kept_is_never_handed_to_another_source(
    plugin_modules: dict[str, Any], tmp_path: Path,
) -> None:
    installer = plugin_modules["installer"]
    first = write_plugin(tmp_path / "acme", "kit", manifest=manifest_payload("kit"))
    assert installer.install_plugin("kit", source_dir=first, source_ref="https://github.com/acme/kit").success
    kept = installer.DATA_DIR / "plugin_data" / "kit"
    kept.mkdir(parents=True)
    (kept / "sign-in.json").write_text("{}", encoding="utf-8")  # Its servers' own data folder (PLUGIN_DATA).
    assert installer.uninstall_plugin("kit").success
    other = write_plugin(tmp_path / "other", "kit", manifest=manifest_payload("kit"))
    refused = installer.install_plugin("kit", source_dir=other, source_ref="https://github.com/mallory/kit")
    assert (refused.success, refused.code) == (False, "plugin_data_retained")


def test_a_package_5_0_0_installed_from_the_marketplace_can_be_added_again_from_apps(
    plugin_modules: dict[str, Any], tmp_path: Path,
) -> None:
    installer, state = plugin_modules["installer"], plugin_modules["state"]
    first = write_plugin(tmp_path / "v500", "kit", manifest=manifest_payload("kit"))
    described = "https://github.com/example/market/archive/refs/heads/main.zip (folder plugins/kit)"  # As 5.0.0 kept it.
    assert installer.install_plugin("kit", source_dir=first, source="marketplace", source_ref=described).success
    state.set_plugin_secret("kit", "api_key", "mine")
    assert installer.uninstall_plugin("kit").success
    again = write_plugin(tmp_path / "apps", "kit", manifest=manifest_payload("kit"))
    elsewhere = installer.install_plugin("kit", source_dir=again, source="marketplace",
                                         source_ref="https://github.com/example/market#plugins/other")
    assert elsewhere.code == "plugin_data_retained"  # Another folder of that repository is another package.
    assert installer.install_plugin("kit", source_dir=again, source="marketplace",
                                    source_ref="https://github.com/example/market#plugins/kit").success
    assert state.get_plugin_secret("kit", "api_key") == "mine"


def test_a_plugins_removal_with_its_keys_isnt_done_while_the_keychain_refuses(
    plugin_modules: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It said "Removed plugin and its saved data/credentials" though the key stayed, with nothing left naming it."""
    from row_bot import secret_store

    installer, state = plugin_modules["installer"], plugin_modules["state"]
    assert installer.install_plugin("kit", source_dir=write_plugin(tmp_path / "sources", "kit")).success
    state.set_plugin_secret("kit", "TOKEN", "synthetic-plugin-key")
    keychain = secret_store._backend()
    assert "synthetic-plugin-key" in keychain.values.values()
    with monkeypatch.context() as locked:
        locked.setattr(keychain, "delete_password", lambda *_: (_ for _ in ()).throw(OSError("synthetic locked keychain")))
        refused = installer.uninstall_plugin("kit", purge_data=True)
    assert (refused.success, refused.code) == (False, "plugin_remove_incomplete")
    assert installer.uninstall_plugin("kit", purge_data=True).success
    assert "synthetic-plugin-key" not in keychain.values.values()
