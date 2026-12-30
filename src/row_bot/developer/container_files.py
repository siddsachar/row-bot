"""Files in a container's copy of the code folder, read and written there and nowhere else.

Something still running in the container can put a link in the place of a file or folder at any moment, also right after
a path was checked. So every folder on the way to a file is held, never followed as a link, while the file is used.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import os
import pathlib
import stat
import subprocess
import tempfile
import uuid

from row_bot import file_replace
from row_bot.file_ownership import DirectoryOwnershipError, directory_identity, guard_directory

_FLAGS = getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


@dataclass(frozen=True)
class Kept:
    """What a name in the copy is: a file's bytes and permissions, or where a link points."""

    data: bytes = b""
    link: str | None = None
    mode: int | None = None  # None: what a new file gets.


@contextmanager
def _held(folder: pathlib.Path) -> Iterator[int | None]:
    if stat.S_ISREG(folder.lstat().st_mode):
        raise NotADirectoryError(f"{folder.name} is a file.")
    try:
        with guard_directory(folder, directory_identity(folder, parent=True)) as descriptor:
            yield descriptor
    except DirectoryOwnershipError:
        raise PermissionError(f"{folder.name} isn't a folder in the code folder's copy, or a link stands in for it.") \
            from None


@contextmanager
def _place(root: pathlib.Path, path: str, *, make: bool = False) -> Iterator[tuple[str, int | None]]:
    """How to name *path* in system calls while its folder in *root* (which holds no link) is held: (name, folder)."""
    *folders, name = pathlib.PurePosixPath(path).parts
    folder = root
    for part in folders:
        inner = folder / part
        if make and not os.path.lexists(inner):
            with _held(folder) as held, suppress(FileExistsError):
                os.mkdir(inner if held is None else part, dir_fd=held)
        folder = inner
    with _held(folder) as held:
        yield (str(folder / name) if held is None else name), held


def read(root: pathlib.Path, path: str) -> Kept | None:
    """What *path* is in *root*, None when no file or link is there; OSError when it can't be read there."""
    try:
        with _place(root, path) as (name, held):
            info = os.stat(name, dir_fd=held, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                return Kept(link=os.readlink(name, dir_fd=held))
            if stat.S_ISDIR(info.st_mode):
                return None
            if not stat.S_ISREG(info.st_mode):
                raise PermissionError(f"{path} isn't a file.")
            with os.fdopen(os.open(name, os.O_RDONLY | _FLAGS, dir_fd=held), "rb") as handle:
                if not os.path.samestat(os.fstat(handle.fileno()), info):
                    raise PermissionError(f"{path} was replaced while it was read.")
                return Kept(handle.read(), mode=stat.S_IMODE(info.st_mode))
    except (FileNotFoundError, NotADirectoryError):
        return None


def put(root: pathlib.Path, path: str, what: Kept | None) -> None:
    """Make *path* in *root* be *what*, in one step; None deletes it. A link there is replaced, never followed."""
    with _place(root, path, make=what is not None) as (name, held):
        if what is None:
            os.unlink(name, dir_fd=held)
            return
        temporary = os.path.join(os.path.dirname(name), f".{uuid.uuid4().hex}.tmp")
        try:
            if what.link is not None:
                os.symlink(what.link, temporary, dir_fd=held)
            else:
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FLAGS, 0o666, dir_fd=held)
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(what.data)
                    if held is not None and what.mode is not None:
                        os.fchmod(handle.fileno(), what.mode)
            if held is None:
                file_replace.replace(temporary, name)
            else:
                os.replace(temporary, name, src_dir_fd=held, dst_dir_fd=held)
        except OSError:
            with suppress(OSError):
                os.unlink(temporary, dir_fd=held)
            raise


def _drop_empty_folders(root: pathlib.Path, path: str) -> None:
    """Git leaves no folder behind that a patch emptied."""
    with suppress(OSError):
        for folder in list(pathlib.PurePosixPath(path).parents)[:-1]:
            with _place(root, str(folder)) as (name, held):
                os.rmdir(name, dir_fd=held)


def _all(root: pathlib.Path) -> dict[str, Kept]:
    found = {}
    for folder, folders, names in os.walk(root):
        for name in [*names, *(name for name in folders if os.path.islink(os.path.join(folder, name)))]:
            path = pathlib.Path(folder, name).relative_to(root).as_posix()
            if (what := read(root, path)) is not None:
                found[path] = what
    return found


def apply_patch(root: pathlib.Path, patch: str, *, like: pathlib.Path) -> None:
    """Apply *patch* to the copy *root*, with the line endings and attributes of the code folder *like*.

    Git opens files by their names, so it works in a folder of its own, on what it reads from the patch; what
    comes out is then put in the copy, all of it or nothing.
    """
    from row_bot.developer.edits import _inside_root, git_without_folder_settings, refuse_git_folder, \
        refuse_git_folder_patch

    names = set(refuse_git_folder_patch(root, patch))
    # Git also reads how to end a file's lines from the .gitattributes in the folders it is in.
    names.update((folder / ".gitattributes").as_posix()
                 for name in list(names) for folder in pathlib.PurePosixPath(name).parents)
    with tempfile.TemporaryDirectory(prefix="row-bot-patch-") as temporary:
        own = pathlib.Path(temporary).resolve() / "files"
        own.mkdir()
        before = {name: what for name in sorted(names) if (what := read(root, name)) is not None}
        for name, what in before.items():
            put(own, name, what)
        with git_without_folder_settings(own, like=like) as env:
            done = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=str(own), env=env,
                                  input=patch.encode("utf-8"), capture_output=True, timeout=30, check=False)
        if done.returncode != 0:
            raise ValueError((done.stderr or done.stdout or b"Patch did not apply.").decode("utf-8", "replace").strip())
        after = _all(own)
    changed = [name for name in {**before, **after} if before.get(name) != after.get(name)]
    for name in changed:
        refuse_git_folder(root, name, _inside_root(root, name))
    made: list[str] = []
    try:
        for name in sorted(changed, key=lambda name: name in after):  # What goes makes room for what comes.
            put(root, name, after.get(name))
            made.append(name)
            if name not in after:
                _drop_empty_folders(root, name)
    except OSError:
        for name in reversed(made):
            with suppress(OSError):
                put(root, name, before.get(name))
        raise
