"""A sandbox's own settings places for the tools that sign in on this computer, and the GitHub sign-in it may be lent.

GitHub's CLI, Git, the cloud tools, Docker, npm and other assistants' CLIs each keep a sign-in in the person's home
folder or keychain, where every program they start finds it. A sandbox is told of other places instead, kept in its
own folder: empty, but for the settings that hold no sign-in (who commits are from, a registry's address, Docker's
context). So its programs are signed in to nothing the person didn't lend it.

- GitHub is the one of these the person can lend (``lent_sign_ins``): off at first, switched on when it is made or
  later in its row. While it is, the sandbox asks the Row-Bot that made it for the token each time it's needed and
  gives it to the commands it runs, as ``GH_TOKEN``. It is never written to a file, and the switch works at once.
- Not lent, ``GH_TOKEN`` says so (``NOT_LENT``): with none at all, the GitHub CLI would look in the keychain, whatever
  its settings folder. GitHub refuses it like any wrong token.
- Git asks no helper but that token, no SSH key and no window. GitHub's SSH addresses go over HTTPS.
- The files those sign-ins are kept in are private to a sandbox (``login_places``), as the real data folder is.

A sandbox runs as the person, so this isn't a wall: a program they approve there can still look for a sign-in itself.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

GITHUB = "github"
FOLDER = "places"
# What the GitHub CLI is given instead of the person's token; it reads as what it is where a tool prints it.
NOT_LENT = "not-lent-to-this-sandbox"
HOW_TO_LEND = ("This sandbox isn't lent your GitHub sign-in. To lend it, open Settings › Data › Sandboxes in your own "
               "Row-Bot and choose Lend your GitHub sign-in in this sandbox's More menu.")
# From the person's environment, besides what sandboxes._SECRET_NAME drops: programs that answer Git's questions with
# their sign-in, a profile their own settings name, and Git settings given one by one (their KEY_n go as secrets do,
# and Git stops at a count without them).
_DROPPED = frozenset({"GIT_ASKPASS", "SSH_ASKPASS", "GIT_SSH", "GIT_CONFIG_COUNT", "AWS_PROFILE",
                      "AWS_DEFAULT_PROFILE", "PGPASSFILE"})
_DROPPED_STARTS = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "VSCODE_GIT_")
# The person's own Git settings a sandbox starts with: who commits are from, and how files and connections work.
_GIT_SETTINGS = ("user.name", "user.email", "core.autocrlf", "core.eol", "core.longpaths", "core.symlinks",
                 "core.quotepath", "core.precomposeunicode", "http.sslbackend", "http.sslcainfo", "http.sslcapath",
                 "http.schannelcheckrevoke", "merge.conflictstyle", "fetch.prune", "safe.directory")
_GIT_SECTIONS = ("init.", "pull.", "push.", "rebase.", "filter.lfs.")
# Git asks this for a GitHub password: the lent token, or nothing.
_GIT_HELPER = ('!f() { test "$1" = get || return 0; case "$GH_TOKEN" in ""|' + NOT_LENT + ') return 0;; esac; '
               'printf "username=x-access-token\\npassword=%s\\n" "$GH_TOKEN"; }; f')


def _in_sandbox() -> bool:
    return os.environ.get("ROW_BOT_SANDBOX") == "1"


# ── In the Row-Bot that makes it ─────────────────────────────────────────────


def dropped(name: str) -> bool:
    """Whether the person's variable *name* stays out of a sandbox because it leads to a sign-in of theirs."""
    upper = name.upper()
    return upper in _DROPPED or upper.startswith(_DROPPED_STARTS) or upper in _OURS


