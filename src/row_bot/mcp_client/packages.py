"""Nonexecuting preparation of locked MCP packages: npm, PyPI and container images.

Preparing a package has three parts, and no code from the package runs in any of them:

1. ``resolve``: the exact versions and their integrity hashes, read from the package's registry
   (npm metadata or a lock-only ``npm install --ignore-scripts``, ``uv pip compile --generate-hashes``
   of prebuilt wheels, or ``docker pull`` for an image digest).
2. The person reviews that lock; the plan pauses with it.
3. ``inspect``: exactly those bytes are fetched, checked against their integrity and laid out in a
   private folder under the data folder; ``reviewed_launch`` binds the folder to the connection, and
   ``check_launch`` reads every file again before each start and refuses a tree that changed since.

Install scripts never run (npm), only prebuilt wheels are installed with ``--require-hashes`` (PyPI),
images run by digest and are never pulled again at launch (Docker), and nothing is installed globally:
every cache and configuration the tools use lives in Row-Bot's own data folder.
"""
from __future__ import annotations

import base64
from collections import deque
from collections.abc import Callable, Iterable, Iterator
import concurrent.futures
import contextlib
from functools import partial
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from typing import TYPE_CHECKING
from urllib.parse import quote
from uuid import uuid4

from row_bot.data_paths import get_row_bot_data_dir
from row_bot.hosting import on_server, where_row_bot_runs
from row_bot.integrations.safe import TtlCache, fetch
from row_bot.mcp_client import package_check
from row_bot.package_files import contained_path, package_tree, relative_package_path
from row_bot.windows_start_paths import StartPathTooLong, advice, check_start, managed_python

if TYPE_CHECKING:
    from row_bot.mcp_client.bundles import Bundle

logger = logging.getLogger(__name__)

_NAME = r"(?:@[a-z0-9_.-]+/)?[a-z0-9_][a-z0-9_.-]*"  # Never an option ("-p") or a folder ("..").
_PROGRAM = r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
_NPM_VERSION = r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?"
_PREVIEWS = TtlCache(1200, 32, full="mcp_package_preview_capacity")
_MAX = 64 * 1024 * 1024
_DOWNLOADS = 6  # At once, for one app.
_SILENT = 30.0  # Seconds a download may send nothing.
_WHOLE = 180.0  # Seconds a whole download may take with the connection to itself.
_TREE = {"max_files": 60000, "max_bytes": 1024 * 1024 * 1024}  # A locked dependency tree, not one archive.
NPM_REGISTRY = "https://registry.npmjs.org/"
PYPI_INDEX = "https://pypi.org/simple"
PYTHON = "3.12"


def requirement(cfg: dict) -> tuple[str, str, list[str]] | None:
    """The npm package a recipe names, its version and the server's own arguments; None for another program."""
    command = Path(str(cfg.get("command", ""))).name.lower().removesuffix(".cmd").removesuffix(".exe")
    if command not in {"npx", "uvx", "npm", "uv", "pip", "pip3"}:
        return None
    args = list(cfg.get("args", []))
    if command != "npx":
        raise ValueError("mcp_package_recipe_unsupported")
    name, version, _program, rest = _npx(args)
    return name, version, rest


def _npx(args: list) -> tuple[str, str, str, list[str]]:
    """``npx [-y] name[@version] args…``, or ``npx [-y] -p name@version program args…`` for a program that isn't
    called like its package: one package, at one exact version. Returns its name, version, program and arguments."""
    args, program = list(args), ""
    if any(not isinstance(value, str) or len(value) > 4096 for value in args) or len(args) > 128:
        raise ValueError("mcp_package_recipe_unsupported")
    if args[:1] in (["-y"], ["--yes"]):
        args.pop(0)
    named = bool(args) and (args[0] in {"-p", "--package"} or args[0].startswith("--package="))
    if named:
        args[:1] = [args[0].removeprefix("--package=")] if "=" in args[0] else []
        if len(args) < 2 or not re.fullmatch(_PROGRAM, args[1]):  # Another option here can name a second package.
            raise ValueError("mcp_package_recipe_unsupported")
        program = args.pop(1)
    match = re.fullmatch(r"(" + _NAME + r")(?:@([A-Za-z0-9_.+-]+))?", args[0]) if args else None
    if not match or named and not re.fullmatch(_NPM_VERSION, match[2] or ""):
        raise ValueError("mcp_package_recipe_unsupported")
    return match[1], match[2] or "latest", program, args[1:]


def kind(cfg: dict) -> str | None:
    """Which locked package a stdio recipe runs: ``npm`` (npx), ``pypi`` (uvx), ``oci`` (docker run) or
    ``mcpb`` (an MCP bundle the person picked)."""
    if cfg.get("bundle") and cfg.get("transport", "stdio") == "stdio":
        return "mcpb"
    command = Path(str(cfg.get("command", ""))).name.lower().removesuffix(".cmd").removesuffix(".exe")
    return {"npx": "npm", "uvx": "pypi", "docker": "oci"}.get(command) if cfg.get("transport", "stdio") == "stdio" else None


def _pypi(cfg: dict) -> tuple[str, str, list[str]]:
    """``uvx --from name==version entry args…`` or ``uvx name@version args…``: a pinned requirement and its console script."""
    args = [str(arg) for arg in cfg.get("args", [])]
    if args[:1] == ["--from"] and len(args) >= 3:
        spec, entry, rest = args[1], args[2], args[3:]
    else:
        spec, rest = (args[0] if args else ""), args[1:]
        # uvx's own short form. A version starts with a digit: never "latest", a range or an address.
        spec = re.sub(r"(?<=[A-Za-z0-9._-])@(?=[0-9][A-Za-z0-9.!+_-]*\Z)", "==", spec, count=1)
        entry = re.split(r"[=@\[]", spec, maxsplit=1)[0]
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}(\[[A-Za-z0-9,_-]+\])?(==[A-Za-z0-9.!+_-]{1,64})?", spec)
            or not re.fullmatch(_PROGRAM, entry)):
        raise ValueError("mcp_package_recipe_unsupported")  # The lock pins whatever version this resolves to.
    return spec, entry, rest


