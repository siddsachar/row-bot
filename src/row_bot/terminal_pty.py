"""Cross-platform PTY backend for the interactive terminal.

Provides a unified ``PtySession`` interface that works on both Windows
(via ``pywinpty`` / ConPTY) and Unix/macOS (via the stdlib ``pty`` module).

Static helpers ``detect_shell()`` and ``detect_platform()`` are used by
the agent prompt injection and the shell tool to auto-detect the user's
OS and shell so commands are written in the correct syntax.
"""

from __future__ import annotations

import codecs
import logging
import os
import platform
import shutil
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

_IS_WINDOWS = platform.system() == "Windows"


# The console hosts ConPTY attaches to the shell; stopping one ends the shell.
_CONSOLE_HOSTS = {"conhost.exe", "openconsole.exe"}


def _validate_dimensions(cols: int, rows: int) -> None:
    if (type(cols) is not int or type(rows) is not int
            or not 20 <= cols <= 500 or not 5 <= rows <= 200):
        raise ValueError("invalid_terminal_size")


# ═══════════════════════════════════════════════════════════════════════════
# Platform / shell detection
# ═══════════════════════════════════════════════════════════════════════════

def detect_shell() -> tuple[str, str]:
    """Return ``(shell_path, shell_type)`` for the current platform.

    ``shell_type`` is one of ``"powershell"``, ``"pwsh"``, ``"cmd"``,
    ``"bash"``, ``"zsh"``, ``"fish"``, ``"sh"``.
    """
    if _IS_WINDOWS:
        # Prefer pwsh (PowerShell 7+) over legacy powershell 5.x
        pwsh = shutil.which("pwsh")
        if pwsh:
            return pwsh, "pwsh"
        ps = shutil.which("powershell")
        if ps:
            return ps, "powershell"
        cmd = shutil.which("cmd")
        return cmd or "cmd.exe", "cmd"

    # Unix / macOS
    shell = os.environ.get("SHELL", "")
    if not shell or not os.path.isfile(shell):
        for candidate in ("bash", "zsh", "sh"):
            found = shutil.which(candidate)
            if found:
                shell = found
                break
        else:
            shell = "/bin/sh"

    name = os.path.basename(shell).lower()
    if "zsh" in name:
        shell_type = "zsh"
    elif "bash" in name:
        shell_type = "bash"
    elif "fish" in name:
        shell_type = "fish"
    else:
        shell_type = "sh"

    return shell, shell_type


# Windows PowerShell's ``$PSVersionTable.PSVersion`` is 5.1 and the build and revision of its engine's file,
# so the first prompt of every run reads the file instead of starting a PowerShell to ask. (The registry's
# PowerShellEngine\PowerShellVersion lags it after an update.)
_WINDOWS_POWERSHELL_ENGINE = (
    r"Microsoft.NET\assembly\GAC_MSIL\System.Management.Automation\v4.0_3.0.0.0__31bf3856ad364e35"
    r"\System.Management.Automation.dll"
)


def _windows_powershell_version() -> str:
    import ctypes
    from ctypes import wintypes

    path = os.path.join(os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows",
                        _WINDOWS_POWERSHELL_ENGINE)
    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(path, None)
    data = ctypes.create_string_buffer(size)
    fixed = ctypes.c_void_p()
    length = wintypes.UINT()
    if not size or not version.GetFileVersionInfoW(path, 0, size, data) or not version.VerQueryValueW(
        data, "\\", ctypes.byref(fixed), ctypes.byref(length)
    ):
        raise OSError(f"no version in {path}")
    # VS_FIXEDFILEINFO: signature, structure version, then the file version's high and low words.
    _signature, _structure, _high, low = ctypes.cast(fixed, ctypes.POINTER(ctypes.c_uint32 * 4)).contents
    return f"5.1.{low >> 16}.{low & 0xFFFF}"


def _get_shell_version(shell_path: str, shell_type: str) -> str:
    """Get the version string for the detected shell."""
    try:
        if shell_type == "powershell" and _IS_WINDOWS:
            return _windows_powershell_version()
        if shell_type in ("powershell", "pwsh"):
            result = subprocess.run(
                [shell_path, "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"],
                capture_output=True, text=True, timeout=5,
            )
        elif shell_type == "cmd":
            return ""  # cmd doesn't have a useful version command
        else:
            result = subprocess.run(
                [shell_path, "--version"],
                capture_output=True, text=True, timeout=5,
            )
        output = (result.stdout or "").strip().split("\n")[0].strip()
        return output
    except Exception:
        return ""


