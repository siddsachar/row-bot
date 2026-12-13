from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

from fastapi import FastAPI
import pytest
from starlette.testclient import TestClient

from row_bot.access.config import AccessConfig
from row_bot.access.middleware import AccessMiddleware
from row_bot.access.request_context import SessionIdentity
from row_bot.client_assets import AssetValidationError, install_client_assets, load_client_assets


@pytest.fixture
def build(tmp_path: Path) -> Path:
    root = tmp_path / "client"
    (root / "assets").mkdir(parents=True)
    (root / ".vite").mkdir()
    files = {"index.html": b'<html><head><script>window.theme="dark";</script></head><body><script type="module" src="/app-v2/assets/index-abcdef12.js"></script></body></html>',
             "app.webmanifest": b'{"name":"Row-Bot fixture"}',
             "service-worker.js": b"self.addEventListener('fetch', () => {});",
             "icon-192.png": b"fixture-192",
             "icon-512.png": b"fixture-512",
             "icon-maskable-192.png": b"fixture-maskable-192",
             "icon-maskable-512.png": b"fixture-maskable-512",
             "screenshot-phone.webp": b"fixture-phone",
             "screenshot-wide.webp": b"fixture-wide",
             "assets/index-abcdef12.js": b"export const fixture = true;",
             "assets/index-abcdef12.css": b"body { color: black }"}
    for name, data in files.items():
        (root / name).write_bytes(data)
    (root / "asset-manifest.json").write_text(json.dumps({"version": 1, "files": {
        name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)} for name, data in files.items()}}))
    (root / ".vite/manifest.json").write_text(json.dumps({"index.html": {
        "file": "assets/index-abcdef12.js", "isEntry": True, "css": ["assets/index-abcdef12.css"]}}))
    return root


def client(root: Path, *, mode: str = "desktop", middleware: bool = True) -> TestClient:
    app = FastAPI()
    @app.get("/")
    def root_route():
        return {"surface": "existing root fixture"}
    @app.get("/connect")
    def connect():
        return {"surface": "connect"}
    @app.get("/mobile/pair")
    def pair():
        return {"surface": "pair"}
    install_client_assets(app, asset_root=root)
    install_client_assets(app, asset_root=root)
    host = AccessMiddleware(app, config=AccessConfig.build(deployment_mode=mode, allowed_hosts=("localhost",)),
                            session_authenticator=lambda scope, _provenance: SessionIdentity(device_id="fixture", session_id="fixture")
                            if (b"x-fixture-session", b"yes") in scope["headers"] else None) if middleware else app
    return TestClient(host, base_url="http://localhost:8080", client=("127.0.0.1", 51000), follow_redirects=False)


def test_dual_host_cache_history_and_private_manifest(build: Path) -> None:
    host = client(build)
    assert host.get("/").json() == {"surface": "existing root fixture"}
    assert host.get("/app-v2").headers["location"] == "/app-v2/"
    # Reloading a Home tab stays on that tab (B406).
    assert host.get("/app-v2?tab=monitor").headers["location"] == "/app-v2/?tab=monitor"
    shell = host.get("/app-v2/")
    assert shell.status_code == 200 and shell.headers["cache-control"] == "no-store"
    assert "sha256-" in shell.headers["content-security-policy"]
    assert "frame-src 'self' blob: https://www.youtube-nocookie.com" in shell.headers["content-security-policy"]
    assert "object-src 'none'" in shell.headers["content-security-policy"]
    directives = dict(part.strip().split(' ', 1) for part in shell.headers["content-security-policy"].split(';') if part.strip())
    assert directives['media-src'].split() == ["'self'", 'blob:']
    # The app refuses every frame, its own origin's too: generated pages, app views and
    # published decks are served from this origin, and must never frame approval cards.
    assert directives['frame-ancestors'].split() == ["'none'"]
    assert shell.headers["x-frame-options"] == "DENY"
    # Inline PDF attachments come from their own address, framed same-origin; no plugins.
    assert directives['frame-src'].split() == ["'self'", 'blob:', 'https://www.youtube-nocookie.com']
    assert directives['object-src'].split() == ["'none'"]
    # The page reaches only its own origin: Live voice providers are relayed by the host.
    assert directives['connect-src'].split() == ["'self'"]
    assert host.get("/app-v2/conversations/fixture", headers={"Accept": "text/html"}).content == shell.content
    assert host.head("/app-v2/").content == b""
    assert host.head("/app-v2/").headers["content-length"] == str(len(shell.content))
    asset = host.get("/app-v2/assets/index-abcdef12.js")
    assert "immutable" in asset.headers["cache-control"]
    assert asset.headers["x-content-type-options"] == "nosniff"
    for name in ("mermaid.min.js", "vis-network.min.js", "plotly.min.js"):
        runtime = host.get("/app-v2/runtime/" + name)
        assert runtime.status_code == 200
        assert runtime.headers["content-type"].startswith("text/javascript")
        assert runtime.headers["x-content-type-options"] == "nosniff"
    for path in (".vite/manifest.json", "asset-manifest.json", "assets/missing.js", "assets/missing", "secret.txt", "%252e%252e/secret", "a%5cb"):
        assert host.get("/app-v2/" + path, headers={"Accept": "text/html"}).status_code == 404
    assert host.get("/app-v2/conversation").status_code == 404
    # The person's own signed-in window (A0): the client's pages still take no POST.
    signed_in = {"Origin": "http://localhost:8080", "x-fixture-session": "yes"}
    assert host.post("/app-v2/", headers=signed_in).status_code == 405