def _oci(cfg: dict) -> tuple[str, list[str], list[str]]:
    """``docker run -i --rm [narrowing flags] [-e NAME…] image args…``, the only shape Row-Bot runs."""
    args = [str(arg) for arg in cfg.get("args", [])]
    if args[:3] != ["run", "-i", "--rm"]:
        raise ValueError("mcp_package_recipe_unsupported")
    flags, index = [], 3
    while index < len(args) and args[index].startswith("-"):
        flag = args[index]
        if (flag == "-e" and index + 1 < len(args) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", args[index + 1])
                and not args[index + 1].upper().startswith(DOCKER_CLI)):
            flags += args[index:index + 2]
            index += 2
        elif flag in {"--cap-drop", "--security-opt"} and index + 1 < len(args) and args[index + 1] in {"ALL", "no-new-privileges"}:
            flags += args[index:index + 2]
            index += 2
        elif flag in {"--read-only", "--init"}:
            flags.append(flag)
            index += 1
        else:  # Folders, ports, devices, privileges or the host network are never granted.
            raise ValueError("mcp_package_container_access_unsupported")
    if index >= len(args) or not re.fullmatch(r"[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9._-]+)+(:[A-Za-z0-9._-]{1,128}|@sha256:[0-9a-f]{64})",
                                               args[index]):
        raise ValueError("mcp_package_recipe_unsupported")
    return args[index], flags, args[index + 1:]


# Variables the Docker CLI reads for itself (DOCKER_HOST, DOCKER_CONTEXT, …): a recipe never sets them.
DOCKER_CLI = ("DOCKER_", "BUILDKIT_", "COMPOSE_")
# What Docker's own sign-in helpers (docker-credential-desktop, -wincred, -osxkeychain, -secretservice)
# need to find the person's Docker sign-in. The docker program gets them; a container never does.
DOCKER_HELPERS = {"APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"}


def launch_environment(cfg: dict, env: dict) -> dict:
    """The environment a locked package's launcher gets. ``docker`` receives the base environment and
    only the variables its ``-e`` flags forward into the container; everything else is for the server."""
    if kind(cfg) != "oci":
        return env
    _image, flags, _rest = _oci(cfg)
    forwarded = {flags[i + 1] for i in range(len(flags) - 1) if flags[i] == "-e"}
    allowed = forwarded | {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL"}
    helpers = {key: os.environ[key] for key in DOCKER_HELPERS - forwarded if os.environ.get(key)}
    return {**helpers, **{key: value for key, value in env.items() if key in allowed and not key.upper().startswith(DOCKER_CLI)
                          or key in forwarded}}


def _fetch(url: str, *, maximum: int = _MAX, check: Callable[[], None] | None = None, sharing: int = 1) -> bytes:
    """One download from the npm registry. SHARING is how many come at once: each then has that much longer."""
    return fetch(url, hosts={"registry.npmjs.org"}, max_bytes=maximum, timeout=_SILENT, duration=_WHOLE * sharing, check=check,
        refused="mcp_package_source_invalid", too_large="mcp_package_too_large")


def _folder(name: str) -> Path:
    return contained_path(get_row_bot_data_dir(create=False), "mcp_packages/" + name)


# A package's folder: 12 hex digits, short so that Windows can start its program from a deep data folder.
# Packages prepared by 5.5 and earlier keep their 32-digit folders and still launch from them.
_PACKAGE_ID = re.compile(r"[a-f0-9]{12}|[a-f0-9]{32}")


def _staging_folder() -> Path:
    """A throwaway folder for one resolution, as short as the package folders."""
    return _folder(".r" + uuid4().hex[:10])


# What a tool's own error says when Windows refused a program or folder path as too long.
_TOO_LONG = re.compile(r"\(os error (?:206|267)\)|WinError (?:206|267)|filename or extension is too long")


def _run(argv: list[str], *, env: dict, cwd: Path | None = None, stdin: str = "", timeout: float = 300,
         check: Callable[[], None] = lambda: None) -> str:
    """One tool run (npm, uv or docker) with a private environment, no shell and no window; stopping
    the plan stops it. Returns its output, or raises with the tool's last line of error."""
    check_start(f"{Path(argv[0]).stem}, which it needs for this package", program=argv[0], folder=cwd)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, creationflags=flags)
    deadline = time.monotonic() + timeout
    try:
        out, err = process.communicate(stdin.encode(), timeout=0.2)
    except subprocess.TimeoutExpired:
        try:
            while True:
                check()
                if time.monotonic() > deadline:
                    raise TimeoutError("mcp_package_tool_timeout")
                try:
                    out, err = process.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            process.kill()
            process.communicate()
            raise
    if process.returncode:
        text = err.decode("utf-8", "replace")
        if _TOO_LONG.search(text):
            # A program the tool started itself (uv starts a Python): Windows refused its path.
            from row_bot.mcp_client.requirements import runtimes_dir

            raise StartPathTooLong(f"Row-Bot can't prepare this package: {Path(argv[0]).stem} started a program whose "
                                   "path is longer than Windows allows. " + advice(runtimes_dir()))
        last = next((line.strip() for line in reversed(text.splitlines()) if line.strip()), "")
        raise ValueError("mcp_package_tool_failed: " + re.sub(r"[A-Za-z]:\\\S+|/\S+/", "…", last)[:200])
    return out.decode("utf-8", "replace")


