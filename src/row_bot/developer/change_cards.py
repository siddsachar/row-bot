"""What a Developer approval shows: every file it creates, changes or deletes, with the change itself.

The words are Row-Bot's own and are worked out from the files as they are now, never from the model's summary. A
patch is tried on a copy of its files first, so the card shows what it would really do. Everything a card shows is in
its ``binding``: when a file, the patch or a commit is another one by the time of the yes, it is asked again.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import difflib
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
from typing import Any
from urllib.parse import urlsplit

from row_bot import text_files
from row_bot.application.approval_projection import listed_actions
from row_bot.developer import edits
from row_bot.developer import review
from row_bot.developer.git import _run_git, branch_changes, sanitize_branch_name
from row_bot.developer.sandbox_runtime import SandboxPendingChange, _client_file_patch, carry_over_pending_change
from row_bot.tools.approval_gate import call_binding

# Texts longer than this together aren't compared line by line: the card says so, and the person decides.
_COMPARE_CHARS = 8_000_000
# Python compares this many lines at once; Git, which stays quick whatever the lines are, compares more.
_PYTHON_LINES = 1_000
# Characters that show as nothing or reorder what is around them: a card names them instead.
_UNSEEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
                     "\ufff9-\ufffb\U000e0000-\U000e007f]")


def visible(text: object) -> str:
    """*text* with every character that can't be seen named, as in ``<U+202E>``."""
    return _UNSEEN.sub(lambda match: f"<U+{ord(match.group()):04X}>", str(text or ""))


def _line(text: object) -> str:
    return visible(" ".join(str(text or "").split()))


@dataclass(frozen=True)
class Shown:
    """One part of a card (a file, or what is left out), what it was made from, and whether it shows all of it."""

    words: str
    made_from: tuple[str, ...] = ()
    whole: bool = True


def _digest(data: bytes | None) -> str:
    return "" if data is None else hashlib.sha256(data).hexdigest()


def digests(root: pathlib.Path, paths: Iterable[str]) -> list[list[str]]:
    """What each file holds now, for a card that names files without showing them."""
    return [[path, _digest((root / path).read_bytes() if (root / path).is_file() else None)] for path in paths]


def _counts(added: int, removed: int) -> str:
    return " ".join(part for part in (f"+{added:,}" if added else "", f"−{removed:,}" if removed else "") if part)


def _style(data: bytes) -> tuple[object, ...]:
    """How the file is kept: its byte order mark, its codec, and which line endings it has."""
    text, bom, codec = text_files.decode(data, "backslashreplace")
    windows = text.count("\r\n")
    return bom, codec, windows > 0, text.count("\n") > windows, text.count("\r") > windows


def _lines(text: str) -> list[str]:
    lines = text.split("\n")
    return lines if lines[-1] else lines[:-1]


def _difference(old: list[str], new: list[str]) -> list[str]:
    """The lines of a unified difference, from its first "@@"."""
    if not old or not new or len(old) + len(new) <= _PYTHON_LINES:
        return list(difflib.unified_diff(old, new, lineterm=""))[2:]
    with tempfile.TemporaryDirectory(prefix="row-bot-difference-") as folder:
        for name, lines in (("old", old), ("new", new)):
            (pathlib.Path(folder) / name).write_bytes("".join(f"{line}\n" for line in lines).encode("utf-8", "replace"))
        done = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "diff", "--no-index",
                               "--no-color", "--no-ext-diff", "--no-textconv", "--text", "--unified=3", "--", "old", "new"],
                              cwd=folder, capture_output=True, timeout=30, check=False)
    if done.returncode not in {0, 1}:
        raise ValueError("Git couldn't compare the file with what it would become.")
    rows = done.stdout.decode("utf-8", "replace").split("\n")[:-1]
    start = next((at for at, row in enumerate(rows) if row.startswith("@@")), len(rows))
    # Git adds the line a part is under after its "@@ … @@": left out, as it is no part of the change.
    return [re.sub(r"^(@@ [^@]+ @@).*", r"\1", row) for row in rows[start:]]