def detect_platform() -> dict[str, str]:
    """Return a dict describing the current platform and shell.

    Keys: ``os``, ``os_version``, ``arch``, ``shell_path``, ``shell_type``,
    ``shell_version``.
    """
    system = platform.system()
    if system == "Windows":
        os_name = "Windows"
        ver = platform.version()  # e.g. "10.0.22631"
        # Map build number to friendly name
        build = ver.split(".")[-1] if ver else ""
        try:
            build_int = int(build)
            if build_int >= 22000:
                os_name = "Windows 11"
            else:
                os_name = "Windows 10"
        except ValueError:
            pass
        os_version = ver
    elif system == "Darwin":
        os_name = "macOS"
        os_version = platform.mac_ver()[0]  # e.g. "14.3"
    else:
        os_name = system  # "Linux"
        os_version = platform.release()

    arch = platform.machine()  # "AMD64", "x86_64", "arm64"
    shell_path, shell_type = detect_shell()
    shell_version = _get_shell_version(shell_path, shell_type)

    return {
        "os": os_name,
        "os_version": os_version,
        "arch": arch,
        "shell_path": shell_path,
        "shell_type": shell_type,
        "shell_version": shell_version,
    }


# ═══════════════════════════════════════════════════════════════════════════
# PTY Session
# ═══════════════════════════════════════════════════════════════════════════