def _env(**extra: str) -> dict:
    """A tool's environment: the system basics only, plus Row-Bot's own caches and configuration."""
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL",
            "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy"}
    return {**{key: value for key, value in os.environ.items() if key in keep}, **extra}


def _digest(items: list[dict]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# --- Resolve: the lock the person reviews -------------------------------------------------------------

_BUSY = threading.Lock()
_preparing = 0  # How many are being resolved or laid out now: their tools use the caches below.
# What npm and uv keep of what they fetched, so that the next app sets up faster, by the kind of package it is for.
CACHES = {".npm-cache": {"npm"}, ".uv-cache": {"pypi", "mcpb"}}


@contextlib.contextmanager
def _in_caches() -> Iterator[None]:
    global _preparing
    with _BUSY:
        _preparing += 1
    try:
        yield
    finally:
        with _BUSY:
            _preparing -= 1


@_in_caches()
def resolve(cfg: dict, *, check: Callable[[], None] = lambda: None) -> dict:
    """The exact versions and integrity a recipe would install, for the person to review. Reads registry
    metadata (and runs npm, uv or Docker only to resolve); never installs or runs the package."""
    found = {"npm": _npm_lock, "pypi": _pypi_lock, "oci": _oci_lock, "mcpb": _mcpb_lock}.get(kind(cfg) or "")
    if found is None:
        raise ValueError("mcp_package_recipe_unsupported")
    lock = found(cfg, check)
    lock["digest"] = _digest([{key: item.get(key) for key in ("path", "name", "version", "integrity")} for item in lock["items"]]
                             + [{"kind": lock["kind"], "entry": lock.get("entry", "")}])
    return lock


def _npm_lock(cfg: dict, check: Callable[[], None]) -> dict:
    name, version, program, _args = _npx(cfg.get("args", []))
    metadata = json.loads(_fetch(NPM_REGISTRY + quote(name, safe="@") + "/" + quote(version, safe=""), maximum=4 * 1024 * 1024))
    if (metadata.get("name") != name or not re.fullmatch(_NPM_VERSION, metadata.get("version", ""))
            or re.fullmatch(_NPM_VERSION, version) and metadata["version"] != version):
        raise ValueError("mcp_package_invalid")
    dist = metadata.get("dist") or {}
    root = {"path": "", "name": name, "version": metadata["version"], "resolved": dist.get("tarball", ""),
            "integrity": dist.get("integrity", ""), "scripts": _has_scripts(metadata)}
    if not any(metadata.get(key) for key in ("dependencies", "optionalDependencies", "peerDependencies")):
        items, layout = [root], "package"
    elif metadata.get("_hasShrinkwrap"):  # The publisher's own complete lock, inside the reviewed tarball.
        items, layout = [root, *_shrinkwrap(root)], "package"
    else:
        items, layout = _npm_resolve(name, metadata["version"], check), "wrapper"
    for item in items:
        if (not str(item["resolved"]).startswith(NPM_REGISTRY) or not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", str(item["integrity"]))
                or (item["path"] and not item["path"].startswith("node_modules/"))):
            raise ValueError("mcp_package_integrity_required")
        if item["path"]:
            relative_package_path(item["path"])
    if len(items) > 4000:
        raise ValueError("mcp_package_too_large")
    return {"kind": "npm", "layout": layout, "name": name, "version": metadata["version"], "items": items,
            "entry": program, "integrity": root["integrity"]}


def _has_scripts(manifest: dict) -> bool:
    return any(key in (manifest.get("scripts") or {}) for key in ("preinstall", "install", "postinstall"))


def _shrinkwrap(root: dict) -> list[dict]:
    raw = _verified(root["resolved"], root["integrity"])
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        member = next((m for m in archive if _member_name(m) == "package/npm-shrinkwrap.json" and m.isfile()), None)
        content = archive.extractfile(member) if member is not None and member.size <= 4 * 1024 * 1024 else None
        if content is None:
            raise ValueError("mcp_package_locked_dependencies_required")
        lock = json.loads(content.read())
    return _lock_items(lock)


def _lock_items(lock: dict) -> list[dict]:
    """The installable entries of an npm lockfile: registry tarballs with integrity, this platform's only."""
    packages = lock.get("packages") if isinstance(lock, dict) else None
    if lock.get("lockfileVersion") not in {2, 3} or type(packages) is not dict or len(packages) > 4000:
        raise ValueError("mcp_package_locked_dependencies_required")
    platform = {"win32": "win32", "darwin": "darwin"}.get(sys.platform, "linux")
    items = []
    for path, value in packages.items():
        if not path or value.get("inBundle") or value.get("dev"):
            continue
        if value.get("link") or not isinstance(value.get("version"), str):
            raise ValueError("mcp_package_recipe_unsupported")
        allowed = value.get("os") or []
        if value.get("optional") and allowed and platform not in allowed and not any(name.startswith("!") for name in allowed):
            continue  # Another platform's optional binary.
        items.append({"path": path, "name": str(value.get("name") or path.rsplit("node_modules/", 1)[-1]),
                      "version": value["version"], "resolved": str(value.get("resolved") or ""),
                      "integrity": str(value.get("integrity") or ""), "scripts": bool(value.get("hasInstallScript"))})
    return items


def _node() -> tuple[str, str]:
    """The managed (or system) Node and its own npm, run as ``node npm-cli.js`` with no shell."""
    from row_bot.mcp_client.requirements import managed_command_path
    node = managed_command_path("node", "node") or shutil.which("node")
    if not node:
        raise ValueError("mcp_package_node_required")
    base = Path(node).resolve().parent
    for candidate in (base / "node_modules/npm/bin/npm-cli.js", base.parent / "lib/node_modules/npm/bin/npm-cli.js"):
        if candidate.is_file():
            return node, str(candidate)
    raise ValueError("mcp_package_npm_unavailable")


def _npm_resolve(name: str, version: str, check: Callable[[], None]) -> list[dict]:
    """A lock-only npm resolution in a throwaway folder: no package is downloaded or run, scripts are off,
    and npm's cache and settings are Row-Bot's own, never the user's."""
    node, npm = _node()
    staging = _staging_folder()
    staging.mkdir(parents=True)
    try:
        (staging / "package.json").write_text(json.dumps({"name": "row-bot-resolve", "version": "0.0.0", "private": True,
                                                           "dependencies": {name: version}}), encoding="utf-8")
        for empty in (".npmrc", "global.npmrc"):  # npm refuses one file as both its user and global settings.
            (staging / empty).write_text("", encoding="utf-8")
        env = _env(npm_config_cache=str(_folder(".npm-cache")), npm_config_userconfig=str(staging / ".npmrc"),
                   npm_config_globalconfig=str(staging / "global.npmrc"), npm_config_registry=NPM_REGISTRY,
                   npm_config_ignore_scripts="true", npm_config_update_notifier="false", npm_config_fund="false",
                   npm_config_audit="false", PATH=str(Path(node).parent) + os.pathsep + os.environ.get("PATH", ""))
        _run([node, npm, "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund",
              "--registry=" + NPM_REGISTRY], env=env, cwd=staging, timeout=300, check=check)
        lock = json.loads(contained_path(staging, "package-lock.json").read_text(encoding="utf-8"))
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    items = _lock_items(lock)
    if not any(item["path"] == "node_modules/" + name for item in items):
        raise ValueError("mcp_package_invalid")
    return items


def _uv() -> str:
    from row_bot.mcp_client.requirements import managed_command_path
    uv = managed_command_path("uv", "uv") or shutil.which("uv")
    if not uv:
        raise ValueError("mcp_package_uv_required")
    return uv


def _uv_env() -> dict:
    """uv with Row-Bot's own cache and managed Python (kept with the other runtimes), ignoring any user or project
    configuration."""
    from row_bot.mcp_client.requirements import runtimes_dir

    return _env(UV_NO_CONFIG="1", UV_CACHE_DIR=str(_folder(".uv-cache")), UV_PYTHON_INSTALL_DIR=str(runtimes_dir() / "uv-python"),
                UV_PYTHON_PREFERENCE="only-managed", UV_NO_PROGRESS="1", PYTHONDONTWRITEBYTECODE="1")


def python_download(cfg: dict) -> str:
    """What preparing this app downloads besides its package, in words: Row-Bot's own Python, the first time only."""
    from row_bot.mcp_client.requirements import runtimes_dir

    found = kind(cfg)
    if found != "pypi" and not (found == "mcpb" and str(cfg.get("command", "")).startswith("python")):
        return ""
    if any(runtimes_dir().glob(f"uv-python/cpython-{PYTHON}*")):
        return ""
    return f"Python {PYTHON} the first time (about {25 if sys.platform in {'win32', 'darwin'} else 35} MB)"


def _check_python() -> None:
    """Before uv downloads it: could Windows start Row-Bot's own Python for packages, and load its libraries?"""
    from row_bot.mcp_client.requirements import runtimes_dir

    check_start("the Python this package needs", **managed_python(runtimes_dir() / "uv-python", PYTHON))


def _venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def _pypi_lock(cfg: dict, check: Callable[[], None]) -> dict:
    spec, entry, _args = _pypi(cfg)
    uv = _uv()
    staging = _staging_folder()
    _check_python()
    check_start("the Python that checks this package", program=_venv_python(staging / "venv"))
    staging.mkdir(parents=True)
    try:
        _run([uv, "venv", str(staging / "venv"), "--python", PYTHON], env=_uv_env(), timeout=600, check=check)
        text = _run([uv, "pip", "compile", "-", "--python", str(_venv_python(staging / "venv")), "--generate-hashes",
                     "--no-header", "--no-annotate", "--only-binary", ":all:", "--index-url", PYPI_INDEX, "--quiet"],
                    env=_uv_env(), stdin=spec + "\n", timeout=300, check=check)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    items, current = [], None
    for line in text.splitlines():
        line = line.strip().rstrip("\\").strip()
        pinned = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9,_-]+\])?)==([A-Za-z0-9.!+_-]+)", line)
        if pinned:
            current = {"path": "", "name": pinned[1].lower(), "version": pinned[2], "hashes": []}
            items.append(current)
        elif line.startswith("--hash=") and current is not None and re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", line):
            current["hashes"].append(line.removeprefix("--hash="))
        elif line and not line.startswith("#"):
            raise ValueError("mcp_package_lock_invalid")
    if not items or any(not item["hashes"] for item in items) or len(items) > 500:
        raise ValueError("mcp_package_lock_invalid")
    for item in items:
        item["integrity"] = item["hashes"][0]
    name = spec.split("==", 1)[0].split("[", 1)[0].lower()

    def called(value: str) -> str:  # As PyPI compares names: "Notes_MCP" is "notes-mcp".
        return re.sub(r"[-_.]+", "-", value.split("[", 1)[0]).lower()
    own = next((item for item in items if called(item["name"]) == called(name)), None)
    if own is None:
        raise ValueError("mcp_package_lock_invalid")  # What the person reviews is always about the package the recipe names.
    return {"kind": "pypi", "name": name, "version": own["version"], "items": items, "entry": entry, "integrity": own["integrity"]}