def file_change(path: str, before: bytes | None, after: bytes | None, *, executable: bool = False) -> Shown | None:
    """A file's part of the card: what happens to it, then its difference; None when nothing changes."""
    if before == after and not executable:
        return None
    verb = "Creates" if before is None else "Deletes" if after is None else "Changes"
    made_from, lead = (path, _digest(before), _digest(after), str(executable)), f"{verb} {_line(path)}"
    notes = ["It can be run as a program."] if executable else []
    if any(data is not None and text_files.is_binary(data) for data in (before, after)):
        sizes = " → ".join(f"{len(data):,} bytes" for data in (before, after) if data is not None)
        return Shown("\n".join([f"{lead} ({sizes})", *notes, "It isn't text, so what's in it can't be shown here."]),
                     made_from, False)
    old, new = (text_files.plain_newlines(text_files.decode(data or b"", "backslashreplace")[0]) for data in (before, after))
    if len(old) + len(new) > _COMPARE_CHARS:
        return Shown(f"{lead}\nIt's too large to show here ({len(old):,} characters before, {len(new):,} after).",
                     made_from, False)
    if before is not None and after is not None:
        if _style(before) != _style(after) or old == new:
            notes.append("Its line endings or encoding change.")
        if old and new and old.endswith("\n") != new.endswith("\n"):
            notes.append("The line break after its last line is " + ("added." if new.endswith("\n") else "removed."))
    rows = _difference(_lines(old), _lines(new))
    counts = _counts(sum(row.startswith("+") for row in rows), sum(row.startswith("-") for row in rows))
    return Shown("\n".join([lead + (f" ({counts})" if counts else ""), *notes, *map(visible, rows)]), made_from)


# ── A patch tried on a copy ─────────────────────────────────────────────────


class _Copy:
    """The files a patch names, copied to a throwaway folder where Git reads the patch as it would in the real one."""

    def __init__(self, folder: pathlib.Path, root: pathlib.Path) -> None:
        self._root, self._private = root, folder
        # In a repository's subfolder Git reads a patch's names from the repository's top.
        self._prefix = _git(root, "rev-parse", "--show-prefix")
        self.files = folder / "files" / self._prefix
        self.files.mkdir(parents=True)
        if self._prefix:
            subprocess.run(["git", "init", "--quiet", str(folder / "files")], check=True, capture_output=True, timeout=30)
        self._before: dict[str, pathlib.Path] = {}
        self._ends = {name: value for name in ("core.autocrlf", "core.eol")
                      if (value := _git(root, "config", "--get", name))}

    def add(self, paths: Iterable[str]) -> None:
        for path in paths:
            if path in self._before:
                continue
            source = edits._validate_relative_path(self._root, path, strip_git_prefix=False)
            self._before[path] = source
            if source.is_file():
                target = self.files / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

    def apply(self, patch: str) -> None:
        """Apply *patch* here as Git would in the folder; ValueError, in Git's words, when it doesn't fit."""
        paths = edits.paths_from_patch(self._root, patch)
        self.add(paths)
        if self._prefix:
            self.add(path.removeprefix(self._prefix) for path in paths)
        settings = [*self._ends.items(), ("core.attributesFile", str(self._attributes(paths))),
                    ("core.hooksPath", str(self._private / "none"))]
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
                   GIT_CEILING_DIRECTORIES=str(self._private), GIT_CONFIG_COUNT=str(len(settings)))
        for index, (name, value) in enumerate(settings):
            env[f"GIT_CONFIG_KEY_{index}"], env[f"GIT_CONFIG_VALUE_{index}"] = name, value
        done = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], cwd=str(self.files), env=env,
                              input=patch.encode("utf-8"), capture_output=True, timeout=30, check=False)
        if done.returncode:
            raise ValueError((done.stderr or done.stdout or b"Patch did not apply.").decode("utf-8", "replace").strip())

    def _attributes(self, paths: list[str]) -> pathlib.Path:
        """How the folder's Git ends each file's lines, as its own attributes say; without them, Git's default."""
        target = self._private / "attributes"
        try:
            policy = edits.capture_patch_git_policy(self._root, paths)["attributes"]
        except ValueError:
            policy = {}
        target.write_text("".join(
            edits._attribute_path(path) + "".join(
                f" {name}" if value == "set" else f" -{name}" if value == "unset" else f" {name}={value}"
                for name, value in row.items() if value != "unspecified") + "\n"
            for path, row in policy.items()), encoding="utf-8")
        return target

    def changes(self) -> list[Shown]:
        """What became of every file, those the patch didn't name in a way Row-Bot reads included."""
        found = {target.relative_to(self.files).as_posix() for target in self.files.rglob("*") if not target.is_dir()}
        shown = []
        for path in sorted(found | set(self._before)):
            source = self._before.get(path) or edits._validate_relative_path(self._root, path, strip_git_prefix=False)
            target = self.files / path
            if target.is_symlink():
                words = f"Makes {_line(path)} a link to {_line(os.readlink(target))}"
                shown.append(Shown(words, (path, words)))
                continue
            before, after = (item.read_bytes() if item.is_file() else None for item in (source, target))
            runs = after is not None and _runs(target) and not (before is not None and _runs(source))
            if change := file_change(path, before, after, executable=runs):
                shown.append(change)
        return shown


