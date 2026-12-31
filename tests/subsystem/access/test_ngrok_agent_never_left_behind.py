"""An ngrok agent never stays behind, whenever its Row-Bot ends or its tunnel fails.

A process standing in for Row-Bot opens tunnels through the real pyngrok, which starts a program named ngrok that
these tests make: no real agent, account, setting or network. Its config file and its token are made up too.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterator
from pathlib import Path

import psutil
import pytest

import row_bot.tunnel as tunnel
from row_bot import owned_processes

pytestmark = [pytest.mark.platform, pytest.mark.slow]

# pyngrok runs "ngrok start --none ...": with Python named ngrok, that is this file, in the folder it runs in.
AGENT = """
import http.server, json, os, socketserver, sys, time

def say(words):
    print("t=2026-01-01T00:00:00+0000 " + words, flush=True)

class Api(http.server.BaseHTTPRequestHandler):
    def answer(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        self.answer(200, {"tunnels": []})
    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if MODE == "refuses":
            return self.answer(502, {"msg": "limited to 1 simultaneous ngrok agent sessions ERR_NGROK_108"})
        port = str(asked["addr"]).rsplit(":", 1)[-1]
        self.answer(201, {"name": asked["name"], "uri": "/api/tunnels/" + port, "proto": "https", "metrics": {},
                          "config": {"addr": port}, "public_url": f"https://managed-{port}.ngrok-free.app"})
    def log_message(self, *_args):
        pass

MODE = os.environ["FAKE_NGROK"]
say('lvl=info msg="open config file"')
if MODE == "refuses the token":
    time.sleep(0.5)  # the answer comes from ngrok, over the internet
    say('lvl=eror msg="session closing" err="The authtoken you specified is not valid. ERR_NGROK_107"')
    sys.exit(1)
if MODE == "never connects":
    time.sleep(300)
server = socketserver.TCPServer(("127.0.0.1", 0), Api)  # HTTPServer looks up this computer's name first
say(f'lvl=info msg="starting web service" addr=127.0.0.1:{server.server_address[1]}')
say('lvl=info msg="tunnel session started"')
say('lvl=info msg="client session established"')
server.serve_forever()
"""

ROW_BOT = """
import json, os, sys
from pyngrok import conf, process
import row_bot.tunnel as tunnel

folder, home, path = sys.argv[1:4]
os.environ["PYTHONHOME"] = home  # for the agent, which is a Python too
os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")
os.chdir(folder)
tunnel._ngrok_authtoken = lambda: "made-up-token"
conf.set_default(conf.PyngrokConfig(ngrok_path=os.path.join(folder, "ngrok" + (".exe" if os.name == "nt" else "")),
                                    config_path=os.path.join(folder, "ngrok.yml")))
provider, said, agents = tunnel.NgrokProvider(), [], []
for port in (8080, 8081):
    try:
        said.append(provider.start(port))
    except tunnel.TunnelError as error:
        said.append(str(error))
    agents.append([item.proc.pid for item in process._current_processes.values()])
recorded = [item["pid"] for item in tunnel.owned_processes._read(tunnel.owned_agents_path())]
provider.stop_all()
print(json.dumps({"said": said, "agents": agents, "recorded": recorded,
                  "left": tunnel.owned_agents_path().exists()}))
"""


@pytest.fixture
def folder(tmp_path) -> Path:
    (tmp_path / "start").write_text(textwrap.dedent(AGENT), encoding="utf-8")
    (tmp_path / "ngrok.yml").write_text("version: 2\n", encoding="utf-8")
    python = Path(getattr(sys, "_base_executable", "") or sys.executable).resolve()
    if sys.platform == "win32":
        shutil.copy2(python, tmp_path / "ngrok.exe")
    else:
        (tmp_path / "ngrok").symlink_to(python)
    return tmp_path


def _environment(folder: Path, mode: str) -> dict[str, str]:
    source = str(Path(tunnel.__file__).resolve().parents[1])
    return {**os.environ, "FAKE_NGROK": mode, "ROW_BOT_DATA_DIR": str(folder / "data"),
            "PYTHONPATH": os.pathsep.join([source, os.environ.get("PYTHONPATH", "")])}


def _row_bot(folder: Path, mode: str) -> subprocess.Popen:
    base = Path(getattr(sys, "_base_executable", "") or sys.executable).resolve().parent
    return subprocess.Popen([sys.executable, "-c", ROW_BOT, str(folder), sys.base_prefix, str(base)],
                            env=_environment(folder, mode), stdout=subprocess.PIPE, text=True)


def _outcome(folder: Path, mode: str) -> dict:
    process = _row_bot(folder, mode)
    try:
        out, _ = process.communicate(timeout=60)
    finally:
        started = psutil.Process(process.pid).children(recursive=True) if process.poll() is None else []
        process.kill()
        _end(started)
    return json.loads(out)


def _end(processes: list[psutil.Process]) -> None:
    for process in processes:
        if process.is_running():
            process.kill()


@pytest.fixture
def someone_elses_agent(folder) -> Iterator[psutil.Process]:
    """An ngrok that Row-Bot never started or recorded."""
    base = Path(getattr(sys, "_base_executable", "") or sys.executable).resolve().parent
    environment = {**_environment(folder, "never connects"), "PYTHONHOME": sys.base_prefix,
                   "PATH": str(base) + os.pathsep + os.environ.get("PATH", "")}
    program = str(folder / ("ngrok.exe" if sys.platform == "win32" else "ngrok"))
    process = subprocess.Popen([program, "start"], cwd=folder, env=environment, stdout=subprocess.DEVNULL)
    yield psutil.Process(process.pid)
    process.kill()
    process.wait(10)


def test_row_bot_ends_while_its_agent_still_connects(folder, someone_elses_agent) -> None:
    ledger = folder / "data" / "runtime" / "ngrok-agents.json"
    row_bot = _row_bot(folder, "never connects")
    started: list[psutil.Process] = []
    try:
        deadline = time.monotonic() + 60
        while not ledger.exists() and row_bot.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert row_bot.poll() is None
        started = psutil.Process(row_bot.pid).children(recursive=True)
        (entry,) = owned_processes._read(ledger)
        agent = psutil.Process(entry["pid"])

        row_bot.kill()
        row_bot.wait(10)
        # On Windows the environment's python.exe starts the real one, which ends a moment after it.
        while owned_processes.same_process(entry["owner_pid"], entry["owner_created"]):
            assert time.monotonic() < deadline
            time.sleep(0.02)

        if sys.platform == "win32":
            agent.wait(10)  # tied to its Row-Bot
            tunnel.cleanup_owned_agents(path=ledger)
        elif sys.platform == "darwin":  # a program there is named after the file its link leads to: Python
            assert owned_processes.cleanup(ledger) == 1
        else:
            assert tunnel.cleanup_owned_agents(path=ledger) == 1
        assert not agent.is_running() or agent.status() == psutil.STATUS_ZOMBIE
        assert not ledger.exists()
        assert someone_elses_agent.is_running()
    finally:
        row_bot.kill()
        _end(started)


@pytest.mark.parametrize(("mode", "words"), [
    ("refuses the token", "ngrok didn't accept the saved authtoken."),
    ("refuses", "as many agents running as it"),
])
def test_a_tunnel_that_fails_says_why_and_leaves_no_agent(folder, mode, words) -> None:
    outcome = _outcome(folder, mode)

    assert len(outcome["said"]) == 2
    assert all(words in said for said in outcome["said"])
    assert outcome["agents"] == [[], []]
    assert outcome["recorded"] == [] and not outcome["left"]


def test_two_tunnels_share_one_recorded_agent(folder) -> None:
    outcome = _outcome(folder, "opens")

    assert outcome["said"] == ["https://managed-8080.ngrok-free.app", "https://managed-8081.ngrok-free.app"]
    first, second = outcome["agents"]
    assert first == second == outcome["recorded"] and len(first) == 1
    assert not outcome["left"]
    assert not psutil.pid_exists(first[0]) or psutil.Process(first[0]).name() not in ("ngrok", "ngrok.exe")
