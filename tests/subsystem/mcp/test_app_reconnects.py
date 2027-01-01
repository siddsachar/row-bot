"""A connected web app that lost its connection comes back when it is next used, and only then under the same rules
as any start (U193). A made-up app over HTTP on loopback; nothing here reaches a real service."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.mcp_transport]


class App:
    """A made-up app. ``mode``: how it answers now ("up", "away": closes without an answer, "refuses": 401,
    "forbids": 403, "forgot": a session it no longer knows, "cuts": takes the call and closes without an answer)."""

    def __init__(self) -> None:
        self.mode, self.opened, self.tried, self.calls = "up", 0, 0, []
        self.description = "Lists the post."
        app = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                asked = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))
                method = asked["method"]
                app.tried += method == "initialize"
                if app.mode == "cuts" and method == "tools/call":
                    app.calls.append(asked["params"]["arguments"])
                if app.mode == "away" or (app.mode == "cuts" and method == "tools/call"):
                    self.close_connection = True
                    return
                if app.mode in {"refuses", "forbids"}:
                    return self._send(401 if app.mode == "refuses" else 403)
                if app.mode == "forgot" and method != "initialize":
                    if self.headers.get("mcp-session-id") != str(app.opened) or app.opened == 1:
                        return self._send(404)
                result = None
                if method == "initialize":
                    app.opened += 1
                    result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                              "serverInfo": {"name": "Post office", "version": "1"}}
                elif method == "tools/list":
                    result = {"tools": [{"name": "list_post", "description": app.description,
                                         "inputSchema": {"type": "object", "properties": {"box": {"type": "string"}}}}]}
                elif method == "tools/call":
                    app.calls.append(asked["params"]["arguments"])
                    result = {"content": [{"type": "text", "text": "two letters"}]}
                self._send(200 if result else 202, {"jsonrpc": "2.0", "id": asked.get("id"), "result": result}
                           if result else None)

            def _send(self, code, value=None):
                body = json.dumps(value).encode() if value else b""
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.send_header("mcp-session-id", str(app.opened))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._send(405)

            do_DELETE = do_GET

            def log_message(self, *args):
                pass

        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.web.server_address[1]}/mcp"


@pytest.fixture
def post(monkeypatch):
    from row_bot.mcp_client import runtime
    app = App()
    app.cfg = {"enabled": True, "servers": {"Post office": {
        "enabled": True, "transport": "streamable_http", "url": app.url, "connect_timeout": 5, "tool_timeout": 20,
        "tools": {}}}}
    monkeypatch.setattr(runtime.mcp_config, "get_config", lambda: app.cfg)
    monkeypatch.setattr(runtime.mcp_config, "clear_agent_cache_if_loaded", lambda: None)
    app.runtime = runtime
    app.server = app.cfg["servers"]["Post office"]
    try:
        yield app
    finally:
        app.web.shutdown()
        runtime.shutdown()
        runtime._statuses.pop("Post office", None)
        runtime._catalog.pop("Post office", None)


def _start(post, *, accept: bool = True):
    post.runtime.discover_enabled_servers()
    owner = post.runtime._servers["Post office"]
    assert owner._ready.wait(10) and owner._connected_admitted
    if accept:
        info = post.runtime._catalog["Post office"]["list_post"]
        post.server["tools"] = {"catalog": {"list_post": {
            "description": info.description, "input_schema": info.input_schema, "effect": info.effect,
            "annotations": info.annotations}}}
    return owner


def _tool(post):
    [tool] = [tool for tool in post.runtime.get_langchain_tools(refresh=False) if tool.name.endswith("list_post")]
    return tool.func


def _lose(post, tool, mode: str = "away"):
    """One call that the app never answers: its connection is gone, and nothing says whether it was done."""
    owner = post.runtime._servers["Post office"]
    post.mode = mode
    with pytest.raises(RuntimeError, match="ended before it answered. If this was a change, check whether it was made"):
        tool(box="lost")
    assert owner._finished.wait(10)
    return owner


def _status(post):
    return post.runtime.get_passive_server_statuses(("Post office",))["Post office"]


def _no_wait(post, monkeypatch):
    monkeypatch.setattr(post.runtime, "_RECONNECT_FIRST_WAIT", 0.0)


def test_an_app_that_lost_its_connection_connects_again_when_it_is_next_used(post):
    _start(post)
    before = _tool(post)  # What a chat already open has.
    _lose(post, before, "cuts")
    post.mode = "up"
    assert "two letters" in before(box="next")
    assert "two letters" in _tool(post)(box="later")
    # The call that was cut is never made again: the app saw it once.
    assert post.calls == [{"box": "lost"}, {"box": "next"}, {"box": "later"}]
    assert post.opened == 2 and _status(post)["status"] == "connected"


def test_a_chat_that_began_while_it_was_away_can_use_it_too(post):
    _start(post)
    _lose(post, _tool(post))
    begun = _tool(post)
    post.mode = "up"
    assert "two letters" in begun(box="a")


def test_a_session_the_service_no_longer_knows_is_opened_again(post):
    """After a night asleep the service answers 404: the connection looks open, but no call can be made in it."""
    _start(post)
    tool = _tool(post)
    _lose(post, tool, "forgot")
    assert "two letters" in tool(box="a")
    assert post.calls == [{"box": "a"}] and post.opened == 2


def test_while_it_is_still_away_it_is_tried_once_then_waits(post, monkeypatch):
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    for _ in range(4):
        with pytest.raises(RuntimeError, match="so this wasn't done"):
            tool(box="b")
    assert post.tried == 2 and post.calls == []  # The start, and one new try for four uses.
    clock = time.monotonic
    monkeypatch.setattr(post.runtime, "_reconnect_clock", lambda: clock() + 31)
    post.mode = "up"
    assert "two letters" in tool(box="c")


def test_an_app_that_drops_every_call_never_loops(post):
    _start(post)
    tool = _tool(post)
    _lose(post, tool, "cuts")
    for _ in range(6):
        with pytest.raises(RuntimeError):
            tool(box="again")
    assert post.opened == 2 and len(post.calls) == 2


def test_uses_at_the_same_time_share_one_new_connection(post):
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode = "up"
    answers: list[str] = []
    uses = [threading.Thread(target=lambda: answers.append(tool(box="x"))) for _ in range(4)]
    for use in uses:
        use.start()
    for use in uses:
        use.join(15)
    assert len(answers) == 4 and all("two letters" in answer for answer in answers) and post.opened == 2


def test_tools_that_changed_meanwhile_wait_for_the_persons_review(post, monkeypatch):
    _no_wait(post, monkeypatch)
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode, post.description = "up", "Lists the post and sends it on."
    with pytest.raises(RuntimeError, match="revoked|changed"):
        tool(box="a")
    assert post.calls == [] and _status(post)["tools_changed"] == {"changed": 1}
    # Lost again while it waits for that review: it isn't tried again.
    post.mode, tried = "away", post.tried
    with pytest.raises(RuntimeError):
        post.runtime._call_tool_sync("Post office", "list_post", {})
    assert post.runtime._servers.get("Post office") is None or post.runtime._servers["Post office"]._finished.wait(10)
    with pytest.raises(RuntimeError, match="is not running"):
        post.runtime._call_tool_sync("Post office", "list_post", {})
    assert post.tried == tried


def test_a_tool_whose_access_changed_meanwhile_is_not_used_under_the_old_one(post):
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode = "up"
    post.server["tools"]["require_approval"] = ["list_post"]
    with pytest.raises(RuntimeError, match="policy changed"):
        tool(box="a")
    assert post.calls == []


@pytest.mark.parametrize("when", ["at the loss", "when it is tried again"])
def test_a_refused_sign_in_is_never_tried_again(post, monkeypatch, when):
    _no_wait(post, monkeypatch)
    owner = _start(post)
    tool = _tool(post)
    if when == "at the loss":
        post.mode = "refuses"
        with pytest.raises(RuntimeError, match="no longer accepts the saved sign-in"):
            tool(box="a")
        assert owner._finished.wait(10)
    else:
        _lose(post, tool)
        post.mode = "refuses"
        with pytest.raises(RuntimeError, match="no longer accepts the saved sign-in"):
            tool(box="a")
    tried = post.tried
    post.mode = "up"
    with pytest.raises(RuntimeError, match="no longer accepts the saved sign-in"):
        tool(box="b")
    assert post.tried == tried and post.calls == [] and _status(post)["sign_in_failed"]


def test_an_account_that_may_no_longer_use_it_is_not_tried_again(post, monkeypatch):
    _no_wait(post, monkeypatch)
    _start(post)
    tool = _tool(post)
    _lose(post, tool, "forbids")
    post.mode = "up"
    with pytest.raises(RuntimeError, match="is not running"):
        tool(box="a")
    assert (post.tried, post.calls) == (1, [])


def test_a_turn_stopped_while_it_connects_again_asks_the_app_nothing(post, monkeypatch):
    from row_bot.cancellation import CancellationScope, use_cancellation_scope
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode = "up"
    connect, scope = post.runtime.McpServerRuntime._connect, CancellationScope()

    async def stopped(self):
        scope.cancel()
        await asyncio.sleep(0.5)
        await connect(self)
    monkeypatch.setattr(post.runtime.McpServerRuntime, "_connect", stopped)
    with use_cancellation_scope(scope):
        assert tool(box="a") == "MCP tool call stopped by user."
    assert post.calls == []


def test_an_included_apps_own_spelling_of_the_same_address_is_the_same_app(post):
    """One started from its setup is read a little differently from one read when Row-Bot starts."""
    same, other = post.runtime._same_app, {**post.server, "auth": {"mode": "none"}}
    assert same({**post.server, "transport": "http", "source": {"kind": "plugin"}},
                {**post.server, "transport": "streamable_http", "source": {"kind": "plugin"}, "cwd": "x"})
    assert not same(post.server, {**post.server, "headers": {"X-Team": "b"}}) and not same(post.server, other)


@pytest.mark.parametrize("change", ["off", "all off", "removed", "another address", "stopped"])
def test_off_stays_off(post, monkeypatch, change):
    _no_wait(post, monkeypatch)
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode = "up"
    if change == "off":
        post.server["enabled"] = False
    elif change == "all off":
        post.cfg["enabled"] = False
    elif change == "removed":
        post.cfg["servers"].clear()
    elif change == "another address":
        post.server["url"] = post.url + "/other"
    else:
        post.runtime.stop_server("Post office")
    with pytest.raises(RuntimeError):
        tool(box="a")
    with pytest.raises(RuntimeError):
        post.runtime._call_tool_sync("Post office", "list_post", {})
    assert (post.tried, post.calls) == (1, [])


def test_turned_off_while_it_connects_again_it_never_opens(post, monkeypatch):
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    post.mode = "up"
    connect = post.runtime.McpServerRuntime._connect

    async def turned_off(self):
        post.server["enabled"] = False
        await connect(self)
    monkeypatch.setattr(post.runtime.McpServerRuntime, "_connect", turned_off)
    with pytest.raises(RuntimeError):
        tool(box="a")
    assert post.calls == [] and "Post office" not in post.runtime._servers


def test_an_app_that_never_connected_is_not_tried_again(post, monkeypatch):
    _no_wait(post, monkeypatch)
    post.mode = "away"
    post.runtime.discover_enabled_servers()
    owner = post.runtime._servers.get("Post office")
    assert owner is None or owner._finished.wait(15)
    post.mode = "up"
    for _ in range(2):
        with pytest.raises(RuntimeError, match="is not running"):
            post.runtime._call_tool_sync("Post office", "list_post", {})
    assert post.tried == 1


def test_a_local_program_is_never_started_again_by_itself(post):
    server = post.runtime.McpServerRuntime("Local", {"enabled": True, "transport": "stdio", "command": "synthetic"})
    server._connected_admitted = True
    server._note_loss(RuntimeError("gone"))
    assert "Local" not in post.runtime._lost


@pytest.mark.parametrize("back", [True, False])
def test_it_is_tried_once_by_itself_a_few_minutes_later(post, monkeypatch, back):
    monkeypatch.setattr(post.runtime, "_RECONNECT_BY_ITSELF", 0.2)
    _start(post)
    owner = _lose(post, _tool(post))
    post.mode = "up" if back else "away"
    ends = time.monotonic() + 10
    while time.monotonic() < ends and post.tried < 2:
        time.sleep(0.02)
    time.sleep(0.8)  # Long enough for more tries, if there were any.
    assert post.tried == 2 and post.calls == []
    assert (post.runtime._servers.get("Post office") not in (None, owner)) is back


def test_a_short_loss_is_no_problem_to_act_on_but_a_lasting_one_is(post, monkeypatch):
    from row_bot.integrations import facts
    _no_wait(post, monkeypatch)
    _start(post)
    tool = _tool(post)
    _lose(post, tool)
    setup = {"auth_mode": "none", "credential_configured": False, "inputs": [], "bindings": [], "requirements": [],
             "package_required": False, "catalog_accepted": True}

    def readiness():
        return facts.status("mcp", "installed", facts.mcp_blockers(setup, _status(post), enabled=True))["readiness"]
    assert _status(post)["status"] == "failed" and readiness() == "ready"
    for _ in range(3):
        with pytest.raises(RuntimeError, match="so this wasn't done"):
            tool(box="a")
    assert readiness() == "attention"
    post.mode = "up"  # Still tried when it is used, so a workflow at night finds it.
    assert "two letters" in tool(box="b") and readiness() == "ready"


@pytest.mark.slow
@pytest.mark.parametrize("kind", ["streamable_http", "sse"])
def test_a_real_server_that_restarted_is_used_again(kind, monkeypatch):
    """With the SDK's own server, over both web transports: the connection looks open until the first call after."""
    import socket

    import uvicorn
    from mcp.server.fastmcp import FastMCP

    from row_bot.mcp_client import runtime

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def serve():
        server = FastMCP("restarts")

        @server.tool()
        async def ping() -> str:
            return "pong"
        app = server.sse_app() if kind == "sse" else server.streamable_http_app()
        web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical",
                                            timeout_graceful_shutdown=1))
        thread = threading.Thread(target=web.run, daemon=True)
        thread.start()
        while not web.started:
            time.sleep(0.05)
        return web, thread

    def end(web, thread):
        web.should_exit = True
        thread.join(15)

    cfg = {"enabled": True, "servers": {"Real": {
        "enabled": True, "transport": kind, "url": f"http://127.0.0.1:{port}/" + ("sse" if kind == "sse" else "mcp"),
        "connect_timeout": 10, "tool_timeout": 20, "tools": {}}}}
    monkeypatch.setattr(runtime.mcp_config, "get_config", lambda: cfg)
    running = serve()
    try:
        runtime.discover_enabled_servers()
        assert runtime._servers["Real"]._ready.wait(10)
        [tool] = runtime.get_langchain_tools(refresh=False)
        assert "pong" in tool.func()
        end(*running)
        running = serve()
        with pytest.raises(RuntimeError, match="ended before it answered"):
            tool.func()
        assert "pong" in tool.func()
    finally:
        end(*running)
        runtime.shutdown()
        runtime._statuses.pop("Real", None)
        runtime._catalog.pop("Real", None)