def _runs(path: pathlib.Path) -> bool:
    return os.name != "nt" and bool(path.stat().st_mode & 0o111)


@contextmanager
def _copy_of(root: pathlib.Path):
    with tempfile.TemporaryDirectory(prefix="row-bot-change-") as folder:
        yield _Copy(pathlib.Path(folder).resolve(), root)  # A Mac's temporary folder is reached through a link.


# ── What each action changes ────────────────────────────────────────────────


def writing(root: pathlib.Path, path: str, content: str) -> list[Shown]:
    """What replacing or making one file does."""
    target = edits._validate_relative_path(root, path)
    old = target.read_bytes() if target.is_file() else None
    name = target.relative_to(root.resolve()).as_posix()
    change = file_change(name, old, text_files.encode_like(content, old, suffix=target.suffix))
    return [change] if change else []


def patching(root: pathlib.Path, patch: str) -> list[Shown]:
    """What a patch does, tried on a copy; ValueError when it doesn't fit the files as they are now."""
    with _copy_of(root) as copy:
        copy.apply(patch)
        return copy.changes()


def importing(root: pathlib.Path, batch: Sequence[SandboxPendingChange]) -> list[Shown]:
    """What a container's waiting changes do to the code folder as it is now, taken in order as the import takes
    them: each as it is, else merged into the newer files, else left out with whatever built on it."""
    left_out: dict[str, None] = {}
    with _copy_of(root) as copy:
        for change in batch:
            if left_out.keys().isdisjoint(change.files):
                copy.add(change.files)
                try:
                    copy.apply(change.patch)
                    continue
                except ValueError:
                    merged = carried_patch(change, copy.files)
                try:
                    if merged is not None:
                        if merged:
                            copy.apply(merged)
                        continue
                except ValueError:
                    pass
            left_out.update(dict.fromkeys(change.files))
        shown = copy.changes()
    if left_out:
        words = (f"Leaves out {', '.join(map(_line, left_out))}: changed here since the container changed "
                 f"{'it' if len(left_out) == 1 else 'them'}, in the same lines.")
        shown.append(Shown(words, tuple(left_out)))
    return [*shown, Shown("", tuple(f"{change.id}:{_digest(change.patch.encode('utf-8', 'replace'))}"
                                    for change in batch))]


