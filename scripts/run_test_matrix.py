from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@dataclass(frozen=True)
class CommandSpec:
    name: str
    argv: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "argv": list(self.argv), "env": dict(self.env)}

    def display(self) -> str:
        return " ".join(self.argv)


def _cmd(name: str, *argv: str, env: dict[str, str] | None = None) -> CommandSpec:
    return CommandSpec(name=name, argv=tuple(argv), env=env or {})


TEST_ENV = {
    "ROW_BOT_DATA_DIR": str(
        Path(
            os.environ.get(
                "ROW_BOT_MATRIX_DATA_DIR",
                str(REPO_ROOT / ".tmp" / "matrix_row_bot"),
            )
        )
    ),
    "ROW_BOT_TEST_MODE": "1",
    # Install stats off: an app a lane starts must never reach the real stats service. Tests of
    # install stats clear this and point it at a fake service.
    "ROW_BOT_INSTALL_COUNT": "0",
}
COVERAGE_ENV = {**TEST_ENV, "COVERAGE_FILE": str(REPO_ROOT / ".tmp" / "coverage" / ".coverage")}

DETERMINISTIC = "not live_provider and not e2e"
# docs.yml owns the docs and marketing tooling tests; they read docs sources, not app code.
APP_LANES = ("tests", "--ignore=tests/docs", "--ignore=tests/marketing")

