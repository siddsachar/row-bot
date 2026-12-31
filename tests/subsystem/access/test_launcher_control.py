from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from row_bot.access.launcher_control import (
    LAUNCHER_CONTROL_NONCE_HEADER,
    LAUNCHER_CONTROL_PORT_ENV,
    LAUNCH_SECRET_ENV,
    LauncherControlServer,
    LauncherControlStatus,
    _is_loopback,
    request_allow_foreground,
    request_launcher_relaunch,
    request_launcher_restart,
    request_open_browser,
    request_open_link,
    request_open_window,
    request_quit,
    request_layers,
    request_stage,
)


def _post(
    port: int,
    secret: str,
    nonce: str,
    path: str = "/v1/restart-child",
) -> int:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=b"",
        method="POST",
        headers={
            "Authorization": f"Bearer {secret}",
            LAUNCHER_CONTROL_NONCE_HEADER: nonce,
        },
    )
    with urllib.request.urlopen(request, timeout=2) as response:
        return int(response.status)


def test_launcher_control_accepts_one_authenticated_restart() -> None:
    restarted = threading.Event()
    server = LauncherControlServer(restarted.set, secret="s" * 43)
    port = server.start()
    try:
        result = request_launcher_restart(
            environ={
                LAUNCH_SECRET_ENV: server.secret,
                LAUNCHER_CONTROL_PORT_ENV: str(port),
            }
        )
        assert result.status is LauncherControlStatus.ACCEPTED
        assert result.restart_required is False
        assert restarted.wait(2)
    finally:
        server.stop()


def test_launcher_control_rejects_bad_secret_and_replay() -> None:
    called = threading.Event()
    server = LauncherControlServer(called.set, secret="v" * 43)
    port = server.start()
    nonce = "n" * 24
    try:
        with pytest.raises(urllib.error.HTTPError) as bad:
            _post(port, "wrong" * 12, nonce)
        assert bad.value.code == 403
        assert _post(port, server.secret, nonce) == 202
        with pytest.raises(urllib.error.HTTPError) as replay:
            _post(port, server.secret, nonce)
        assert replay.value.code == 409
        assert called.wait(2)
    finally:
        server.stop()


def test_launcher_control_accepts_authenticated_launcher_shutdown_once() -> None:
    restarted = threading.Event()
    shutdown = threading.Event()
    server = LauncherControlServer(
        restarted.set,
        shutdown_launcher=shutdown.set,
        secret="k" * 43,
    )
    port = server.start()
    nonce = "s" * 24
    try:
        assert (
            _post(port, server.secret, nonce, "/v1/shutdown-launcher") == 202
        )
        assert shutdown.wait(2)
        assert not restarted.is_set()
        with pytest.raises(urllib.error.HTTPError) as replay:
            _post(port, server.secret, nonce, "/v1/shutdown-launcher")
        assert replay.value.code == 409
    finally:
        server.stop()


def test_launcher_control_hides_shutdown_route_without_callback() -> None:
    server = LauncherControlServer(lambda: None, secret="h" * 43)
    port = server.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as missing:
            _post(port, server.secret, "m" * 24, "/v1/shutdown-launcher")
        assert missing.value.code == 404
    finally:
        server.stop()


def test_launcher_control_missing_or_dead_channel_requires_restart() -> None:
    missing = request_launcher_restart(environ={})
    assert missing.status is LauncherControlStatus.UNAVAILABLE
    assert missing.restart_required is True

    dead = request_launcher_restart(
        environ={
            LAUNCH_SECRET_ENV: "x" * 43,
            LAUNCHER_CONTROL_PORT_ENV: "1",
        },
        timeout=0.1,
    )
    assert dead.status is LauncherControlStatus.ERROR
    assert dead.restart_required is True


def test_launcher_control_environment_is_ephemeral_and_server_stops() -> None:
    server = LauncherControlServer(lambda: None, secret="z" * 43)
    port = server.start()
    assert server.child_environment() == {
        LAUNCH_SECRET_ENV: "z" * 43,
        LAUNCHER_CONTROL_PORT_ENV: str(port),
    }
    server.stop()
    assert server.port is None
    with pytest.raises(OSError):
        _post(port, "z" * 43, "q" * 24)


