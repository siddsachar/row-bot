"""The server's front door: `/` opens the React client for every caller.

NiceGUI used to answer `/` on this computer (the legacy UI); the server is
plain FastAPI now and `/` redirects to `/app-v2/`, keeping the query, so old
bookmarks and scripts land in React. A remote browser without a session is
sent to Connect first, then to React.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.subsystem

_FRONT_DOOR = textwrap.dedent('''
    import json, sys
    from starlette.testclient import TestClient
    import row_bot.app as server
    peer = sys.argv[1]
    client = TestClient(server.app, base_url="http://localhost:8080", client=(peer, 50123))
    answers = {}
    for method, path in (("GET", "/?tab=workflows"), ("HEAD", "/"), ("GET", "/favicon.ico")):
        response = client.request(method, path, headers={"accept": "text/html"}, follow_redirects=False)
        answers[f"{method} {path}"] = [response.status_code, response.headers.get("location", ""),
                                       response.headers.get("content-type", "")]
    print(json.dumps(answers))
''')

_COMPRESSION = textwrap.dedent('''
    import json
    from starlette.applications import Starlette
    from starlette.responses import Response, StreamingResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient
    import row_bot.app as server
    outermost = server.app.user_middleware[0]
    def media(kind, streamed):
        async def pieces():
            yield b"x" * 5000
            yield b"x" * 5000
        return lambda request: (StreamingResponse(pieces(), media_type=kind, headers={"Content-Length": "10000"})
                                if streamed else Response(b"x" * 10000, media_type=kind))
    saved = {"Content-Disposition": "attachment; filename=notes.txt"}
    paths = {"json": "application/json", "page": "text/html", "script": "text/javascript", "svg": "image/svg+xml",
             "video": "video/mp4", "sound": "audio/mpeg", "picture": "image/png", "photo": "image/jpeg",
             "pdf": "application/pdf", "zip": "application/zip", "file": "application/octet-stream"}
    routes = [Route(f"/{name}{i}", media(kind, i)) for name, kind in paths.items() for i in (0, 1)]
    routes += [Route("/saved", lambda request: Response(b"x" * 10000, media_type="text/plain", headers=saved)),
               Route("/part", lambda request: Response(b"x" * 10000, 206, media_type="text/plain"))]
    client = TestClient(outermost.cls(Starlette(routes=routes), **outermost.kwargs))
    answers = {route.path[1:]: client.get(route.path, headers={"accept-encoding": "gzip"}) for route in routes}
    print(json.dumps({"order": [item.cls.__name__ for item in server.app.user_middleware][1:],
                      "gzipped": sorted(name for name, answer in answers.items()
                                        if answer.headers.get("content-encoding") == "gzip"),
                      "length": sorted(name for name, answer in answers.items()
                                       if answer.headers.get("content-length") == "10000"),
                      "whole": all(len(answer.content) == 10000 for answer in answers.values())}))
''')


def _probe(tmp_path, script: str, *args: str, **env: str):
    environment = {**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path / "data"), "ROW_BOT_TEST_MODE": "1", **env}
    result = subprocess.run([sys.executable, "-c", script, *args], env=environment,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_this_computer_opens_react_from_the_root(tmp_path) -> None:
    answers = _probe(tmp_path, _FRONT_DOOR, "127.0.0.1")

    assert answers["GET /?tab=workflows"][:2] == [307, "/app-v2/?tab=workflows"]
    assert answers["HEAD /"][:2] == [307, "/app-v2/"]
    assert answers["GET /favicon.ico"][0] == 200
    assert answers["GET /favicon.ico"][2] in {"image/x-icon", "image/vnd.microsoft.icon"}


def test_a_remote_browser_connects_first_and_then_opens_react(tmp_path) -> None:
    answers = _probe(tmp_path, _FRONT_DOOR, "203.0.113.7",
                     ROW_BOT_DEPLOYMENT_MODE="server", ROW_BOT_ALLOWED_HOSTS="localhost")

    assert answers["GET /?tab=workflows"][0] == 303
    assert answers["GET /?tab=workflows"][1].startswith("/connect?next=%2Fapp-v2%2F")


def test_text_leaves_compressed_outside_the_access_gate_and_media_as_it_is(tmp_path) -> None:
    sent = _probe(tmp_path, _COMPRESSION)

    assert sent["order"] == ["AccessMiddleware"]
    assert sent["whole"]
    assert sent["gzipped"] == sorted(f"{name}{i}" for name in ("json", "page", "script", "svg") for i in (0, 1))
    # A video's, a picture's or a saved file's length is known, so its progress and its end are too.
    assert sent["length"] == sorted([*(f"{name}{i}" for name in (
        "video", "sound", "picture", "photo", "pdf", "zip", "file") for i in (0, 1)), "saved", "part"])