def variables(folder: Path, *, claude: bool = False) -> dict[str, str]:
    """What tells the tools a sandbox runs of its own places in *folder* (its ``FOLDER``). With *claude*, the person
    lent it their Claude plan, so Claude Code keeps the place it has."""
    found = {
        "GH_CONFIG_DIR": folder / "gh",
        "GLAB_CONFIG_DIR": folder / "glab",
        "GIT_CONFIG_GLOBAL": folder / "gitconfig",
        "AWS_CONFIG_FILE": folder / "aws" / "config",
        "AWS_SHARED_CREDENTIALS_FILE": folder / "aws" / "credentials",
        "AZURE_CONFIG_DIR": folder / "azure",
        "CLOUDSDK_CONFIG": folder / "gcloud",
        "KUBECONFIG": folder / "kube" / "config",
        "DOCKER_CONFIG": folder / "docker",
        "NPM_CONFIG_USERCONFIG": folder / "npmrc",
        "NETRC": folder / "netrc",
        "HF_TOKEN_PATH": folder / "huggingface-token",
        "CODEX_HOME": folder / "codex",
        "GEMINI_CLI_HOME": folder / "gemini",
        "CLAUDE_CONFIG_DIR": folder / "claude",
    }
    if claude:
        del found["CLAUDE_CONFIG_DIR"]
    return {**{name: str(place) for name, place in found.items()},
            "GH_TOKEN": NOT_LENT, "GH_ENTERPRISE_TOKEN": NOT_LENT, "GH_PROMPT_DISABLED": "1",
            "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
            "GIT_SSH_COMMAND": "ssh -F none -o IdentityFile=none -o IdentityAgent=none -o BatchMode=yes"}


# Claude Code's own place is the person's to keep when they lend their plan, so it isn't dropped by name.
_OURS = frozenset(variables(Path("."))) - {"CLAUDE_CONFIG_DIR"}