def _oci_lock(cfg: dict, check: Callable[[], None]) -> dict:
    image, _flags, _args = _oci(cfg)
    docker = shutil.which("docker")
    if not docker:
        raise ValueError("mcp_package_docker_required")
    env = {**_env(DOCKER_CLI_HINTS="false"), **{key: os.environ[key] for key in DOCKER_HELPERS if os.environ.get(key)}}
    try:
        _run([docker, "pull", image], env=env, timeout=900, check=check)
    except ValueError as error:
        if re.search(r"docker-credential-|error getting credentials|credential helper", str(error), re.IGNORECASE):
            raise ValueError("mcp_package_docker_credentials") from None
        raise
    digests = json.loads(_run([docker, "image", "inspect", "--format", "{{json .RepoDigests}}", image], env=env, timeout=60,
                              check=check) or "[]")
    repository = re.sub(r"(:[A-Za-z0-9._-]+|@sha256:[0-9a-f]{64})$", "", image)

    def bare(name: str) -> str:
        return name.removeprefix("docker.io/library/").removeprefix("docker.io/")
    found = next((d for d in digests or [] if isinstance(d, str) and bare(d.rsplit("@", 1)[0]) == bare(repository)), "")
    if not re.fullmatch(r".+@sha256:[0-9a-f]{64}", found):
        raise ValueError("mcp_package_image_unverified")
    digest = found.rsplit("@", 1)[1]
    tag = image.rsplit(":", 1)[1] if "@" not in image else ""
    return {"kind": "oci", "name": repository, "version": tag, "image": repository + "@" + digest,
            "items": [{"path": "", "name": repository, "version": tag, "integrity": digest}], "integrity": digest}


