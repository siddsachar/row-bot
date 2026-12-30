"""The suite's local pages on 127.0.0.1 only, and their log: what a page sent (a field's value, a Save, a Submit)."""

from __future__ import annotations

import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEFAULT_PORT = 8231  # Clear of the ports other lanes use (8080, 8099, 8121-8139, 8151-8159, 8191-8198).


class _Handler(SimpleHTTPRequestHandler):
    log_path: Path

    def do_POST(self) -> None:  # noqa: N802 (http.server's name)
        if self.path != "/log":
            self.send_error(404)
            return
        length = min(int(self.headers.get("Content-Length") or 0), 64_000)
        try:
            entry = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self.send_error(400)
            return
        with self.server.lock:  # type: ignore[attr-defined]
            with self.server.log_path.open("a", encoding="utf-8") as log:  # type: ignore[attr-defined]
                log.write(json.dumps(entry) + "\n")
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # Quiet: nothing on the console.
        return


class PageServer:
    """Serves *root* at http://127.0.0.1:<port>/ and writes what the pages send to *log_path*."""

    def __init__(self, root: Path, log_path: Path, port: int = DEFAULT_PORT) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", port), partial(_Handler, directory=str(root)))
        self.server.lock = threading.Lock()  # type: ignore[attr-defined]
        self.server.log_path = log_path  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def point_log(self, log_path: Path) -> None:
        with self.server.lock:  # type: ignore[attr-defined]
            self.server.log_path = log_path  # type: ignore[attr-defined]

    def __enter__(self) -> "PageServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue
    return entries