# One PR browser pass: boot, first run, shell, overlays, a turn's lifecycle, chat,
# providers, restart recovery, the desktop Buddy window, Buddy's stage and pill, the UI primitives and the
# approval levels (Hands-off's one-time dialog, the reviewer's notes), background
# processes (start, view output, stop), Row-Bot's browser (a local address asked
# for once per chat, screenshots, page sizes, recordings), computer use on a fake desktop
# (its step and live picture, asking first, "Carry on?", a setup problem) and video edits and many
# images at once (the ffmpeg download asked for once, edits with Stop, contact sheets), a turn of
# several steps read in the order it happened (each step's words, activity and media, live and reloaded),
# files sent to the person's devices (the download on another device, its notice) or a chat app,
# a workflow's steps as a flowchart (branches, loops, a broken branch, a card opening its step),
# favourite and hidden models (the picker's menu, More models, Settings › Models and Setup),
# Row-Bot's questions with options (asked, answered, collapsed; a helper's and a workflow's),
# a workflow's own code folder, schedule zone, missed runs and "Always ask me" cards,
# Outlook through your own Microsoft app (its guide, a code from another device, its states and
# cards) with Microsoft 365's tenant step and a failed step in words,
# pages (a plan approved and sent, a dashboard, a checklist, Library › Pages, the sandbox),
# and Learning (preview): turning it on, its tab, Teach and Undo, a chat switched off, the personal
# model's download, training, its versions, comparing, trying and using it, the night's look
# for things to improve with the changes it drafted, testing and using those changes, how Row-Bot
# learns (its learning methods, their comparisons and Undo), and training on Hugging Face (sign in, the
# quote, a run at each stage, lost contact, done).
# The order means nothing: CI's jobs share these by how long each takes (smoke_shard).
BROWSER_SMOKE_SPECS = (
    "bootstrap",
    "setup-first-run",
    "shell",
    "overlays",
    "unified-lifecycle",
    "conversation-first",
    "self-system",
    "settings-providers",
    "unified-restart",
    "buddy-overlay",
    "buddy-living",
    "buddy-stage",
    "polish-foundation",
    "apps-and-skills",
    "conversation-approvals",
    "conversation-processes",
    "conversation-browser",
    "browser-pane",
    "computer-use",
    "conversation-media",
    "turn-steps",
    "conversation-delivery",
    "workspace-folders",
    "sandbox-prepare",
    "helpers",
    "apps-sign-in-elsewhere",
    "model-visibility",
    "question-cards",
    "workflow-review",
    "watches",
    "pages",
    "answer-components",
    "library-media",
    "video-panel",
    "sandboxes",
    "x-accounts",
    "outlook",
    "incognito",
    "conversation-fork",
    # Save as a skill (C1): the offer by name, the review sheet, edit, approve, Settings' "From".
    "skill-offers",
    "live-updates",
    # The activity log (D1): every action and who decided, its filters, CSV and Clear; Monitor's line.
    "activity-log",
    # Always allow (D1): a card's rule and its dry run, the rule allowing it next time, Settings' rules.
    "always-allow",
    "learning",
    "learning-training",
    "learning-download",
    "learning-version",
    "learning-use",
    "learning-diagnosis",
    "learning-starting-model",
    "learning-changes",
    "learning-method",
    "learning-hugging-face",
    "learning-other-models",
    # The setup page's sign-in link clears its code from the address (A1): security-sensitive.
    "setup-link",
    # The request budget: API requests at app open and during one reply stay under their numbers.
    "request-budget",
    # Show Row-Bot how (C3): record in the Browser pane, the steps, the draft with "What you showed", Try it.
    # Last, so the specs before it keep their shards.
    "browser-demo",
    # A phone's Send and + with the keyboard open: one tap, never a misfire. Appended for the same reason.
    "phone-composer",
    # The phone helpers (a paired phone's handshake, tap paths) the phone specs build on. Appended likewise.
    "phone-foundations",
    # The phone's navigation (A1): four tabs and no drawer, ‹ back, Workflows' own header, one Search. Appended likewise.
    "phone-shell",
    # The phone's Chats tab (A2): Chats | Files, named icon filters, long-press and Select, no checkboxes. Appended likewise.
    "phone-chats",
    # The phone's conversation header (B1): the model under the title, New chat, ⋯, long-press for older messages. Appended likewise.
    "phone-conversation",
    # Working on, on a phone (B3): a design previewed and paged, a code folder's Changes and Files; Edit, Run
    # and Git say "Open this on your computer". Appended likewise.
    "phone-panels",
    # Knowledge on a phone (B4, 5.6 E1 and E2): Home's row, search, type chips, a memory's sheet, edit, delete,
    # import, clean-up and Activity from the menu, and the graph on the person's own links. Appended likewise.
    "phone-memory",
    # Home on a phone (C1): Approve and Deny on Home through the server's gate, the sheet, Now, Recent, Talk
    # from the docked Ask box, the notifications card, and the deep links. Appended likewise.
    "phone-home",
    # Workflows on a phone (C2): rows with a status line and a switch, All/Running/Failed/Off chips, the sheet's
    # Run now, Open chat and runs, + starting the chat that sets one up, the editor on the computer. Appended likewise.
    "phone-workflows",
    # Settings on a phone (C3): This phone's notifications switch and theme, Row-Bot's six pages, More settings
    # with every other page, one header row "‹ Models" with no second search, deep links. Appended likewise.
    "phone-settings",
    # Back and sheets for the native shells (A3): Back closes the open sheet or menu first, one level per Back,
    # then leaves; theme-color follows the theme; no pull-to-refresh; the desktop unchanged. Appended likewise.
    "phone-back",
    # Row-Bot Voice (V1): a spoken turn through the real capture worklet, socket and engine; the voice bar in
    # every state at desktop and phone width, light and dark. Appended likewise.
    "voice-duplex",
    # Live voice (V4): the Talk menu's providers, the disclosure before first use, a relayed session in the
    # voice bar, several starts on one page; desktop and phone, light and dark. Appended likewise.
    "live-voice",
    # Streaming speech models (V1b): Settings › Voice's pick for this computer, Download, progress, Remove, at
    # desktop and phone width, light and dark. Appended likewise.
    "voice-speech-models",
    # Languages (V8): Settings › Voice › Language, the English-only notice and the voices per language; the bar's
    # captions in French and Arabic (right to left); desktop and phone, light and dark. Appended likewise.
    "voice-languages",
    # Presence and control (V7): the microphone and speaker picker with devices plugged in and pulled out, the
    # Windows app's hold-to-talk key, Talk from Home, the iPhone's listening limits. Appended likewise.
    "voice-presence",
    # The wake word (V10): off until turned on in Settings, its mark while it listens, hearing it (a stand-in
    # model) starts Row-Bot Voice, one click stops it; absent on a phone; desktop and phone, light and dark.
    "wake-word",
    # Eyes (V6): share the camera or screen during voice, a still goes with the spoken turn and shows in the
    # person's message; the sharing controls at desktop and phone width, light and dark. Appended likewise.
    "voice-share",
    # Finals first, end to end (W1, W2, W8): a film's working files fold and its final shows large; a whole video
    # made in a chat (generate, record with beats, make, review, change, present) and its Outputs pane, one tile
    # per output with versions and working files; desktop and phone, light and dark. Appended likewise.
    "media-finals",
    # Generative UI (G1): a reply's interface drawn from Row-Bot's controls, edited, pressed, kept on reload.
    # Appended likewise.
    "generative-ui",
    # The composer's Markdown keys (lists, nesting, code blocks, paste) and a phone's Return for a new line.
    # Appended likewise.
    "composer-formatting",
    # Every control a phone's composer opens, by touch: approvals (the Hands-off mark too), agent, mode, apps,
    # skills, Talk, Dictate, Send above the keyboard and Stop. Appended likewise.
    "phone-composer-controls",
    # A published deck runs sandboxed: it can't script the Row-Bot window that opened it. Appended likewise.
    "published-isolation",
    # Projects (5.6 P2): make one, its page and instructions, a chat in it, Move with Undo, drag onto it,
    # delete keeping its chats and Undo; phone chips, the page and Back. Appended likewise.
    "projects",
    # The same on a phone: the Library and Knowledge filtered by project, a workflow put in one.
    "phone-projects",
    # Knowledge's header and views (5.6 B2): + Add › Memory, Review beside the clean-up suggestions, Activity's
    # Dream Cycle, and Scope to a project or general memory; light and dark. Appended likewise.
    "knowledge-header",
    # A document's page (5.6 C2): read, being read, removed and failed, light and dark. Appended likewise.
    "document-page",
    # Knowledge's Documents on a phone (5.6 E2): beside Memories, following Scope, from Review and from an empty
    # library with the file picker; Home's Knowledge row when search needs its model. Appended likewise.
    "phone-documents",
    # A message from a phone's Home over a slow, stale or lossy link: always its own new chat, or kept in the
    # box; unsent text survives a reload and the app closing. Appended likewise.
    "phone-ask",
    # Apps and Skills on a phone: one header line, filters inside the search, Advanced behind ⋯, and an app's
    # maker, warning and where words go without a tap. Appended likewise.
    "phone-apps",
    # Opening a chat on a phone: asked for once, on the tap, whichever way; the chat left behind never shows on
    # the way; Back returns to the same place in Chats. Appended likewise.
    "phone-open-chat",
    # A chat's look on a phone: one row until there is a draft, a first letter that moves no message, suggestions
    # by name, 44px targets under small pills. Appended likewise.
    "phone-chat-look",
    # Stop, Send and Keep going change places: a press counts for what the person saw, by mouse, touch and key,
    # on the computer and a phone. Appended likewise.
    "composer-press",
    # A phone with text twice the size: names on two lines, times under names, short hints, no line over another.
    # Appended likewise.
    "phone-large-text",
    # What appears by itself on a phone (a notice, Buddy's strip, the offer to install) covers no button at the
    # foot, over the keyboard and with large text too; a notice waits while a card does. Appended likewise.
    "phone-notices",
    # For you on a phone: Buddy's strip, the greeting and a notice lead to what waits, and a draft opens before its
    # moment is done. Appended likewise.
    "phone-for-you",
)
# Nightly at desktop width, in four fixture runs (each run starts a fresh backend).
BROWSER_NIGHTLY_SPECS = (
    "capability-surfaces", "conversation-layout", "install-count", "ledger-fixes", "media", "message-content",
    "navigation", "panels", "persistence", "polish-visual", "resources",
    "settings-claude-plan", "settings-models", "settings-routes", "settings", "sidebar", "suggestions",
    "terminal", "theme", "visual-alignment", "voice", "workflows", "hosted-first-run", "place-words",
    "memory-guidance", "hosted-settings", "backup-model", "hermes-import", "storage", "conversation-reconnect",
    "home-overview", "learning-jobs", "learning-practice", "learning-runs-in", "library-loading", "local-model-sheet",
    "earlier-version", "memory-import", "memory-review", "narration", "pasted-keys", "payments", "sandbox-outbox",
    "voice-cloud-speech", "evidence-safety", "copy-diagnostics", "text-files",
    # Presses whose request or answer the line lost, on the computer and a phone (sets its own sizes).
    "lost-line",
    # What a chat's update of a memory changed unasked: put back in the chat and in Knowledge, also on a phone.
    "unasked-changes",
    # A document read again with a model on another computer: its question on the row, on Home and before anything is sent.
    "document-asks",
)
# Apps in chat connect fake apps and run fake turns: a backend of their own, so no other spec sees them.
BROWSER_APPS_SPECS = ("apps-in-chat", "app-views")
BROWSER_UNIFIED_SPECS = (
    "unified-history", "unified-panels", "unified-quality", "unified-recovery",
    "unified-resources", "unified-waiting",
)
# Specs that run only in their own windows (auth states, compact sizes, offline, PWA, remote).
BROWSER_DEDICATED_PROJECTS = tuple(f"--project=chromium-{name}" for name in (
    "auth-expired", "auth-revoked", "auth-unauthorized", "compact-phone", "compact-tablet", "compact-narrow",
    "offline-reconnect", "pwa-update", "remote-resource",
))
# The specs those windows run: each project picks its own (frontend/playwright.config.ts).
BROWSER_DEDICATED_SPECS = ("auth-state", "compact", "offline-reconnect", "pwa-update", "remote-resource")
# Nightly at phone width: the shell, settings and conversation surfaces.
BROWSER_PHONE_SPECS = (
    "capability-surfaces", "conversation-layout", "message-content", "overlays",
    "polish-foundation", "polish-visual", "settings-models", "settings-providers",
    "settings-routes", "settings", "shell", "sidebar", "terminal", "theme",
    "unified-panels", "unified-quality", "visual-alignment", "apps-sign-in-elsewhere",
    "model-visibility", "learning", "learning-training", "learning-download", "learning-version", "learning-use", "learning-starting-model",
    "learning-method",
    "learning-hugging-face",
    "learning-other-models",
    "settings-claude-plan", "install-count", "hosted-first-run", "place-words", "memory-guidance",
    "hosted-settings", "backup-model", "hermes-import", "first-run-local", "storage", "conversation-reconnect",
    "home-overview", "learning-jobs", "learning-practice", "learning-runs-in", "pasted-keys", "copy-diagnostics",
    "document-page", "text-files", "document-asks",
)
# Performance budgets and pixel baselines (recorded on Windows): a quiet local machine only.
BROWSER_BUDGET_SPECS = ("unified-startup", "unified-memory", "unified-performance", "polish-snapshots", "buddy-stage-budget",
                        "phone-graph-budget")


