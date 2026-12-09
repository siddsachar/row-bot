"""Settings › Storage › Models and runtimes through the API: where they are, and moving them.

The move is chosen in the desktop app's own folder picker on this computer; another device sees where they are
but can't move them.
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from row_bot import data_paths, downloads_location
from tests.subsystem.client_protocol.test_protocol_security import _native_proof, bootstrap, client_app

pytestmark = pytest.mark.subsystem

LOCATION = "/api/v1/storage/downloads"


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    (folder / "local_models").mkdir(parents=True)
    (folder / "local_models" / "qwen.gguf").write_bytes(b"m" * 4096)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folder))
    monkeypatch.delenv(data_paths.DOWNLOADS_DIR_ENV, raising=False)
    monkeypatch.setattr(downloads_location, "_MOVE", downloads_location.Move())
    yield folder
    downloads_location.wait(10)


def _pick(client, proof, headers, path: Path) -> str:
    """A folder picked in the desktop window's chooser, claimed as this session's grant (as the app does)."""
    picked = client.post("/api/v1/native/selections/complete", headers={"Origin": "http://localhost"},
                         json={**proof, "selection_kind": "folder", "intent_id": str(uuid4()),
                               "intent": "settings_folder", "conversation_id": None,
                               "destination": "settings", "path": str(path)})
    assert picked.status_code == 200, picked.text
    claimed = client.post("/api/v1/resources/folder-selection/claim", headers=headers,
                          json={"reference": picked.json()["reference"]})
    assert claimed.status_code == 200, claimed.text
    return claimed.json()["grant_id"]


def test_the_desktop_app_checks_then_moves_the_models_and_runtimes(data, tmp_path):
    target = tmp_path / "Models"
    target.mkdir()
    client, _service, _active = client_app()
    with client:
        proof, headers = _native_proof(client)
        view = client.get(LOCATION, headers=headers).json()
        assert view["move_available"] is True and view["in_data_folder"] is True
        assert view["size_bytes"] == 4096 and view["move"]["state"] == "idle"

        grant = _pick(client, proof, headers, target)
        plan = client.post(f"{LOCATION}/plan", headers=headers, json={"folder_grant": grant})
        assert plan.status_code == 200, plan.text
        assert (plan.json()["problem"], plan.json()["size_bytes"], plan.json()["started"]) == ("", 4096, False)
        assert not (target / "local_models").exists(), "checking moves nothing"

        moved = client.post(f"{LOCATION}/move", headers={**headers, "Idempotency-Key": str(uuid4())},
                            json={"folder_grant": grant})
        assert moved.status_code == 200, moved.text
        assert moved.json()["started"] is True
        downloads_location.wait(30)
        view = client.get(LOCATION, headers=headers).json()
        assert view["move"]["state"] == "done" and view["chosen"] is True and view["in_data_folder"] is False
    assert (target / "local_models" / "qwen.gguf").is_file() and not (data / "local_models").exists()


def test_another_device_sees_where_they_are_but_cannot_move_them(data, tmp_path):
    client, _service, _active = client_app(remote=True)
    with client:
        _handshake, headers = bootstrap(client)
        view = client.get(LOCATION, headers=headers)
        assert view.status_code == 200 and view.json()["move_available"] is False

        refused = client.post(f"{LOCATION}/plan", headers=headers, json={"folder_grant": "a" * 43})
        assert refused.status_code == 403
        back = client.post(f"{LOCATION}/plan", headers=headers, json={"folder_grant": None})
        assert back.status_code == 200 and back.json()["problem"] == "same_place"
    assert (data / "local_models" / "qwen.gguf").is_file()


def _projects_python(data: Path) -> Path:
    """The Python installed for the person's projects (L3-5), as python_runtime records it."""
    home = data / "runtimes" / "python" / "cpython-3.13.9"
    home.mkdir(parents=True)
    (home / "python.exe").write_bytes(b"MZ")
    (home.parent / "install.json").write_text('{"version": "3.13.9", "executable": "cpython-3.13.9/python.exe"}',
                                             encoding="utf-8")
    return home.parent


def test_storage_shows_the_python_for_projects_and_removes_it(data):
    folder = _projects_python(data)
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        held = sum(file.stat().st_size for file in folder.rglob("*") if file.is_file())
        view = client.get(LOCATION, headers=headers).json()
        assert view["projects_python"] == {"version": "3.13.9", "size_bytes": held}
        assert view["size_bytes"] >= 4096 + held, "the models and runtimes total includes it"

        removed = client.post(f"{LOCATION}/python/remove", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert removed.status_code == 200, removed.text
        assert removed.json()["projects_python"] is None
    assert not folder.exists()


def test_a_sandbox_cannot_remove_its_hosts_python(data, monkeypatch):
    folder = _projects_python(data)
    monkeypatch.setenv(data_paths.DOWNLOADS_DIR_ENV, str(data))
    client, _service, _active = client_app()
    with client:
        _proof, headers = _native_proof(client)
        refused = client.post(f"{LOCATION}/python/remove", headers={**headers, "Idempotency-Key": str(uuid4())})
        assert refused.status_code == 403
    assert (folder / "install.json").is_file()