def carried_patch(change: SandboxPendingChange, root: pathlib.Path) -> str | None:
    """The patch that merges *change* into *root*'s newer files (B334): "" when they have it already, None when it
    can't be carried over."""
    merged = carry_over_pending_change(change, root)
    if merged is None:
        return None
    now = {path: (root / path).read_text(encoding="utf-8", errors="replace") if (root / path).is_file() else None
           for path in merged}
    return "".join(_client_file_patch(path, now[path], merged[path]) for path in change.files
                   if now[path] != merged[path])


def restoring(names: Iterable[str], files: Iterable[tuple[str, bytes | None, bytes | None]] | None,
              folders: Iterable[str]) -> list[Shown]:
    """What an undo does to each file: (path, as it is now, as it was); None when that can't be read now."""
    if files is None:
        words = f"Puts back {', '.join(map(_line, names))}. What changes in them can't be shown now."
        shown = [Shown(words, (words,), False)]
    else:
        shown = [change for path, now, was in files if (change := file_change(path, now, was))]
    kept = ", ".join(map(_line, folders))
    return [*shown, *([Shown(f"Folders it had made stay: {kept}", (kept,))] if kept else [])]


# ── The cards ───────────────────────────────────────────────────────────────


def card(tool: str, label: str, question: str, shown: Sequence[Shown], *, args: dict[str, Any]) -> dict[str, Any]:
    """The approval payload that shows *shown*: one part is the card's text, several are its list, each cut only
    where the card itself would cut it, and then saying so."""
    words = [part.words for part in shown if part.words] or ["Nothing changes."]
    parts = listed_actions(words)
    whole = all(part.whole for part in shown) and [part.strip() for part in words] == parts
    return {
        "tool": tool, "label": label, "question": question, "args": args, "file_changes": True,
        "description": "\n\n".join(parts),
        **({"actions": parts} if len(parts) > 1 else {}),
        **({} if whole else {"whole": False}),  # Never left to the reviewer: it can't judge what it can't read.
        "binding": call_binding(tool, [args, [[part.words, *part.made_from] for part in shown]]),
    }


def text_card(tool: str, label: str, lines: Iterable[str], *, args: dict[str, Any], made_from: object = None,
              **more: Any) -> dict[str, Any]:
    """An approval payload in words, bound to them and to *made_from*."""
    description = "\n".join(lines)
    return {"tool": tool, "label": label, "description": description, "args": args, **more,
            "binding": call_binding(tool, [args, description, made_from])}


def counted(number: int, word: str) -> str:
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def ask_for(make: Callable[[], dict[str, Any]], ask: Callable[[dict[str, Any]], object]) -> bool:
    """Ask for exactly what *make*'s card shows. Made again after the yes: when it now says something else, that is
    asked instead, and the old yes counts for nothing."""
    asked = make()
    for _attempt in range(3):
        if not ask(asked):
            return False
        now = make()
        if now["binding"] == asked["binding"]:
            return True
        asked = {**now, "changed": True}
    raise ValueError("What this would change kept changing while it was being approved, so nothing was done. "
                     "Try again once the files are at rest.")


# ── Git ─────────────────────────────────────────────────────────────────────


def _git(path: str | pathlib.Path, *args: str) -> str:
    """What Git answers, "" when it can't."""
    try:
        return review._git(pathlib.Path(path).expanduser(), list(args), timeout=20).strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def head(path: str) -> str:
    return _git(path, "rev-parse", "--verify", "--quiet", "HEAD")


def branch(path: str) -> str:
    return _git(path, "branch", "--show-current")


def _status(path: str, *paths: str) -> dict[str, str]:
    """Each changed file, named from the repository's top, with its two-letter state."""
    rows = review._git(pathlib.Path(path).expanduser(),
                       ["status", "--porcelain=v1", "-z", "-uall", "--no-renames", "--", *paths], timeout=30)
    return {row[3:]: row[:2] for row in rows.split("\0") if row}