def test_open_window_needs_its_own_token_which_opens_nothing_else() -> None:
    """B214: a second start asks the running launcher to show its window."""
    opened = threading.Event()
    shutdown = threading.Event()
    server = LauncherControlServer(
        lambda: None,
        shutdown_launcher=shutdown.set,
        open_window=lambda: opened.set() or True,
        secret="s" * 43,
    )
    port = server.start()
    try:
        assert server.open_token and server.open_token != server.secret
        assert request_open_window(port, server.open_token) is LauncherControlStatus.ACCEPTED
        assert opened.is_set()
        with pytest.raises(urllib.error.HTTPError) as launch_secret:
            _post(port, server.secret, "a" * 24, "/v1/open-window")
        assert launch_secret.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as widened:
            _post(port, server.open_token, "b" * 24, "/v1/shutdown-launcher")
        assert widened.value.code == 403
        assert not shutdown.is_set()
    finally:
        server.stop()


def test_quit_needs_its_own_token_which_does_nothing_else() -> None:
    """VF8: the quit token, published in the data folder, quits and opens or restarts nothing."""
    quit_asked = threading.Event()
    opened = threading.Event()
    shutdown = threading.Event()
    restarted = threading.Event()
    server = LauncherControlServer(
        restarted.set,
        shutdown_launcher=shutdown.set,
        open_window=lambda: opened.set() or True,
        quit_launcher=quit_asked.set,
        secret="s" * 43,
    )
    port = server.start()
    try:
        assert len({server.quit_token, server.open_token, server.secret}) == 3
        for index, path in enumerate(("/v1/open-window", "/v1/shutdown-launcher", "/v1/restart-child")):
            with pytest.raises(urllib.error.HTTPError) as widened:
                _post(port, server.quit_token, f"{index}" * 24, path)
            assert widened.value.code == 403
        for index, token in enumerate((server.open_token, server.secret)):
            with pytest.raises(urllib.error.HTTPError) as other:
                _post(port, token, f"q{index}" * 12, "/v1/quit")
            assert other.value.code == 403
        assert not quit_asked.is_set()
        assert request_quit(port, server.quit_token) is LauncherControlStatus.ACCEPTED
        assert quit_asked.wait(2)
        assert not (opened.is_set() or shutdown.is_set() or restarted.is_set())
    finally:
        server.stop()


def test_quit_is_refused_without_its_token_or_from_a_web_page() -> None:
    """VF8: no token, a wrong one, or a browser page's request (it carries an Origin) never quits."""
    quit_asked = threading.Event()
    server = LauncherControlServer(lambda: None, quit_launcher=quit_asked.set)
    port = server.start()

    def post(headers: dict[str, str]) -> int:
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/quit", data=b"", method="POST", headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return int(response.status)
        except urllib.error.HTTPError as error:
            return error.code

    try:
        assert post({LAUNCHER_CONTROL_NONCE_HEADER: "n" * 24}) == 403
        assert post({"Authorization": "Bearer " + "w" * 43, LAUNCHER_CONTROL_NONCE_HEADER: "o" * 24}) == 403
        assert post({"Authorization": "Bearer " + server.quit_token, LAUNCHER_CONTROL_NONCE_HEADER: "p" * 24,
                     "Origin": "https://example.com"}) == 403
        assert post({"Authorization": "Bearer " + server.quit_token, LAUNCHER_CONTROL_NONCE_HEADER: "r" * 24,
                     "Origin": "null"}) == 403
        assert not quit_asked.is_set()
    finally:
        server.stop()