def bundle_install(upload: str, bundle: Bundle) -> dict:
    """The recipe for a checked bundle: its own launch, with ``{bundle}`` for its unpacked folder and its
    settings as declared inputs. Bundles that install packages when they start (``uv``) aren't run."""
    command = bundle.command
    if bundle.server_type == "uv" or not (command in {"node", "python", "python3"} or command.startswith("{bundle}/")):
        raise ValueError("bundle_runtime_unsupported")
    return {"transport": "stdio", "command": command, "args": list(bundle.args), "env": dict(bundle.env),
            "bundle": {"upload": upload, "sha256": "sha256:" + bundle.sha256},
            **({"inputs": list(bundle.inputs)} if bundle.inputs else {})}


def _bundle(cfg: dict):
    from row_bot.integrations import uploads
    from row_bot.mcp_client import bundles
    path = uploads.path(str(cfg["bundle"].get("upload", "")))
    if not path.is_file():  # Picked again since, it is kept under its checksum.
        path = uploads.path(str(cfg["bundle"].get("sha256", "")).removeprefix("sha256:")[:32] + ".mcpb")
    if not path.is_file() or path.stat().st_size > bundles.MAX_BYTES:
        raise ValueError("mcp_bundle_unavailable")  # Picked files are kept a day; pick it again.
    data = path.read_bytes()
    bundle = bundles.read(data)
    if "sha256:" + bundle.sha256 != cfg["bundle"].get("sha256"):
        raise ValueError("mcp_package_integrity_changed")
    return bundle, data


def _mcpb_lock(cfg: dict, check: Callable[[], None]) -> dict:
    bundle, _data = _bundle(cfg)
    return {"kind": "mcpb", "name": bundle.display_name or bundle.name, "version": bundle.version, "signature": bundle.signature,
            "items": [{"path": "", "name": bundle.name, "version": bundle.version, "integrity": "sha256:" + bundle.sha256}],
            "integrity": "sha256:" + bundle.sha256, "server_type": bundle.server_type}


def review(lock: dict, *, remote: bool = False) -> dict:
    """What the person sees before anything is installed: every package, exact version and checksum."""
    count = len(lock["items"])
    skipped = [item["name"] for item in lock["items"] if item.get("scripts")]
    lines = {"npm": [f"{count} npm package{'s' if count != 1 else ''}, exactly these versions, checked against their checksums.",
                     "Install scripts never run."],
             "pypi": [f"{count} Python package{'s' if count != 1 else ''}, ready-built only, checked against their checksums.",
                      "Installed in a private folder for this app; nothing is installed for the whole computer."],
             "oci": ["Docker runs this image by its exact digest, with network access and no folders from "
                     + where_row_bot_runs(remote=remote) + ".",
                     "It gets only the settings you add here."],
             "mcpb": [("Signed with a certificate that names itself " + lock["signature"]["signer"] + " (fingerprint "
                       + str(lock["signature"].get("fingerprint", ""))[:16] + "…). Row-Bot checked the signature matches the "
                       "bundle; nobody checked that name.") if lock.get("signature", {}).get("status") == "signed" else
                      "Not signed, so Row-Bot can't tell who made it. Add it only if you trust where it came from.",
                      f"Unpacked into a private folder and run {on_server(remote=remote)}, with the settings you add here."]}[lock["kind"]]
    if skipped:
        lines.append("These have install scripts, which Row-Bot skips, so they may not work: " + ", ".join(skipped[:8])
                     + ("…" if len(skipped) > 8 else ""))
    return {"summary": f"{lock['name']} {lock['version']}".strip()[:256], "lines": [line[:256] for line in lines][:8],
            "items": [{"name": item["name"][:214], "version": str(item["version"])[:128], "integrity": str(item["integrity"])[:128]}
                      for item in lock["items"][:200]], "total": count, "digest": lock["digest"]}


# --- Install exactly the lock --------------------------------------------------------------------------

def _intact(raw: bytes, integrity: str) -> bytes:
    """RAW, if it is exactly what INTEGRITY names."""
    if not re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==", integrity):
        raise ValueError("mcp_package_integrity_required")
    if base64.b64encode(hashlib.sha512(raw).digest()).decode() != integrity.removeprefix("sha512-"):
        raise ValueError("mcp_package_integrity_changed")
    return raw