def test_assets_require_same_host_auth_and_pairing_remains_public(build: Path) -> None:
    host = client(build, mode="server")
    assert host.get("/app-v2/", headers={"Accept": "text/html"}).headers["location"].startswith("/connect?")
    assert host.get("/app-v2/assets/index-abcdef12.js").status_code == 401
    assert host.get("/app-v2/", headers={"x-fixture-session": "yes"}).status_code == 200
    assert host.get("/app-v2/", headers={"Host": "foreign.invalid"}).status_code == 400
    assert host.get("/connect").status_code == host.get("/mobile/pair").status_code == 200
    assert client(build, middleware=False).get("/app-v2/").status_code == 401


def test_a_phone_can_install_the_app_before_signing_in_and_nothing_else_opens(build: Path) -> None:
    """Browsers fetch the app manifest without the session cookie, so a sign-in on it made Edge and
    Chrome say the hosted Row-Bot "can't be installed" (10 Nov, Railway)."""
    host = client(build, mode="server")
    manifest = host.get("/app-v2/app.webmanifest")
    assert manifest.status_code == 200 and manifest.json() == {"name": "Row-Bot fixture"}
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert host.get("/app-v2/icon-192.png").content == b"fixture-192"
    assert host.get("/app-v2/icon-512.png").content == b"fixture-512"
    assert host.get("/app-v2/icon-maskable-512.png").content == b"fixture-maskable-512"
    assert host.get("/app-v2/screenshot-phone.webp").content == b"fixture-phone"
    # The service worker, the app and its code still need a sign-in.
    for path in ("/app-v2/service-worker.js", "/app-v2/assets/index-abcdef12.js", "/app-v2/index.html"):
        assert host.get(path).status_code == 401
    assert host.get("/app-v2/", headers={"Accept": "text/html"}).headers["location"].startswith("/connect?")


def test_missing_build_does_not_break_existing_root(tmp_path: Path) -> None:
    host = client(tmp_path / "absent")
    assert host.get("/").status_code == 200
    assert host.get("/app-v2/").status_code == 503


def test_missing_preview_runtime_preserves_existing_root_and_fails_new_client_safely(build: Path, monkeypatch) -> None:
    from row_bot.designer.runtime import loader
    def missing():
        raise OSError("private runtime path")
    monkeypatch.setattr(loader, "read_runtime_assets", missing)
    host = client(build)
    assert host.get("/").status_code == 200
    response = host.get("/app-v2/")
    assert response.status_code == 503
    assert "private runtime path" not in response.text


def test_preloaded_bytes_remain_exact_after_disk_swap(build: Path) -> None:
    host = client(build)
    expected = host.get("/app-v2/assets/index-abcdef12.js").content
    (build / "assets/index-abcdef12.js").write_text("private replacement")
    assert host.get("/app-v2/assets/index-abcdef12.js").content == expected
    with pytest.raises(AssetValidationError):
        load_client_assets(build)