# The nightly sets run long against one shared fixture backend: a test that
# trips on timing gets one more try (Playwright reports it as flaky); a real
# failure fails twice. The pull-request smoke and the budgets never retry.
NIGHTLY_RETRY = ("--retries=1",)


def _specs(*names: str) -> tuple[str, ...]:
    # Playwright matches file filters as regular expressions against the path;
    # "/name\.spec\.ts" selects exactly that file (not "unified-<name>.spec.ts").
    return tuple(rf"/{name}\.spec\.ts" for name in names)


def _browser(name: str, *playwright_args: str, engine: str = "chromium") -> CommandSpec:
    # Needs a local browser: Playwright's own (CI) or, for Chromium, an installed
    # channel named by ROW_BOT_BROWSER_CHANNEL (msedge on the maintainer's machine). A CI step sets
    # ROW_BOT_BROWSER_TIMEOUT inside its own time limit, so the run stops itself and says what was running.
    return _cmd(name, "uv", "run", "python", "tests/browser/client_workspace/run_browser.py", "--engine", engine,
                "--timeout", os.environ.get("ROW_BOT_BROWSER_TIMEOUT", "7200"), "--", *playwright_args, env=TEST_ENV)


def _browser_smoke(specs: tuple[str, ...]) -> CommandSpec:
    return _browser("browser-smoke", "--project=chromium-desktop", "--project=chromium-buddy-overlay", *_specs(*specs))


