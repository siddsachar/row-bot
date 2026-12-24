from __future__ import annotations

from row_bot.computer_use.readiness import load_cua_manifest


def test_reviewed_manifest_is_exact_and_never_latest() -> None:
    manifest = load_cua_manifest()
    assert manifest["version"] == "0.64.4"
    assert manifest["tag"] == "cua-driver-rs-v0.64.4"
    assert manifest["commit"] == "cf3ce28f4a559b3d5a8427a3c8beda16c110566f"
    assert manifest["license"] == "MIT"
    assert manifest["reviewed_service_capabilities"] == ["verify_state", "invoke_menu"]
    assert {
        key: value["sha256"]
        for key, value in manifest["assets"].items()
    } == {
        "windows-x86_64": "fee3c0706c567ecec71fa179e7af76f5e742c28cce9d8d44ebccadf76bead18a",
        "windows-arm64": "e79b0e0f4e5b208b324f3c20241296463d9b2820e5d923d34c44f6decd971952",
        "macos-universal": "68435a040c22039c5a564631ad48bc2d79eaf7050a925eb90becd212e8dd7bd6",
    }
    for asset in manifest["assets"].values():
        assert len(asset["sha256"]) == 64
        assert "/cua-driver-rs-v0.64.4/" in asset["url"]
        assert "latest" not in asset["url"]