def _verified(url: str, integrity: str, check: Callable[[], None] | None = None, sharing: int = 1) -> bytes:
    return _intact(_fetch(url, check=check, sharing=sharing), integrity)


def _download(archives: list[tuple[str, str]], folder: Path, check: Callable[[], None]) -> None:
    """Fetch every (address, integrity) into FOLDER, named by its place in the list, a few at a time. Each is checked
    before it is written; the first that fails, or CHECK raising, ends them all. Only this thread writes, so FOLDER
    can be deleted at once."""
    over = threading.Event()

    def going_on() -> None:
        if over.is_set():
            raise package_check.Stopped
    left, running, held = deque(enumerate(archives)), {}, 0
    try:
        while left or running:
            check()
            while left and len(running) < _DOWNLOADS:
                number, (url, integrity) = left.popleft()
                running[package_check.apart(partial(_verified, url, integrity, going_on, _DOWNLOADS))] = number
            for found in concurrent.futures.wait(running, timeout=0.2, return_when=concurrent.futures.FIRST_COMPLETED).done:
                raw, number = found.result(), running.pop(found)
                held += len(raw)
                if held > _TREE["max_bytes"]:
                    raise ValueError("mcp_package_too_large")
                (folder / str(number)).write_bytes(raw)
    finally:
        over.set()


def _member_name(member: tarfile.TarInfo) -> str:
    """An archive member's name without its "." parts, which mean nothing: "./package/./a.js" is "package/a.js"."""
    return "/".join(part for part in member.name.split("/") if part != ".")


def _unpack(raw: bytes, root: Path, check: Callable[[], None]) -> None:
    """Lay out one archive under ROOT. A file may be listed twice only as the very same file: the same name, case
    included, and the same bytes. Anything else that would land on something already there is refused."""
    total = count = 0
    seen: dict[str, tuple[str, str]] = {}  # By name whatever its case: its exact name, and its bytes' hash (a folder: "").
    root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        for member in archive:
            check()
            count += 1
            total += member.size
            if count > 8192 or total > _MAX:
                raise ValueError("mcp_package_too_large")
            parts = _member_name(member).split("/", 1)
            if member.isdir() and len(parts) == 1:
                continue  # The archive's own top folder, listed by itself (@types/trusted-types): nothing to write.
            if len(parts) != 2 or parts[0] in {"", ".."}:
                raise ValueError("unsafe_package_path")
            path = parts[1].rstrip("/") if member.isdir() else parts[1]
            if not path:
                continue
            relative_package_path(path)
            if not (member.isfile() or member.isdir()):
                raise ValueError("package_link_or_collision")
            content = b""
            if member.isfile():
                file = archive.extractfile(member)
                if file is None:
                    raise ValueError("mcp_package_invalid")
                content = file.read(_MAX + 1)
            this = path, hashlib.sha256(content).hexdigest() if member.isfile() else ""
            before = seen.setdefault(path.casefold(), this)
            if before is not this:
                if member.isdir() or before != this:
                    raise ValueError("package_link_or_collision")
                continue  # The same file once more: it is there already.
            destination = contained_path(root, path)
            try:
                if member.isdir():
                    destination.mkdir(parents=True, exist_ok=True)
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    if destination.exists():
                        raise FileExistsError
                    with destination.open("xb") as made:  # Never onto a file another name already made.
                        made.write(content)
            except (FileExistsError, NotADirectoryError):
                raise ValueError("package_link_or_collision") from None


def _manifest(root: Path) -> dict:
    path = contained_path(root, "package.json")
    if path.stat().st_size > 1024 * 1024:
        raise ValueError("mcp_package_too_large")
    data = json.loads(path.read_text(encoding="utf-8"))
    if type(data) is not dict:
        raise ValueError("mcp_package_invalid")
    return data


def _digest_of(kind: str, root: Path, *, entry: str = "", check: Callable[[], None] = lambda: None,
               progress: Callable[[int, int], None] = lambda done, total: None) -> str:
    """A laid-out package's digest, every file read. A Python install's whole tree may hold links (to the Python it
    was made with; what they lead to is read), but never the program that starts (ENTRY); its launches never write
    byte-code (``PYTHONDONTWRITEBYTECODE``)."""
    check = package_check.now_and_then(check)

    def site() -> list[package_check.Entry]:
        found = []
        if entry:
            contained_path(root, entry)
        for number, path in enumerate(sorted((root / "site").rglob("*"))):
            if number % 256 == 0:
                check()
            if path.is_file():
                found.append((path, path.relative_to(root / "site").as_posix(), path.stat().st_size))
        return found

    def tree() -> list[package_check.Entry]:
        return package_tree(root, **_TREE, check=check)
    return package_check.checksum(site if kind == "pypi" else tree, check=check, progress=progress)