def _engine_smoke(engine: str, specs: tuple[str, ...]) -> CommandSpec:
    """The browser smoke specs on Firefox or WebKit (the Buddy overlay is Chromium only)."""
    return _browser(f"browser-{engine}", f"--project={engine}-desktop",
                    *_specs(*(spec for spec in specs if spec != "buddy-overlay")), engine=engine)


def unlisted_specs() -> list[str]:
    """The browser specs no set names: they would never run, and nothing would say so."""
    listed = {*BROWSER_SMOKE_SPECS, *BROWSER_NIGHTLY_SPECS, *BROWSER_APPS_SPECS, *BROWSER_UNIFIED_SPECS,
              *BROWSER_DEDICATED_SPECS, *BROWSER_PHONE_SPECS, *BROWSER_BUDGET_SPECS}
    found = {path.name.removesuffix(".spec.ts") for path in (REPO_ROOT / "frontend/tests/browser").glob("*.spec.ts")}
    return sorted(found - listed)


def smoke_extras() -> tuple[str, ...]:
    """The specs outside the smoke set that look for words this change removed from the client.

    Only when ROW_BOT_SMOKE_DIFF_BASE names the commit to compare with (CI sets it for a pull request);
    each one added, and why, is printed (scripts/browser_affected_specs.py).
    """
    base = os.environ.get("ROW_BOT_SMOKE_DIFF_BASE", "").strip()
    if not base:
        return ()
    from scripts.browser_affected_specs import select

    extras, lines = select(base, REPO_ROOT, BROWSER_SMOKE_SPECS)
    for line in lines:
        print(line, flush=True)
    return extras


def browser_spec_weights() -> dict[str, float]:
    """Each browser spec's seconds in CI (``scripts/shard_weights.py --browser`` refreshes them)."""
    return json.loads((REPO_ROOT / "tests/browser_spec_weights.json").read_text(encoding="utf-8"))


