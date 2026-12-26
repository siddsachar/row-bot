"""Where Git takes its repository from, for Git that Row-Bot starts itself or runs without asking.

Git also reads a folder as its own when it only looks like one: a ``HEAD`` beside ``objects`` and ``refs``, under any
name. Such a folder can be ordinary files. Row-Bot never uses it on its own: a command that would asks first, and
Row-Bot's own calls find no repository there.
"""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
from collections.abc import Mapping

_HEAD = re.compile(rb"ref: ?refs/|[0-9a-f]{40}")


def looks_like_git_folder(folder: pathlib.Path) -> bool:
    """Whether *folder*'s own files could make Git read it as a repository's data."""
    def there(name: str) -> bool:
        return os.path.lexists(folder / name)

    return there("HEAD") and (there("commondir") or (there("objects") and there("refs")))


def _is_repository(git: pathlib.Path) -> bool:
    """Whether ``.git`` is one that Git takes: a repository's folder, or a file that names one."""
    if git.is_file():
        with git.open("rb") as handle:
            return handle.read(8) == b"gitdir: "
    if not looks_like_git_folder(git):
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
        if looks_like_git_folder(folder):
            return True
        if _is_repository(folder / ".git"):
            return False
    return False


def only_named_repositories(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Variables to add to *base* (the app's own by default) so that Git from 2.38 takes no such folder itself."""
    values = os.environ if base is None else base
    count = values.get("GIT_CONFIG_COUNT", "")
    index = int(count) if count.isdigit() else 0
    return {"GIT_CONFIG_COUNT": str(index + 1), f"GIT_CONFIG_KEY_{index}": "safe.bareRepository",
            f"GIT_CONFIG_VALUE_{index}": "explicit"}


def unasked_git_environment(folder: str | os.PathLike[str], base: Mapping[str, str] | None = None, *,
                            lookalike: bool = False) -> dict[str, str]:
    """Variables to add for a command in *folder* that only reads and that the person didn't approve themself:
    Git finds no repository in *lookalike* files, whatever its version."""
    none = {"GIT_DIR": str(pathlib.Path(folder) / ".git" / "not-a-repository")} if lookalike else {}
    return {**only_named_repositories(base), **none}


def own_git_environment(folder: str | os.PathLike[str], *, reads: bool = True) -> dict[str, str]:
    """The environment for a Git call Row-Bot makes itself in *folder*. An older Git doesn't know the setting: it is
    held to the folder's own ``.git``, and without one says that this isn't a repository. A call that isn't one that
    *reads* may start the project's hooks, whose own tools can use bare repositories: the setting isn't theirs."""
    env = {**os.environ, **(only_named_repositories() if reads else {})}
    if finds_a_lookalike(folder):
        env["GIT_DIR"] = str(pathlib.Path(folder).resolve() / ".git")
    return env


def folder_prefix(folder: pathlib.Path) -> str:
    """Where *folder* is inside its repository ("app/"), as Git sees it; "" for the repository's own folder or
    without one."""
    try:
        if _is_repository(folder / ".git"):
            return ""
        done = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-prefix"], capture_output=True,
                              text=True, encoding="utf-8", errors="surrogateescape", timeout=10, check=False,
                              env=own_git_environment(folder))
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.rstrip("\r\n") if done.returncode == 0 else ""