def test_open_browser_needs_the_open_token_and_only_opens_the_browser() -> None:
    """R31: the macOS menu-bar app's Open in Browser asks the launcher, which alone can sign the tab in."""
    browsed = threading.Event()
    windowed = threading.Event()
    quit_asked = threading.Event()
    server = LauncherControlServer(
        lambda: None,
        open_window=lambda: windowed.set() or True,
        open_browser=lambda: browsed.set() or True,
        quit_launcher=quit_asked.set,
        secret="s" * 43,
    )
    port = server.start()
    try:
        for index, token in enumerate((server.secret, server.quit_token, "w" * 43)):
            with pytest.raises(urllib.error.HTTPError) as refused:
                _post(port, token, f"b{index}" * 12, "/v1/open-browser")
            assert refused.value.code == 403
        assert not browsed.is_set()
        assert request_open_browser(port, server.open_token) is LauncherControlStatus.ACCEPTED
        assert browsed.is_set()
        assert not (windowed.is_set() or quit_asked.is_set())
    finally:
        server.stop()


def test_open_browser_is_refused_while_quitting_and_unavailable_in_server_mode() -> None:
    quitting = LauncherControlServer(lambda: None, open_browser=lambda: False)
    port = quitting.start()
    try:
        assert request_open_browser(port, quitting.open_token) is LauncherControlStatus.REJECTED
    finally:
        quitting.stop()
    server_mode = LauncherControlServer(lambda: None)
    port = server_mode.start()
    try:
        assert request_open_browser(port, server_mode.open_token) is LauncherControlStatus.UNAVAILABLE
    finally:
        server_mode.stop()


def test_open_window_is_refused_while_the_launcher_quits() -> None:
    server = LauncherControlServer(lambda: None, open_window=lambda: False)
    port = server.start()
    try:
        assert request_open_window(port, server.open_token) is LauncherControlStatus.REJECTED
    finally:
        server.stop()


def test_open_window_is_unavailable_without_a_window_and_fails_with_nobody_listening() -> None:
    server = LauncherControlServer(lambda: None)
    port = server.start()
    try:
        assert request_open_window(port, server.open_token) is LauncherControlStatus.UNAVAILABLE
    finally:
        server.stop()
    assert request_open_window(port, "t" * 43, timeout=0.5) is LauncherControlStatus.ERROR


_ADD_APP = "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2Fmcp"


def test_an_install_link_goes_with_the_open_token_and_only_opens_the_link() -> None:
    """EC-M1: a second start opened with a row-bot:// link hands the link to the running launcher."""
    links: list[str] = []
    windowed = threading.Event()
    server = LauncherControlServer(
        lambda: None,
        open_window=lambda: windowed.set() or True,
        open_link=lambda link: links.append(link) or True,
        secret="s" * 43,
    )
    port = server.start()
    try:
        assert request_open_link(port, server.open_token, _ADD_APP) is LauncherControlStatus.ACCEPTED
        assert links == [_ADD_APP] and not windowed.is_set()
        assert request_open_link(port, server.secret, _ADD_APP) is LauncherControlStatus.REJECTED
        assert links == [_ADD_APP]
    finally:
        server.stop()


@pytest.mark.parametrize(
    "link",
    [
        "row-bot://add-app?url=http%3A%2F%2Fmcp.example.com",
        "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com&command=calc",
        "row-bot://run?command=calc",
        "https://mcp.example.com",
        "row-bot://add-app?url=https%3A%2F%2Fmcp.example.com%2F%3Fapi_key%3Dsk-live-1",
        "",
    ],
)
def test_the_running_launcher_shows_that_it_refused_a_link_without_passing_it_on(link: str) -> None:
    links: list[str] = []
    server = LauncherControlServer(lambda: None, open_link=lambda value: links.append(value) or True)
    port = server.start()
    try:
        assert request_open_link(port, server.open_token, link) is LauncherControlStatus.ACCEPTED
        assert links == [""]
    finally:
        server.stop()


def test_an_install_link_needs_its_body_and_nothing_else_in_it() -> None:
    links: list[str] = []
    server = LauncherControlServer(lambda: None, open_link=lambda value: links.append(value) or True)
    port = server.start()
    try:
        for index, body in enumerate((b"", b"{}", b'{"link": "%s", "run": true}' % _ADD_APP.encode(), b"x" * 9000)):
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/open-link",
                data=body,
                method="POST",
                headers={"Authorization": f"Bearer {server.open_token}", LAUNCHER_CONTROL_NONCE_HEADER: f"{index}" * 24},
            )
            with pytest.raises(urllib.error.HTTPError) as refused:
                urllib.request.urlopen(request, timeout=2)
            assert refused.value.code == 400
        assert links == []
    finally:
        server.stop()