def prepare(folder: Path) -> None:
    """Make the places in *folder*, with the person's settings that hold no sign-in. What a sandbox's own commands
    saved there since stays; a reset starts them again."""
    for name in ("gh", "glab", "aws", "azure", "gcloud", "kube", "docker", "codex", "gemini", "claude"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    for name, make in (("gitconfig", _git_settings), ("npmrc", _npm_settings), ("docker/config.json", _docker_settings)):
        if (folder / name).exists():
            continue
        try:
            text = make(folder)
        except Exception:
            logger.warning("A sandbox couldn't take this computer's %s settings; it starts with its own", name,
                           exc_info=True)
            text = _GIT_ONLY_LENT if name == "gitconfig" else _DOCKER_NOBODY if name == "docker/config.json" else ""
        (folder / name).write_text(text, encoding="utf-8", newline="\n")


def _quoted(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{escaped}"'


# An empty helper forgets those named before it: the system's own (the keychain's, Git Credential Manager).
_GIT_ONLY_LENT = f"""[credential]
\thelper =
[credential "https://github.com"]
\thelper = {_quoted(_GIT_HELPER)}
[core]
\taskpass =
[url "https://github.com/"]
\tinsteadOf = git@github.com:
\tinsteadOf = ssh://git@github.com/
"""


def _person_git() -> list[tuple[str, str]]:
    """The person's own Git settings, by name."""
    git = shutil.which("git")
    if git is None:
        return []
    done = subprocess.run([git, "config", "--global", "--includes", "--null", "--list"], capture_output=True,
                          timeout=10, check=False, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode != 0:
        return []  # They have none.
    pairs = (item.partition("\n") for item in done.stdout.decode("utf-8", "replace").split("\0") if item)
    return [(name, value) for name, _, value in pairs]


def _git_settings(_folder: Path) -> str:
    lines = []
    for name, value in _person_git():
        if name.lower() in _GIT_SETTINGS or name.lower().startswith(_GIT_SECTIONS):
            section, _, key = name.rpartition(".")
            first, _, rest = section.partition(".")
            lines.append(f"[{first}{f' {_quoted(rest)}' if rest else ''}]\n\t{key} = {_quoted(value)}\n")
    return "".join(lines) + _GIT_ONLY_LENT


def _npm_settings(_folder: Path) -> str:
    """The person's npm settings but for sign-ins: what is kept for one registry (``//…``) and anything named like
    one, or an address with a password in it."""
    found = Path(os.environ.get("NPM_CONFIG_USERCONFIG") or Path.home() / ".npmrc")
    if not found.is_file():
        return ""
    kept = []
    for line in found.read_text(encoding="utf-8", errors="replace").splitlines():
        name = line.partition("=")[0].strip().lower()
        if not name.startswith(("//", "username", "email", "cert", "key")) and "=" in line and "@" not in \
                line.partition("=")[2] and not any(part in name for part in ("auth", "password", "token")):
            kept.append(line)
    return "".join(f"{line}\n" for line in kept)


# Docker looks in the keychain when its settings name no sign-in at all; one nobody uses keeps it from there.
_NOBODY = {"auths": {"nobody.invalid": {}}}
_DOCKER_NOBODY = json.dumps(_NOBODY)


def _docker_settings(folder: Path) -> str:
    """Docker's context, so containers run where the person's do, and its plug-ins; no registry sign-in."""
    home = Path(os.environ.get("DOCKER_CONFIG") or Path.home() / ".docker")
    try:
        saved = json.loads((home / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    settings: dict[str, Any] = dict(_NOBODY)
    if isinstance(saved, dict) and isinstance(saved.get("currentContext"), str):
        settings["currentContext"] = saved["currentContext"]
    extra = saved.get("cliPluginsExtraDirs") if isinstance(saved, dict) else None
    plugins = [str(home / "cli-plugins")] if (home / "cli-plugins").is_dir() else []
    plugins += [str(item) for item in extra] if isinstance(extra, list) else []
    if plugins:
        settings["cliPluginsExtraDirs"] = plugins
    if (home / "contexts" / "meta").is_dir():  # Where each one is; its certificates (``tls``) stay.
        shutil.copytree(home / "contexts" / "meta", folder / "docker" / "contexts" / "meta", dirs_exist_ok=True)
    return json.dumps(settings)


def can_lend_github() -> bool:
    """Whether this Row-Bot has a GitHub sign-in to lend, from wherever it uses one itself. A capture asks no CLI."""
    from row_bot.docs_capture import is_docs_capture
    from row_bot.github_account import resolve_github_token

    return resolve_github_token(include_cli=not is_docs_capture()).configured


def github_to_lend() -> dict[str, Any] | None:
    """That sign-in as a sandbox may have it now, in ``sandbox_lending.current``'s shape; None without one."""
    from row_bot.github_account import resolve_github_token

    token = resolve_github_token()
    return {"values": {"access_token": token.value}, "metadata": {}} if token.configured else None


# ── In the sandbox ───────────────────────────────────────────────────────────

# One command asks a few times over; the next one asks again, so the person's switch works at once.
_ASKED_AGAIN = 3.0
_refused_until = 0.0


def lent_github() -> str:
    """In a sandbox: the GitHub token it is lent now, or "". Asked of the Row-Bot that made it, so the person's switch
    works while the sandbox runs."""
    global _refused_until
    from row_bot.providers import lent_sign_ins

    if not _in_sandbox() or time.monotonic() < _refused_until:
        return ""
    try:
        return lent_sign_ins.borrow(GITHUB, keep=_ASKED_AGAIN)[0].get("access_token", "")
    except lent_sign_ins.SignInUnavailable:
        _refused_until = time.monotonic() + _ASKED_AGAIN
        return ""


def github_variables() -> dict[str, str]:
    """In a sandbox, for a command or terminal in it: the GitHub token it is lent now. Empty when it's lent none, so
    the one that says so stays; empty outside a sandbox."""
    token = lent_github()
    return {"GH_TOKEN": token} if token else {}


def kept(environ: Mapping[str, str]) -> dict[str, str]:
    """In a sandbox: its own places, from *environ*, for a program given only part of it. Empty outside one."""
    if not _in_sandbox():
        return {}
    return {name: value for name, value in environ.items() if name.upper() in _OURS
            or name.upper() == "CLAUDE_CONFIG_DIR"}


_LOGINS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".config/gh", ".config/glab-cli", ".config/gcloud",
           ".config/git/credentials", ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass",
           ".docker/config.json", ".codex/auth.json", ".claude/.credentials.json", ".gemini/oauth_creds.json",
           ".cache/huggingface/token", ".cache/huggingface/stored_tokens")
_APPDATA_LOGINS = ("GitHub CLI", "gcloud", "glab-cli")
_places: tuple[float, str, list[Path]] | None = None


def login_places() -> list[Path]:
    """In a sandbox: where this computer's tools keep the person's sign-ins, as files. They're private to it, like the
    real data folder: its file tools and commands never read them. Only those that are there (looked for once a
    minute); empty outside a sandbox."""
    global _places
    if not _in_sandbox():
        return []
    home, now = Path.home(), time.monotonic()
    if _places is None or now - _places[0] > 60 or _places[1] != str(home):
        found = [home / name for name in _LOGINS]
        if roaming := os.environ.get("APPDATA"):
            found += [Path(roaming) / name for name in _APPDATA_LOGINS]
        _places = (now, str(home), [place for place in found if place.exists()])
    return _places[2]