def smoke_shard(shard: str, specs: tuple[str, ...] = BROWSER_SMOKE_SPECS,
                weights: dict[str, float] | None = None) -> tuple[str, ...]:
    """The browser specs one CI job runs for ROW_BOT_TEST_SHARD=k/N.

    Dealt by their seconds in CI, the longest first, each to the job with the least so far, so the jobs finish
    together. A spec new since the weights were taken comes after them, as a typical one, so it moves no other.
    Every spec lands in exactly one job.
    """
    index, _, total = shard.partition("/")
    if not (index.isdigit() and total.isdigit() and 1 <= int(index) <= int(total)):
        raise ValueError(f"ROW_BOT_TEST_SHARD must look like 1/2, not {shard!r}")
    weights = browser_spec_weights() if weights is None else weights
    known = sorted(weights[spec] for spec in specs if spec in weights)
    typical = known[len(known) // 2] if known else 1.0
    loads = [0.0] * int(total)
    kept: set[str] = set()
    for spec in sorted(specs, key=lambda spec: (spec not in weights, -weights.get(spec, typical), spec)):
        lightest = loads.index(min(loads))
        loads[lightest] += weights.get(spec, typical)
        if lightest == int(index) - 1:
            kept.add(spec)
    return tuple(spec for spec in specs if spec in kept)


# pytest-xdist: one worker per CPU; a file's tests stay on one worker (module
# fixtures, and tests that rely on their file's order). A worker that crashes
# fails the run at once: after a restart, loadfile hands finished files out
# again and every worker waits forever (pytest-xdist 3.8).
PARALLEL = ("-n", "auto", "--dist", "loadfile", "--max-worker-restart=0")

# A test that never ends says so, with every thread's stack, instead of using up its CI job in silence
# (tests/helpers/hung_tests.py). After ten minutes it is failed and the run goes on; where that can't be done
# (Windows, a test that won't be interrupted) its worker is ended after fifteen, and pytest-xdist names it.
HUNG_TESTS = ("-p", "tests.helpers.hung_tests", "-o", "hung_test_seconds=600",
              "-o", "faulthandler_timeout=900", "-o", "faulthandler_exit_on_timeout=true")


# The end of the log names what failed, and what was skipped and why: a tool missing on one system skipped every
# test that needs it there, and nothing said so.
SUMMARY = "-rfEs"


def _pytest(name: str, *args: str, marker: str = DETERMINISTIC, env: dict[str, str] = TEST_ENV) -> CommandSpec:
    return _cmd(name, "uv", "run", "python", "-m", "pytest", *args, *HUNG_TESTS, "-m", marker, "-q", SUMMARY, env=env)


COMMANDS: dict[str, CommandSpec] = {
    "lock-check": _cmd("lock-check", "uv", "lock", "--check"),
    "requirements-check": _cmd("requirements-check", "python", "scripts/export_locked_requirements.py", "--check"),
    "sync-test": _cmd("sync-test", "uv", "sync", "--locked", "--all-extras", "--group", "test"),
    "ruff-safety": _cmd(
        "ruff-safety", "uv", "run", "--group", "lint", "ruff", "check", ".",
        "--select", "E9,F63,F7,F82", "--output-format=github",
    ),
    # Product code never deserializes with pickle or an unsafe yaml loader.
    "ruff-deserialization": _cmd(
        "ruff-deserialization", "uv", "run", "--group", "lint", "ruff", "check", "src", "app.py", "launcher.py",
        "--select", "S301,S506", "--output-format=github",
    ),
    "dependency-requirements": _cmd(
        "dependency-requirements", "uv", "run", "python", "scripts/dependency_requirements.py", env=TEST_ENV,
    ),
    "client-platform-boundaries": _cmd(
        "client-platform-boundaries", "uv", "run", "python", "scripts/check_client_platform_boundaries.py",
        env=TEST_ENV,
    ),
    "client-platform-contracts": _cmd(
        "client-platform-contracts", "uv", "run", "python", "scripts/generate_client_platform_contracts.py", "--check",
        env=TEST_ENV,
    ),
    "runtime-deps": _cmd(
        "runtime-deps", "uv", "run", "python", "scripts/verify_runtime_dependencies.py", "all", env=TEST_ENV,
    ),
    "client-foundation": _cmd("client-foundation", "python", "scripts/run_client_checks.py", env=TEST_ENV),
    # The client's unit tests with the clock ahead: a test whose fixed date runs out by then fails now, not on the
    # day it turns every branch red. Two months ahead, and a week: a date a week old reads "last week", and one two
    # months old "2 months ago" again, so a test that looks for "ago" fails only in between.
    "client-ahead": _cmd("client-ahead", "python", "scripts/run_client_checks.py", "--days-ahead", "60", env=TEST_ENV),
    "client-week-ahead": _cmd(
        "client-week-ahead", "python", "scripts/run_client_checks.py", "--days-ahead", "7", env=TEST_ENV,
    ),
    # The PR pass: every deterministic app test once. CI splits it by file with
    # ROW_BOT_TEST_SHARD=k/N (tests/conftest.py). Coverage is the nightly's: recording it nearly doubled
    # these tests' processor time, and nothing here read it. Each test's time is kept (and the slowest
    # named in the log), so a shard creeping towards its job's limit shows which tests grew.
    "python": _pytest(
        "python", *APP_LANES, *PARALLEL, "--junitxml=.tmp/test-times/python-tests.xml", "--durations=25",
        marker=f"not slow and {DETERMINISTIC}",
    ),
    # The nightly pass: the same lanes with the slow tests, split the same way.
    "python-full": _pytest(
        "python-full", *APP_LANES, *PARALLEL, "--cov=src/row_bot", "--cov-report=xml:.tmp/coverage/python-full.xml",
        env=COVERAGE_ENV,
    ),
    # The nightly pass without coverage (Windows and macOS nightly jobs).
    "deterministic": _pytest("deterministic", *APP_LANES, *PARALLEL),
    # OS-sensitive tests; CI runs them on Windows (the shipped Python 3.13) and macOS.
    "platform": _pytest("platform", "tests", *PARALLEL, marker=f"platform and not slow and {DETERMINISTIC}"),
    "app-smoke": _cmd(
        "app-smoke", "uv", "run", "python", "scripts/smoke_app.py", "--port", "8090", "--timeout", "120",
        env={**TEST_ENV, "ROW_BOT_AUTO_START_OLLAMA": "0"},
    ),
    # The launcher owns its launch secret, so the smoke uses the public probes (B203).
    "launcher-smoke": _cmd(
        "launcher-smoke", "uv", "run", "python", "scripts/smoke_app.py", "--port", "8092", "--timeout", "180",
        "--public-probes", "--", "python", "launcher.py", "--server", "--no-open", "--no-splash", "--no-ollama",
        "--port", "8092",
        env={**TEST_ENV, "ROW_BOT_AUTO_START_OLLAMA": "0"},
    ),
    "contracts": _pytest("contracts", "tests/contracts"),
    "subsystem": _pytest("subsystem", "tests/subsystem", *PARALLEL),
    "installer-contracts": _pytest("installer-contracts", "tests/subsystem/installer", "tests/contracts/installers"),
    "docs": _pytest("docs", "tests/docs", "tests/marketing"),
    # The installation count's collector (services/install-count, N6): its Worker in workerd with a local
    # D1 and rate limiter. Install it first (npm ci --ignore-scripts --prefix services/install-count);
    # Wrangler's own usage metrics stay off.
    "install-count-worker": _cmd(
        "install-count-worker", "node", "services/install-count/node_modules/vitest/vitest.mjs", "run",
        "--root", "services/install-count", env={"WRANGLER_SEND_METRICS": "false"},
    ),
    # The relay for row-bot.ai/railway/ (services/railway-relay): its Worker in workerd, with Railway's API
    # mocked. Install it first (npm ci --ignore-scripts --prefix services/railway-relay).
    "railway-relay-worker": _cmd(
        "railway-relay-worker", "node", "services/railway-relay/node_modules/vitest/vitest.mjs", "run",
        "--root", "services/railway-relay", env={"WRANGLER_SEND_METRICS": "false"},
    ),
    "browser-smoke": _browser_smoke(BROWSER_SMOKE_SPECS),
    "browser-nightly-desktop": _browser("browser-nightly-desktop", *NIGHTLY_RETRY, "--project=chromium-desktop", *_specs(*BROWSER_NIGHTLY_SPECS)),
    "browser-nightly-unified": _browser("browser-nightly-unified", *NIGHTLY_RETRY, "--project=chromium-desktop", *_specs(*BROWSER_UNIFIED_SPECS)),
    "browser-nightly-apps": _browser("browser-nightly-apps", *NIGHTLY_RETRY, "--project=chromium-desktop", *_specs(*BROWSER_APPS_SPECS)),
    "browser-nightly-dedicated": _browser("browser-nightly-dedicated", *NIGHTLY_RETRY, *BROWSER_DEDICATED_PROJECTS),
    "browser-nightly-phone": _browser("browser-nightly-phone", *NIGHTLY_RETRY, "--project=chromium-phone", *_specs(*BROWSER_PHONE_SPECS)),
    # The phone's own path through a Deck and a chat (the target in + › Chat settings, Files, the Chats
    # tab's New chat, Talk before words): the tests tagged @phone, not the whole specs (3.3 min on a phone).
    "browser-nightly-phone-paths": _browser(
        "browser-nightly-phone-paths", *NIGHTLY_RETRY, "--project=chromium-phone", "--grep", "@phone",
        *_specs("unified-resources", "unified-lifecycle"),
    ),
    "browser-firefox": _engine_smoke("firefox", BROWSER_SMOKE_SPECS),
    "browser-webkit": _engine_smoke("webkit", BROWSER_SMOKE_SPECS),
    "browser-budgets": _browser("browser-budgets", "--project=chromium-desktop", *_specs(*BROWSER_BUDGET_SPECS)),
    # The phone's pixel baselines (the other budgets are desktop budgets).
    "browser-budgets-phone": _browser("browser-budgets-phone", "--project=chromium-phone", *_specs("polish-snapshots")),
}


QUALITY = (
    "lock-check",
    "requirements-check",
    "ruff-safety",
    "ruff-deserialization",
    "dependency-requirements",
    "client-platform-boundaries",
    "client-platform-contracts",
)

TIER_COMMANDS: dict[str, tuple[str, ...]] = {
    "quality": QUALITY,
    "client-foundation": ("client-foundation",),
    "client-ahead": ("client-ahead", "client-week-ahead"),
    "python": ("python",),
    "platform": ("runtime-deps", "platform", "launcher-smoke"),
    "browser-smoke": ("browser-smoke",),
    "browser-nightly": (
        "browser-nightly-desktop", "browser-nightly-unified", "browser-nightly-apps", "browser-nightly-dedicated",
        "browser-nightly-phone", "browser-nightly-phone-paths",
    ),
    "browser-firefox": ("browser-firefox",),
    "browser-webkit": ("browser-webkit",),
    "browser-budgets": ("browser-budgets", "browser-budgets-phone"),
    "app-smoke": ("app-smoke",),
    # What the Linux PR lane runs, in one local command.
    "pr": (*QUALITY, "client-foundation", "runtime-deps", "python", "app-smoke"),
    "nightly": (*QUALITY, "client-foundation", "runtime-deps", "python-full", "app-smoke"),
    # The nightly tier's tests alone: nightly.yml's second Linux shard.
    "python-full": ("python-full",),
    "deterministic": ("deterministic",),
    "fast": ("ruff-safety", "ruff-deserialization", "client-platform-boundaries", "client-platform-contracts", "contracts"),
    "dependency-integrity": ("lock-check", "requirements-check", "sync-test", "dependency-requirements", "runtime-deps"),
    "contracts": ("contracts",),
    "subsystem": ("subsystem",),
    "installer-contracts": ("installer-contracts",),
    "docs": ("docs",),
    "install-count": ("install-count-worker",),
    "railway-relay": ("railway-relay-worker",),
}


def _dedupe_commands(names: tuple[str, ...]) -> list[CommandSpec]:
    specs: list[CommandSpec] = []
    seen: set[str] = set()
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        specs.append(COMMANDS[name])
    return specs


def changed_files_from_git(base: str) -> list[str]:
    changed: list[str] = []

    def _append_names(argv: tuple[str, ...]) -> bool:
        result = subprocess.run(
            argv,
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode != 0:
            return False
        for line in result.stdout.splitlines():
            name = line.strip()
            if name and name not in changed:
                changed.append(name)
        return True

    if not _append_names(("git", "diff", "--name-only", f"{base}...HEAD")):
        _append_names(("git", "diff", "--name-only", base))
    _append_names(("git", "diff", "--name-only", "HEAD"))
    _append_names(("git", "ls-files", "--others", "--exclude-standard"))
    return changed


# Tests that read every file under some folder, so a change to any one of them can fail them: which changes, and the tests.
WHOLE_TREE_TESTS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("tests/", "src/row_bot/"), ("tests/subsystem/installer/test_platform_marker.py",)),
    (("src/row_bot/",), ("tests/subsystem/regression/test_backend_text_encoding.py",)),
    ((".github/", "installer/", "scripts/"),
     ("tests/contracts/installers", "tests/subsystem/installer/test_test_matrix_runner.py")),
)


