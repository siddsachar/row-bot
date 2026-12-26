from __future__ import annotations

import json
import sys

import pytest


pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]


def test_smoke_app_main_parses_command_and_returns_status(monkeypatch, capsys) -> None:
    import scripts.smoke_app as smoke_app

    captured = {}

    def fake_run_app_smoke(**kwargs):
        captured.update(kwargs)
        result = smoke_app.SmokeResult(ok=True, port=kwargs["port"])
        result.add("PASS", "fake smoke")
        return result

    monkeypatch.setattr(smoke_app, "run_app_smoke", fake_run_app_smoke)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "smoke_app.py",
            "--port",
            "8124",
            "--timeout",
            "3",
            "--cwd",
            ".",
            "--no-root-check",
            "--public-probes",
            "--",
            "python",
            "app.py",
        ],
    )

    assert smoke_app.main() == 0
    assert captured["port"] == 8124
    assert captured["timeout"] == 3
    assert captured["check_root"] is False
    assert captured["public_probes"] is True
    # A bare `python` runs with the smoke's own interpreter (the virtual environment's).
    assert captured["command"] == [sys.executable, "app.py"]
    assert "[PASS] fake smoke" in capsys.readouterr().out


@pytest.mark.parametrize("public_probes", [False, True])
def test_smoke_app_selects_authenticated_or_public_probe_contract(
    monkeypatch, tmp_path, public_probes
) -> None:
    import scripts.smoke_app as smoke_app

    captured: dict[str, object] = {"requests": []}

    class FakeProcess:
        pid = 12345
        returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    class FakeResponse:
        status = 200

        def __init__(self, body: bytes):
            self._body = body

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self, _limit=None):
            return self._body

    def fake_popen(*_args, **kwargs):
        captured["env"] = kwargs["env"]
        return FakeProcess()

    def fake_urlopen(request, timeout=None):
        captured["requests"].append(request)
        url = request.full_url if hasattr(request, "full_url") else str(request)
        if url.endswith("/api/launcher-ping"):
            return FakeResponse(b'{"app":"row-bot"}')
        if url.endswith("/api/startup-state"):
            return FakeResponse(json.dumps({"ready": True}).encode())
        if url.endswith("/healthz"):
            return FakeResponse(json.dumps({"ok": True, "status": "alive"}).encode())
        if url.endswith("/readyz"):
            return FakeResponse(json.dumps({"ok": True, "status": "ready"}).encode())
        return FakeResponse(b"")

    monkeypatch.setenv("ROW_BOT_INSTALL_COUNT", "1")
    monkeypatch.setattr(smoke_app, "_port_open", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(smoke_app.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(smoke_app.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(smoke_app, "_http_get", lambda url: (
        (307, "/app-v2/", b"") if url.endswith(":8125/") else (200, "", b'<div id="root"></div>')))

    result = smoke_app.run_app_smoke(
        command=["python", "app.py"],
        cwd=tmp_path,
        port=8125,
        timeout=1,
        wait_startup_ready=True,
        public_probes=public_probes,
        data_dir=tmp_path / "data",
    )

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["ROW_BOT_INSTALL_COUNT"] == "0"  # the smoked app is never counted as an installation
    secret = env[smoke_app.LAUNCH_SECRET_ENV]
    assert isinstance(secret, str)
    assert len(secret) >= 32
    requests = captured["requests"]
    probes = [
        request
        for request in requests
        if hasattr(request, "full_url")
        and request.full_url.endswith(
            ("/api/launcher-ping", "/api/startup-state", "/healthz", "/readyz")
        )
    ]
    assert len(probes) == 2
    if public_probes:
        assert [request.full_url.rsplit("/", 1)[-1] for request in probes] == [
            "healthz",
            "readyz",
        ]
        assert all(request.get_header("Authorization") is None for request in probes)
    else:
        assert all(
            request.get_header("Authorization") == f"Bearer {secret}"
            for request in probes
        )
    assert result.ok is True
    assert secret not in repr(result.messages)


def test_the_installed_app_a_layout_smoke_starts_is_never_counted_as_an_installation(monkeypatch, tmp_path) -> None:
    import scripts.smoke_install_layout as layout

    started: dict[str, object] = {}
    monkeypatch.setenv("ROW_BOT_INSTALL_COUNT", "1")
    monkeypatch.setattr(layout.subprocess, "Popen", lambda *_args, **kwargs: started.update(kwargs))
    monkeypatch.setattr(layout, "_job_owning_tree", lambda _process: None)

    launcher = layout.Launcher(["Row-Bot"], tmp_path / "data", tmp_path / "launcher.log")
    launcher._out.close()

    assert started["env"]["ROW_BOT_INSTALL_COUNT"] == "0"
    assert started["env"]["ROW_BOT_DATA_DIR"] == str(tmp_path / "data")
