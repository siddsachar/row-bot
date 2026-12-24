"""Small signed catalog packs, made with a key that lives only in the test's memory."""
from __future__ import annotations

import base64
import json
import lzma
from pathlib import Path

import pytest

from row_bot.integrations import pack
import scripts.catalog_pack as release

NOW = 1_797_000_000.0  # 11 December 2026.


def throwaway_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    return Ed25519PrivateKey.generate()


def public(key) -> dict[str, str]:
    raw = release.public_bytes(key)
    return {pack.key_id(raw): base64.b64encode(raw).decode("ascii")}


def write_parts(package: Path, *, app: str = "Example", captured_at: float = NOW) -> None:
    """The parts of a tiny catalog with one app, laid out as the application folder has them."""
    from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
    entries = marketplace.registry_entries({"servers": [{
        "server": {"name": "org.example/one", "version": "1.0.0", "title": app, "description": "Fixture",
                   "remotes": [{"type": "streamable-http", "url": "https://mcp.example.org/mcp"}]},
        "_meta": {"io.modelcontextprotocol.registry/official": {"status": "active", "updatedAt": "2026-12-01T00:00:00Z"}}}]})
    snapshot = registry_snapshot.build_snapshot(entries, captured_at=captured_at, watermark="2026-12-01T00:00:00Z",
                                                left_out={"nothing_to_set_up": 0, "same_address": 0})
    digest = json.loads(lzma.decompress(snapshot).partition(b"\n")[0])["digest"]
    apps = [{"id": "example", "name": app, "publisher": "Example", "category": "developer", "summary": "Fixture",
             "refs": ["registry:org.example"], "variants": ["hosted_mcp"]}]
    parts = {
        "apps.json": {"schema_version": pack.PARTS["apps.json"][1], "apps": apps},
        "broker_apps.json": {"schema_version": 1, "composio": ["Example"]},
        "icons.json": {"schema_version": 1, "icons": {}},
        "skills.json": {"schema_version": 1, "skills": []},
        "recommended_servers.json": [],
        "registry_snapshot.jsonl.xz": snapshot,
        "registry_signals.json.xz": registry_signals.encode(captured_at=captured_at, snapshot_digest=digest,
                                                            repositories={}, records={}),
    }
    for name, value in parts.items():
        path = package / pack.PARTS[name][0] / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode("utf-8"))


def write_signed(key, *, version: str, release_version: str = "9.8.7") -> dict:
    """Sign the parts in the package ``pack`` points at, without the release's own checks."""
    manifest = release.build_manifest(pack.shipped, version=version, release=release_version, captured_at=NOW)
    pack.shipped_manifest().write_text(json.dumps(release.sign_manifest(manifest, key)), encoding="utf-8")
    return manifest


def refuse(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Run the app on as if it had started with its catalog refused and none kept. The caller clears
    ``catalog_readers()`` afterwards."""
    from row_bot.integrations import apps
    from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
    nothing = pack.Pack("refused", (tmp_path / "nothing").joinpath, reason="pack_signature_invalid")
    monkeypatch.setattr(pack, "current", lambda: nothing)
    monkeypatch.setattr(apps, "_PATH", pack.part("apps.json"))
    monkeypatch.setattr(registry_snapshot, "SHIPPED", pack.part("registry_snapshot.jsonl.xz"))
    monkeypatch.setattr(registry_signals, "SHIPPED", pack.part("registry_signals.json.xz"))
    monkeypatch.setattr(marketplace, "CATALOG_PATH", pack.part("recommended_servers.json"))
    monkeypatch.setattr(marketplace, "CURATED_STARTER_CATALOG", marketplace._load_curated_catalog())
    for reader in catalog_readers():
        reader.cache_clear()


def catalog_readers() -> tuple:
    """What reads a part of the pack once and remembers it."""
    from row_bot.integrations import apps, brokers, icons, sources
    return (apps.catalog, apps.digest, apps.way_at, apps._name_index, apps._topics, apps._shared_hosts, apps._blanks, apps._app_names,
            apps._product_names, brokers.app_names, icons.marks, sources.featured_skills)


def use_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, key) -> Path:
    """Point the app at a package folder of its own, trusting ``key`` alone."""
    package = tmp_path / "package"
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(pack, "_PACKAGE", package)
    monkeypatch.setattr(pack, "PUBLIC_KEYS", public(key))
    return package
