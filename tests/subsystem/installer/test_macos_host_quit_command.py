"""`row-bot --quit` on the Mac quits the Row-Bot that runs, and starts no second menu-bar app (R20).

Builds installer/macos/RowBotTrayHost.m with clang next to a fake bundled Python that only
records how it was started, then runs the host with ``--quit``. ``--version`` is asked the same way.
"""
from __future__ import annotations

import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot import install_layout as layout


pytestmark = [
    pytest.mark.subsystem,
    pytest.mark.installer,
    pytest.mark.platform,
    pytest.mark.skipif(sys.platform != "darwin", reason="the macOS tray host"),
]

SOURCE = Path("installer/macos/RowBotTrayHost.m")


@pytest.fixture(scope="module")
def host(tmp_path_factory) -> Path:
    if shutil.which("xcrun") is None:
        pytest.skip("needs the Xcode command line tools")
    folder = tmp_path_factory.mktemp("host")
    program = folder / "row-bot"
    result = subprocess.run(
        ["xcrun", "clang", "-fobjc-arc", "-fblocks", "-framework", "Cocoa", "-framework", "Security",
         "-mmacosx-version-min=14.0", str(SOURCE.resolve()), "-o", str(program)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    # A bare program's bundle is its folder: python/ and app/ beside it are the "bundled" version.
    python = folder / "python" / "bin" / "python3"
    python.parent.mkdir(parents=True)
    python.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$ROW_BOT_TEST_RECORD"\nexit "${ROW_BOT_TEST_EXIT:-0}"\n',
        encoding="utf-8",
    )
    python.chmod(0o755)
    (folder / "app").mkdir()
    (folder / "app" / "launcher.py").write_text("", encoding="utf-8")
    return program


def _quit(host: Path, tmp_path: Path, code: int) -> tuple[subprocess.CompletedProcess, list[str]]:
    record = tmp_path / "args.txt"
    env = {
        **os.environ,
        "ROW_BOT_DATA_DIR": str(tmp_path / "data"),
        "ROW_BOT_INSTALL_ROOT": str(tmp_path / "install"),
        "ROW_BOT_INSTALL_COUNT": "0",
        "ROW_BOT_TEST_RECORD": str(record),
        "ROW_BOT_TEST_EXIT": str(code),
    }
    result = subprocess.run([str(host), "--quit"], env=env, capture_output=True, text=True,
                            timeout=30, check=False)
    started = record.read_text(encoding="utf-8").splitlines() if record.exists() else []
    return result, started


@pytest.mark.parametrize("code", [0, 1])
def test_quit_runs_the_launchers_quit_and_returns_its_answer(host, tmp_path, code) -> None:
    result, started = _quit(host, tmp_path, code)

    assert started[1:] == ["--quit"] and started[0].endswith("app/launcher.py")
    assert result.returncode == code


def test_quit_opens_no_menu_bar_app_and_touches_no_launch_state(host, tmp_path) -> None:
    result, _started = _quit(host, tmp_path, 0)

    assert result.returncode == 0  # it returned: no menu-bar app's run loop was entered
    assert not (tmp_path / "install" / "state.json").exists()  # no launch was counted or rolled back


def _app(host: Path, tmp_path: Path, bundle: str) -> tuple[Path, Path, dict[str, str]]:
    """A Row-Bot.app of version *bundle* with the update 5.5.2 installed: its program, install root and environment."""
    contents = tmp_path / "Row-Bot.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    program = Path(shutil.copy2(host, contents / "MacOS" / "row-bot"))
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleIdentifier": "ai.row-bot.assistant", "CFBundleExecutable": "row-bot", "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": bundle}))
    install = tmp_path / "install"
    for folder in (contents / "Resources", install / "versions" / "5.5.2"):
        shutil.copytree(host.parent / "python", folder / "python")
        shutil.copytree(host.parent / "app", folder / "app")
    env = {**os.environ, "ROW_BOT_DATA_DIR": str(tmp_path / "data"), "ROW_BOT_INSTALL_ROOT": str(install),
           "ROW_BOT_INSTALL_COUNT": "0", "ROW_BOT_NO_MOVE_TO_APPLICATIONS": "1",
           "ROW_BOT_TEST_RECORD": str(tmp_path / "args.txt")}
    return program, install, env


# The app's version, the saved active version, its failed starts, and the version that would start.
STARTS = [
    ("5.5.2", None, 0, "5.5.2"),
    ("5.5.1", "5.5.2", 0, "5.5.2"),  # an update is the active version
    ("5.5.3", "5.5.2", 0, "5.5.3"),  # a newer app dragged in wins over it
    ("5.5.1", "9.9.9", 0, "5.5.1"),  # the active version's folder is gone
    ("5.5.1", "5.5.2", 2, "5.5.1"),  # the update failed twice: the next start goes back
]


def _saved_state(install: Path, bundle: str, state: str | None, failed: int) -> None:
    if state:
        layout.write_state(install, layout.InstallState(active=state, previous=bundle, pending_verification=True,
                                                        unverified_launches=failed))


def _everything(install: Path) -> dict[Path, bytes | None]:
    return {path: path.read_bytes() if path.is_file() else None for path in install.rglob("*")}


@pytest.mark.parametrize("bundle, state, failed, expected", STARTS)
def test_asking_for_the_version_prints_it_and_opens_nothing(host, tmp_path, bundle, state, failed, expected) -> None:
    """It used to open the app and print nothing: the terminal waited until Row-Bot was quit."""
    program, install, env = _app(host, tmp_path, bundle)
    _saved_state(install, bundle, state, failed)
    before = _everything(install)

    result = subprocess.run([str(program), "--version"], env=env, capture_output=True, text=True, timeout=30, check=False)

    assert (result.returncode, result.stdout) == (0, f"Row-Bot {expected}\n")
    assert not (tmp_path / "args.txt").exists() and not (tmp_path / "data").exists()
    assert _everything(install) == before


# Says how it was started, then what it was given to read, and ends as asked or when it is stopped.
LAUNCHER = '''#!/bin/sh
trap 'echo stopped; exit 43' TERM
env > "$ROW_BOT_TEST_RECORD.env"
pwd > "$ROW_BOT_TEST_RECORD.cwd"
echo "$0"
for word in "$@"; do echo "<$word>"; done
if [ -n "$ROW_BOT_TEST_WAIT" ]; then echo ready; while :; do sleep 0.1; done; fi
cat
echo problem >&2
exit "${ROW_BOT_TEST_EXIT:-0}"
'''


def _with_launcher(program: Path, install: Path) -> None:
    for folder in (program.parents[1] / "Resources", install / "versions" / "5.5.2"):
        (folder / "python" / "bin" / "python3").write_text(LAUNCHER, encoding="utf-8")


@pytest.mark.parametrize("bundle, state, failed, expected", STARTS)
def test_a_run_in_the_terminal_is_the_launchers_own(host, tmp_path, bundle, state, failed, expected) -> None:
    """`row-bot run` opened the app and ignored the task. The version is the one the app would start; no launch is
    counted, and the words, the input, both outputs and the exit code are the launcher's."""
    program, install, env = _app(host, tmp_path, bundle)
    _with_launcher(program, install)
    _saved_state(install, bundle, state, failed)
    before = _everything(install)
    work = tmp_path / "my work"
    work.mkdir()

    result = subprocess.run([str(program), "run", "--task", "two words", "", "é"], env={**env, "ROW_BOT_TEST_EXIT": "7"},
                            input="from the keyboard\n", capture_output=True, text=True, timeout=30, check=False, cwd=work)

    home = program.parents[1] / "Resources" if expected == bundle else install / "versions" / expected
    assert result.stdout.splitlines() == [
        str(home / "python" / "bin" / "python3"), f"<{home / 'app' / 'launcher.py'}>",
        "<run>", "<--task>", "<two words>", "<>", "<é>", "from the keyboard"]
    assert (result.stderr, result.returncode) == ("problem\n", 7)
    assert Path((tmp_path / "args.txt.cwd").read_text(encoding="utf-8").strip()).samefile(home / "app")
    assert _everything(install) == before


@pytest.mark.parametrize("words", [
    ["--help"], ["-h"], ["access", "list", "--json"], ["plugins", "validate", "my plugin"], ["--compact-chats"],
    ["--restore-data", "latest"], ["--restore-data=backup"],
], ids=" ".join)
def test_the_launchers_other_commands_run_in_the_terminal_and_the_app_writes_nothing(host, tmp_path, words) -> None:
    program, install, env = _app(host, tmp_path, "5.5.2")
    _with_launcher(program, install)

    result = subprocess.run([str(program), *words], env=env, input="", capture_output=True, text=True, timeout=30,
                            check=False)

    assert result.stdout.splitlines()[2:] == [f"<{word}>" for word in words]
    assert result.returncode == 0
    assert not (tmp_path / "data").exists() and not (install / "state.json").exists()


@pytest.mark.parametrize("word", ["--reset-db", "--reset-tasks-db"])
def test_what_the_mac_app_does_not_offer_says_so_and_opens_nothing(host, tmp_path, word) -> None:
    program, install, env = _app(host, tmp_path, "5.5.2")
    _with_launcher(program, install)

    result = subprocess.run([str(program), word], env=env, input="", capture_output=True, text=True, timeout=30, check=False)

    assert (result.returncode, result.stdout, result.stderr) == (
        1, "", f"row-bot: {word} isn't available in the Mac app\n")
    assert not (tmp_path / "data").exists() and not (tmp_path / "args.txt.env").exists()


def test_stopping_a_run_stops_the_launcher_itself(host, tmp_path) -> None:
    program, install, env = _app(host, tmp_path, "5.5.2")
    _with_launcher(program, install)
    with subprocess.Popen([str(program), "run"], env={**env, "ROW_BOT_TEST_WAIT": "1"}, stdout=subprocess.PIPE,
                          text=True) as running:
        try:
            assert any(line == "ready\n" for line in running.stdout)
            running.terminate()
            assert running.wait(timeout=30) == 43
            assert running.stdout.read() == "stopped\n"
        finally:
            running.kill()


def test_a_run_gets_the_environment_of_a_normal_start(host, tmp_path) -> None:
    """The same, but for the variable that says the launcher's parent is the Mac app."""
    program, install, env = _app(host, tmp_path, "5.5.1")
    _with_launcher(program, install)
    _saved_state(install, "5.5.1", "5.5.2", 0)

    def environment() -> dict[str, str]:
        lines = (tmp_path / "args.txt.env").read_text(encoding="utf-8").splitlines()
        shell = {"_", "SHLVL", "PWD", "OLDPWD"}
        return {name: value for name, _, value in (line.partition("=") for line in lines) if name not in shell}

    subprocess.run([str(program), "run"], env=env, input="", capture_output=True, timeout=30, check=True)
    ours = environment()
    (tmp_path / "args.txt.env").unlink()
    with subprocess.Popen([str(program), "--", "--no-tray"], env={**env, "ROW_BOT_TEST_WAIT": "1"},
                          stdout=subprocess.PIPE, text=True) as app:
        try:
            assert any(line == "ready\n" for line in app.stdout)
            normal = environment()
            app.terminate()
            app.wait(timeout=30)
        finally:
            app.kill()

    assert ours["ROW_BOT_INSTALL_ROOT"] == str(install)
    assert normal.pop("ROW_BOT_NATIVE_TRAY_HOST") == "1"
    assert normal.pop("ROW_BOT_TEST_WAIT") == "1"
    # What macOS sets for any program that becomes an app.
    assert {**normal, "__CF_USER_TEXT_ENCODING": ""} == {**ours, "__CF_USER_TEXT_ENCODING": ""}


# A server for `serve`: says which version it is and what it was given, then does the next thing on its list: wait to
# be stopped, install the update and ask to be started again, or end with that code.
SERVER = '''#!/bin/sh
trap 'echo stopping; sleep 1; echo stopped; exit 43' TERM
here="$(basename "$(dirname "$(dirname "$(dirname "$0")")")")"
shift
echo "$here host=${ROW_BOT_NATIVE_TRAY_HOST:-}" "$@"
list="$ROW_BOT_TEST_RECORD.list"
next="$(head -n 1 "$list")"
sed -i.bak 1d "$list"
case "$next" in
    wait) echo ready; while :; do sleep 0.1; done ;;
    update) cp "$ROW_BOT_TEST_RECORD.updated" "$ROW_BOT_INSTALL_ROOT/state.json"; exit 75 ;;
    *) exit "$next" ;;
esac
'''


@pytest.fixture
def server(host, tmp_path):
    """Row-Bot 5.5.1 with the update 5.5.2 beside it, and the things its servers do one after another."""
    program, install, env = _app(host, tmp_path, "5.5.1")
    for folder in (program.parents[1] / "Resources", install / "versions" / "5.5.2"):
        (folder / "python" / "bin" / "python3").write_text(SERVER, encoding="utf-8")

    def does(*things: str) -> None:
        (tmp_path / "args.txt.list").write_text("".join(f"{thing}\n" for thing in things), encoding="utf-8")

    return SimpleNamespace(program=program, install=install, env=env, does=does)


def _serve(server, *words: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(server.program), "serve", *words], env=server.env, input="", capture_output=True,
                          text=True, timeout=60, check=False)


