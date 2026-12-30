"""What a yes to a command covers for the rest of a chat is what its card says.

Allowing a command allows later ones of the same kind in the chat's folder: running programs and making new files is
one kind, changing a file that is there another. A command that deletes, goes outside the folder or can't be read asks
each time. Commands are only read here; the shell session is a fake and nothing runs.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot.application import approval_grants
from row_bot.tools import approval_gate, command_effects, shell_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CHAT = "chat-allowed-commands"
PROGRAMS, CHANGES = "run_command", "change_files"


@pytest.fixture
def folder(tmp_path) -> Path:
    root = tmp_path / "work"
    for name in ("src", "docs", "tests"):
        (root / name).mkdir(parents=True)
    for name in ("a.txt", "b.txt", "x.py", "package.json", "src/app.py", "docs/x.md", "tests/test_app.py"):
        (root / name).write_text("words\n", encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "mine.txt").write_text("mine\n", encoding="utf-8")
    return root


def kinds(command: str, folder: Path, shell: str = "sh", **given) -> set[str]:
    return set(command_effects.covered_kinds(command, folder, folder, shells=(shell,), **given))


# ── What each command counts as ──────────────────────────────────────────────

EVERYDAY = [
    "npm test", "npm run build", "npm run lint", "pytest -q", "python -m pytest tests/test_app.py::test_one",
    "python x.py --count 3", "npx tsc --noEmit", "ruff check src", "cargo test", "go test ./...", "make build",
    "git add -A", "git fetch", "git checkout -b feature", "mkdir out", "echo hello > new.txt", "cp a.txt a-copy.txt",
    "cd src; python app.py", 'python -c "print(1+1)"', "cp -r src build2",
]


@pytest.mark.parametrize("command", [
    *EVERYDAY,
    "npm test 2>&1 | tail -20",
    "npm test > /dev/null 2>&1",
    "cd src && python app.py",
    "CI=1 npm test",
    "cat > new.py <<'EOF'\nif 1 > 0: print('/etc/hosts')\nEOF",
    "printf 'x' | tee new.txt",
    'for f in tests/*.py; do python "$f"; done',
    "find . -name '*.py' | xargs wc -l",
    'grep -rn "/api/" src | head',
    "sed s/a/b/ a.txt > new.txt",
    'echo "a > a.txt"',
])
def test_everyday_commands_are_one_kind_in_sh(folder, command):
    assert kinds(command, folder) == {PROGRAMS}


@pytest.mark.parametrize("command", [
    *EVERYDAY,
    "npm test 2>&1 | Select-Object -Last 20",
    "npm test; if ($LASTEXITCODE -ne 0) { Write-Output failed }",
    "$env:CI = '1'; npm test",
    "pytest -q > $null",
    "Set-Content new.txt 'see /etc/hosts'",
    "'x' | Out-File new.txt",
    "New-Item -ItemType Directory build2",
    "Get-ChildItem -Recurse *.py | ForEach-Object { $_.Name }",
    'cmd /c "npm test > nul"',
])
def test_everyday_commands_are_one_kind_in_powershell(folder, command):
    assert kinds(command, folder, "powershell") == {PROGRAMS}


@pytest.mark.parametrize("command", [
    "echo y > a.txt",
    "echo y >> a.txt",
    "> a.txt",
    "cd docs && echo y > x.md",
    "printf x | tee a.txt",
    "cp a.txt b.txt",
    "cp a.txt docs/x.md",
    "cp src/* docs/",
    "mv a.txt c.txt",
    "rsync -a src/ docs/",
    "sed -i 's/a/b/' a.txt",
    "perl -pi -e 's/a/b/' a.txt",
    "truncate -s 0 a.txt",
    "dd if=/dev/null of=a.txt",
    "bash -c 'echo y > a.txt'",
    "npm test && echo y > a.txt",
    'for f in *.txt; do echo x > "$f"; done',
    "find . -name '*.txt' -exec sed -i s/a/b/ {} +",
    "find . -name '*.txt' | xargs sed -i s/a/b/",
    "f=a.txt; echo x > $f",
    "echo $(echo y > a.txt)",
    "f() { echo y > a.txt; }; f",
    "cat > a.txt <<EOF\nx\nEOF",
    "git checkout -- a.txt",
    "git restore .",
    "git reset --hard",
    "git stash",
    "tar xf x.tar",
    "curl -o a.txt https://files.test/a",
])
def test_changing_a_file_that_is_there_is_a_kind_of_its_own_in_sh(folder, command):
    assert CHANGES in kinds(command, folder)


@pytest.mark.parametrize("command", [
    "echo y > a.txt",
    'echo y >> "a.txt"',
    "cd docs; echo y > x.md",
    "Clear-Content a.txt",
    "Set-Content -Value x -Path a.txt",
    "Add-Content a.txt x",
    "'x' | Out-File -FilePath a.txt",
    "npm test | Tee-Object a.txt",
    "Copy-Item a.txt b.txt",
    "Move-Item a.txt c.txt",
    "ren a.txt z.txt",
    "robocopy src docs",
    "New-Item a.txt -Force",
    'cmd /c "echo y>a.txt"',
    "cmd /c copy a.txt b.txt",
    'cmd /c "type nul > a.txt"',
    'powershell -Command "Set-Content a.txt x"',
    'bash -c "echo y > a.txt"',
    "npm test; echo y > a.txt",
    "if ($true) { echo y > a.txt }",
    "Get-ChildItem *.txt | ForEach-Object { Set-Content $_ x }",
    "foreach ($f in Get-ChildItem *.txt) { Clear-Content $f }",
    "Get-Item a.txt | Clear-Content",
    "$f = 'a.txt'; Set-Content $f x",
    "$o = Set-Content a.txt x",
    "Set-Alias foo Clear-Content; foo a.txt",
    "git checkout -- a.txt",
    "Expand-Archive x.zip .",
])
def test_changing_a_file_that_is_there_is_a_kind_of_its_own_in_powershell(folder, command):
    assert CHANGES in kinds(command, folder, "powershell")


@pytest.mark.parametrize("command", [
    "echo y > ../other/mine.txt",
    "mv a.txt ../other/",
    "cp ../other/mine.txt .",
    "echo y > ~/x",
    "echo y > $HOME/x",
    "cd .. && npm test",
    "cd && ls",
    "python ../other/x.py",
    "python -c \"open('../other/mine.txt','w')\"",
    "python x.py -c ../other/settings",
    "grep --regexp=x ../other/mine.txt",
    "npm --prefix=../other test",
    "node x.js file:///other/mine.txt",
    "python - <<'EOF'\nopen('../other/mine.txt','w')\nEOF",
    "bash -c 'echo y > ../x'",
    "tar -C .. -xf x.tar",
    "sed -n 'w ../x' a.txt",
    "ln -s ../other here",
    # What can't be read.
    "echo y > $UNKNOWN_PLACE",
    "echo y > $(cat name)",
    "$COMMAND a",
    'eval "$COMMAND"',
    "cat list | xargs sed -i s/a/b/",
    "cat x.sh | sh",
    # What deletes, publishes, or changes the computer or another one.
    "rm a.txt",
    "bash -c 'rm a.txt'",
    "find . -name '*.txt' -delete",
    "find . | xargs rm",
    "git clean -fd",
    "sh -c 'git push'",
    "rsync --delete -a src/ docs/",
    "npm publish",
    "npm install -g x",
    "sudo make install",
    "git config --global user.name x",
    "ssh host ls",
])
def test_outside_the_folder_unreadable_or_deleting_asks_each_time_in_sh(folder, command):
    assert kinds(command, folder) == set()


@pytest.mark.parametrize("command", [
    "echo y > ../other/mine.txt",
    "Move-Item a.txt ../other/",
    "Copy-Item ../other/mine.txt .",
    "Set-Content $env:USERPROFILE/x.txt x",
    "Set-Content ~/x.txt x",
    "cd ..; npm test",
    'cmd /c "echo y > ../other/mine.txt"',
    'powershell -Command "cd ..; echo y > z"',
    "Set-Content //server/share/x y",
    "Set-Content new.txt,../other/mine.txt x",
    "Set-Content $unknown x",
    "Get-Content list.txt | ForEach-Object { Clear-Content $_ }",
    "[IO.File]::WriteAllText('a.txt','x')",
    "$o = [IO.File]::Delete('a.txt')",
    "$t = @{Path='a.txt'; Value='x'}; Set-Content @t",
    "& $cmd",
    "iex $x",
    "powershell -EncodedCommand QQ==",
    "Remove-Item a.txt",
    "cmd /c del a.txt",
    "Get-ChildItem | ForEach-Object { $_.Delete() }",
    "robocopy src docs /MIR",
    "git -C . push",
    "Set-ItemProperty HKCU:/x y 1",
    "Start-Process powershell -Verb RunAs",
])
def test_outside_the_folder_unreadable_or_deleting_asks_each_time_in_powershell(folder, command):
    assert kinds(command, folder, "powershell") == set()


def test_a_link_that_leads_out_of_the_folder_is_outside_it(folder):
    try:
        (folder / "elsewhere").symlink_to(folder.parent / "other", target_is_directory=True)
    except OSError:
        pytest.skip("this account can't make links")

    assert kinds("echo y > elsewhere/mine.txt", folder) == set()
    assert kinds("cd elsewhere && npm test", folder) == set()


def test_a_container_works_on_its_own_copy_of_the_folder(folder):
    assert kinds("cd /workspace && npm test", folder, container=True) == {PROGRAMS}
    assert kinds("echo y > /workspace/a.txt", folder, container=True) == {CHANGES}
    assert kinds("rm a.txt", folder, container=True) == set()


# ── The chat, through the tools ──────────────────────────────────────────────


@contextlib.contextmanager
def _in(conversation: str):
    from row_bot import agent

    token = agent._current_thread_id_var.set(conversation)
    try:
        yield
    finally:
        agent._current_thread_id_var.reset(token)


@pytest.fixture
def chat(folder, monkeypatch):
    """The shell tool in a conversation at Ask: ``run`` gives the cards a command showed, ``allow`` answers its card
    with "Allow in this chat"."""
    state = SimpleNamespace(cards=[], reviewed=[], mode="approve", folder=folder)
    session = SimpleNamespace(cwd=str(folder), own_folder="", run_command=lambda command, **_: {
        "output": "done", "exit_code": 0, "duration": 0.0, "cwd": str(folder)})

    def person(card):
        state.cards.append(card)
        return True

    def review(payload, **_):
        from row_bot.approval_review import ReviewVerdict

        state.reviewed.append(payload)
        return ReviewVerdict("ask", "You didn't ask for this.")

    monkeypatch.setattr(shell_tool, "workspace_folder", lambda: folder)
    monkeypatch.setattr(shell_tool._session_manager, "get_session", lambda *_: session)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr("row_bot.approval_review.review", review)
    monkeypatch.setattr("langgraph.types.interrupt", person)

    def run(command: str, conversation: str = CHAT) -> list[dict]:
        before = len(state.cards)
        with _in(conversation):
            shell_tool.ShellTool().execute(command)
        return state.cards[before:]

    def allow(command: str, scope: str = "chat") -> None:
        [card] = run(command)
        approval_grants.grant(CHAT, approval_grants.approval_kinds(card), scope)

    state.run, state.allow, state.session = run, allow, session
    yield state
    approval_grants.end_chat(CHAT)


def test_an_allowed_test_run_covers_the_next_test_build_and_lint_and_changes_no_file(chat):
    chat.allow("npm test")

    for command in ("npm test", "npm run build", "ruff check src", "python x.py", "echo hi > new.txt"):
        assert chat.run(command) == [], command
    for command in ("echo hi > a.txt", "cp a.txt b.txt", "mv a.txt c.txt", "npm test; echo hi > a.txt",
                    "echo hi > ../other/mine.txt", "git push", "rm a.txt"):
        assert len(chat.run(command)) == 1, command


def test_an_allowed_change_covers_other_changes_in_the_folder_only(chat):
    chat.allow("echo hi > a.txt")

    assert chat.run("mv a.txt c.txt") == []
    assert chat.run("cp a.txt b.txt") == []
    for command in ("npm test", "echo hi > new.txt", "echo hi > ../other/mine.txt", "rm a.txt"):
        assert len(chat.run(command)) == 1, command


def test_allowing_the_rest_of_a_turn_covers_no_more(chat):
    chat.allow("npm test", scope="turn")

    assert chat.run("npm test") == []
    assert len(chat.run("echo hi > a.txt")) == 1


def test_a_helper_of_the_chat_has_what_the_chat_allowed_and_no_more(chat, monkeypatch):
    monkeypatch.setattr("row_bot.approval_rules.conversations_here", lambda: ["helper", CHAT])
    chat.allow("npm test")

    assert chat.run("npm run lint", "helper") == []
    assert len(chat.run("echo hi > a.txt", "helper")) == 1


def test_under_auto_the_reviewer_decides_what_the_yes_does_not_cover(chat):
    chat.allow("npm test")
    chat.mode = "auto"

    chat.run("npm run build")
    assert chat.reviewed == []
    chat.run("echo hi > a.txt")
    chat.run("echo hi > ../other/mine.txt")
    assert [item["args"]["command"] for item in chat.reviewed] == ["echo hi > a.txt", "echo hi > ../other/mine.txt"]


def test_a_shell_that_left_the_folder_asks_each_time(chat):
    chat.allow("npm test")
    chat.session.cwd = str(chat.folder.parent / "other")

    [card] = chat.run("npm test")
    assert approval_grants.approval_kinds(card) is None


def test_a_yes_in_one_folder_does_not_count_in_another(folder):
    def card(root: Path) -> dict:
        return {"tool": "developer_run_command", "label": "Run Developer shell command",
                "args": {"command": "npm test"}, "command_covers": command_effects.allowance("npm test", root, root)}

    approval_grants.grant(CHAT, approval_grants.approval_kinds(card(folder)), "chat")
    try:
        assert approval_grants.granted(CHAT, card(folder))
        assert not approval_grants.granted(CHAT, card(folder.parent / "other"))
    finally:
        approval_grants.end_chat(CHAT)


def test_a_command_card_that_does_not_say_what_it_covers_asks_each_time():
    for tool in ("run_command", "developer_run_command", "start_process", "wait_for"):
        assert approval_grants.approval_kinds({"tool": tool, "label": "Run", "args": {"command": "npm test"}}) is None


def test_a_background_program_is_read_with_its_folder_and_variables(chat, monkeypatch):
    monkeypatch.setattr("row_bot.background_processes.start", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("no")))

    def card(command: str, **given) -> dict:
        before = len(chat.cards)
        with _in(CHAT), contextlib.suppress(ValueError):
            shell_tool.ShellTool().start_process(command, **given)
        [asked] = chat.cards[before:]
        return asked

    assert approval_grants.approval_kinds(card("npm run watch", folder="src"))
    assert approval_grants.approval_kinds(card("npm run watch", folder="../other")) is None
    assert approval_grants.approval_kinds(card("npm run watch", env={"OUT_DIR": "../other"})) is None


def test_a_command_checked_again_and_again_counts_by_what_it_does(chat, monkeypatch):
    from row_bot.tools import waits_tool

    monkeypatch.setattr("row_bot.data_paths.workspace_folder", lambda *_a, **_k: chat.folder)

    def check(command: str) -> dict:
        before = len(chat.cards)
        with _in(CHAT):
            waits_tool._check_approval(command, 5, "it passes")
        return chat.cards[before:]

    [card] = check("npm test")
    approval_grants.grant(CHAT, approval_grants.approval_kinds(card), "chat")
    assert check("npm run build") == []
    assert len(check("echo hi > a.txt")) == 1
    assert len(check("rm a.txt")) == 1


# ── What the card says ───────────────────────────────────────────────────────


def test_the_card_says_what_the_yes_covers(chat):
    def words(command: str) -> str:
        return approval_grants.covers_in_words(chat.run(command)[0])

    programs, changes = words("npm test"), words("echo hi > a.txt")

    assert "without Row-Bot seeing it" in programs and "itself changes a file" in programs
    assert "commands that change, replace or move files" in changes and "rograms" not in changes
    assert "in this folder" in programs and "in this folder" in changes
    assert all("outside the folder" in said and len(said) <= 240 for said in (programs, changes))
    assert "any site" in words("curl https://files.test/a -o new.txt")
    assert words("echo hi > ../other/mine.txt") == ""
    assert approval_grants.covers_in_words({"tool": "workspace_write_file", "label": "Write file"}) == ""