def changed_test_paths(changed_files: list[str], root: Path = REPO_ROOT) -> list[str]:
    """The tests for changed files, by convention: changed test files themselves;
    for `src/row_bot/<package>/...` the `tests/<lane>/<package>` folders; for
    `src/row_bot/<module>.py` the `test_<module>*.py` files. And the quick tests
    that read the whole tree. A local shortcut: the PR lane runs everything."""
    selected: list[str] = []
    for name in (path.replace("\\", "/") for path in changed_files):
        parts = name.split("/")
        if parts[0] == "tests" and parts[-1].startswith("test_") and name.endswith(".py"):
            candidates = [root / name]
        elif name.startswith("src/row_bot/") and len(parts) > 3:
            candidates = [root / "tests" / lane / parts[2] for lane in ("contracts", "subsystem", "integration")]
        elif name.startswith("src/row_bot/") and name.endswith(".py"):
            candidates = sorted((root / "tests").rglob(f"test_{Path(name).stem}*.py"))
        else:
            candidates = []
        for candidate in candidates:
            relative = candidate.relative_to(root).as_posix()
            if candidate.exists() and relative not in selected:
                selected.append(relative)
    for folders, tests in WHOLE_TREE_TESTS:
        if any(path.replace("\\", "/").startswith(folders) for path in changed_files):
            selected.extend(test for test in tests if (root / test).exists() and test not in selected)
    return selected