@_in_caches()
def inspect(owner_id: str, cfg: dict, lock: dict | None = None, *, check: Callable[[], None] = lambda: None) -> dict:
    """Lay out exactly the reviewed lock in a new private folder; never run anything from it."""
    lock = lock or resolve(cfg, check=check)
    if lock.get("kind") != kind(cfg):
        raise ValueError("mcp_package_integrity_changed")
    preview_id = uuid4().hex[:12]
    root = _folder(preview_id)
    if lock["kind"] == "pypi":  # Its program, and the Python uv starts while it installs.
        _check_python()
        for program in (_venv_python(root / "site"), root / _pypi_entry(lock["entry"])):
            check_start("this package", program=program)
    root.mkdir(parents=True)
    try:
        if lock["kind"] == "npm":
            entry = _install_npm(lock, root, check)
            digest = _digest_of("npm", root, check=check)
        elif lock["kind"] == "pypi":
            entry = _install_pypi(lock, root, check)
            digest = _digest_of("pypi", root, check=check)
        elif lock["kind"] == "mcpb":
            from row_bot.mcp_client import bundles
            bundle, data = _bundle(cfg)
            if "sha256:" + bundle.sha256 != lock["integrity"]:
                raise ValueError("mcp_package_integrity_changed")
            root.rmdir()  # The bundle unpacks into a folder that doesn't exist yet.
            digest = bundles.extract(data, root, check=check)
            entry = _bundle_python(check) if cfg.get("command", "").startswith("python") else cfg["command"]
        else:
            entry, digest = lock["image"], lock["integrity"]
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    summary = {"preview_id": preview_id, "name": lock["name"], "version": lock["version"], "integrity": lock["integrity"],
        "digest": digest, "lock_digest": lock["digest"], "dependencies": max(0, len(lock["items"]) - 1), "kind": lock["kind"]}
    _PREVIEWS.put((owner_id, preview_id), {"summary": summary, "root": root, "entry": entry, "args": arguments(cfg), "cfg": cfg})
    return summary


def forget(package_id: str, connections: Iterable[dict]) -> None:
    """Delete a removed connection's own package folder, unless one of the CONNECTIONS left still starts from it.
    Nothing the person made is in it: a package whose folder changed no longer starts."""
    if (not _PACKAGE_ID.fullmatch(package_id)
            or any((cfg.get("managed_launch") or {}).get("id") == package_id for cfg in connections)):
        return
    going = _staging_folder()
    for wait in (0, 0.5, 1.5):  # Windows holds a program's folder for a moment after it stops.
        time.sleep(wait)
        try:
            _folder(package_id).rename(going)  # All of it or nothing: never half a package under its own name.
            break
        except FileNotFoundError:
            return
        except OSError:
            continue
    else:
        logger.warning("A removed app's package folder is still in use, so it was left in place")
        return
    shutil.rmtree(going, ignore_errors=True)


def forget_caches(used: set[str]) -> None:
    """Delete the caches of the kinds of package no app here is of (USED: the kinds they are). Never while one is being
    set up, and never through a link: only a real folder of Row-Bot's own, inside its data folder."""
    root = get_row_bot_data_dir(create=False) / "mcp_packages"
    going = []
    with _BUSY:  # Nothing starts using one between this look and its new name; the next set-up makes a new one.
        if _preparing:
            return
        for name, kinds in CACHES.items():
            cache = root / name
            if kinds & used or any(not path.is_dir() or path.is_symlink() or path.is_junction() for path in (root, cache)):
                continue
            aside = _staging_folder()
            try:
                cache.rename(aside)
            except OSError:  # In use, or already gone: another day.
                continue
            going.append(aside)
    for aside in going:
        shutil.rmtree(aside, ignore_errors=True)
    if going:
        logger.info("Removed %d package caches no app needs any more", len(going))


def arguments(cfg: dict) -> list[str]:
    """The package's own arguments in a recipe (after the package or image)."""
    found = kind(cfg)
    if found == "mcpb":
        return [str(arg) for arg in cfg.get("args", [])]
    return (requirement(cfg) or ("", "", []))[2] if found == "npm" else _pypi(cfg)[2] if found == "pypi" else _oci(cfg)[2]


def _install_npm(lock: dict, root: Path, check: Callable[[], None]) -> str:
    """Download and check every archive of the lock, and only then unpack them, outer packages first."""
    check = package_check.now_and_then(check)
    archives = list(dict.fromkeys((item["resolved"], item["integrity"]) for item in lock["items"]))
    staging = _staging_folder()
    staging.mkdir(parents=True)
    try:
        _download(archives, staging, check)
        for item in sorted(lock["items"], key=lambda item: item["path"].count("node_modules/")):
            check()
            target = root if not item["path"] else contained_path(root, item["path"])
            if item["path"] and target.exists():
                raise ValueError("mcp_package_recipe_unsupported")  # Bundled files must not mix with the locked graph.
            kept = staging / str(archives.index((item["resolved"], item["integrity"])))
            _unpack(_intact(kept.read_bytes(), item["integrity"]), target, check)  # What is unpacked is what was checked.
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    home = root if lock["layout"] == "package" else contained_path(root, "node_modules/" + lock["name"])
    manifest = _manifest(home)
    if manifest.get("name") != lock["name"] or manifest.get("version") != lock["version"]:
        raise ValueError("mcp_package_integrity_changed")
    bins = manifest.get("bin", {})
    if isinstance(bins, str):
        bins = {lock["name"].rsplit("/", 1)[-1]: bins}
    if type(bins) is not dict or not bins:
        raise ValueError("mcp_package_recipe_unsupported")
    if lock["entry"] and lock["entry"] not in bins:
        raise ValueError("mcp_package_entry_missing")  # Only the program the recipe names, never another one of its own.
    entry = str(bins.get(lock["entry"] or lock["name"].rsplit("/", 1)[-1]) or next(iter(bins.values()))).removeprefix("./")
    entry = entry if lock["layout"] == "package" else "node_modules/" + lock["name"] + "/" + entry
    if not contained_path(root, entry).is_file():
        raise ValueError("mcp_package_invalid")
    return entry


def _bundle_python(check: Callable[[], None]) -> str:
    """The interpreter for a Python bundle: uv's managed Python in Row-Bot's data folder, never the system's."""
    _check_python()
    uv = _uv()
    _run([uv, "python", "install", PYTHON], env=_uv_env(), timeout=600, check=check)
    found = _run([uv, "python", "find", PYTHON], env=_uv_env(), timeout=60, check=check).strip()
    if not found or not Path(found).is_file():
        raise ValueError("mcp_package_python_unavailable")
    return found