def committed_files(path: str, paths: Sequence[str]) -> tuple[list[str], list[list[str]]]:
    """(the card's lines, what they were made from) for every file a commit takes: the ones asked for, as Git reads
    their names, and whatever was staged before, which Git commits with them."""
    if not (top := _git(path, "rev-parse", "--show-toplevel")):
        _run_git(pathlib.Path(path).expanduser(), ["rev-parse", "--show-toplevel"])  # Says why, as the commit would.
    top = pathlib.Path(top)
    asked, stats = _status(path, *(paths or ["."])), review._workspace_numstat(top)
    lines, made_from = [], []
    for name, state in sorted(_status(path, ":/").items()):
        if name not in asked and state[0] in " ?":
            continue
        what = "Adds" if state == "??" or "A" in state else "Deletes" if "D" in state else "Changes"
        counts = _counts(*(stats.get(name) or (review._count_text_lines_if_safe(top, name) if state == "??" else 0, 0)))
        lines.append(f"- {what} {_line(name)}" + (f" ({counts})" if counts else ""))
        made_from.append([state, *digests(top, [name])[0]])
    return ([f"{counted(len(lines), 'file')}:", *lines] if lines else ["No changed files."]), made_from


def _remote(path: str) -> str:
    """Where origin is, without any name or password kept in its address."""
    address = _git(path, "remote", "get-url", "--push", "origin")
    if "://" in address:
        parts = urlsplit(address)
        return _line(f"{parts.netloc.rsplit('@', 1)[-1]}{parts.path}".removesuffix(".git"))
    return _line(address.rsplit("@", 1)[-1].removesuffix(".git"))


def pushed_commits(path: str) -> list[str]:
    """What pushing the current branch sends: where to, and the commits that aren't there yet."""
    name = branch(path)
    there = f"refs/remotes/origin/{name}"
    lines = [f"Branch {_line(name) or '(none)'} to origin{f' ({where})' if (where := _remote(path)) else ''}"]
    if name and _git(path, "rev-parse", "--verify", "--quiet", there):
        span = [f"{there}..HEAD"]
    else:
        lines.append("The branch is new there.")
        span = ["HEAD", "--not", "--remotes=origin"]
    return lines + _commits(path, span)


def merged_commits(path: str, name: str) -> tuple[list[str], str]:
    """What a fast-forward to branch *name* brings in, its commits and the files they change, and the commit it is."""
    there = _git(path, "rev-parse", "--verify", "--quiet", f"{sanitize_branch_name(name)}^{{commit}}")
    if not there:
        return ["Git finds no such branch."], ""
    files = []
    for row in _git(path, "diff", "--numstat", "-z", "--no-renames", "HEAD", there).split("\0"):
        added, removed, file = (row.split("\t", 2) + ["", ""])[:3]
        if file:
            counts = _counts(*(int(value) if value.isdigit() else 0 for value in (added, removed)))
            files.append(f"- {_line(file)}" + (f" ({counts})" if counts else ""))
    return _commits(path, [f"HEAD..{there}"]) + ([f"{counted(len(files), 'file')}:", *files] if files else []), there


def _commits(path: str, span: list[str]) -> list[str]:
    subjects = [f"- {_line(row)}" for row in _git(path, "log", "--reverse", "--format=%s", *span).splitlines()]
    return [f"{counted(len(subjects), 'commit')}:", *subjects] if subjects else ["No new commits."]


def pull_request_target(path: str) -> list[str]:
    """The branch a pull request is for, where it opens, and the commits it adds."""
    changes, where = branch_changes(path), _remote(path)
    lines = [f"Branch {_line(branch(path)) or '(none)'}" + (f" on {where}" if where else "")]
    return lines + (_commits(path, [f"{changes.base}..HEAD"]) if changes else [])