def changed_commands(changed_files: list[str]) -> list[CommandSpec]:
    changed_files = [path.replace("\\", "/") for path in changed_files]
    python_files = [path for path in changed_files if path.endswith(".py")]
    commands: list[CommandSpec] = []
    # The quick half of CI's quality job, first: seconds each, and each only for a change that can fail it.
    if python_files:
        commands.append(COMMANDS["ruff-safety"])
    if any(path.startswith("src/") or path in {"app.py", "launcher.py"} for path in python_files):
        commands.append(COMMANDS["ruff-deserialization"])
    if any(path.startswith("src/row_bot/") or path == "scripts/check_client_platform_boundaries.py"
           for path in python_files):
        commands.append(COMMANDS["client-platform-boundaries"])
    if any(path.startswith(("src/row_bot/api/", "contracts/client-platform/"))
           or path == "scripts/generate_client_platform_contracts.py" for path in changed_files):
        commands.append(COMMANDS["client-platform-contracts"])
    if any(path.startswith(("frontend/", "contracts/client-platform/"))
           or path == "scripts/run_client_checks.py" for path in changed_files):
        commands.append(COMMANDS["client-foundation"])
    if any(path in {"pyproject.toml", "uv.lock", "requirements.txt", "scripts/dependency_requirements.py",
                    "scripts/export_locked_requirements.py"} for path in changed_files):
        commands.extend(COMMANDS[name] for name in ("lock-check", "requirements-check", "dependency-requirements"))
    if any(path.startswith("services/install-count/") for path in changed_files):
        commands.append(COMMANDS["install-count-worker"])
    if any(path.startswith("services/railway-relay/") for path in changed_files):
        commands.append(COMMANDS["railway-relay-worker"])
    if paths := changed_test_paths(changed_files):
        commands.append(_pytest("changed-tests", *paths))
    return commands


