"""Where Git takes its repository from, for Git that Row-Bot starts itself or runs without asking.

Git also reads a folder as its own when it only looks like one: a ``HEAD`` beside ``objects`` and ``refs``, under any
name. Such a folder can be ordinary files. Row-Bot never uses it on its own: a command that would asks first, and
Row-Bot's own calls find no repository there.
"""

from __future__ import annotations

import functools
import os
import pathlib
import re
import shutil
import subprocess
from collections.abc import Mapping

_HEAD = re.compile(rb"ref: ?refs/|[0-9a-f]{40}")


def _there(path: pathlib.Path) -> bool:
    """``os.path.lexists``, but one that can't be looked at is an OSError, not a no."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def looks_like_git_folder(folder: pathlib.Path) -> bool:
    """Whether *folder*'s own files could make Git read it as a repository's data."""
    return _there(folder / "HEAD") and (
        _there(folder / "commondir") or (_there(folder / "objects") and _there(folder / "refs")))


def _is_repository(git: pathlib.Path) -> bool:
    """Whether ``.git`` is one that Git takes: a repository's folder, or a file that names one."""
    if not _there(git):
        return False
    if git.is_file():
        with git.open("rb") as handle:
            return handle.read(8) == b"gitdir: "
    if not looks_like_git_folder(git) or not (
            (git / "commondir").is_file() or ((git / "objects").is_dir() and (git / "refs").is_dir())):
        return False
    with (git / "HEAD").open("rb") as handle:
        return _HEAD.match(handle.read(64)) is not None


def finds_a_lookalike(start: str | os.PathLike[str]) -> bool:
    """Whether Git, started in *start*, could take a folder that only looks like its own. Git goes from *start*
    upwards, as here; through a link, from either side of it. What can't be read counts as one."""
    try:
        given = pathlib.Path(os.path.abspath(start))
        return any(_lookalike_first(here) for here in {given, given.resolve()})
    except OSError:
        return True


def _lookalike_first(here: pathlib.Path) -> bool:
    for folder in (here, *here.parents):
        if _is_repository(folder / ".git"):
            return False
        if looks_like_git_folder(folder):
            return True
    return False


def only_named_repositories(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Variables to add to *base* (the app's own by default) so that Git from 2.38 takes no such folder itself."""
    values = os.environ if base is None else base
    count = values.get("GIT_CONFIG_COUNT", "")
    index = int(count) if count.isdigit() else 0
    return {"GIT_CONFIG_COUNT": str(index + 1), f"GIT_CONFIG_KEY_{index}": "safe.bareRepository",
            f"GIT_CONFIG_VALUE_{index}": "explicit"}


@functools.lru_cache(maxsize=8)
def _git_knows_the_setting(program: str) -> bool:
    try:
        done = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    version = re.search(r"(\d+)\.(\d+)", done.stdout)
    return version is not None and (int(version[1]), int(version[2])) >= (2, 38)


def git_too_old(env: Mapping[str, str]) -> bool:
    """Whether the Git that *env* finds is from before 2.38, or can't say: ``only_named_repositories`` does nothing
    there. Asked only for a command that would use a lookalike."""
    path = next((value for name, value in env.items() if name.upper() == "PATH"), None)
    program = shutil.which("git", path=path)
    return program is None or not _git_knows_the_setting(program)


def own_git_environment(folder: str | os.PathLike[str], *, reads: bool = True) -> dict[str, str]:
    """The environment for a Git call Row-Bot makes itself in *folder*. An older Git doesn't know the setting: it is
    held to the folder's own ``.git``, and without one says that this isn't a repository. A call that isn't one that
    *reads* may start the project's hooks, whose own tools can use bare repositories: the setting isn't theirs."""
    from row_bot.sandbox_places import github_variables

    env = {**os.environ, **github_variables(), **(only_named_repositories() if reads else {})}
    if finds_a_lookalike(folder):
        env["GIT_DIR"] = str(pathlib.Path(folder).resolve() / ".git")
    return env


def folder_prefix(folder: pathlib.Path) -> str | None:
    """Where *folder* is inside its repository ("app/"), as Git sees it; "" for the repository's own folder or
    without one, None when Git gives no answer."""
    try:
        if _is_repository(folder / ".git"):
            return ""
        done = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-prefix"], capture_output=True,
                              text=True, encoding="utf-8", errors="surrogateescape", timeout=10, check=False,
                              env=own_git_environment(folder))
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode == 0:
        return done.stdout.rstrip("\r\n")
    return "" if done.returncode == 128 else None  # 128: there is no repository to use here.