class PtySession:
    """A cross-platform pseudo-terminal session.

    On Windows, uses ``pywinpty`` (ConPTY).  On Unix/macOS, uses the
    stdlib ``pty`` module with non-blocking reads.
    """

    def __init__(
        self,
        cols: int = 120,
        rows: int = 30,
        cwd: str | None = None,
        shell: str | None = None,
    ):
        _validate_dimensions(cols, rows)
        self.cols = cols
        self.rows = rows
        self._cwd = cwd or os.path.expanduser("~")
        self._closed = False
        self._lock = threading.Lock()

        shell_path, shell_type = detect_shell()
        self.shell_path = shell or shell_path
        self.shell_type = shell_type

        if _IS_WINDOWS:
            self._init_windows()
        else:
            self._init_unix()

    # ── Windows (pywinpty) ─────────────────────────────────────────────

    def _init_windows(self) -> None:
        try:
            from winpty import PtyProcess  # type: ignore[import-untyped]
        except ImportError:
            raise RuntimeError(
                "pywinpty is required for terminal on Windows. "
                "Install with: pip install pywinpty"
            )

        from row_bot.sandbox_places import github_variables

        # PtyProcess.spawn expects a command string
        self._process = PtyProcess.spawn(
            self.shell_path,
            dimensions=(self.rows, self.cols),
            cwd=self._cwd,
            env={**os.environ, **github_variables()},
        )
        self._fd = None  # not used on Windows

    # ── Unix/macOS (stdlib pty) ────────────────────────────────────────

    def _init_unix(self) -> None:
        import fcntl
        import pty
        import struct
        import termios

        master_fd, slave_fd = pty.openpty()

        # Set initial terminal size
        winsize = struct.pack("HHHH", self.rows, self.cols, 0, 0)
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, winsize)

        from row_bot.sandbox_places import github_variables

        env = {**os.environ, **github_variables()}
        env["TERM"] = "xterm-256color"
        env["COLUMNS"] = str(self.cols)
        env["LINES"] = str(self.rows)

        self._process = subprocess.Popen(
            [self.shell_path, "-l"],  # login shell
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=self._cwd,
            env=env,
            preexec_fn=os.setsid,
            close_fds=True,
        )

        os.close(slave_fd)

        # Make master_fd non-blocking
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        self._fd = master_fd

    # ── Public API ─────────────────────────────────────────────────────

    def write(self, data: str) -> None:
        """Write data to the PTY stdin (e.g. keystrokes from xterm.js)."""
        if self._closed:
            return
        with self._lock:
            if _IS_WINDOWS:
                self._process.write(data)
            else:
                os.write(self._fd, data.encode("utf-8", errors="replace"))

    def interrupt(self) -> int:
        """Stop the running command, as Ctrl+C does in a terminal.

        On macOS and Linux the terminal turns Ctrl+C into SIGINT for the
        foreground job.  ConPTY on Windows ignores it as typed input, so the
        shell's running commands (not the shell, not its console host) are
        also stopped.  Returns how many processes were stopped.
        """
        if self._closed:
            return 0
        self.write("\x03")
        if not _IS_WINDOWS:
            return 0
        import psutil

        try:
            shell = psutil.Process(self._process.pid)
            commands = [
                child for child in shell.children()
                if child.name().lower() not in _CONSOLE_HOSTS
            ]
            stopping = [
                process
                for command in commands
                for process in (*command.children(recursive=True), command)
            ]
        except (psutil.Error, OSError):
            return 0
        for process in stopping:
            try:
                process.terminate()
            except (psutil.Error, OSError):
                pass
        psutil.wait_procs(stopping, timeout=2)
        return len(stopping)

    def read(self, size: int = 65536) -> str:
        """Non-blocking read from the PTY stdout.

        Returns an empty string if no data is available or on error.
        """
        if self._closed:
            return ""
        try:
            if _IS_WINDOWS:
                # PtyProcess.read is non-blocking with timeout=0
                return self._process.read(size)
            else:
                data = os.read(self._fd, size)
                return data.decode("utf-8", errors="replace")
        except (OSError, EOFError):
            return ""

    def resize(self, cols: int, rows: int) -> None:
        """Resize the PTY to new dimensions."""
        _validate_dimensions(cols, rows)
        if self._closed:
            return
        self.cols = cols
        self.rows = rows
        with self._lock:
            if _IS_WINDOWS:
                try:
                    self._process.setwinsize(rows, cols)
                except Exception:
                    pass
            else:
                import fcntl
                import struct
                import termios

                winsize = struct.pack("HHHH", rows, cols, 0, 0)
                try:
                    fcntl.ioctl(self._fd, termios.TIOCSWINSZ, winsize)
                except Exception:
                    pass

    def is_alive(self) -> bool:
        """Check whether the shell process is still running."""
        if self._closed:
            return False
        if _IS_WINDOWS:
            return self._process.isalive()
        else:
            return self._process.poll() is None

    def kill(self) -> None:
        """Kill the PTY process."""
        if self._closed:
            return
        self._closed = True
        try:
            if _IS_WINDOWS:
                self._process.close(force=True)
            else:
                import signal

                from row_bot.process_cancellation import signal_group

                if self._process.poll() is None:  # What an ended shell left running stays.
                    try:
                        signal_group(self._process, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        self._process.kill()
                try:
                    os.close(self._fd)
                except OSError:
                    pass
        except Exception:
            logger.debug("Error killing PTY", exc_info=True)

    def close(self) -> None:
        """Gracefully close the PTY (send exit, then kill if needed)."""
        if self._closed:
            return
        try:
            self.write("exit\n")
        except Exception:
            pass
        import time
        time.sleep(0.2)
        if self.is_alive():
            self.kill()
        self._closed = True

    @property
    def pid(self) -> int | None:
        """Return the PID of the underlying shell process."""
        try:
            if _IS_WINDOWS:
                return self._process.pid
            else:
                return self._process.pid
        except Exception:
            return None


# ═══════════════════════════════════════════════════════════════════════════
# One program in a PTY (no shell)
# ═══════════════════════════════════════════════════════════════════════════

_COMMAND_OUTPUT_LIMIT = 256 * 1024
# How long a command's terminal waits, quiet, after its program ends on Windows for output still on its way.
_EXIT_DRAIN_SECONDS = 1.0
_now = time.monotonic


class CommandPty:
    """One program with fixed arguments in a pseudo-terminal: no shell, the given environment and folder.

    Output is read in the background into a bounded buffer (the oldest text goes first when a reader falls
    behind) and handed over by ``read()``, which never blocks. Nothing here looks at, logs or keeps what
    passes beyond that buffer.
    """

    def __init__(self, argv: list[str], *, env: dict[str, str], cwd: str, cols: int = 100,
                 rows: int = 30) -> None:
        _validate_dimensions(cols, rows)
        if not argv or not all(isinstance(part, str) and part for part in argv):
            raise ValueError("invalid_command")
        self._closed = False
        self._lock = threading.Lock()
        self._buffer: list[str] = []
        self._buffered = 0
        self._ended = threading.Event()
        self._last_output = 0.0
        self._exited_at: float | None = None
        self._released = False
        environment = dict(env)
        environment.setdefault("TERM", "xterm-256color")
        if _IS_WINDOWS:
            from winpty import PtyProcess  # type: ignore[import-untyped]

            self._process = PtyProcess.spawn(list(argv), cwd=cwd, env=environment, dimensions=(rows, cols))
            self._fd = None
        else:
            import fcntl
            import pty
            import struct
            import termios

            master_fd, slave_fd = pty.openpty()
            fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            try:
                self._process = subprocess.Popen(
                    list(argv), stdin=slave_fd, stdout=slave_fd, stderr=slave_fd, cwd=cwd, env=environment,
                    start_new_session=True, close_fds=True,
                )
            except BaseException:
                os.close(master_fd)
                raise
            finally:
                os.close(slave_fd)
            self._fd = master_fd
        self._reader = threading.Thread(target=self._read_loop, name="command-pty-reader", daemon=True)
        self._reader.start()

    def _keep(self, data: str) -> None:
        with self._lock:
            self._last_output = _now()
            self._buffer.append(data)
            self._buffered += len(data)
            while self._buffered > _COMMAND_OUTPUT_LIMIT and len(self._buffer) > 1:
                self._buffered -= len(self._buffer.pop(0))

    def _read_loop(self) -> None:
        try:
            if _IS_WINDOWS:
                while not self._closed:
                    try:
                        data = self._process.read(4096)
                    except (EOFError, OSError):
                        break
                    if data:
                        self._keep(data)
            else:
                import select

                decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                while not self._closed:
                    try:
                        ready, _, _ = select.select([self._fd], [], [], 0.1)
                        if not ready:
                            if self._process.poll() is not None:
                                break
                            continue
                        data = os.read(self._fd, 4096)
                    except OSError:
                        break  # EIO: the program ended and the terminal closed
                    if not data:
                        break
                    text = decoder.decode(data)
                    if text:
                        self._keep(text)
        finally:
            self._ended.set()

    def read(self) -> str:
        """What the program wrote since the last call; "" when nothing new."""
        with self._lock:
            text = "".join(self._buffer)
            self._buffer.clear()
            self._buffered = 0
        return text

    def write(self, data: str) -> None:
        if self._closed:
            return
        with self._lock:
            if _IS_WINDOWS:
                self._process.write(data)
            else:
                os.write(self._fd, data.encode("utf-8", errors="replace"))

    def resize(self, cols: int, rows: int) -> None:
        _validate_dimensions(cols, rows)
        if self._closed:
            return
        try:
            if _IS_WINDOWS:
                self._process.setwinsize(rows, cols)
            else:
                import fcntl
                import struct
                import termios

                fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except Exception:
            logger.debug("Resizing a command terminal failed", exc_info=True)

    def is_alive(self) -> bool:
        """The program still runs, or its last output is still being read."""
        if self._closed:
            return False
        if not _IS_WINDOWS:
            return self._process.poll() is None or not self._ended.is_set()
        if self._process.isalive():
            return True
        if self._ended.is_set():
            return False
        # ConPTY keeps the terminal's output open after its program ends, so when the program's last output was
        # read before it exited, the reader waits for an end of file that never comes. Output still on its way
        # gets a short quiet while to arrive; then the program has ended, and its terminal is let go.
        now = _now()
        with self._lock:
            if self._exited_at is None:
                self._exited_at = now
            quiet_since = max(self._exited_at, self._last_output)
        if now - quiet_since < _EXIT_DRAIN_SECONDS:
            return True
        self._release()
        return False

    def _release(self) -> None:
        """Close an ended program's terminal (Windows), so the reader's waiting read returns and its thread
        ends, keeping the output not handed over yet; ``close()`` still drops it."""
        if self._released:
            return
        self._released = True
        try:
            self._process.close(force=True)
        except Exception:
            logger.debug("Letting an ended command's terminal go failed", exc_info=True)

    def close(self) -> None:
        """Stop the program and anything it started in its terminal, unless it has ended, and close the terminal."""
        if self._closed:
            return
        self._closed = True
        try:
            if _IS_WINDOWS:
                if not self._released:
                    self._process.close(force=True)
            else:
                import signal

                from row_bot.process_cancellation import signal_group

                if self._process.poll() is None:  # Else what it left stays: a sign-in's browser.
                    try:
                        signal_group(self._process, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        self._process.kill()
                try:
                    self._process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                try:
                    os.close(self._fd)
                except OSError:
                    pass
        except Exception:
            logger.debug("Closing a command terminal failed", exc_info=True)
        with self._lock:
            self._buffer.clear()
            self._buffered = 0
