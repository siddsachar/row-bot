"""A fake Hugging Face Hub on loopback, enough for ``huggingface_hub.snapshot_download`` to download a model.

    with fake_hub(files={"config.json": b"{}", ...}) as hub:
        snapshot_download(repo_id=hub.repo_id, endpoint=hub.url, cache_dir=...)

Serves the repository (``/api/models/<repo>/revision/<rev>``), its file list (``.../tree/<rev>``) and each file
(``/<repo>/resolve/<commit>/<file>``, HEAD and GET, with the headers the real Hub sends). ``fail`` names files
whose download is cut off part way through, as a dropped connection does, that many times each; ``gets`` counts the GETs
of each file, so a test can see which files a second download fetched again. ``agents`` keeps each request's
User-Agent, ``tokens`` its Authorization and ``paths`` its path: like the real Hub it serves the list of AI coding agents its library asks for.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

COMMIT = "0123456789abcdef0123456789abcdef01234567"


@dataclass
class FakeHub:
    url: str
    repo_id: str
    files: dict[str, bytes]
    fail: Counter = field(default_factory=Counter)
    gets: Counter = field(default_factory=Counter)
    agents: list[str] = field(default_factory=list)
    tokens: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)


@contextmanager
def fake_hub(*, files: dict[str, bytes], repo_id: str = "fake-org/fake-search-model",
             fail: dict[str, int] | None = None) -> Iterator[FakeHub]:
    state = FakeHub(url="", repo_id=repo_id, files=dict(files), fail=Counter(fail or {}))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args) -> None:
            pass

        def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None,
                  *, head: bool = False) -> None:
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _file(self, head: bool) -> None:
            path = unquote(urlsplit(self.path).path)
            prefix = f"/{state.repo_id}/resolve/"
            if not path.startswith(prefix):
                self._send(404, b"{}", head=head)
                return
            _revision, _, name = path[len(prefix):].partition("/")
            body = state.files.get(name)
            if body is None:
                self._send(404, b"{}", {"X-Error-Code": "EntryNotFound"}, head=head)
                return
            headers = {"X-Repo-Commit": COMMIT, "ETag": f'"{hashlib.sha256(body).hexdigest()}"',
                       "Content-Type": "application/octet-stream", "Accept-Ranges": "bytes"}
            if head:
                self._send(200, body, headers, head=True)
                return
            with state.lock:
                state.gets[name] += 1
                cut = state.fail[name] > 0
                state.fail[name] -= 1
            start = 0
            ranged = self.headers.get("Range", "")
            if ranged.startswith("bytes=") and ranged[6:].split("-")[0].isdigit():
                start = int(ranged[6:].split("-")[0])
            part = body[start:]
            self.send_response(206 if start else 200)
            for header, value in headers.items():
                self.send_header(header, value)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            if cut:  # half of it, then the connection drops
                self.wfile.write(part[: len(part) // 2])
                self.wfile.flush()
                self.close_connection = True
                return
            self.wfile.write(part)

        def _keep(self) -> None:
            state.agents.append(self.headers.get("User-Agent", ""))
            state.tokens.append(self.headers.get("Authorization", ""))
            state.paths.append(unquote(urlsplit(self.path).path))

        def do_HEAD(self) -> None:
            self._keep()
            self._file(head=True)

        def do_GET(self) -> None:
            self._keep()
            path = unquote(urlsplit(self.path).path)
            if path == "/api/agent-harnesses":
                self._send(200, b'{"standardEnvVars": ["AI_AGENT"], "harnesses": {}}',
                           {"Content-Type": "application/json"})
                return
            if path.startswith(f"/api/models/{state.repo_id}/tree/"):
                body = json.dumps([
                    {"type": "file", "path": name, "size": len(data), "oid": hashlib.sha1(data).hexdigest()}
                    for name, data in sorted(state.files.items())
                ]).encode()
                self._send(200, body, {"Content-Type": "application/json"})
                return
            if path.startswith(f"/api/models/{state.repo_id}"):
                body = json.dumps({
                    "id": state.repo_id, "modelId": state.repo_id, "sha": COMMIT, "private": False,
                    "siblings": [{"rfilename": name} for name in sorted(state.files)],
                }).encode()
                self._send(200, body, {"Content-Type": "application/json"})
                return
            self._file(head=False)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, name="fake-hugging-face", daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


# Each file's bytes differ: the hub keeps one copy per content, so two files alike would share one GET.
SNAPSHOT_FILES = {
    "config.json": b'{"model_type": "bert"}',
    "model.safetensors": b"weights",
    "tokenizer.json": b'{"version": "1.0"}',
    "modules.json": json.dumps([
        {"idx": 0, "name": "0", "path": "", "type": "sentence_transformers.models.Transformer"},
        {"idx": 1, "name": "1", "path": "1_Pooling", "type": "sentence_transformers.models.Pooling"},
    ]).encode(),
    "1_Pooling/config.json": b'{"pooling_mode_cls_token": true}',
}


def write_snapshot(cache_root, repo_id: str = "mixedbread-ai/mxbai-embed-large-v1", *,
                   leave_out: tuple[str, ...] = ()):
    """A downloaded search model in a Hugging Face cache folder, without *leave_out* (a download that stopped)."""
    from pathlib import Path

    repo = Path(cache_root) / ("models--" + repo_id.replace("/", "--"))
    snapshot = repo / "snapshots" / COMMIT
    for name, body in SNAPSHOT_FILES.items():
        if name not in leave_out:
            (snapshot / name).parent.mkdir(parents=True, exist_ok=True)
            (snapshot / name).write_bytes(body)
    (repo / "refs").mkdir(parents=True, exist_ok=True)
    (repo / "refs" / "main").write_text(COMMIT, encoding="utf-8")
    return snapshot