@pytest.mark.parametrize("change", ["path", "hash", "size", "version", "unhashed", "missing_chunk", "missing_asset", "missing_public_shell"])
def test_rejects_manifest_and_vite_corruption(build: Path, change: str) -> None:
    path = build / "asset-manifest.json"
    manifest = json.loads(path.read_text())
    if change == "path":
        manifest["files"]["../private"] = manifest["files"].pop("assets/index-abcdef12.js")
    elif change == "hash":
        manifest["files"]["index.html"]["sha256"] = "a" * 64
    elif change == "size":
        manifest["files"]["index.html"]["size"] = 90 * 1024 * 1024
    elif change == "version":
        manifest["version"] = 2
    elif change == "unhashed":
        manifest["files"]["assets/plain.js"] = manifest["files"].pop("assets/index-abcdef12.js")
    elif change == "missing_public_shell":
        manifest["files"].pop("service-worker.js")
    else:
        vite = json.loads((build / ".vite/manifest.json").read_text())
        vite["index.html"]["imports" if change == "missing_chunk" else "css"] = ["missing"]
        (build / ".vite/manifest.json").write_text(json.dumps(vite))
    path.write_text(json.dumps(manifest))
    with pytest.raises(AssetValidationError):
        load_client_assets(build)


def test_reparse_boundary_is_rejected_without_os_symlink_permission(build: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = Path.lstat
    class LinkedStat:
        st_mode = 0o120777
        st_file_attributes = 0x400
    monkeypatch.setattr(Path, "lstat", lambda path, **kwargs: LinkedStat() if path == build / "assets" else original(path, **kwargs))
    with pytest.raises(AssetValidationError):
        load_client_assets(build)


def _add_overlay(root: Path, *, entry: bool = True) -> None:
    overlay = b'<html><head><script>window.overlay="theme";</script></head><body><script type="module" src="/app-v2/assets/buddy-overlay-abcdef12.js"></script></body></html>'
    (root / "buddy-overlay.html").write_bytes(overlay)
    (root / "assets/buddy-overlay-abcdef12.js").write_bytes(b"export const buddy = true;")
    manifest = json.loads((root / "asset-manifest.json").read_text())
    for name in ("buddy-overlay.html", "assets/buddy-overlay-abcdef12.js"):
        data = (root / name).read_bytes()
        manifest["files"][name] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    (root / "asset-manifest.json").write_text(json.dumps(manifest))
    vite = json.loads((root / ".vite/manifest.json").read_text())
    vite["buddy-overlay.html"] = {"file": "assets/buddy-overlay-abcdef12.js", "isEntry": entry}
    (root / ".vite/manifest.json").write_text(json.dumps(vite))


def test_desktop_buddy_document_is_its_own_shell_with_its_own_policy(build: Path) -> None:
    _add_overlay(build)
    host = client(build)
    html = {"Accept": "text/html"}
    overlay = host.get("/app-v2/buddy-overlay", headers=html)
    shell = host.get("/app-v2/")
    assert overlay.status_code == 200 and b"window.overlay" in overlay.content
    assert overlay.headers["cache-control"] == "no-store"
    assert overlay.headers["x-frame-options"] == "DENY"
    # Each document's policy allows exactly its own inline bootstrap.
    overlay_hash = "'sha256-" + base64.b64encode(hashlib.sha256(b'window.overlay="theme";').digest()).decode() + "'"
    shell_hash = "'sha256-" + base64.b64encode(hashlib.sha256(b'window.theme="dark";').digest()).decode() + "'"
    assert overlay_hash in overlay.headers["content-security-policy"]
    assert shell_hash not in overlay.headers["content-security-policy"]
    assert overlay_hash not in shell.headers["content-security-policy"]
    # The document is never served as a cacheable asset or to non-page loads.
    direct = host.get("/app-v2/buddy-overlay.html", headers=html)
    assert direct.content == overlay.content and direct.headers["cache-control"] == "no-store"
    assert host.get("/app-v2/buddy-overlay", headers={"Accept": "application/json"}).status_code == 404
    assert host.head("/app-v2/buddy-overlay").headers["content-length"] == str(len(overlay.content))
    assert "immutable" in host.get("/app-v2/assets/buddy-overlay-abcdef12.js").headers["cache-control"]


def test_missing_or_undeclared_buddy_document(build: Path) -> None:
    host = client(build)
    missing = host.get("/app-v2/buddy-overlay", headers={"Accept": "text/html"})
    assert missing.status_code == 503 and b"Buddy is not built" in missing.content
    assert host.get("/app-v2/").status_code == 200
    _add_overlay(build, entry=False)
    with pytest.raises(AssetValidationError):
        load_client_assets(build)