def test_serve_runs_the_server_in_the_terminal(server) -> None:
    """It opened the app. The app's program stays as the server's parent, and ends with its exit code."""
    server.does("3")

    result = _serve(server, "--port", "8123", "two words")

    assert (result.stdout, result.returncode) == ("Resources host=1 serve --port 8123 two words\n", 3)
    assert layout.read_state(server.install).active == "5.5.1"


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_stopping_serve_twice_still_lets_the_server_close_in_order(server, name) -> None:
    server.does("wait", "3")
    with subprocess.Popen([str(server.program), "serve"], env=server.env, stdout=subprocess.PIPE, text=True) as running:
        try:
            assert any(line == "ready\n" for line in running.stdout)
            running.send_signal(getattr(signal, name))
            assert running.stdout.readline() == "stopping\n"
            running.send_signal(getattr(signal, name))
            assert running.wait(timeout=30) == 43
            assert running.stdout.read() == "stopped\n"  # Once, and no server was started again.
        finally:
            running.kill()


def test_serve_under_nohup_outlives_the_terminal(server) -> None:
    server.does("wait")
    with subprocess.Popen(["nohup", str(server.program), "serve"], env=server.env, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True) as running:
        try:
            assert any(line == "ready\n" for line in running.stdout)
            running.send_signal(signal.SIGHUP)
            with pytest.raises(subprocess.TimeoutExpired):
                running.wait(timeout=2)
            running.terminate()
            assert running.wait(timeout=30) == 43
        finally:
            running.kill()