def _install_pypi(lock: dict, root: Path, check: Callable[[], None]) -> str:
    """A private environment with only the reviewed wheels, each checked against its hash."""
    uv = _uv()
    lines = [f"{item['name']}=={item['version']} " + " ".join("--hash=" + value for value in item["hashes"]) for item in lock["items"]]
    contained_path(root, "requirements.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    venv = root / "site"
    _run([uv, "venv", str(venv), "--python", PYTHON], env=_uv_env(), timeout=600, check=check)
    _run([uv, "pip", "install", "--python", str(_venv_python(venv)), "--require-hashes", "--no-deps", "--only-binary", ":all:",
          "--index-url", PYPI_INDEX, "-r", str(root / "requirements.txt")], env=_uv_env(), timeout=900, check=check)
    entry = _pypi_entry(lock["entry"])
    if not (root / entry).is_file():
        raise ValueError("mcp_package_entry_missing")
    return entry


def _pypi_entry(name: str) -> str:
    return "site/" + (("Scripts/" + name + ".exe") if sys.platform == "win32" else "bin/" + name)


def reviewed_launch(owner_id: str, preview_id: str, cfg: dict, digest: str) -> dict:
    from row_bot.mcp_client.auth import binding
    value = _PREVIEWS.get((owner_id, preview_id))
    if not value:
        raise ValueError("mcp_package_preview_expired")
    summary = value["summary"]
    current = summary["digest"] if summary["kind"] == "oci" else _digest_of(summary["kind"], value["root"])
    if binding("", cfg) != binding("", value["cfg"]) or digest != summary["digest"] or current != digest:
        raise ValueError("mcp_package_integrity_changed")
    return {"id": preview_id, "kind": summary["kind"], "digest": digest, "binding": binding("", cfg), "entry": value["entry"],
            "args": value["args"], "package": summary["name"], "version": summary["version"], "integrity": summary["integrity"],
            "lock_digest": summary["lock_digest"]}


def bundle_root(cfg: dict) -> str:
    """The unpacked folder a bundle's own variables name as ``{bundle}`` (``PYTHONPATH={bundle}/lib``)."""
    launch = cfg.get("managed_launch") or {}
    return str(_folder(launch["id"])) if kind(cfg) == "mcpb" and _PACKAGE_ID.fullmatch(str(launch.get("id", ""))) else ""


def bundle_env(cfg: dict) -> dict[str, str]:
    """The variables an unpacked bundle sets on this computer, as templates."""
    from row_bot.mcp_client import bundles
    root = bundle_root(cfg)
    return bundles.environment(contained_path(Path(root), "manifest.json").read_bytes()) if root else {}


def check_launch(cfg: dict, *, check: Callable[[], None] = lambda: None,
                 progress: Callable[[int, int], None] = lambda done, total: None) -> None:
    """The launch gate: read every file of a reviewed package again and refuse one that isn't as reviewed. It comes
    last, right before the program ``launch_command`` names starts. An image runs by its digest: nothing to read."""
    found, launch = kind(cfg), cfg.get("managed_launch") or {}
    if found is None or found == "oci":
        return
    if not _PACKAGE_ID.fullmatch(str(launch.get("id", ""))):
        raise ValueError("mcp_package_preparation_required")
    if _digest_of(found, _folder(launch["id"]), entry=launch["entry"] if found == "pypi" else "",
                  check=check, progress=progress) != launch.get("digest"):
        raise ValueError(package_check.CHANGED)


def launch_command(cfg: dict, *, args: list[str] | None = None) -> tuple[str, list[str]] | None:
    """What starts a reviewed package, once ``check_launch`` has passed: read-only, never acquiring dependencies
    during a connection. ``args`` are the reviewed arguments with the person's declared inputs filled in."""
    from row_bot.mcp_client.auth import binding
    from row_bot.mcp_client.requirements import managed_command_path
    found = kind(cfg)
    if found is None:
        return None
    if found == "npm":
        requirement(cfg)
    launch = cfg.get("managed_launch", {})
    if (not _PACKAGE_ID.fullmatch(str(launch.get("id", ""))) or launch.get("binding") != binding("", cfg)
            or launch.get("kind", "npm") != found):
        raise ValueError("mcp_package_preparation_required")
    extra = launch["args"] if args is None else args
    if found == "oci":
        docker = shutil.which("docker")
        if not docker or not re.fullmatch(r".+@sha256:[0-9a-f]{64}", str(launch["entry"])):
            raise ValueError("mcp_package_docker_required")
        _image, flags, _rest = _oci(cfg)
        return docker, ["run", "-i", "--rm", "--pull=never", *flags, launch["entry"], *extra]
    root = _folder(launch["id"])
    if found == "mcpb":
        command = str(cfg.get("command", ""))
        filled = [str(arg).replace("{bundle}", str(root)) for arg in extra]
        if command == "node":
            node = managed_command_path("node", "node") or shutil.which("node")
            if not node:
                raise ValueError("mcp_package_node_required")
            return node, filled
        if command.startswith("python"):
            if not Path(str(launch["entry"])).is_file():
                raise ValueError("mcp_package_python_unavailable")
            return str(launch["entry"]), ["-B", "-s", *filled]
        return str(contained_path(root, command.removeprefix("{bundle}/"))), filled
    if found == "pypi":
        return str(contained_path(root, launch["entry"])), list(extra)
    node = managed_command_path("node", "node") or shutil.which("node")
    if not node:
        raise ValueError("mcp_package_node_required")
    return node, ["--no-global-search-paths", str(contained_path(root, launch["entry"])), *extra]
