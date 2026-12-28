"""A sandbox is signed in to nothing the person didn't lend it: its own settings places, and GitHub as a switch.

A stand-in GitHub CLI and Git helper hold the person's "sign-in"; no real one is ever asked.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from row_bot import github_account, sandbox_places, sandboxes
from row_bot.providers import lent_sign_ins
from tests.subsystem.client_host.test_sandboxes import (  # noqa: F401
    _all_it_wrote, _answer, _client, bootstrap, fake_process, home, lender, lent, service)


pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

TOKEN = "made-up-github-token"
_REAL_POPEN = subprocess.Popen  # The fixtures put stand-ins in both places.
_REAL_RESOLVE = github_account.resolve_github_token


@pytest.fixture
def github(monkeypatch):
    """This Row-Bot is signed in to GitHub, from here on or not at all."""
    signed_in = {"token": TOKEN}
    monkeypatch.setattr(github_account, "resolve_github_token", lambda **_kwargs: github_account.GitHubToken(
        signed_in["token"], "github_cli" if signed_in["token"] else "", "made-up"))
    return signed_in


@pytest.fixture
def inside(monkeypatch):
    """From here on this process is the sandbox: its environment, and nothing remembered from before. With *lending*,
    it is its Row-Bot too, whose data folder it keeps."""
    def enter(env: dict[str, str], *, lending: bool = False) -> None:
        for name in ("GITHUB_TOKEN", "GH_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        folders = () if lending else (sandboxes.SANDBOX_OF_ENV, "ROW_BOT_DATA_DIR", "ROW_BOT_WORKSPACE")
        for name in (*sandbox_places.variables(Path(".")), sandboxes.SANDBOX_ENV, *folders, lent_sign_ins.LENT_ENV):
            if name in env:
                monkeypatch.setenv(name, env[name])
        monkeypatch.setattr(sandbox_places, "_ASKED_AGAIN", 0.0)
        monkeypatch.setattr(sandbox_places, "_refused_until", 0.0)
        monkeypatch.setattr(sandbox_places, "_places", None)
        monkeypatch.setattr(lent_sign_ins, "_BORROWED", {})

    return enter


def _program(folder: Path, name: str, says: str) -> Path:
    """A program called *name* that runs the Python *says*."""
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / f"{name}_says.py"
    script.write_text(says, encoding="utf-8")
    if os.name == "nt":
        path = folder / f"{name}.cmd"
        path.write_text(f'@"{sys.executable}" -I "{script}" %*\r\n', encoding="utf-8")
    else:
        path = folder / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{script}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


# As the GitHub CLI finds a token: GH_TOKEN, else its settings folder, else the keychain whatever that folder holds.
_GH = """import os, pathlib, sys
token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
kept = pathlib.Path(os.environ["MADE_UP_KEYCHAIN"])
print(token or kept.read_text())
"""


def _run_gh(folder: Path, env: dict[str, str]) -> str:
    keychain = folder / "keychain"
    keychain.write_text("the-persons-own", encoding="utf-8")
    gh = _program(folder / "bin", "gh", _GH)
    done = subprocess.run([str(gh), "auth", "token"], env={**env, "MADE_UP_KEYCHAIN": str(keychain)},
                          capture_output=True, text=True, timeout=30, check=True)
    return done.stdout.strip()


def test_a_sandboxs_tools_have_their_own_empty_places_and_none_of_the_persons(home, monkeypatch):  # noqa: F811
    for name, text in {".aws/credentials": "[default]", ".npmrc": "//registry.npmjs.org/:_authToken=npm_real\n"
                       "@us:registry=https://npm.example\nproxy=http://me:pw@proxy.example\nsave-exact=true\n",
                       ".docker/config.json": json.dumps({"auths": {"ghcr.io": {"auth": "real"}}, "credsStore": "desktop",
                                                          "currentContext": "colima"}),
                       ".docker/contexts/meta/ab/meta.json": "{}", ".docker/contexts/tls/ab/key.pem": "real"}.items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: home)
    for name in ("NPM_CONFIG_USERCONFIG", "DOCKER_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    box = sandboxes.create("Trial")
    env = sandboxes.environment(box, 51234, "x" * 43, base={
        "PATH": "/usr/bin", "HOME": str(home), "GH_TOKEN": TOKEN, "gh_config_dir": "/real", "AWS_PROFILE": "work",
        "KUBECONFIG": "/real/kube", "GIT_ASKPASS": "/code/askpass", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b",
        "GIT_CONFIG_VALUE_0": "real", "SSH_AUTH_SOCK": "/tmp/agent", "DATABASE_URL": "postgres://me:real@db",
        "DB_PASS": "real", "GITHUB_PAT": "real", "COMPASS": "north"})

    places = home / "data" / "sandboxes" / box.sandbox_id / sandbox_places.FOLDER
    sandbox_places.prepare(places)
    for name, place in sandbox_places.variables(places).items():
        assert env[name] == place, name
    assert env["PATH"] == "/usr/bin" and env["HOME"] == str(home) and env["COMPASS"] == "north"
    assert "real" not in json.dumps(env) and TOKEN not in json.dumps(env)
    assert not {"gh_config_dir", "AWS_PROFILE", "GIT_ASKPASS", "GIT_CONFIG_COUNT", "SSH_AUTH_SOCK"} & set(env)

    docker = json.loads((places / "docker" / "config.json").read_text(encoding="utf-8"))
    assert docker["currentContext"] == "colima" and "credsStore" not in docker, "the same Docker, no registry sign-in"
    assert list(docker["auths"]) == ["nobody.invalid"], "none at all would have Docker look in the keychain"
    assert (places / "docker/contexts/meta/ab/meta.json").is_file() and not (places / "docker/contexts/tls").exists()
    assert (places / "npmrc").read_text(encoding="utf-8") == "@us:registry=https://npm.example\nsave-exact=true\n"
    assert not (places / "aws" / "credentials").exists()


def test_the_github_cli_gives_a_sandbox_the_persons_token_only_while_it_is_lent(  # noqa: F811
        fake_process, github, lender, inside, home, monkeypatch):  # noqa: F811
    from row_bot.api_keys import child_environment
    from row_bot.developer.runtime import command_environment
    from row_bot.plugins.worker import _worker_environment

    box = sandboxes.create("Trial")
    sandboxes.start(box.sandbox_id)
    [process] = fake_process
    assert sandboxes.view(sandboxes.get(box.sandbox_id))["github"] == "off", "off at first"
    inside(process.env, lending=True)
    monkeypatch.setattr(subprocess, "Popen", _REAL_POPEN)

    assert _run_gh(home, command_environment()) == sandbox_places.NOT_LENT, "never the keychain's"
    assert _run_gh(home, child_environment()) == sandbox_places.NOT_LENT
    assert _run_gh(home, _worker_environment(home)) == sandbox_places.NOT_LENT, "nor a plugin's"

    assert sandboxes.lend_github(box.sandbox_id, True).sign_ins == ("github",)
    assert _run_gh(home, command_environment()) == TOKEN, "the switch works while it runs"
    assert _run_gh(home, child_environment()) == sandbox_places.NOT_LENT, "a connected app isn't given it"

    sandboxes.lend_github(box.sandbox_id, False)
    assert _run_gh(home, command_environment()) == sandbox_places.NOT_LENT, "and so does taking it back"
    assert TOKEN not in _all_it_wrote(box.sandbox_id) and TOKEN not in json.dumps(process.env), "never written down"


def test_row_bot_in_a_sandbox_never_takes_the_github_clis_sign_in(home, github, inside, monkeypatch):  # noqa: F811
    from row_bot import github_sign_in
    from row_bot.application import client_accounts

    box = sandboxes.create("Trial")
    env = sandboxes.environment(box, 51234, "x" * 43, base={})
    monkeypatch.setattr(github_account, "resolve_github_token", _REAL_RESOLVE)
    monkeypatch.setattr(github_account, "_token_cache", {})
    monkeypatch.setattr(github_account, "_last_verified", None)
    monkeypatch.setattr(github_account, "_github_cli_token", lambda **_k: pytest.fail("asked the GitHub CLI"))
    monkeypatch.setattr(github_account.api_keys, "get_key", lambda _name: "")
    monkeypatch.setattr(github_sign_in, "saved_token", lambda: "")
    monkeypatch.setattr(client_accounts, "resolve_github_cli", lambda: "gh")
    inside(env)

    assert not github_account.resolve_github_token().configured
    status = github_account.shared_github_status()
    assert status.state == "not_configured" and "Lend your GitHub sign-in" in status.message, "it says how to lend it"
    access = client_accounts.read_github_access(owner_id="owner")
    assert access["credential_source"] == "none" and access["cli_installed"] is False

    monkeypatch.setattr(sandbox_places, "lent_github", lambda: TOKEN)
    found = github_account.resolve_github_token()
    assert (found.value, found.source) == (TOKEN, "lent")
    assert client_accounts.read_github_access(owner_id="owner")["credential_source"] == "lent"
    monkeypatch.setattr(github_sign_in, "saved_token", lambda: "its-own")
    assert github_account.resolve_github_token().source == "github_sign_in", "one made in the sandbox comes first"


@pytest.mark.skipif(shutil.which("git") is None, reason="needs Git")
def test_git_in_a_sandbox_asks_no_helper_of_the_persons_and_gives_only_the_lent_token(home, monkeypatch):  # noqa: F811
    asked = home / "asked"
    helper = _program(home / "bin", "helper", f"open({str(asked)!r}, 'w').close()\nprint('username=me\\npassword=real')\n")
    system = home / "system-gitconfig"
    system.write_text(f'[credential]\n\thelper = "!\\"{helper.as_posix()}\\""\n', encoding="utf-8")
    monkeypatch.setattr(sandbox_places, "_person_git", lambda: [
        ("user.name", 'Ada "A" Example'), ("user.email", "ada@example.com"), ("credential.helper", str(helper)),
        ("credential.https://github.com.helper", str(helper)), ("http.extraheader", "Authorization: real"),
        ("url.https://me:real@github.com/.insteadof", "https://github.com/"), ("filter.lfs.required", "true")])
    places = home / "places"
    sandbox_places.prepare(places)
    env = {**{name: value for name, value in os.environ.items() if not name.upper().startswith(("GIT_", "GH_"))},
           **sandbox_places.variables(places), "GIT_CONFIG_SYSTEM": str(system)}

    def git(*args: str, given: str = "", **more: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=home, env={**env, **more}, input=given, capture_output=True,
                              text=True, timeout=30, check=False)

    wants = "protocol=https\nhost=github.com\n\n"
    refused = git("credential", "fill", given=wants)
    assert refused.returncode != 0 and "password" not in refused.stdout and not asked.exists()
    elsewhere = git("credential", "fill", given="protocol=https\nhost=git.example\n\n", GH_TOKEN=TOKEN)
    assert elsewhere.returncode != 0 and TOKEN not in elsewhere.stdout, "the token is GitHub's alone"
    lent_it = git("credential", "fill", given=wants, GH_TOKEN=TOKEN)
    assert f"password={TOKEN}" in lent_it.stdout.splitlines() and not asked.exists()

    assert git("config", "user.name").stdout.strip() == 'Ada "A" Example', "commits are still the person's"
    assert git("config", "filter.lfs.required").stdout.strip() == "true"
    assert "real" not in (places / "gitconfig").read_text(encoding="utf-8")
    git("init", "-q", "repo")
    git("-C", "repo", "remote", "add", "origin", "git@github.com:octo/repo.git")
    assert git("-C", "repo", "remote", "get-url", "origin").stdout.strip() == "https://github.com/octo/repo.git"


def test_the_files_sign_ins_are_kept_in_are_private_to_a_sandbox_only(home, inside, monkeypatch):  # noqa: F811
    from row_bot.data_paths import is_private_data_path
    from row_bot.tools.command_paths import Reach
    from row_bot.tools.filesystem_tool import private_path_refusal
    from row_bot.tools.shell_tool import private_data_reach

    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.delenv("APPDATA", raising=False)
    key, notes = home / ".ssh" / "id_ed25519", home / "notes.txt"
    key.parent.mkdir()
    for path in (key, notes, home / ".git-credentials"):
        path.write_text("made up", encoding="utf-8")
    assert not is_private_data_path(key), "outside a sandbox, as before"

    box = sandboxes.create("Trial")
    inside(sandboxes.environment(box, 51234, "x" * 43, base={}))
    assert is_private_data_path(key) and is_private_data_path(home / ".git-credentials")
    assert not is_private_data_path(notes)
    assert private_data_reach(f'type "{key}"') is Reach.YES
    assert private_data_reach(f'type "{notes}"') is not Reach.YES
    assert "sign-in" in private_path_refusal()


def test_a_chat_asks_once_and_github_is_only_part_of_a_choice_that_says_so(fake_process, lent, github,  # noqa: F811
                                                                           monkeypatch):
    from row_bot.tools import browser_tool

    asked: list[dict] = []
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: asked.append(payload) or answer)
    monkeypatch.setattr(browser_tool, "_chat_model", lambda: "model:openrouter:qwen/qwen3.6-plus")
    for answer, may_use in ((_answer(0), ("openrouter",)), (_answer(1), ("openai", "openrouter")),
                            (_answer(2), ("openai", "openrouter", "github")), (_answer(3), ()),
                            (_answer(other="openai but not github"), ("openai",)),
                            (_answer(other="openai and github"), ("openai", "github")),
                            ({"row_bot_answer": "no_person"}, ())):
        browser_tool.sandbox("create", name="Trial")
        [box] = sandboxes.list_sandboxes()
        assert box.sign_ins == may_use, answer
        sandboxes.delete(box.sandbox_id)

    assert len(asked) == 7
    [card] = asked[0]["questions"]
    assert [option["label"] for option in card["options"]] == [
        "Only OpenRouter", "All but GitHub", "All my sign-ins", "None"]
    assert [("GitHub" in option["description"]) for option in card["options"]] == [False, False, True, False]
    assert "real" in card["options"][2]["description"]


def test_an_older_sandbox_is_lent_github_from_its_row(service, fake_process, github, lender):  # noqa: F811
    """One made before the switch has no GitHub in its record; the person switches it on and off in its menu."""
    box = sandboxes.create("Older").sandbox_id
    with _client(service) as client:
        _, headers = bootstrap(client)

        def act(action: str):
            return client.post(f"/api/v1/row-bot-sandboxes/{box}/{action}", headers=headers)

        assert act("start").json()["github"] == "off"
        token = json.loads(fake_process[-1].env[lent_sign_ins.LENT_ENV])["token"]
        assert lender(token, "github").status_code == 403
        on = act("lend-github").json()
        assert on["github"] == "on" and on["sign_ins"] == ["GitHub (lent)"]
        assert lender(token, "github").json()["values"] == {"access_token": TOKEN}
        github["token"] = ""
        assert lender(token, "github").json()["error"] == "sign_in_unavailable", "signed out here"
        assert act("stop-github").json()["github"] == "none", "with none to lend, nothing is offered"
        assert act("lend-github").status_code == 409
        assert lender(token, "github").status_code == 403


def test_a_reset_starts_its_places_again_and_keeps_what_it_was_lent(fake_process, github):  # noqa: F811
    box = sandboxes.create("Trial", sign_ins=["github"])
    sandboxes.start(box.sandbox_id)
    config = sandboxes._folder(box.sandbox_id) / sandbox_places.FOLDER / "gitconfig"
    first = config.read_text(encoding="utf-8")
    config.write_text(first + "[alias]\n\tx = y\n", encoding="utf-8")
    sandboxes.stop(box.sandbox_id)
    sandboxes.start(box.sandbox_id)
    assert "[alias]" in config.read_text(encoding="utf-8"), "its own settings stay between starts"
    assert sandboxes.reset(box.sandbox_id).sign_ins == ("github",)
    assert not config.exists()
    sandboxes.start(box.sandbox_id)
    assert config.read_text(encoding="utf-8") == first


def test_a_sandbox_tells_its_agent_github_is_not_lent_and_how_to_lend_it(home, inside, monkeypatch):  # noqa: F811
    from row_bot.self_knowledge import get_dynamic_state

    box = sandboxes.create("Trial")
    inside(sandboxes.environment(box, 51234, "x" * 43, base={}))
    assert sandbox_places.HOW_TO_LEND in get_dynamic_state()
    monkeypatch.setattr(github_account, "resolve_github_token",
                        lambda **_kwargs: github_account.GitHubToken(TOKEN, "lent", "made-up"))
    assert "GitHub" not in get_dynamic_state()