def commands_for_tier(tier: str, changed_files: list[str] | None = None) -> list[CommandSpec]:
    if tier == "changed":
        return changed_commands(changed_files or [])
    if tier not in TIER_COMMANDS:
        raise KeyError(f"unknown tier: {tier}")
    # CI splits the browser smoke set across jobs, as it splits the python tier, on every engine.
    shard = os.environ.get("ROW_BOT_TEST_SHARD", "").strip()
    if tier == "browser-smoke" and shard:
        # With the nightly specs this change may break: one alone can take 4 minutes, so the jobs share them too.
        extras = smoke_extras()
        specs = smoke_shard(shard, BROWSER_SMOKE_SPECS + extras)
        if extras:
            print(f"browser-smoke: of those, this job runs {', '.join(set(extras) & set(specs)) or 'none'}", flush=True)
        return [_browser_smoke(specs)]
    if tier == "browser-smoke" and (extras := smoke_extras()):
        return [_browser_smoke(BROWSER_SMOKE_SPECS + extras)]
    if shard and tier in {"browser-firefox", "browser-webkit"}:
        return [_engine_smoke(tier.removeprefix("browser-"), smoke_shard(shard))]
    return _dedupe_commands(TIER_COMMANDS[tier])


def run_commands(commands: list[CommandSpec], *, continue_on_failure: bool) -> int:
    exit_code = 0
    for spec in commands:
        print(f":: {spec.name}: {spec.display()}", flush=True)
        env = {**os.environ, **spec.env}
        result = subprocess.run(spec.argv, cwd=REPO_ROOT, env=env, check=False)
        if result.returncode != 0:
            exit_code = result.returncode
            if not continue_on_failure:
                return exit_code
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run Row-Bot's explicit local/CI test matrix tiers.")
    parser.add_argument(
        "tier",
        choices=sorted([*TIER_COMMANDS.keys(), "changed"]),
        help="Matrix tier to run.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print commands without executing them.")
    parser.add_argument("--json-plan", action="store_true", help="Print the command plan as JSON.")
    parser.add_argument("--continue-on-failure", action="store_true", help="Run remaining commands after a failure.")
    parser.add_argument("--base", default="origin/main", help="Git base for the changed tier.")
    parser.add_argument("--changed-file", action="append", default=[], help="Changed file path for deterministic tests.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.tier.startswith("browser-") and (unlisted := unlisted_specs()):
        print(f"No browser set runs {', '.join(unlisted)}: add each to BROWSER_SMOKE_SPECS, BROWSER_NIGHTLY_SPECS "
              "or the set that fits, in scripts/run_test_matrix.py.", file=sys.stderr)
        return 2
    changed_files = args.changed_file or (changed_files_from_git(args.base) if args.tier == "changed" else [])
    commands = commands_for_tier(args.tier, changed_files=changed_files)
    if args.tier == "changed":
        from scripts.browser_near_specs import describe, pick

        # Only said: CI's "Nearby browser specs" job runs them. On stderr, beside --json-plan's output.
        for line in describe(pick(changed_files)):
            print(line, file=sys.stderr, flush=True)

    if args.json_plan:
        print(json.dumps({"tier": args.tier, "commands": [spec.as_dict() for spec in commands]}, indent=2))
    elif args.dry_run:
        for spec in commands:
            print(f":: {spec.name}: {spec.display()}")

    if args.dry_run:
        return 0
    return run_commands(commands, continue_on_failure=args.continue_on_failure)


if __name__ == "__main__":
    raise SystemExit(main())