def test_an_install_link_is_unavailable_without_a_window_and_refused_while_quitting() -> None:
    server = LauncherControlServer(lambda: None)
    port = server.start()
    try:
        assert request_open_link(port, server.open_token, _ADD_APP) is LauncherControlStatus.UNAVAILABLE
    finally:
        server.stop()
    quitting = LauncherControlServer(lambda: None, open_link=lambda _link: False)
    port = quitting.start()
    try:
        assert request_open_link(port, quitting.open_token, _ADD_APP) is LauncherControlStatus.REJECTED
    finally:
        quitting.stop()


def test_a_refusal_arrives_whole_when_the_request_is_still_on_its_way(monkeypatch: pytest.MonkeyPatch) -> None:
    # Long enough that a slow test computer can't run it out.
    monkeypatch.setattr("row_bot.access.launcher_control._LAST_READ_S", 20.0, raising=False)
    server = LauncherControlServer(lambda: None, open_link=lambda _link: True)
    port = server.start()
    body = json.dumps({"link": _ADD_APP}).encode()
    try:
        for path, token, status in (
            ("/v1/open-window", server.open_token, b"404"),
            ("/v1/open-link", "wrong", b"403"),
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as line:
                line.sendall(
                    f"POST {path} HTTP/1.1\r\nHost: launcher\r\nAuthorization: Bearer {token}\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n".encode()
                )
                time.sleep(0.05)  # Refused by now; the body only comes after that.
                line.sendall(body)
                time.sleep(0.05)  # A reset, if there is one, is here before the answer is read.
                answer = b"".join(iter(lambda: line.recv(4096), b""))
            assert answer.split(b" ")[1] == status and answer.endswith(b"}")
    finally:
        server.stop()


def test_launcher_control_loopback_check_is_exact() -> None:
    assert _is_loopback("127.0.0.1")
    assert _is_loopback("::1")
    assert _is_loopback("::ffff:127.0.0.1")
    assert not _is_loopback("192.168.1.8")
    assert not _is_loopback("localhost")


def test_relaunch_needs_the_launch_secret_and_only_relaunches() -> None:
    """An update switch asks the launcher to quit with code 75 (and nothing else)."""
    relaunched = threading.Event()
    restarted = threading.Event()
    server = LauncherControlServer(
        restarted.set,
        relaunch_launcher=relaunched.set,
        open_window=lambda: True,
        secret="r" * 43,
    )
    port = server.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as with_open_token:
            _post(port, server.open_token, "c" * 24, "/v1/relaunch")
        assert with_open_token.value.code == 403
        result = request_launcher_relaunch(
            environ={LAUNCH_SECRET_ENV: server.secret, LAUNCHER_CONTROL_PORT_ENV: str(port)}
        )
        assert result.accepted
        assert relaunched.wait(2)
        assert not restarted.is_set()
    finally:
        server.stop()
    no_route = LauncherControlServer(lambda: None, secret="q" * 43)
    port = no_route.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as missing:
            _post(port, no_route.secret, "d" * 24, "/v1/relaunch")
        assert missing.value.code == 404
    finally:
        no_route.stop()
    assert request_launcher_relaunch(environ={}).accepted is False


def test_buddys_stage_opens_and_closes_only_with_the_launch_secret() -> None:
    """WP2: the server asks for the stage windows; the open token (published in the data folder) can't."""
    asked: list[bool] = []
    server = LauncherControlServer(lambda: None, stage=lambda show: asked.append(show) or show,
                                   open_window=lambda: True, secret="t" * 43)
    port = server.start()
    environ = {LAUNCH_SECRET_ENV: server.secret, LAUNCHER_CONTROL_PORT_ENV: str(port)}
    try:
        assert request_stage(True, environ=environ).accepted
        # The window process couldn't close it (no stage there): refused, so nothing waits on it.
        assert request_stage(False, environ=environ).status is LauncherControlStatus.REJECTED
        with pytest.raises(urllib.error.HTTPError) as with_open_token:
            _post(port, server.open_token, "e" * 24, "/v1/stage-show")
        assert with_open_token.value.code == 403
        assert asked == [True, False]
    finally:
        server.stop()
    no_window = LauncherControlServer(lambda: None, secret="u" * 43)
    port = no_window.start()
    try:
        result = request_stage(True, environ={LAUNCH_SECRET_ENV: no_window.secret,
                                              LAUNCHER_CONTROL_PORT_ENV: str(port)})
        assert result.accepted is False
    finally:
        no_window.stop()
    assert request_stage(True, environ={}).accepted is False


def test_the_app_windows_layers_leave_copies_of_the_screen_only_with_the_launch_secret() -> None:
    asked: list[bool] = []
    server = LauncherControlServer(lambda: None, layers=lambda leave: asked.append(leave) or leave,
                                   open_window=lambda: True, secret="v" * 43)
    port = server.start()
    environ = {LAUNCH_SECRET_ENV: server.secret, LAUNCHER_CONTROL_PORT_ENV: str(port)}
    try:
        assert request_layers(True, environ=environ).accepted
        assert request_layers(False, environ=environ).status is LauncherControlStatus.REJECTED
        with pytest.raises(urllib.error.HTTPError) as with_open_token:
            _post(port, server.open_token, "f" * 24, "/v1/layers-leave")
        assert with_open_token.value.code == 403
        assert asked == [True, False]
    finally:
        server.stop()
    assert request_layers(True, environ={}).accepted is False


def _post_body(port: int, token: str, nonce: str, path: str, body: bytes) -> int:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=body, method="POST",
        headers={"Authorization": f"Bearer {token}", LAUNCHER_CONTROL_NONCE_HEADER: nonce,
                 "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=2) as response:
        return int(response.status)


def test_allow_foreground_takes_only_a_process_id_and_only_with_the_launch_secret() -> None:
    """Computer use (Windows): the server asks the launcher to have its window let Cua Driver's process bring an
    app forward. Only with the secret, only a plain process id, and the window's answer is passed back."""
    asked: list[int] = []
    server = LauncherControlServer(lambda: None, allow_foreground=lambda pid: asked.append(pid) or pid == 5100,
                                   open_window=lambda: True, quit_launcher=lambda: None, secret="f" * 43)
    port = server.start()
    environ = {LAUNCH_SECRET_ENV: server.secret, LAUNCHER_CONTROL_PORT_ENV: str(port)}
    try:
        for index, token in enumerate((server.open_token, server.quit_token, "wrong" * 9)):
            with pytest.raises(urllib.error.HTTPError) as refused:
                _post_body(port, token, f"t{index}" * 12, "/v1/allow-foreground", b'{"pid":5100}')
            assert refused.value.code == 403
        for index, body in enumerate((b"", b'{"pid":true}', b'{"pid":-1}', b'{"pid":0}', b'{"pid":"5100"}',
                                      b'{"pid":5100.0}', b'{"pid":4294967296}', b'{"pid":5100,"x":1}', b"[5100]",
                                      b"not json", b'{"pid":' + b"1" * 70 + b"}")):
            with pytest.raises(urllib.error.HTTPError) as bad:
                _post_body(port, server.secret, f"b{index:02d}" * 8, "/v1/allow-foreground", body)
            assert bad.value.code == 400, body
        assert asked == []
        assert request_allow_foreground(5100, environ=environ).accepted
        # The window wasn't in front, or the process isn't one the server started: refused.
        assert request_allow_foreground(4242, environ=environ).status is LauncherControlStatus.REJECTED
        assert asked == [5100, 4242]
    finally:
        server.stop()
    no_window = LauncherControlServer(lambda: None, secret="g" * 43)
    port = no_window.start()
    try:
        result = request_allow_foreground(5100, environ={LAUNCH_SECRET_ENV: no_window.secret,
                                                         LAUNCHER_CONTROL_PORT_ENV: str(port)})
        assert result.accepted is False
    finally:
        no_window.stop()
    assert request_allow_foreground(5100, environ={}).status is LauncherControlStatus.UNAVAILABLE