def test_serve_starts_again_into_the_update_it_installed(server, tmp_path) -> None:
    layout.write_state(server.install, layout.InstallState(active="5.5.2", previous="5.5.1", pending_verification=True))
    (server.install / "state.json").rename(tmp_path / "args.txt.updated")
    server.does("update", "0")

    result = _serve(server)

    assert result.stdout.splitlines() == ["Resources host=1 serve", "5.5.2 host=1 serve"]
    assert result.returncode == 0


def test_serve_goes_back_from_an_update_that_does_not_start(server) -> None:
    _saved_state(server.install, "5.5.1", "5.5.2", 0)
    server.does("3", "3", "0")

    result = _serve(server)

    assert result.stdout.splitlines() == ["5.5.2 host=1 serve"] * 2 + ["Resources host=1 serve"]
    assert (result.returncode, layout.read_state(server.install).active) == (0, "5.5.1")


def test_serve_stops_when_asked_to_start_again_over_and_over(server) -> None:
    server.does(*["75"] * 9)

    result = _serve(server)

    assert len(result.stdout.splitlines()) == 3 and result.returncode == 1
    assert "stopping" in result.stderr


def test_serve_beside_a_row_bot_on_the_same_data_folder_is_the_launchers_to_refuse(server, tmp_path) -> None:
    """As on Windows and Linux: launcher.py says so and ends, and it is no failed start of the version."""
    import fcntl

    _saved_state(server.install, "5.5.1", "5.5.2", 1)
    before = _everything(server.install)
    (tmp_path / "data").mkdir()
    server.does("1", "0")

    with (tmp_path / "data" / "launcher.lock").open("wb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = _serve(server)

    assert (result.stdout, result.returncode) == ("5.5.2 host= serve\n", 1)
    assert _everything(server.install) == before


@pytest.mark.parametrize("given, started", [
    # A port of its own (a test profile): still no menu of the launcher's, beside this app's own.
    (["--port", "8192"], ["--no-tray", "--port", "8192"]),
    (["--tray"], ["--tray"]),
    (["--server", "--port", "8192"], ["--server", "--port", "8192"]),
    (["--no-tray", "--native"], ["--no-tray", "--native"]),
], ids=" ".join)
def test_words_after_the_separator_keep_one_menu_bar_item(host, tmp_path, given, started) -> None:
    """`Row-Bot -- --port 8192` started a launcher in tray mode: two Row-Bot icons in the menu bar (S13)."""
    program, install, env = _app(host, tmp_path, "5.5.1")
    _with_launcher(program, install)
    _saved_state(install, "5.5.1", "5.5.2", 0)

    with subprocess.Popen([str(program), "--", *given], env={**env, "ROW_BOT_TEST_WAIT": "1"},
                          stdout=subprocess.PIPE, text=True) as app:
        try:
            words = []
            for line in app.stdout:
                if line == "ready\n":
                    break
                if line.startswith("<"):
                    words.append(line.strip()[1:-1])
            app.terminate()
            app.wait(timeout=30)
        finally:
            app.kill()

    assert words[-len(started):] == started
    assert words.count("--no-tray") <= 1


@pytest.mark.slow
def test_a_newer_app_keeps_a_downloaded_version_that_still_runs_until_a_later_start(host, tmp_path) -> None:
    """A dragged-in app deletes the downloaded versions it replaces; one that is still open would lose its files (U39)."""
    program, install, env = _app(host, tmp_path, "5.6.0")
    (program.parents[1] / "Resources" / "python" / "bin" / "python3").write_text(SERVER, encoding="utf-8")
    layout.write_state(install, layout.InstallState(active="5.5.2"))
    folder = install / "versions" / "5.5.2"
    code = tmp_path / "busy.c"
    code.write_text("#include <unistd.h>\nint main(void) { sleep(120); return 0; }\n", encoding="utf-8")
    subprocess.run(["xcrun", "clang", str(code), "-o", str(folder / "busy")], check=True)

    def start_until(done) -> bool:
        (tmp_path / "args.txt.list").write_text("wait\n", encoding="utf-8")
        with subprocess.Popen([str(program), "serve"], env=env, stdout=subprocess.PIPE, text=True) as running:
            try:
                assert any(line == "ready\n" for line in running.stdout)
                deadline = time.monotonic() + 15
                while not done() and time.monotonic() < deadline:
                    time.sleep(0.1)
                return done()
            finally:
                running.terminate()
                running.wait(timeout=30)

    log = tmp_path / "data" / "launcher-host.log"
    busy = subprocess.Popen([str(folder / "busy")])
    try:
        assert start_until(lambda: log.exists() and "kept_staged_version version=5.5.2" in log.read_text(encoding="utf-8"))
        assert (folder / "busy").exists()
    finally:
        busy.kill()
        busy.wait()
    assert layout.read_state(install).active == "5.6.0"
    assert start_until(lambda: not folder.exists())
